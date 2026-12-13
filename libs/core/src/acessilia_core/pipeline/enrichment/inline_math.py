"""The inline math stage: mark the math runs inside text and table cells.

Runs inside the plan since core 0.3.20, as the ``inline-math-marker`` method
of the document's ``mark-inline-math`` obligation (#640, M4b): it marks the
prose, and the tables whose marks went stale; a block the plan adds gets its
marks on the replan, which replaced the pass after execution of #599. The
table enrichment marks its tables' cells.

Since #1132 (C-09) the detection and the splice are the Toolbox's
``document.math.mark_inline@1`` (:mod:`acessilia_core.manifest.toolbox_inline_math`):
this module keeps the Core's own decisions -- which elements are targets, the
policy, the stale marks, the metadata a result becomes -- and applies the
capability's per-element answers atomically, correlated by the fingerprints the
Core computed. The capability is an optional call: a ``spans_unavailable``
answer, or a Toolbox whose catalogue does not offer it (or does not know or
bind its provider), is the documented degradation -- the detection is recorded
``unavailable`` in ``configuration["inline_math_detection"]`` and nothing is
mutated. That degradation is the capability's *absence*, not a service outage:
a missing source artifact, an unavailable provider or a timeout propagate as
the operational failures they are, so the executor's existing policy decides
between a failed attempt, a bounded deferral and a recovery suspension
(:mod:`acessilia_core.execution.failure_classes`). A contract violation (of
the answer or of the Core's own request), an authority mismatch and a
cancellation fail the method; nothing falls back to a local computation.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from acessilia_core.config import DocumentConfig, ToolboxConfig
from acessilia_core.execution.failure_classes import uncertain_outcome
from acessilia_core.logger import logger
from acessilia_core.manifest.derived import INLINE_MATH_CONTENT_TYPES, record_derived
from acessilia_core.manifest.inline_math_policy import (
    INLINE_MATH_LEGACY_POLICY,
    INLINE_MATH_POLICIES,
    INLINE_MATH_POLICY_KEY,
)
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.manifest.toolbox_inline_math import (
    CAPABILITY,
    bounded_requests,
    element_payload,
    mark_inline_math,
    overlay_payload,
    page_heights,
)
from acessilia_core.pipeline.toolbox import _source_artifact_id
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.errors import (
    ToolboxCapabilityNotFound,
    ToolboxIncompatibleEndpoint,
    ToolboxProviderNotBound,
    ToolboxProviderNotFound,
    ToolboxUnavailable,
)
from docstruct.text.negation_overlay import is_detached_overlay

#: Element types whose text the exporters render as prose with inline math.
_INLINE_MATH_ELEMENT_TYPES = INLINE_MATH_CONTENT_TYPES - {"table"}

#: The recorded status of the detection, on the manifest.
_INLINE_MATH_STATUS_KEY = "inline_math_detection"

#: The failures that prove the optional capability is absent, not down: the
#: Toolbox does not publish it, does not know the provider, does not bind it to
#: the capability, or the endpoint does not publish it as the SDK expects. Their
#: broad superclass (``ToolboxCapabilityError``) is deliberately not included,
#: and neither is the generic ``ToolboxError``: an unknown failure is not
#: evidence of absence.
_ABSENCE_ERRORS: tuple[type[BaseException], ...] = (
    ToolboxCapabilityNotFound,
    ToolboxProviderNotFound,
    ToolboxProviderNotBound,
    ToolboxIncompatibleEndpoint,
)


def inline_math_policy(manifest: ProcessingManifest) -> str:
    """The policy recorded when the manifest was planned, or ``fonts``.

    This is the pure selector's source: it has no job configuration and must
    keep a legacy manifest's previous ``fonts`` obligations. A manifest from
    before #873 has no policy; an invalid recorded value also falls back to
    ``fonts`` (never silently disabling the selector) and is logged. Execution
    paths with the job configuration use :func:`_inline_math_enabled`, where
    the job is authoritative."""
    value = manifest.extractor.configuration.get(INLINE_MATH_POLICY_KEY)
    if value is None:
        return INLINE_MATH_LEGACY_POLICY
    if isinstance(value, str) and value in INLINE_MATH_POLICIES:
        return value
    logger.warning(
        "Manifest {}: invalid {} {!r}; using {}",
        manifest.manifest_id,
        INLINE_MATH_POLICY_KEY,
        value,
        INLINE_MATH_LEGACY_POLICY,
    )
    return INLINE_MATH_LEGACY_POLICY


def _inline_math_enabled(manifest: ProcessingManifest, document: DocumentConfig) -> bool:
    """Whether the job enabled the typographic detection for this source.

    The job's ``DocumentConfig`` is authoritative in the execution paths that
    receive it (the optional-call gate, the prose/table handlers and the status
    message), so a divergent or invalid value recorded in a recovered manifest
    cannot enable or disable work behind the job's back. The pure selector
    (:func:`inline_math_policy`) reads the recorded field for the plan.
    """
    return (
        document.inline_math_detection == "fonts"
        and manifest.source.media_type == "application/pdf"
    )


def inline_math_detection_status(manifest: ProcessingManifest, document: DocumentConfig) -> str:
    """How the detection ran, for the steps' messages: ``off`` (disabled, or
    not a PDF), ``unavailable`` (the Toolbox could not read the text layer)
    or ``fonts`` (the marks ran)."""
    if not _inline_math_enabled(manifest, document):
        return "off"
    if manifest.extractor.configuration.get(_INLINE_MATH_STATUS_KEY) == "unavailable":
        return "unavailable"
    return "fonts"


def _is_prose_inline_math_candidate(element: ManifestElement) -> bool:
    return (
        element.type in _INLINE_MATH_ELEMENT_TYPES
        and bool((element.text or "").strip())
        and _INLINE_MATH_STATUS_KEY not in element.metadata
        and any(provenance.bbox is not None for provenance in element.provenance)
    )


def _table_has_inline_math_box(element: ManifestElement) -> bool:
    return element.type == "table" and any(
        provenance.bbox is not None for provenance in element.provenance
    )


def _is_table_inline_math_candidate(element: ManifestElement) -> bool:
    return (
        _table_has_inline_math_box(element)
        and isinstance(element.metadata.get("table_ast"), dict)
        and _INLINE_MATH_STATUS_KEY not in element.metadata
    )


def inline_math_calls_capability(
    manifest: ProcessingManifest, document: DocumentConfig
) -> bool:
    """Whether the inline-math step will call ``document.math.mark_inline``.

    Only a PDF with the detection on; then the prose with boxes and no mark
    yet, or a stale mark, makes the step call it (#859)."""
    if not _inline_math_enabled(manifest, document):
        return False
    return any(
        _is_prose_inline_math_candidate(element) for element in manifest.elements
    ) or bool(inline_math_renewed(manifest))


def table_inline_math_candidates(
    manifest: ProcessingManifest, *, readable: Iterable[ManifestElement] = ()
) -> list[ManifestElement]:
    """The tables the table step will mark, including the ones it reads first.

    A table with a ``table_ast`` and a box is a candidate now; a table the
    step is about to read (``readable``) becomes one once the reading writes
    its AST, and a re-read invalidates a previous mark (#840). The step marks
    only tables the detection can locate (#859)."""
    readable_ids = {element.id for element in readable}
    return [
        element
        for element in manifest.elements
        if _table_has_inline_math_box(element)
        and (
            _is_table_inline_math_candidate(element)
            or element.id in readable_ids
        )
    ]


def table_enrichment_calls_capability(
    manifest: ProcessingManifest,
    document: DocumentConfig,
    *,
    readable: Iterable[ManifestElement] = (),
) -> bool:
    """Whether the table step will call ``document.math.mark_inline`` for its cells."""
    if not _inline_math_enabled(manifest, document):
        return False
    return bool(table_inline_math_candidates(manifest, readable=readable))


def _overlay_candidates(manifest: ProcessingManifest) -> list[ManifestElement]:
    """The detached negation slashes of the document, the capability's overlays."""
    return [
        element for element in manifest.elements if is_detached_overlay(element.text)
    ]


def _empty_counts() -> dict[str, int]:
    return {"elements": 0, "marked": 0, "unmatched": 0}


def _request_payloads(
    manifest: ProcessingManifest, elements: Sequence[ManifestElement]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[int, float | None]]:
    """The elements and overlays a request carries, and the heights it placed them with."""
    heights = page_heights(manifest)
    payloads = [
        payload
        for element in elements
        if (payload := element_payload(element, heights)) is not None
    ]
    overlays = [
        payload
        for element in _overlay_candidates(manifest)
        if (payload := overlay_payload(element, heights)) is not None
    ]
    return payloads, overlays, heights


def _apply_results(
    manifest: ProcessingManifest,
    answer: Any,
    heights: Mapping[int, float | None],
) -> tuple[dict[str, int], int]:
    """Apply each fresh element result atomically; count the stale ones.

    A result whose element changed since the request is skipped without
    mutation, while its fresh siblings in the same answer still apply. An
    applied element records its detection metadata and derived result, and
    loses any stale flag.
    """
    counts = _empty_counts()
    by_id = {element.id: element for element in manifest.elements}
    stale = 0
    for result in answer.results:
        element = by_id.get(str(result.get("id")))
        if element is None or not _result_is_fresh(element, result, heights):
            stale += 1
            continue
        matched = int(result["matched_runs"])
        unmatched = int(result["unmatched_runs"])
        if result.get("changed"):
            if result.get("text") is not None:
                element.text = result["text"]
            if result.get("table_ast") is not None:
                element.metadata["table_ast"] = result["table_ast"]
        if result.get("changed") or matched or unmatched:
            element.metadata[_INLINE_MATH_STATUS_KEY] = {
                "marked": matched,
                "unmatched": unmatched,
            }
            record_derived(element, _INLINE_MATH_STATUS_KEY)
            counts["elements"] += 1
            counts["marked"] += matched
            counts["unmatched"] += unmatched
        element.metadata.pop("inline_math_stale", None)
    return counts, stale


def _apply_claims(
    manifest: ProcessingManifest,
    answer: Any,
    heights: Mapping[int, float | None],
) -> int:
    """Record each fresh overlay claim; return the stale ones.

    The claim only says which element hosts the run that overlapped the
    overlay: the ``negation_overlay`` metadata the reattachment reads is the
    Core's to write, and an overlay another step already claimed keeps it.
    """
    by_overlay = {element.id: element for element in manifest.elements}
    stale = 0
    for claim in answer.claimed_overlays:
        overlay = by_overlay.get(str(claim.get("overlay_id")))
        if overlay is None or not _claim_is_fresh(overlay, claim, heights):
            stale += 1
            continue
        if "negation_overlay" in overlay.metadata:
            continue
        overlay.metadata["negation_overlay"] = {
            "outcome": "inline-math",
            "host": claim["host_id"],
        }
    return stale


async def _mark_elements(
    manifest: ProcessingManifest,
    source_path: Path,
    elements: Sequence[ManifestElement],
    *,
    toolbox: ToolboxConfig,
    ports: RunPorts,
    record_status: bool = True,
) -> dict[str, int]:
    """Mark ``elements`` through the capability, in requests within its bounds.

    A document past the published bounds (pages, elements, overlays) is sent
    in several requests (:func:`bounded_requests`), each verified and applied
    on its own: nothing is mutated before its answer is verified and every item
    is correlated with the current manifest, so a stale element or overlay is
    skipped while its fresh siblings still apply. The detection is recorded
    ``unavailable`` when no request found usable spans, or when the capability
    is absent (:func:`_capability_absent`), which stops the remaining requests;
    an operational failure (a missing artifact, an unavailable provider, a
    timeout) is not an absence: it propagates and the executor's policy decides
    what it means. The elements an earlier request marked keep their marks.
    """
    payloads, overlays, heights = _request_payloads(manifest, elements)
    if not payloads:
        return _empty_counts()
    counts = _empty_counts()
    read = False
    for request in bounded_requests(policy="fonts", elements=payloads, overlays=overlays):
        state, marked = await _mark_request(
            manifest, source_path, request, heights, toolbox=toolbox, ports=ports
        )
        if state == "absent":
            read = False
            break
        if state == "read":
            read = True
            counts = {key: counts[key] + marked[key] for key in counts}
    if not read:
        manifest.extractor.configuration[_INLINE_MATH_STATUS_KEY] = "unavailable"
    elif record_status:
        manifest.extractor.configuration[_INLINE_MATH_STATUS_KEY] = "fonts"
    return counts


def _absence_leaves(error: BaseException) -> list[BaseException]:
    """The failures an aggregate carries, one per endpoint or provider, opened
    recursively: a failover's causes, or the failure itself."""
    if isinstance(error, ToolboxUnavailable):
        return [leaf for _, cause in error.causes for leaf in _absence_leaves(cause)]
    return [error]


def _capability_absent(error: BaseException | None) -> bool:
    """Whether a failed call proves the optional capability's absence.

    ``document.math.mark_inline`` is an optional call of its methods
    (``METHOD_OPTIONAL_CAPABILITIES``): a Toolbox whose catalogue does not
    publish it, or that does not know or bind its provider, degrades the
    detection to ``unavailable``. That is the absence of functionality, not an
    outage: a missing source artifact, an unavailable provider, a timeout and
    every other transport failure are operational failures, and so is an
    unknown ``ToolboxError`` -- they propagate, and the executor's policy
    (:mod:`acessilia_core.execution.failure_classes`) decides between a failed
    attempt, a bounded deferral and a recovery suspension. A ``ToolboxUnavailable``
    aggregate counts as absence only when it carries at least one cause and
    every leaf is one of :data:`_ABSENCE_ERRORS`; a mixed or empty aggregate is
    an outage. Authority, cancellation, wait-timeout and recovery errors and an
    invalid answer never get here (they propagate from :func:`mark_inline_math`).
    """
    if error is None:
        return False
    leaves = _absence_leaves(error)
    return bool(leaves) and all(isinstance(leaf, _ABSENCE_ERRORS) for leaf in leaves)


async def _mark_request(
    manifest: ProcessingManifest,
    source_path: Path,
    request: dict[str, Any],
    heights: Mapping[int, float | None],
    *,
    toolbox: ToolboxConfig,
    ports: RunPorts,
) -> tuple[str, dict[str, int]]:
    """Run one bounded request: ``read`` with its counts, ``no_spans`` or ``absent``.

    A ``spans_unavailable`` answer (a successful read with nothing usable) and
    the capability's absence are recorded ``degraded`` and mutate nothing. Any
    other failure propagates (fail-closed, never a local fallback): an
    uncertain outcome (a timeout or transport failure after the request may
    have left) is re-raised without settling a decision, since the Core cannot
    claim a known outcome for an operation that may still be running; a known
    operational failure is recorded ``failed`` with its typed reason and
    re-raised unchanged.
    """
    outcome = await mark_inline_math(
        manifest,
        request,
        source_path=source_path,
        artifact_id=_source_artifact_id(manifest),
        toolbox=toolbox,
        ports=ports,
    )
    if outcome.answer is None:
        error = outcome.error
        if _capability_absent(error):
            logger.info("Inline math detection skipped: {} unavailable ({})", CAPABILITY, error)
            reason = type(error).__name__
            outcome.settle(manifest, applied="degraded", reason=reason, ports=ports)
            return "absent", _empty_counts()
        if error is not None and uncertain_outcome(error):
            # The operation may be admitted: the executor suspends for recovery
            # by its identity, so no decision may claim a known outcome first.
            raise error
        failed_reason = None if error is None else type(error).__name__
        outcome.settle(manifest, applied="failed", reason=failed_reason, ports=ports)
        if error is not None:
            raise error
        raise InlineMathCapabilityError("inline math marking produced no answer")
    answer = outcome.answer
    if answer.status == "spans_unavailable":
        logger.warning("Inline math marking skipped: the text layer has no usable spans")
        outcome.settle(manifest, applied="degraded", reason="spans_unavailable", ports=ports)
        return "no_spans", _empty_counts()
    counts, stale = _apply_results(manifest, answer, heights)
    stale += _apply_claims(manifest, answer, heights)
    if stale:
        # A stale item was skipped without mutation; its siblings applied.
        logger.info("Inline math: {} stale item(s) skipped", stale)
    outcome.settle(
        manifest,
        applied="adopted" if counts["elements"] else "not_applied",
        ports=ports,
    )
    return "read", counts


class InlineMathCapabilityError(RuntimeError):
    """The inline math capability failed; the method must fail closed."""


def _result_is_fresh(
    element: ManifestElement,
    result: Mapping[str, Any],
    heights: Mapping[int, float | None],
) -> bool:
    """Whether ``result`` still describes ``element`` as the manifest has it."""
    payload = element_payload(element, heights)
    return payload is not None and payload["input_fingerprint"] == result.get(
        "input_fingerprint"
    )


def _claim_is_fresh(
    overlay: ManifestElement,
    claim: Mapping[str, Any],
    heights: Mapping[int, float | None],
) -> bool:
    """Whether ``claim`` still describes ``overlay`` as the manifest has it."""
    payload = overlay_payload(overlay, heights)
    return payload is not None and payload["input_fingerprint"] == claim.get(
        "input_fingerprint"
    )


async def _mark_inline_math(
    manifest: ProcessingManifest,
    source_path: Path,
    document: DocumentConfig,
    *,
    toolbox: ToolboxConfig,
    ports: RunPorts,
    targets: frozenset[str] | None = None,
) -> dict[str, int]:
    """Write the inline math of PDF prose as ``$…$`` (#265, #1132).

    The capability finds each run of math in an element's lines from the text
    layer's fonts and splices it into the element's text where both character
    sequences align; the canonical enrichment then converts each span (MathML,
    speech). A negation slash a run composed into its relation (``h \\neq 0``)
    comes back as a claimed overlay, recorded on the detached-slash element
    (``negation_overlay`` outcome ``inline-math``), so the later reattachment
    does not compose another ``=`` of the paragraph. Returns
    ``{elements, marked, unmatched}``; the detection is skipped for other
    media, with ``INLINE_MATH_DETECTION=off`` and when the text layer has no
    usable spans.
    """
    if not _inline_math_enabled(manifest, document):
        return _empty_counts()
    candidates = [
        element
        for element in manifest.elements
        if _is_prose_inline_math_candidate(element)
        and (targets is None or element.id in targets)
    ]
    if not candidates:
        return _empty_counts()
    counts = await _mark_elements(
        manifest, source_path, candidates, toolbox=toolbox, ports=ports
    )
    if counts["elements"]:
        logger.info("Inline math from the text layer's fonts: {}", counts)
    return counts


async def _mark_table_inline_math(
    manifest: ProcessingManifest,
    source_path: Path,
    document: DocumentConfig,
    *,
    toolbox: ToolboxConfig,
    ports: RunPorts,
    targets: frozenset[str] | None = None,
) -> dict[str, int]:
    """Write the inline math of PDF table cells as ``$…$`` (#260, #1132).

    Run after the table enrichment so a table read again keeps its marks. The
    capability gives each run to the cell whose text holds it and splices each
    cell on its own; a fraction set in a header cell (two stacked script-size
    lines) becomes ``\\frac``. Returns ``{elements, marked, unmatched}``,
    skipping as the prose step does. ``targets`` limits the marks to those
    tables (an obligation's, #832); ``None`` is every table. The overlays stay
    the whole document's context.
    """
    if not _inline_math_enabled(manifest, document):
        return _empty_counts()
    tables = [
        element
        for element in manifest.elements
        if _is_table_inline_math_candidate(element)
        and (targets is None or element.id in targets)
    ]
    if not tables:
        return _empty_counts()
    counts = await _mark_elements(
        manifest, source_path, tables, toolbox=toolbox, ports=ports, record_status=False
    )
    for table in tables:
        # The table has just been attempted; a stale flag from the content
        # change that brought it here no longer applies (the documented
        # degradation included: an attempt that cannot mark will not mark it).
        table.metadata.pop("inline_math_stale", None)
    if counts["elements"]:
        logger.info("Inline math of table cells from the text layer's fonts: {}", counts)
    return counts


def inline_math_pending(manifest: ProcessingManifest) -> list[str]:
    """The elements the inline math step still has work on, in document order.

    In a PDF, only when the manifest records the ``fonts`` policy:
    - the prose elements with boxes and text that no detection has marked
      yet, which the detection marks;
    - the prose or table elements whose marks went stale
      (``inline_math_renewed``), which the step marks again.

    With the detection ``off`` the step has no target: it cannot mark a run
    from the fonts, and the formula conversions are invalidated by the payload
    projection against the delivered context (ADR-0036), not by this step.
    The policy comes from the manifest (``inline_math_detection_policy``,
    #873), never from the ambient config. A block the plan added (a
    ``rescue-omitted`` paragraph) is one of the candidates, so it gets the step
    on the replan (#640, M4b) instead of in a pass after execution (#599).
    """
    if manifest.source.media_type != "application/pdf":
        return []
    if inline_math_policy(manifest) != "fonts":
        return []
    renewed = inline_math_renewed(manifest)
    return [
        element.id for element in manifest.elements
        if _is_prose_inline_math_candidate(element) or element.id in renewed
    ]


def inline_math_renewed(manifest: ProcessingManifest) -> set[str]:
    """The elements whose inline math marks went stale (``inline_math_stale``).

    A table adopted from the secondary provider, or any prose element whose
    mark a later handler invalidated, belongs here. The step clears the flag
    when it marks the element, so a flagged element that a satisfied obligation
    of the step covers was changed after it: its earlier marks no longer hold,
    and it joins a new obligation (``DocumentStep.renewed``). An exhausted
    obligation still covers it, so a failed attempt cannot reopen forever.
    With the detection off nothing can renew a mark, so the step owns no
    stale element; the payload projection still handles the formula
    conversions (ADR-0036)."""
    if manifest.source.media_type != "application/pdf":
        return set()
    if inline_math_policy(manifest) != "fonts":
        return set()
    return {
        element.id for element in manifest.elements
        if element.metadata.get("inline_math_stale")
        and (
            _is_prose_inline_math_candidate(element)
            or _is_table_inline_math_candidate(element)
        )
    }


async def _enrich_inline_math(
    manifest: ProcessingManifest,
    source_path: Path,
    document: DocumentConfig,
    *,
    toolbox: ToolboxConfig,
    ports: RunPorts,
    targets: frozenset[str] | None = None,
) -> dict[str, int]:
    """Mark the inline math of ``targets`` (``None``: every candidate): the
    prose, then the stale tables, whose flag is cleared once tried. Returns
    the sum of both steps' ``{elements, marked, unmatched}``.

    With the detection off the two mark functions do nothing, but an admitted
    legacy target still loses its ``inline_math_stale`` flag: it records that
    the attempt cannot mark this element again, not a typographic change. The
    element's content and the results already recorded stay untouched.
    """
    prose = await _mark_inline_math(
        manifest, source_path, document, toolbox=toolbox, ports=ports, targets=targets
    )
    stale = frozenset(
        element.id for element in manifest.elements
        if element.metadata.get("inline_math_stale") and (targets is None or element.id in targets)
    )
    tables = (
        await _mark_table_inline_math(
            manifest, source_path, document, toolbox=toolbox, ports=ports, targets=stale
        )
        if stale else _empty_counts()
    )
    for element in manifest.elements:
        if element.id in stale:
            element.metadata.pop("inline_math_stale", None)
    return {key: prose[key] + tables[key] for key in prose}
