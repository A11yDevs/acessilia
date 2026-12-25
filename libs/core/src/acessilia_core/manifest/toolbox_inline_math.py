"""The Core's only seam to ``document.math.mark_inline@1`` (#1132, C-09).

The capability (published by the Toolbox's ``docstruct-math`` provider) finds
the inline math of a typeset PDF in the text layer's fonts and writes it back
as ``$latex$``, in prose elements and inside table cells. This module builds
the closed request from the manifest, verifies the answer against it and keeps
the durable record of what the Core did with it; the adoption policy and the
manifest mutation stay in
:mod:`acessilia_core.pipeline.enrichment.inline_math`.

Division of work (ADR-0032, ``D-F3-4``):

- **The capability computes.** Detection and splicing of each element, the
  assignment of a table's runs to its cells and the claiming of the overlay
  regions a written run lies in. It answers evidence only: it never mutates a
  manifest.
- **The Core decides.** Which elements are targets, which policy applies,
  whether a result is stale, what metadata a decision becomes, and when a
  derived result is renewed stay in the enrichment module.
- **Nothing local replaces it.** The capability is an optional call of its
  methods: its catalogue or binding absence (a Toolbox that does not publish
  it, or does not know or bind its provider) and the ``spans_unavailable``
  status degrade the detection to ``unavailable``, never through a local
  ``docstruct`` call. Authority, cancellation, wait-timeout, recovery and
  contract-violation errors propagate unconverted, and so do an outage, a
  timeout or a missing source artifact -- the executor's failure policy
  decides those (#1162) -- and a refusal of the Core's own request fails the
  method (ADR-0035, ADR-0040).

Request rules (the published ``inline-math@1`` operation object):

- the PDF is the execute envelope's input, by ``artifact_id`` when the
  extractor stored the source or as a file otherwise; ``pages``, ``policy``,
  ``elements`` and ``overlay_candidates`` are the closed parameter object;
- every bbox is sent TOPLEFT, the capability's end-to-end origin: a manifest
  box of another origin is converted with its page height (an unconvertible
  one is left out, as ``docstruct`` used to leave it out);
- every element and overlay carries the Core's own ``input_fingerprint``,
  computed here before the call and echoed verbatim by the capability. The
  Core recomputes it from the current manifest before applying an answer, so a
  stale item is skipped while its fresh siblings still apply.

Observability (option B, ratified 2026-12-10) uses
:mod:`acessilia_core.capability_records` and the existing journal through
:func:`acessilia_core.ports.remote_operation`, like the C-10 seams: one durable
record per logical call in the canonical six states, with the Core's own input
digest (H1), the ids in the scope (H3) and the binding's versions stored
opaquely (H4).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any

from acessilia_core.capability_records import (
    CapabilityDecision,
    clear_capability_failure,
    mark_capability_failure,
    record_decisions,
)
from acessilia_core.config import ToolboxConfig
from acessilia_core.manifest.models import (
    BoundingBox,
    ManifestElement,
    ProcessingManifest,
)
from acessilia_core.manifest.toolbox_docstruct_capabilities import (
    PROPAGATING_ERRORS,
    invalid_answer,
    journal_identity,
    open_client,
    outcome_unknown,
    request_digest,
    retryable,
    terminal_state,
)
from acessilia_core.ports import RunPorts, answer_of, failed_call, remote_operation
from acessilia_sdk.toolbox.clients.inline_math import (
    CAPABILITY as INLINE_MATH_CAPABILITY,
    CONTRACT as INLINE_MATH_CONTRACT,
    ToolboxInlineMathClient,
)
from acessilia_sdk.toolbox.errors import ToolboxOperationCancelled

#: The capability id and the request contract this seam speaks.
CAPABILITY = INLINE_MATH_CAPABILITY
CONTRACT = INLINE_MATH_CONTRACT
#: The capability publishes no ``operation`` discriminator: one closed object.
OPERATION = "mark_inline"
#: The label the Core's errors and records give the capability.
LABEL = "inline math"
#: The binding versions the published result always carries. ``runtime`` is
#: published too but not required by the schema, so it is not demanded here.
VERSION_KEYS: tuple[str, ...] = ("docstruct", "docstruct_math", "pymupdf", "span_source_digest")
#: The statuses of the published result: marked work, or the documented
#: degradation after a successful read with no usable span.
STATUSES = frozenset({"marked", "spans_unavailable"})
#: The element types the capability's request schema accepts.
BLOCK_TYPES = frozenset(
    {"paragraph", "heading", "table", "list_item", "caption", "footnote", "other"}
)
#: The published request bounds (``inline-math-request@1``): a document past
#: any of them is sent in several requests (:func:`bounded_requests`).
MAX_PAGES = 200
MAX_ELEMENTS = 2_000
MAX_OVERLAYS = 2_000
# ── Request building ────────────────────────────────────────────────────────


def _canonical(value: Any) -> str:
    """The published fingerprint serialization (addendum §5.3, D3)."""
    return json.dumps(value, ensure_ascii=True, sort_keys=True, default=str)


def fingerprint(value: Any) -> str:
    """``sha256:`` over the published canonical serialization of ``value``."""
    return "sha256:" + hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def element_fingerprint(
    *,
    text: str | None,
    table_ast: Mapping[str, Any] | None,
    placements: Sequence[Mapping[str, Any]],
) -> str:
    """The per-element identity the capability echoes and the Core rechecks."""
    return fingerprint(
        {"text": text, "table_ast": table_ast, "placements": list(placements)}
    )


def overlay_fingerprint(
    *,
    text: str,
    bbox: Sequence[float],
    page_number: int,
    coord_origin: str = "TOPLEFT",
) -> str:
    """The per-overlay identity, over the coordinates actually sent."""
    return fingerprint(
        {
            "text": text,
            "bbox": list(bbox),
            "page_number": page_number,
            "coord_origin": coord_origin,
        }
    )


def page_heights(manifest: ProcessingManifest) -> dict[int, float | None]:
    """Each page's height, for converting a manifest box to TOPLEFT."""
    return {page.page_number: page.height for page in manifest.pages}


