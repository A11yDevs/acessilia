"""Live ``document.text.repair_unicode@1`` calls (#804 F2/F3, C-03, issue #1118).

Replaces the local ``docstruct.text.unicode_repair``/``docstruct.text.negation_overlay``
algorithms with bounded, page-aligned batch calls. Request and response stay
plain JSON dicts: this module only moves bytes, partitions elements by page
within the published request limits, and builds requests from
:class:`ManifestElement`, the same division ``toolbox_fusion_candidate_provider``
uses for ``document.fusion.candidate@1``.

Batching invariants (Architect addendum for #1118 / PR #1133):

- **Page-aligned atomic units:** negation-overlay host resolution in Toolbox
  (``operations/unicode_repair.py``) is strictly intra-page, so a page group
  is never split across batches. Unnumbered elements form an isolated group
  that is never combined with numbered pages.
- **D1 (two-step document-wide threshold):** detection probes every included
  batch and aggregates ``document_evidence`` linearly; multi-batch repair first
  runs a ``mode="detect"`` probe over all included batches to compute the
  document-wide ``allow_standalone_override`` boolean once and forces that
  override on every ``mode="repair"`` batch. Single-batch documents skip the
  probe and call ``mode="repair"`` directly.
- **D2 / D4 (partial degradation with structured visibility):** a single page
  group that alone exceeds ``MAX_ELEMENTS`` or ``MAX_PAYLOAD_BYTES`` is
  excluded before any network call, signaled via a structured
  ``legacy-unicode-batch-overflow`` :class:`Observation` carrying the offending
  page and ``pages_excluded`` evidence, while the remaining pages are still
  detected and repaired over their own aggregate.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from acessilia_core.config import ToolboxConfig
from acessilia_core.hashing import json_size
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    MSG_OBSERVATION_LEGACY_UNICODE_BATCH_OVERFLOW,
    MSG_OBSERVATION_LEGACY_UNICODE_RECOVERY_SKIPPED,
)
from acessilia_core.logger import logger
from acessilia_core.manifest.detectors.text import normalize_unicode_mode
from acessilia_core.manifest.models import ManifestElement, Observation
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox.clients import ToolboxUnicodeRepairClient
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxError,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
)
from acessilia_sdk.toolbox.recovery import is_automatic_recovery

CONTRACT = "unicode-repair@1"
RepairMode = Literal["detect", "repair"]
LimitKind = Literal["elements", "bytes"]

#: Observation kind emitted when a single page group alone exceeds the
#: ``document.text.repair_unicode@1`` request bounds (follows the
#: ``UNSTRUCTURED_PAGE_OBSERVATION_KIND`` module-constant precedent).
UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND = "legacy-unicode-batch-overflow"

#: Observation kind emitted when the legacy-Unicode detect probe is skipped
#: because the manifest is being rebuilt from a retained extraction during
#: automatic recovery (#1142): a new Toolbox submission is forbidden, so the
#: skip must stay visible instead of looking identical to a disabled feature
#: or an absent Toolbox (payload.py's ``_is_payload_cacheable`` reads this
#: kind to keep the result out of the cache).
UNICODE_REPAIR_RECOVERY_SKIPPED_OBSERVATION_KIND = "legacy-unicode-recovery-skipped"

#: Published element-count limit from ``unicode-repair-request@1.json``
#: (``properties.elements.maxItems``, Toolbox commit ``8d77f359``). Hardcoded
#: in Core because no generated SDK DTO exists for this capability.
MAX_ELEMENTS = 2_000

#: Published serialized UTF-8 byte cap for the complete request payload from
#: ``unicode-repair-request@1.json`` / ``docs/unicode-repair.md`` (Toolbox
#: commit ``8d77f359``; hardcoded in Core, mirroring
#: ``text_normalization.MAX_PAYLOAD_BYTES``).
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024

#: Slack, in PDF points, when finding the element a negation slash lies in
#: (mirrors the retired ``pipeline.elements._OVERLAY_HOST_TOLERANCE``).
OVERLAY_HOST_TOLERANCE = 1.5

#: Word-internal spaced accents needed before standalone ones are treated as
#: the same extraction defect (mirrors the retired
#: ``pipeline.handlers.unicode_repair._UNICODE_STANDALONE_SPACING_MIN``).
STANDALONE_SPACING_MIN = 5

#: Integer counters summed linearly across ``mode="detect"`` batches.
_EVIDENCE_COUNTER_KEYS: tuple[str, ...] = (
    "elements_with_signal",
    "combining_runs",
    "combining_marks",
    "dotless",
    "spacing_diacritics",
    "spacing_word_internal",
    "replacement_characters",
)

#: Separator length in bytes used by ``json.dumps(request, ensure_ascii=False)``
#: in ``ToolboxUnicodeRepairClient.repair`` (``", "``).
_JSON_ITEM_SEPARATOR_BYTES = 2

#: Manifest element type -> capability ``block_type``. Absent keys (formula,
#: picture, code, ...) are "formula" when the type is literally ``formula``
#: (the capability's own ``host-is-latex`` exception needs it), else "other":
#: never a repair target, but still a possible overlay host.
_BLOCK_TYPES: dict[str, str] = {
    "paragraph": "prose",
    "list_item": "prose",
    "caption": "prose",
    "footnote": "prose",
    "page_header": "prose",
    "page_footer": "prose",
    "heading": "heading",
    "title": "heading",
    "table": "table",
}

#: Soft refusals the capability's own taxonomy raises (InvalidInputError,
#: UnsupportedMediaTypeError, ProviderExecutionError, ProviderTimeoutError,
#: provider/catalogue unavailability, ...): degrade to "no evidence", the
#: same tier ``_handle_norm_fix_method`` soft-declines. Authority/cancellation
#: errors are listed separately below and are never in this tuple: they must
#: propagate instead.
_SOFT_REFUSALS: tuple[type[Exception], ...] = (ToolboxError, ValueError)
#: Must propagate unconverted: an uncertain or cancelled operation, never
#: treated as "the capability declined" (existing policy, mirrors
#: ``_handle_norm_fix_method``'s own tiering in text_normalization.py).
_PROPAGATING_ERRORS: tuple[type[Exception], ...] = (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
)


@dataclass(frozen=True)
class ExcludedUnicodeRepairPage:
    """One atomic page group that alone exceeds the capability request bounds."""

    page_number: int | None
    element_ids: tuple[str, ...]
    element_count: int
    payload_bytes: int
    limit: LimitKind


@dataclass(frozen=True)
class UnicodeRepairBatch:
    """One bounded, page-aligned subset of elements for ``unicode-repair@1``."""

    pages: tuple[int | None, ...]
    elements: tuple[ManifestElement, ...]
    payload_bytes: int


@dataclass(frozen=True)
class UnicodeRepairPartition:
    """Result of page-aligned partitioning: bounded batches plus excluded pages."""

    batches: tuple[UnicodeRepairBatch, ...]
    excluded_pages: tuple[ExcludedUnicodeRepairPage, ...]

    @property
    def pages_excluded(self) -> list[int | None]:
        return [item.page_number for item in self.excluded_pages]


@dataclass(frozen=True)
class UnicodeRepairDetection:
    """Aggregated detect-mode evidence together with any overflow observations."""

    evidence: dict[str, Any] | None
    excluded_pages: tuple[ExcludedUnicodeRepairPage, ...] = ()
    observations: tuple[Observation, ...] = ()


@dataclass(frozen=True)
class UnicodeRepairExecution:
    """Collected repair-mode responses (before applying) plus overflow metadata."""

    responses: tuple[dict[str, Any], ...]
    excluded_pages: tuple[ExcludedUnicodeRepairPage, ...] = ()
    observations: tuple[Observation, ...] = ()
    allow_standalone_applied: bool | None = None


def _block_type(element: ManifestElement) -> str:
    if element.type in _BLOCK_TYPES:
        return _BLOCK_TYPES[element.type]
    return "formula" if element.type == "formula" else "other"


def _element_page_key(element: ManifestElement) -> int | None:
    """Page group key matching the ``page_number`` sent on the wire.

    Elements with provenance use ``provenance[0].page_number`` (same rule as
    :func:`_page_and_bbox`, so a multi-page table belongs to its first page);
    elements without provenance use ``element.page_number``, keeping truly
    unnumbered elements (``None``) in an isolated group.
    """
    if element.provenance:
        return element.provenance[0].page_number
    return element.page_number


def _page_label(page_number: int | None) -> str:
    return str(page_number) if page_number is not None else "unnumbered"


def _page_and_bbox(element: ManifestElement) -> tuple[int, dict[str, Any] | None]:
    """The element's representative ``(page_number, bbox)`` for this batch.

    The first provenance entry, matching the convention already used
    elsewhere in the core to expose a single page/box externally
    (``detectors/types.py``, ``manifest/slides.py``). The published
    ``unicode-repair-request@1`` schema accepts a single ``(page_number, bbox)``
    per element id, so a multi-page element (such as a table spanning a page
    break) is represented only by ``provenance[0]``: a detached slash on a
    later page of that table intentionally resolves to ``"no-host"`` rather
    than matching across pages (covered by
    ``TestNegationOverlays.test_detached_slash_on_later_page_of_multipage_table_is_no_host``).
    """
    page_number = element.page_number or 1
    if not element.provenance:
        return page_number, None
    provenance = element.provenance[0]
    page_number = provenance.page_number or page_number
    if provenance.bbox is None:
        return page_number, None
    box = provenance.bbox
    return page_number, {
        "left": box.left,
        "top": box.top,
        "right": box.right,
        "bottom": box.bottom,
        "coord_origin": box.coord_origin,
    }


def _element_payload(element: ManifestElement) -> dict[str, Any]:
    page_number, bbox = _page_and_bbox(element)
    is_table = element.type == "table"
    return {
        "id": element.id,
        "block_type": _block_type(element),
        "page_number": page_number,
        "bbox": bbox,
        "text": None if is_table else element.text,
        "table_ast": element.metadata.get("table_ast") if is_table else None,
        "overlay_already_resolved": "negation_overlay" in element.metadata,
    }


def build_request(
    elements: Sequence[ManifestElement],
    *,
    mode: RepairMode,
    language: str,
    allow_standalone_override: bool | None = None,
) -> dict[str, Any]:
    """The wire request for one batch call over ``elements``."""
    return {
        "contract": CONTRACT,
        "mode": mode,
        "language": language or "pt-BR",
        "policy": {
            "standalone_spacing_min": STANDALONE_SPACING_MIN,
            "allow_standalone_override": allow_standalone_override,
            "overlay_host_tolerance": OVERLAY_HOST_TOLERANCE,
        },
        "elements": [_element_payload(element) for element in elements],
    }


def _envelope_base_bytes(*, language: str) -> int:
    """Worst-case serialized byte size for an empty ``elements`` request.

    ``mode="detect"`` and ``mode="repair"`` are both 6 bytes, while
    ``allow_standalone_override=False`` (``false``, 5 bytes) is the longest
    override serialization (``null``/``true`` are 4 bytes). Measuring against
    ``False`` guarantees every batch fits under both probe and repair modes.
    """
    return json_size(
        build_request(
            [],
            mode="repair",
            language=language,
            allow_standalone_override=False,
        )
    )


def _group_serialized_inner_bytes(elements: Sequence[ManifestElement]) -> int:
    """Serialized bytes of ``elements`` joined with ``", "`` inside the JSON array."""
    total = sum(json_size(_element_payload(element)) for element in elements)
    return total + _JSON_ITEM_SEPARATOR_BYTES * (len(elements) - 1)


def _check_group_overflow(
    page_key: int | None,
    group_elements: Sequence[ManifestElement],
    *,
    standalone_bytes: int,
    element_limit: int,
    byte_limit: int,
) -> ExcludedUnicodeRepairPage | None:
    count = len(group_elements)
    limit: LimitKind | None = None
    if count > element_limit:
        limit = "elements"
    elif standalone_bytes > byte_limit:
        limit = "bytes"
    if limit is None:
        return None
    return ExcludedUnicodeRepairPage(
        page_number=page_key,
        element_ids=tuple(element.id for element in group_elements),
        element_count=count,
        payload_bytes=standalone_bytes,
        limit=limit,
    )


def _pack_numbered_groups(
    groups: dict[int | None, list[ManifestElement]],
    *,
    base_bytes: int,
    element_limit: int,
    byte_limit: int,
) -> tuple[list[UnicodeRepairBatch], list[ExcludedUnicodeRepairPage]]:
    batches: list[UnicodeRepairBatch] = []
    excluded: list[ExcludedUnicodeRepairPage] = []
    pending_pages: list[int | None] = []
    pending_elements: list[ManifestElement] = []
    pending_bytes = base_bytes

    for page_key in sorted(key for key in groups if key is not None):
        group_elements = groups[page_key]
        group_inner_bytes = _group_serialized_inner_bytes(group_elements)
        standalone_bytes = base_bytes + group_inner_bytes
        overflow = _check_group_overflow(
            page_key,
            group_elements,
            standalone_bytes=standalone_bytes,
            element_limit=element_limit,
            byte_limit=byte_limit,
        )
        if overflow is not None:
            excluded.append(overflow)
            continue

        if pending_elements and (
            len(pending_elements) + len(group_elements) > element_limit
            or pending_bytes + _JSON_ITEM_SEPARATOR_BYTES + group_inner_bytes
            > byte_limit
        ):
            batches.append(
                UnicodeRepairBatch(
                    pages=tuple(pending_pages),
                    elements=tuple(pending_elements),
                    payload_bytes=pending_bytes,
                )
            )
            pending_pages, pending_elements, pending_bytes = [], [], base_bytes

        pending_bytes = (
            pending_bytes + _JSON_ITEM_SEPARATOR_BYTES + group_inner_bytes
            if pending_elements
            else standalone_bytes
        )
        pending_pages.append(page_key)
        pending_elements.extend(group_elements)

    if pending_elements:
        batches.append(
            UnicodeRepairBatch(
                pages=tuple(pending_pages),
                elements=tuple(pending_elements),
                payload_bytes=pending_bytes,
            )
        )
    return batches, excluded


def partition_unicode_repair_batches(
    elements: Sequence[ManifestElement],
    *,
    language: str = "pt-BR",
    max_elements: int | None = None,
    max_payload_bytes: int | None = None,
) -> UnicodeRepairPartition:
    """Partition ``elements`` into page-aligned batches within request limits.

    Pages are ordered deterministically in ascending ``page_number`` order while
    preserving relative element order within each page. Truly unnumbered
    elements (no ``provenance`` and ``page_number is None``) form an isolated
    group that is never combined into a batch with numbered pages.

    Any single page group that alone exceeds ``max_elements`` or
    ``max_payload_bytes`` is excluded rather than split, preserving intra-page
    overlay/host resolution and enabling partial degradation (D4).
    """
    if not elements:
        return UnicodeRepairPartition(batches=(), excluded_pages=())

    element_limit = MAX_ELEMENTS if max_elements is None else max_elements
    byte_limit = MAX_PAYLOAD_BYTES if max_payload_bytes is None else max_payload_bytes
    base_bytes = _envelope_base_bytes(language=language)

    groups: dict[int | None, list[ManifestElement]] = {}
    for element in elements:
        groups.setdefault(_element_page_key(element), []).append(element)

    batches, excluded = _pack_numbered_groups(
        groups,
        base_bytes=base_bytes,
        element_limit=element_limit,
        byte_limit=byte_limit,
    )

    if None in groups:
        unnumbered = groups[None]
        standalone_bytes = base_bytes + _group_serialized_inner_bytes(unnumbered)
        overflow = _check_group_overflow(
            None,
            unnumbered,
            standalone_bytes=standalone_bytes,
            element_limit=element_limit,
            byte_limit=byte_limit,
        )
        if overflow is not None:
            excluded.append(overflow)
        else:
            batches.append(
                UnicodeRepairBatch(
                    pages=(None,),
                    elements=tuple(unnumbered),
                    payload_bytes=standalone_bytes,
                )
            )

    return UnicodeRepairPartition(
        batches=tuple(batches),
        excluded_pages=tuple(excluded),
    )


def build_overflow_observations(
    excluded_pages: Sequence[ExcludedUnicodeRepairPage],
) -> tuple[Observation, ...]:
    """Build structured ``legacy-unicode-batch-overflow`` observations for excluded pages."""
    if not excluded_pages:
        return ()
    pages_excluded: list[int | None] = [page.page_number for page in excluded_pages]
    observations: list[Observation] = []
    for page in excluded_pages:
        suffix = f"{page.page_number:04d}" if page.page_number is not None else "unnumbered"
        label = _page_label(page.page_number)
        observations.append(
            Observation(
                id=f"observation-{UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND}-{suffix}",
                kind=UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND,
                severity="error",
                message=t(MSG_OBSERVATION_LEGACY_UNICODE_BATCH_OVERFLOW).format(
                    page=label,
                    limit=page.limit,
                    elements=page.element_count,
                    payload_bytes=page.payload_bytes,
                ),
                target_ids=list(page.element_ids),
                evidence={
                    "page_number": page.page_number,
                    "element_count": page.element_count,
                    "payload_bytes": page.payload_bytes,
                    "limit": page.limit,
                    "pages_excluded": list(pages_excluded),
                },
            )
        )
    return tuple(observations)


def _log_excluded_pages(
    excluded_pages: Sequence[ExcludedUnicodeRepairPage], *, stage: str
) -> None:
    for page in excluded_pages:
        logger.error(
            "Legacy-Unicode {} excluded oversized page {} "
            "(limit={}, elements={}, payload_bytes={})",
            stage,
            _page_label(page.page_number),
            page.limit,
            page.element_count,
            page.payload_bytes,
        )


async def _call(toolbox: ToolboxConfig, request: dict[str, Any]) -> dict[str, Any]:
    client = make_toolbox_client(ToolboxUnicodeRepairClient, toolbox)
    try:
        return await client.repair(request, use_remote_cache=toolbox.use_remote_cache)
    finally:
        await client.close()


def _unwrap_document(envelope: Any) -> dict[str, Any]:
    """Extract the ``unicode-repair@1`` payload from the Toolbox response envelope."""
    document = envelope.get("document") if isinstance(envelope, dict) else None
    if not isinstance(document, dict):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox unicode repair capability answered without a document object"
        )
    return document


def _extract_binding_versions(document: dict[str, Any]) -> dict[str, str]:
    binding = document.get("binding")
    versions = binding.get("versions") if isinstance(binding, dict) else None
    if not isinstance(versions, dict) or not all(
        isinstance(key, str) and isinstance(value, str)
        for key, value in versions.items()
    ):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox unicode repair capability answered without valid binding.versions"
        )
    return versions


def _check_binding_versions(documents: Sequence[dict[str, Any]]) -> None:
    """Verify every batch response in one logical execution carries identical ``binding.versions``."""
    if not documents:
        return
    expected = _extract_binding_versions(documents[0])
    for document in documents[1:]:
        actual = _extract_binding_versions(document)
        if actual != expected:
            raise ToolboxProviderOutputInvalid(
                "The Toolbox unicode repair batches returned inconsistent "
                f"binding.versions: {expected!r} != {actual!r}"
            )


def _aggregate_document_evidence(
    documents: Sequence[dict[str, Any]],
    *,
    pages_excluded: Sequence[int | None] = (),
) -> dict[str, Any] | None:
    """Linearly sum ``document_evidence`` counters across included batch responses."""
    if not documents:
        return None
    totals = {key: 0 for key in _EVIDENCE_COUNTER_KEYS}
    for document in documents:
        evidence = document.get("document_evidence")
        if not isinstance(evidence, dict):
            return None
        for key in _EVIDENCE_COUNTER_KEYS:
            totals[key] += int(evidence.get(key, 0) or 0)
    aggregated: dict[str, Any] = {
        **totals,
        "allow_standalone_applied": totals["spacing_word_internal"]
        >= STANDALONE_SPACING_MIN,
    }
    if pages_excluded:
        aggregated["pages_excluded"] = list(pages_excluded)
    return aggregated


async def _run_detect_batches(
    toolbox: ToolboxConfig,
    batches: Sequence[UnicodeRepairBatch],
    *,
    language: str,
) -> list[dict[str, Any]]:
    client = make_toolbox_client(ToolboxUnicodeRepairClient, toolbox)
    documents: list[dict[str, Any]] = []
    try:
        total = len(batches)
        for index, batch in enumerate(batches, start=1):
            logger.debug(
                "Unicode repair detect batch {}/{}: pages={}, elements={}, bytes={}",
                index,
                total,
                batch.pages,
                len(batch.elements),
                batch.payload_bytes,
            )
            request = build_request(
                batch.elements,
                mode="detect",
                language=language,
                allow_standalone_override=None,
            )
            envelope = await client.repair(
                request, use_remote_cache=toolbox.use_remote_cache
            )
            documents.append(_unwrap_document(envelope))
    finally:
        await client.close()
    _check_binding_versions(documents)
    return documents


async def _run_repair_batches(
    toolbox: ToolboxConfig,
    batches: Sequence[UnicodeRepairBatch],
    *,
    language: str,
) -> tuple[list[dict[str, Any]], bool | None]:
    client = make_toolbox_client(ToolboxUnicodeRepairClient, toolbox)
    try:
        total = len(batches)
        if total == 1:
            batch = batches[0]
            logger.debug(
                "Unicode repair batch 1/1: pages={}, elements={}, bytes={}",
                batch.pages,
                len(batch.elements),
                batch.payload_bytes,
            )
            request = build_request(
                batch.elements,
                mode="repair",
                language=language,
                allow_standalone_override=None,
            )
            envelope = await client.repair(
                request, use_remote_cache=toolbox.use_remote_cache
            )
            document = _unwrap_document(envelope)
            _check_binding_versions([document])
            evidence = document.get("document_evidence")
            applied = (
                bool(evidence.get("allow_standalone_applied"))
                if isinstance(evidence, dict)
                and "allow_standalone_applied" in evidence
                else None
            )
            return [document], applied

        probe_documents: list[dict[str, Any]] = []
        for index, batch in enumerate(batches, start=1):
            logger.debug(
                "Unicode repair probe batch {}/{}: pages={}, elements={}, bytes={}",
                index,
                total,
                batch.pages,
                len(batch.elements),
                batch.payload_bytes,
            )
            probe_request = build_request(
                batch.elements,
                mode="detect",
                language=language,
                allow_standalone_override=None,
            )
            probe_envelope = await client.repair(
                probe_request, use_remote_cache=toolbox.use_remote_cache
            )
            probe_documents.append(_unwrap_document(probe_envelope))

        _check_binding_versions(probe_documents)
        probe_evidence = _aggregate_document_evidence(probe_documents)
        if probe_evidence is None:
            raise ToolboxProviderOutputInvalid(
                "The Toolbox unicode repair detect probe answered without document_evidence"
            )
        allow_standalone_override = bool(probe_evidence["allow_standalone_applied"])

        repair_documents: list[dict[str, Any]] = []
        for index, batch in enumerate(batches, start=1):
            logger.debug(
                "Unicode repair batch {}/{}: pages={}, elements={}, bytes={}, "
                "allow_standalone_override={}",
                index,
                total,
                batch.pages,
                len(batch.elements),
                batch.payload_bytes,
                allow_standalone_override,
            )
            repair_request = build_request(
                batch.elements,
                mode="repair",
                language=language,
                allow_standalone_override=allow_standalone_override,
            )
            repair_envelope = await client.repair(
                repair_request, use_remote_cache=toolbox.use_remote_cache
            )
            repair_documents.append(_unwrap_document(repair_envelope))

        _check_binding_versions([*probe_documents, *repair_documents])
        return repair_documents, allow_standalone_override
    finally:
        await client.close()


def call_unicode_repair(
    elements: list[ManifestElement],
    *,
    mode: RepairMode,
    language: str,
    toolbox: ToolboxConfig,
    allow_standalone_override: bool | None = None,
) -> dict[str, Any]:
    """Run ``document.text.repair_unicode@1`` once, synchronously.

    Unwraps ``envelope["document"]`` once so both detection and repair read
    the ``unicode-repair@1`` result payload rather than the Toolbox transport
    envelope. Raises the SDK's typed errors unconverted (including
    :class:`ToolboxProviderOutputInvalid` if the envelope has no ``document``
    object): this seam never falls back to a local computation (module
    docstring). The caller decides which kinds degrade gracefully and which
    must propagate; :func:`detect_document_evidence` and
    ``pipeline/handlers/unicode_repair.py`` each apply their own policy.
    """
    request = build_request(
        elements,
        mode=mode,
        language=language,
        allow_standalone_override=allow_standalone_override,
    )
    envelope = run_sync(_call(toolbox, request))
    return _unwrap_document(envelope)


def detect_document_evidence_result(
    elements: list[ManifestElement],
    *,
    language: str,
    toolbox: ToolboxConfig,
) -> UnicodeRepairDetection:
    """Bounded, page-aligned ``mode="detect"`` probe returning evidence and overflow observations."""
    if not elements:
        return UnicodeRepairDetection(evidence=None)

    partition = partition_unicode_repair_batches(elements, language=language)
    observations = build_overflow_observations(partition.excluded_pages)
    if partition.excluded_pages:
        _log_excluded_pages(partition.excluded_pages, stage="detection")

    if not partition.batches:
        return UnicodeRepairDetection(
            evidence=None,
            excluded_pages=partition.excluded_pages,
            observations=observations,
        )

    try:
        documents = run_sync(
            _run_detect_batches(toolbox, partition.batches, language=language)
        )
    except _PROPAGATING_ERRORS:
        raise
    except _SOFT_REFUSALS as exc:
        logger.warning("Legacy-Unicode detection refused: {}", exc)
        return UnicodeRepairDetection(
            evidence=None,
            excluded_pages=partition.excluded_pages,
            observations=observations,
        )

    evidence = _aggregate_document_evidence(
        documents, pages_excluded=partition.pages_excluded
    )
    return UnicodeRepairDetection(
        evidence=evidence,
        excluded_pages=partition.excluded_pages,
        observations=observations,
    )


def detect_document_evidence(
    elements: list[ManifestElement],
    *,
    language: str,
    toolbox: ToolboxConfig,
) -> dict[str, Any] | None:
    """Aggregated ``mode="detect"`` ``document_evidence`` across bounded batches, or ``None``.

    ``None`` means: nothing to inspect (``elements`` is empty or every page
    alone exceeded the request limits), the capability/provider refused (an
    ordinary :class:`ToolboxError` or :class:`ValueError`), or any other
    non-propagating condition -- the detector then emits no legacy-Unicode
    need, never a local docstruct fallback (Coordinator decision, #1118).
    Cancellation, authority-class, and contract-violation errors propagate
    unconverted instead of being treated as a refusal.
    """
    return detect_document_evidence_result(
        elements, language=language, toolbox=toolbox
    ).evidence


def _recovery_skipped_unicode_observation() -> Observation:
    return Observation(
        id=f"observation-{UNICODE_REPAIR_RECOVERY_SKIPPED_OBSERVATION_KIND}",
        kind=UNICODE_REPAIR_RECOVERY_SKIPPED_OBSERVATION_KIND,
        severity="warning",
        message=t(MSG_OBSERVATION_LEGACY_UNICODE_RECOVERY_SKIPPED),
        evidence={"reason": "automatic-recovery"},
    )


def detect_evidence_if_enabled_result(
    elements: list[ManifestElement],
    *,
    legacy_unicode_repair: str,
    language: str,
    toolbox: ToolboxConfig | None,
) -> UnicodeRepairDetection:
    """:func:`detect_document_evidence_result`, skipped when nothing calls it.

    No ``toolbox`` or ``legacy_unicode_repair == "off"`` each mean the probe
    was never going to run anyway: evidence is ``None``, unmarked. During
    automatic recovery (#1142), the probe would otherwise call with a
    configured Toolbox and an enabled mode, but no new submission is
    admitted; that skip is not an ordinary negative result, so it is marked
    with a ``legacy-unicode-recovery-skipped`` observation, which also keeps
    the resulting payload out of the cache (#1142 correction, RV-01).
    """
    if toolbox is None or normalize_unicode_mode(legacy_unicode_repair) == "off":
        return UnicodeRepairDetection(evidence=None)
    if is_automatic_recovery():
        return UnicodeRepairDetection(
            evidence=None, observations=(_recovery_skipped_unicode_observation(),)
        )
    return detect_document_evidence_result(
        elements, language=language, toolbox=toolbox
    )


def detect_evidence_if_enabled(
    elements: list[ManifestElement],
    *,
    legacy_unicode_repair: str,
    language: str,
    toolbox: ToolboxConfig | None,
) -> dict[str, Any] | None:
    """:func:`detect_document_evidence`, skipped when there is nothing to call.

    No ``toolbox`` (the caller has none to call with) or ``"off"`` (the
    feature is disabled) each mean: do not call, evidence is ``None``. One
    line for ``build_processing_manifest``/``_handle_rescue_omitted_method``,
    the two callers that gate their own live call on both conditions (#1118).
    """
    return detect_evidence_if_enabled_result(
        elements,
        legacy_unicode_repair=legacy_unicode_repair,
        language=language,
        toolbox=toolbox,
    ).evidence


def repair_unicode_batches(
    elements: list[ManifestElement],
    *,
    language: str,
    toolbox: ToolboxConfig,
) -> UnicodeRepairExecution:
    """Collect bounded, page-aligned ``mode="repair"`` responses without mutating elements.

    Multi-batch inputs run a ``mode="detect"`` probe across all included
    batches first so ``allow_standalone_override`` is decided once
    document-wide over the included pages and forced identically on every
    repair batch (D1). Oversized single pages are excluded before any network
    call and reported through ``excluded_pages``/``observations`` (D4).
    """
    partition = partition_unicode_repair_batches(elements, language=language)
    observations = build_overflow_observations(partition.excluded_pages)
    if partition.excluded_pages:
        _log_excluded_pages(partition.excluded_pages, stage="repair")

    if not partition.batches:
        return UnicodeRepairExecution(
            responses=(),
            excluded_pages=partition.excluded_pages,
            observations=observations,
            allow_standalone_applied=None,
        )

    responses, allow_standalone = run_sync(
        _run_repair_batches(toolbox, partition.batches, language=language)
    )
    return UnicodeRepairExecution(
        responses=tuple(responses),
        excluded_pages=partition.excluded_pages,
        observations=observations,
        allow_standalone_applied=allow_standalone,
    )


__all__ = [
    "CONTRACT",
    "MAX_ELEMENTS",
    "MAX_PAYLOAD_BYTES",
    "OVERLAY_HOST_TOLERANCE",
    "STANDALONE_SPACING_MIN",
    "UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND",
    "UNICODE_REPAIR_RECOVERY_SKIPPED_OBSERVATION_KIND",
    "ExcludedUnicodeRepairPage",
    "UnicodeRepairBatch",
    "UnicodeRepairDetection",
    "UnicodeRepairExecution",
    "UnicodeRepairPartition",
    "build_overflow_observations",
    "build_request",
    "call_unicode_repair",
    "detect_document_evidence",
    "detect_document_evidence_result",
    "detect_evidence_if_enabled",
    "detect_evidence_if_enabled_result",
    "partition_unicode_repair_batches",
    "repair_unicode_batches",
]