def top_left_bbox(
    box: BoundingBox, page_height: float | None
) -> list[float] | None:
    """``[left, top, right, bottom]`` of ``box`` in TOPLEFT origin, or ``None``.

    A box already TOPLEFT is sent as it is; a bottom-left one is flipped with
    its page height, the conversion ``docstruct`` used to do. An unknown
    origin, or a bottom-left box on a page with no height, cannot be placed and
    is left out.
    """
    if box.coord_origin == "TOPLEFT":
        return [box.left, box.top, box.right, box.bottom]
    if box.coord_origin == "BOTTOMLEFT" and page_height is not None:
        return [box.left, page_height - box.top, box.right, page_height - box.bottom]
    return None


def _placements(
    element: ManifestElement, heights: Mapping[int, float | None]
) -> list[dict[str, Any]]:
    placements: list[dict[str, Any]] = []
    for provenance in element.provenance:
        if provenance.bbox is None:
            continue
        bbox = top_left_bbox(provenance.bbox, heights.get(provenance.page_number))
        if bbox is None:
            continue
        placements.append({"page_number": provenance.page_number, "bbox": bbox})
    return placements


def element_payload(
    element: ManifestElement, heights: Mapping[int, float | None]
) -> dict[str, Any] | None:
    """One request element, or ``None`` when no box of it can be placed.

    A table carries its ``table_ast`` so the capability splices its cells; a
    prose element carries its text. The type is projected onto the published
    enum, ``other`` for the manifest types it does not name.
    """
    placements = _placements(element, heights)
    if not placements:
        return None
    table_ast = element.metadata.get("table_ast") if element.type == "table" else None
    if element.type == "table" and not isinstance(table_ast, dict):
        return None
    payload: dict[str, Any] = {
        "id": element.id,
        "type": element.type if element.type in BLOCK_TYPES else "other",
        "input_fingerprint": element_fingerprint(
            text=element.text, table_ast=table_ast, placements=placements
        ),
        "text": element.text,
        "placements": placements,
    }
    if table_ast is not None:
        payload["table_ast"] = table_ast
    return payload


def overlay_payload(
    element: ManifestElement, heights: Mapping[int, float | None]
) -> dict[str, Any] | None:
    """One overlay candidate, or ``None`` when its box cannot be placed."""
    for provenance in element.provenance:
        if provenance.bbox is None:
            continue
        bbox = top_left_bbox(provenance.bbox, heights.get(provenance.page_number))
        if bbox is None:
            return None
        text = element.text or ""
        return {
            "id": element.id,
            "page_number": provenance.page_number,
            "bbox": bbox,
            "text": text,
            "input_fingerprint": overlay_fingerprint(
                text=text, bbox=bbox, page_number=provenance.page_number
            ),
        }
    return None


def parameters(
    *,
    pages: Iterable[int],
    policy: str,
    elements: Sequence[Mapping[str, Any]],
    overlays: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """The closed ``inline-math@1`` operation object (no source of spans)."""
    return {
        "contract": CONTRACT,
        "pages": sorted(set(pages)),
        "policy": policy,
        "elements": list(elements),
        "overlay_candidates": list(overlays),
    }


def element_targets(payloads: Iterable[Mapping[str, Any]]) -> tuple[int, ...]:
    """The pages a request's elements lie on, for its ``pages``."""
    return tuple(
        sorted(
            {
                placement["page_number"]
                for payload in payloads
                for placement in payload.get("placements") or ()
            }
        )
    )


def _pages_of(payload: Mapping[str, Any]) -> set[int]:
    return {placement["page_number"] for placement in payload.get("placements") or ()}


def _overlays_on(
    by_page: Mapping[int, Sequence[Mapping[str, Any]]], pages: Iterable[int]
) -> int:
    return sum(len(by_page.get(page, ())) for page in pages)


def _exceeds_bounds(
    chunk: Sequence[Mapping[str, Any]],
    pages: set[int],
    by_page: Mapping[int, Sequence[Mapping[str, Any]]],
) -> bool:
    return (
        len(chunk) >= MAX_ELEMENTS
        or len(pages) > MAX_PAGES
        or _overlays_on(by_page, pages) > MAX_OVERLAYS
    )


def bounded_requests(
    *,
    policy: str,
    elements: Sequence[Mapping[str, Any]],
    overlays: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """The ``inline-math@1`` requests carrying ``elements``, each within the bounds.

    The published request takes at most :data:`MAX_PAGES` pages,
    :data:`MAX_ELEMENTS` elements and :data:`MAX_OVERLAYS` overlay candidates,
    so a larger document is split: the elements are taken in document order and
    a request closes before the next element would push it past a bound. Each
    request carries only the overlays on its own pages, since the capability
    claims an overlay only for a run written on the overlay's page; a later
    request's claim of an overlay an earlier one already claimed is ignored by
    the adoption, as a second run of one call would be. An element that alone
    exceeds a bound is sent alone, and the capability's refusal fails it.
    """
    by_page: dict[int, list[Mapping[str, Any]]] = {}
    for overlay in overlays:
        by_page.setdefault(overlay["page_number"], []).append(overlay)
    chunks: list[list[Mapping[str, Any]]] = []
    pages: set[int] = set()
    for payload in elements:
        merged = pages | _pages_of(payload)
        if not chunks or _exceeds_bounds(chunks[-1], merged, by_page):
            chunks.append([])
            merged = _pages_of(payload)
        chunks[-1].append(payload)
        pages = merged
    return [_chunk_request(chunk, overlays, policy) for chunk in chunks]


def _chunk_request(
    chunk: Sequence[Mapping[str, Any]],
    overlays: Sequence[Mapping[str, Any]],
    policy: str,
) -> dict[str, Any]:
    pages = element_targets(chunk)
    on_pages = set(pages)
    return parameters(
        pages=pages,
        policy=policy,
        elements=chunk,
        overlays=[overlay for overlay in overlays if overlay["page_number"] in on_pages],
    )


# ── Answer verification ─────────────────────────────────────────────────────


@dataclass(frozen=True)
class InlineMathAnswer:
    """One verified answer: its status, its per-element results and binding."""

    status: str
    stats: Mapping[str, int]
    results: tuple[Mapping[str, Any], ...]
    claimed_overlays: tuple[Mapping[str, Any], ...]
    request_fingerprint: str
    versions: Mapping[str, str]

    @property
    def changed(self) -> bool:
        """Whether any element of the answer carries an applied change."""
        return any(result.get("changed") for result in self.results)


_invalid = partial(invalid_answer, f"{LABEL} capability")


def _fingerprint(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.startswith("sha256:") or len(value) != 71:
        raise _invalid(f"answered no valid {what} fingerprint ({value!r})")
    return value


def _counts(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _invalid(f"answered an invalid {what} ({value!r})")
    return value


def _verified_binding(
    document: Mapping[str, Any], span_source_digest: str
) -> tuple[str, dict[str, str]]:
    """The answer's binding: the request fingerprint and the published versions."""
    binding = document.get("binding")
    if not isinstance(binding, Mapping):
        raise _invalid("answered without a binding")
    versions = binding.get("versions")
    if not isinstance(versions, Mapping):
        raise _invalid("answered without binding.versions")
    missing = [
        key
        for key in VERSION_KEYS
        if not isinstance(versions.get(key), str) or not versions.get(key)
    ]
    if missing:
        raise _invalid(f"answered without the published binding versions ({', '.join(missing)})")
    if versions["span_source_digest"] != span_source_digest:
        raise _invalid(
            f"answered span_source_digest {versions['span_source_digest']!r}, "
            f"not the source's {span_source_digest!r}"
        )
    fingerprint = _fingerprint(binding.get("request_fingerprint"), "request")
    return fingerprint, {key: str(value) for key, value in versions.items()}


def _verified_results(results: Any, sent: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Each result, checked against the element it was sent for."""
    if not isinstance(results, list):
        raise _invalid("answered without a results list")
    seen: set[str] = set()
    for result in results:
        if not isinstance(result, Mapping):
            raise _invalid("answered a result that is not an object")
        identifier = result.get("id")
        if not isinstance(identifier, str) or identifier not in sent:
            raise _invalid(f"answered a result for {identifier!r}, which was not sent")
        if identifier in seen:
            raise _invalid(f"answered two results for {identifier!r}")
        seen.add(identifier)
        if result.get("input_fingerprint") != sent[identifier]["input_fingerprint"]:
            raise _invalid(f"answered a result for {identifier!r} with another fingerprint")
        if not isinstance(result.get("changed"), bool):
            raise _invalid(f"answered a result for {identifier!r} without a changed flag")
        _counts(result.get("matched_runs"), "matched_runs")
        _counts(result.get("unmatched_runs"), "unmatched_runs")
        if result.get("text") is not None and not isinstance(result.get("text"), str):
            raise _invalid(f"answered a non-text text for {identifier!r}")
        if result.get("table_ast") is not None and not isinstance(result.get("table_ast"), dict):
            raise _invalid(f"answered a non-object table_ast for {identifier!r}")
    if seen != set(sent):
        raise _invalid(f"answered {len(seen)} results for {len(sent)} elements sent")
    return results


def _verified_claims(
    claimed: Any, overlays: Mapping[str, Any], sent: Mapping[str, Any]
) -> list[Mapping[str, Any]]:
    """Each overlay claim, checked against the overlay it was sent for."""
    if not isinstance(claimed, list):
        raise _invalid("answered without a claimed_overlays list")
    seen: set[str] = set()
    for claim in claimed:
        if not isinstance(claim, Mapping):
            raise _invalid("answered a claim that is not an object")
        overlay_id = claim.get("overlay_id")
        if not isinstance(overlay_id, str) or overlay_id not in overlays:
            raise _invalid(f"claimed {overlay_id!r}, which was not sent as an overlay")
        if overlay_id in seen:
            raise _invalid(f"claimed {overlay_id!r} twice")
        seen.add(overlay_id)
        if claim.get("outcome") != "inline-math":
            raise _invalid(f"claimed {overlay_id!r} with outcome {claim.get('outcome')!r}")
        if claim.get("host_id") not in sent:
            raise _invalid(f"claimed {overlay_id!r} for host {claim.get('host_id')!r}, not sent")
        if claim.get("input_fingerprint") != overlays[overlay_id]["input_fingerprint"]:
            raise _invalid(f"claimed {overlay_id!r} with another fingerprint")
    return claimed


def _verified_stats(stats: Any, results: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """The totals, checked against the results they summarize."""
    if not isinstance(stats, Mapping):
        raise _invalid("answered without stats")
    elements = _counts(stats.get("elements"), "stats.elements")
    marked = _counts(stats.get("marked"), "stats.marked")
    unmatched = _counts(stats.get("unmatched"), "stats.unmatched")
    if elements != len(results):
        raise _invalid(f"answered stats.elements={elements} for {len(results)} results")
    if marked != sum(result["matched_runs"] for result in results):
        raise _invalid("answered stats.marked that disagrees with its results")
    if unmatched != sum(result["unmatched_runs"] for result in results):
        raise _invalid("answered stats.unmatched that disagrees with its results")
    return {"elements": elements, "marked": marked, "unmatched": unmatched}


def verified_answer(
    envelope: Any,
    request: Mapping[str, Any],
    *,
    span_source_digest: str,
) -> InlineMathAnswer:
    """The answer of ``request``, verified as its own contract.

    A wrong contract, a binding that omits a published version or names another
    span source, a status outside the published enum, a result for an element
    that was not sent (or with a fingerprint the Core did not compute), a claim
    for an overlay that was not sent, or totals that disagree with the results
    are all contract violations, never results to apply (ADR-0040).
    """
    document = envelope.get("document") if isinstance(envelope, Mapping) else None
    if not isinstance(document, Mapping):
        raise _invalid("answered without a document object")
    if document.get("contract") != CONTRACT:
        raise _invalid(f"answered contract {document.get('contract')!r}, not {CONTRACT!r}")
    status = document.get("status")
    if status not in STATUSES:
        raise _invalid(f"answered status {status!r} outside the published enum")
    request_fingerprint, versions = _verified_binding(document, span_source_digest)
    sent = {element["id"]: element for element in request["elements"]}
    overlays = {overlay["id"]: overlay for overlay in request["overlay_candidates"]}
    results = _verified_results(document.get("results"), sent)
    claimed = _verified_claims(document.get("claimed_overlays"), overlays, sent)
    stats = _verified_stats(document.get("stats"), results)
    return InlineMathAnswer(
        status=str(status),
        stats=stats,
        results=tuple(results),
        claimed_overlays=tuple(claimed),
        request_fingerprint=request_fingerprint,
        versions=versions,
    )


def span_source_digest(manifest: ProcessingManifest) -> str:
    """The canonical digest of the source PDF, as the binding must report it."""
    return "sha256:" + manifest.source.sha256


# ── The call, its record and its failure ────────────────────────────────────


@dataclass(frozen=True)
class InlineMathFailure:
    """Why the logical call produced no usable answer.

    ``target_ids`` names the unit the retryable marker (RC-1) covers;
    ``input_digest`` is the Core's digest of the request, computed before the
    call (H1), so a failed record has its key too.
    """

    reason: str
    error_type: str
    target_ids: tuple[str, ...] = ()
    input_digest: str = ""
    applied: str = "failed"
    retryable: bool = True


@dataclass(frozen=True)
class InlineMathOutcome:
    """One logical call: its verified answer, or why it has none."""

    request: Mapping[str, Any]
    targets: tuple[str, ...]
    answer: InlineMathAnswer | None = None
    failure: InlineMathFailure | None = None
    operation_id: str | None = None
    #: The error the failure describes, kept so the caller can re-raise it
    #: unchanged (a cancellation and a contract violation already propagated).
    error: BaseException | None = None

    @property
    def ok(self) -> bool:
        """Whether the operation produced an answer the caller may adopt."""
        return self.failure is None and self.answer is not None

    def decision(self, *, applied: str, reason: str | None) -> CapabilityDecision:
        """The durable record of this call (spec §9 of #1135, §6.5 of #1132)."""
        answer = self.answer
        return CapabilityDecision(
            capability=CAPABILITY,
            operation=OPERATION,
            input_digest=request_digest(self.request),
            target_ids=self.targets or (f"operation:{OPERATION}",),
            applied=applied,
            reason=reason,
            response_fingerprint=None if answer is None else answer.request_fingerprint,
            versions=None if answer is None else dict(answer.versions),
            operation_id=self.operation_id,
        )

    def settle(
        self,
        manifest: ProcessingManifest,
        *,
        applied: str,
        reason: str | None = None,
        ports: RunPorts | None = None,
    ) -> None:
        """Store the call's decision and keep the RC-1 marker in step.

        The decisions go to the shared helper's durable row, the single
        applied-state authority; a failure leaves the content-free retryable
        marker, and a success clears the marker an earlier attempt of the same
        targets left behind. A deterministic rejection is recorded without
        blocking the run's cache (spec §8.2.1 of #1135).
        """
        record_decisions(
            None if ports is None else ports.capability_records,
            (self.decision(applied=applied, reason=reason),),
        )
        failure = self.failure
        if failure is None:
            if self.targets:
                clear_capability_failure(
                    manifest,
                    capability=CAPABILITY,
                    operation=OPERATION,
                    target_ids=self.targets,
                )
            return
        if failure.target_ids:
            mark_capability_failure(
                manifest,
                capability=CAPABILITY,
                operation=OPERATION,
                target_ids=failure.target_ids,
                reason=failure.error_type or "capability_failed",
                retryable=failure.retryable,
            )


def _targets(request: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(element["id"] for element in request.get("elements") or ())


async def mark_inline_math(
    manifest: ProcessingManifest,
    request: dict[str, Any],
    *,
    source_path: Any,
    artifact_id: str | None,
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
) -> InlineMathOutcome:
    """Run ``document.math.mark_inline@1`` once, or report why it could not.

    The PDF is sent by ``artifact_id`` when the caller has a stored source
    artifact whose digest is the manifest's source, and as ``source_path``
    otherwise; the capability resolves it (never the Core) and no raw span
    crosses the boundary. A cancellation and an invalid answer are recorded
    before they propagate; a wait timeout or a pending recovery propagates with
    the journal row unresolved; any other error comes back as the outcome's
    failure for the caller to classify (the capability's absence degrades,
    anything else fails closed).
    """
    targets = _targets(request)
    slot, fingerprint = journal_identity(
        capability=CAPABILITY,
        operation=OPERATION,
        request=request,
        manifest_id=manifest.source.document_id,
        revision=manifest.revision,
        target_id=f"{OPERATION}:" + ",".join(targets),
    )
    operations = None if ports is None else ports.operations
    try:
        async with open_client(ToolboxInlineMathClient, toolbox) as client:
            with remote_operation(
                operations,
                slot,
                capability=CAPABILITY,
                request_fingerprint=fingerprint,
                verify_authority=toolbox.verify_authority,
                fallback_task_id=str(manifest.source.document_id),
            ) as identifier:
                envelope = await client.mark_inline_math(
                    request,
                    artifact_id=artifact_id,
                    file_path=None if artifact_id else source_path,
                    use_remote_cache=toolbox.use_remote_cache,
                )
        # Verified inside the try: an invalid answer is a decided outcome, so
        # its record is written before the error leaves (spec §9 of #1135).
        operation_id = None if operations is None else identifier
        with answer_of(operation_id):
            answer = verified_answer(
                envelope, request, span_source_digest=span_source_digest(manifest)
            )
    except PROPAGATING_ERRORS as error:
        if not outcome_unknown(error):
            failed = InlineMathFailure(
                reason=str(error),
                error_type=type(error).__name__,
                target_ids=targets,
                input_digest=request_digest(request),
                applied=(
                    "cancelled"
                    if isinstance(error, ToolboxOperationCancelled)
                    else terminal_state(error)
                ),
                retryable=retryable(error),
            )
            InlineMathOutcome(
                request=request,
                targets=targets,
                failure=failed,
                operation_id=failed_call(error).operation_id,
            ).settle(manifest, applied=failed.applied, reason=failed.error_type, ports=ports)
        raise
    except Exception as error:  # noqa: BLE001 - classified by the caller
        return InlineMathOutcome(
            request=request,
            targets=targets,
            failure=InlineMathFailure(
                reason=str(error),
                error_type=type(error).__name__,
                target_ids=targets,
                input_digest=request_digest(request),
                retryable=retryable(error),
            ),
            operation_id=failed_call(error).operation_id,
            error=error,
        )
    return InlineMathOutcome(
        request=request, targets=targets, answer=answer, operation_id=operation_id
    )


__all__ = [
    "BLOCK_TYPES",
    "CAPABILITY",
    "CONTRACT",
    "InlineMathAnswer",
    "InlineMathFailure",
    "InlineMathOutcome",
    "LABEL",
    "MAX_ELEMENTS",
    "MAX_OVERLAYS",
    "MAX_PAGES",
    "OPERATION",
    "STATUSES",
    "VERSION_KEYS",
    "bounded_requests",
    "element_fingerprint",
    "element_payload",
    "element_targets",
    "fingerprint",
    "mark_inline_math",
    "overlay_fingerprint",
    "overlay_payload",
    "page_heights",
    "parameters",
    "span_source_digest",
    "top_left_bbox",
    "verified_answer",
]
