"""The inline math stage: mark the math runs inside text and table cells.

Runs inside the plan since core 0.3.20, as the ``inline-math-marker`` method
of the document's ``mark-inline-math`` obligation (#640, M4b): it marks the
prose, and the tables whose marks went stale; a block the plan adds gets its
marks on the replan, which replaced the pass after execution of #599. The
table enrichment marks its tables' cells. It reads the source's text
spans through the core's per-document reader (``_TextSpanReader``, which binds
``acessilia_core.toolbox.text_spans``; a step that gets ``None`` records the
failure in ``configuration["inline_math_detection"]``), finds the math runs of
each boxed element with ``docstruct.text.inline_math``, splices them into the
text or the table cells, and claims the negation slashes that overlay a
relation. Moved verbatim from the PDDL orchestrator (#402, phase 3, step 6).
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from acessilia_core.config import DocumentConfig, ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.derived import INLINE_MATH_CONTENT_TYPES, record_derived
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.elements import _OVERLAY_HOST_TOLERANCE, _bbox
from acessilia_core.pipeline.toolbox import _source_artifact_id
from acessilia_core.ports import RunPorts
from docstruct.geometry.boxes import holds_point
from docstruct.tables.ast import TABLE_SECTIONS
from docstruct.text.inline_math import (
    Placement,
    assign_runs_to_cells,
    detect_inline_math_by_page,
    splice_inline_math,
    top_left_box,
)
from docstruct.text.negation_overlay import is_detached_overlay

#: The manifest field that records the run's inline-math detection policy
#: (#873), the values it accepts, and the legacy default. The job configuration
#: owns the value; a work manifest carries it so the selector never reads the
#: ambient configuration.
INLINE_MATH_POLICY_KEY = "inline_math_detection_policy"
INLINE_MATH_POLICIES = frozenset({"fonts", "off"})
INLINE_MATH_LEGACY_POLICY = "fonts"

#: Element types whose text the exporters render as prose with inline math.
_INLINE_MATH_ELEMENT_TYPES = INLINE_MATH_CONTENT_TYPES - {"table"}


class _TextSpanReader:
    """The text layer's spans of one document, each page fetched once (#260).

    The prose and table steps of the inline math detection run as different
    planned methods (``inline-math-marker`` and ``table-enrichment``, #640
    M4b and M2); reading through one reader, a page is requested from the
    Toolbox once, and a capability that failed is not asked again.

    The reader keeps only what identifies the source (its path and artifact
    id), not the manifest: the plan's executor works on a copy of it. A step
    that gets ``None`` records the detection as ``unavailable`` on the
    manifest it is enriching.
    """

    def __init__(
        self, manifest: ProcessingManifest, source_path: Path, toolbox: ToolboxConfig
    ) -> None:
        self._artifact_id = _source_artifact_id(manifest)
        self._source_path = source_path
        self._toolbox = toolbox
        self._pages: dict[int, dict[str, Any]] = {}
        self._failed = False

    async def pages(self, wanted: Iterable[int]) -> dict[int, dict[str, Any]] | None:
        """The spans of every page read so far, ``wanted`` included; ``None`` when
        the Toolbox cannot read them (recorded as ``unavailable``)."""
        from acessilia_core.toolbox.text_spans import fetch_text_spans
        from acessilia_sdk.toolbox.errors import ToolboxError

        if self._failed:
            return None
        missing = sorted(set(wanted) - set(self._pages))
        if missing:
            try:
                self._pages.update(
                    await fetch_text_spans(
                        self._source_path,
                        missing,
                        toolbox=self._toolbox,
                        artifact_id=self._artifact_id,
                    )
                )
            except ToolboxError as exc:
                logger.info("Inline math detection skipped: document.text.spans failed ({})", exc)
                self._failed = True
                return None
        return self._pages


def run_text_spans(
    ports: RunPorts, manifest: ProcessingManifest, source_path: Path, toolbox: ToolboxConfig
) -> _TextSpanReader:
    """The text-span reader of the run (``ports``), so a page is fetched once
    for the prose step and the table step, both inside the plan.

    One per run: the first call builds it, from its ``manifest``,
    ``source_path`` and ``toolbox``, and every later call gets that reader
    whatever it passes (``RunServices.shared``). A run is one document.
    """
    return ports.services.shared(
        "text-spans", lambda: _TextSpanReader(manifest, source_path, toolbox)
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


def record_inline_math_policy(manifest: ProcessingManifest, policy: str) -> str:
    """Record the run's effective policy in a work manifest (#873).

    The job's configuration is authoritative at every composition point (a new
    run, a recovered checkpoint, a migration seed). A different value already
    recorded is replaced, with a warning, so the selector and the plan/replan
    reconciliation agree with the job. Execution paths that receive the job's
    ``DocumentConfig`` use it directly (:func:`_inline_math_enabled`) and are
    never governed by a divergent recorded value. An invalid job policy is
    refused instead of silently disabling the step."""
    if policy not in INLINE_MATH_POLICIES:
        raise ValueError(
            "inline_math_detection must be one of "
            + ", ".join(sorted(INLINE_MATH_POLICIES))
            + f"; got {policy!r}"
        )
    recorded = manifest.extractor.configuration.get(INLINE_MATH_POLICY_KEY)
    if recorded is not None and recorded != policy:
        logger.warning(
            "Manifest {}: {} {!r} differs from the job policy {!r}; using the "
            "job policy",
            manifest.manifest_id,
            INLINE_MATH_POLICY_KEY,
            recorded,
            policy,
        )
    manifest.extractor.configuration[INLINE_MATH_POLICY_KEY] = policy
    return policy


def inherit_inline_math_policy(
    manifest: ProcessingManifest, source: ProcessingManifest
) -> str | None:
    """Give a recovered work manifest the policy its plan recorded.

    A legacy plan manifest has no field (adding one would change the hash its
    plan binds); the execution handlers fall back to the job's document config
    and the replan records the policy before reconciling."""
    if INLINE_MATH_POLICY_KEY not in source.extractor.configuration:
        return None
    return record_inline_math_policy(manifest, inline_math_policy(source))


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
    if manifest.extractor.configuration.get("inline_math_detection") == "unavailable":
        return "unavailable"
    return "fonts"


def _boxed_pages(elements: Iterable[ManifestElement]) -> list[int]:
    return sorted(
        {
            provenance.page_number
            for element in elements
            for provenance in element.provenance
            if provenance.bbox is not None
        }
    )


def _is_prose_inline_math_candidate(element: ManifestElement) -> bool:
    return (
        element.type in _INLINE_MATH_ELEMENT_TYPES
        and bool((element.text or "").strip())
        and "inline_math_detection" not in element.metadata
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
        and "inline_math_detection" not in element.metadata
    )


def inline_math_reads_spans(
    manifest: ProcessingManifest, document: DocumentConfig
) -> bool:
    """Whether the inline-math step will read ``document.text.spans``.

    Only a PDF with the detection on; then the prose with boxes and no mark
    yet, or a table whose marks went stale, makes the step read the text layer
    (#859)."""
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


def table_enrichment_reads_spans(
    manifest: ProcessingManifest,
    document: DocumentConfig,
    *,
    readable: Iterable[ManifestElement] = (),
) -> bool:
    """Whether the table step will read ``document.text.spans`` for its cells."""
    if not _inline_math_enabled(manifest, document):
        return False
    return bool(table_inline_math_candidates(manifest, readable=readable))


def _claim_run_negations(
    overlays: list[ManifestElement],
    host: ManifestElement,
    marked: Iterable[Any],
    spans: dict[int, dict[str, Any]],
    heights: dict[int, float | None],
) -> None:
    for run in marked:
        for slash in run.negations:
            _claim_negation_overlay(overlays, host, slash, run.page, spans, heights)


def _splice_prose_element(
    element: ManifestElement,
    *,
    spans: dict[int, dict[str, Any]],
    heights: dict[int, float | None],
    overlays: list[ManifestElement],
    counts: dict[str, int],
) -> None:
    detection = detect_inline_math_by_page(_placements(element), spans, heights)
    if not detection.runs:
        return
    result = splice_inline_math(element.text or "", detection)
    counts["elements"] += 1
    counts["marked"] += len(result.marked)
    counts["unmatched"] += len(result.unmatched)
    element.metadata["inline_math_detection"] = {
        "marked": len(result.marked),
        "unmatched": len(result.unmatched),
    }
    if result.marked:
        element.text = result.text
        _claim_run_negations(overlays, element, result.marked, spans, heights)
    record_derived(element, "inline_math_detection")


def _table_text_cells(table: ManifestElement) -> list[dict[str, Any]]:
    cells: list[dict[str, Any]] = []
    for section in TABLE_SECTIONS:
        for row in table.metadata["table_ast"].get(section) or []:
            if not isinstance(row, dict):
                continue
            for cell in row.get("cells") or []:
                if isinstance(cell, dict) and isinstance(cell.get("text"), str):
                    cells.append(cell)
    return cells


def _splice_table_element(
    table: ManifestElement,
    *,
    spans: dict[int, dict[str, Any]],
    heights: dict[int, float | None],
    overlays: list[ManifestElement],
    counts: dict[str, int],
) -> None:
    detection = detect_inline_math_by_page(_placements(table), spans, heights)
    if not detection.runs:
        return
    cells = _table_text_cells(table)
    detections, left_out = assign_runs_to_cells(
        detection, [cell["text"] for cell in cells]
    )
    marked, unmatched = [], list(left_out)
    for cell, cell_detection in zip(cells, detections):
        if not cell_detection.runs:
            continue
        result = splice_inline_math(cell["text"], cell_detection)
        cell["text"] = result.text
        marked.extend(result.marked)
        unmatched.extend(result.unmatched)
    counts["elements"] += 1
    counts["marked"] += len(marked)
    counts["unmatched"] += len(unmatched)
    table.metadata["inline_math_detection"] = {
        "marked": len(marked),
        "unmatched": len(unmatched),
    }
    record_derived(table, "inline_math_detection")
    _claim_run_negations(overlays, table, marked, spans, heights)


async def _mark_inline_math(
    manifest: ProcessingManifest,
    source_path: Path,
    document: DocumentConfig,
    text_spans: _TextSpanReader,
    *,
    targets: frozenset[str] | None = None,
) -> dict[str, int]:
    """Write the inline math of PDF prose as ``$…$``, from the text layer's fonts (#265).

    Docling reports no inline formula region for a typeset PDF, so
    ``s(t) = t³`` arrives as ``s ( t ) = t 3``. The text layer still has the
    fonts and baselines (ADR 0011): the Toolbox's ``document.text.spans``
    returns them, ``docstruct.text.inline_math`` finds each run of math in an
    element's lines and rebuilds its LaTeX, and splices it into the element's
    text where both character sequences align. The canonical enrichment then
    converts each span (MathML, speech).

    A negation slash the run composed into its relation (``h \\neq 0``) is
    recorded on its detached-slash element (``negation_overlay`` outcome
    ``inline-math``), so the later reattachment does not compose another
    ``=`` of the paragraph. Returns ``{elements, marked, unmatched}``; the
    detection is skipped for other media, with ``INLINE_MATH_DETECTION=off``
    and when the Toolbox cannot read the spans.
    """
    counts = {"elements": 0, "marked": 0, "unmatched": 0}
    if not _inline_math_enabled(manifest, document):
        return counts
    candidates = [
        element
        for element in manifest.elements
        if _is_prose_inline_math_candidate(element)
        and (targets is None or element.id in targets)
    ]
    pages = _boxed_pages(candidates)
    if not pages:
        return counts
    spans = await text_spans.pages(pages)
    if spans is None:
        # The reader keeps no manifest: the step records it on the one it
        # enriches, the copy the plan's executor returns included.
        manifest.extractor.configuration["inline_math_detection"] = "unavailable"
        return counts

    heights = {page.page_number: page.height for page in manifest.pages}
    overlays = [
        element for element in manifest.elements if is_detached_overlay(element.text)
    ]
    for element in candidates:
        _splice_prose_element(
            element, spans=spans, heights=heights, overlays=overlays, counts=counts
        )
    manifest.extractor.configuration["inline_math_detection"] = "fonts"
    if counts["elements"]:
        logger.info("Inline math from the text layer's fonts: {}", counts)
    return counts


async def _mark_table_inline_math(
    manifest: ProcessingManifest,
    source_path: Path,
    document: DocumentConfig,
    text_spans: _TextSpanReader,
    *,
    targets: frozenset[str] | None = None,
) -> dict[str, int]:
    """Write the inline math of PDF table cells as ``$…$`` (#260).

    The prose step's detection over the table's text-layer lines, run after
    the table enrichment so a table read again keeps its marks. A table's
    cells carry no boxes: ``assign_runs_to_cells`` gives each run to the cell
    whose text holds it, and each cell is spliced on its own. A fraction set
    in a header cell (two stacked script-size lines) becomes ``\\frac``.
    Returns ``{elements, marked, unmatched}``, skipping as the prose step does.
    ``targets`` limits the marks to those tables (an obligation's, #832);
    ``None`` is every table. The overlays stay the whole document's context.
    """
    counts = {"elements": 0, "marked": 0, "unmatched": 0}
    if not _inline_math_enabled(manifest, document):
        return counts
    tables = [
        element
        for element in manifest.elements
        if _is_table_inline_math_candidate(element)
        and (targets is None or element.id in targets)
    ]
    pages = _boxed_pages(tables)
    if not pages:
        return counts
    spans = await text_spans.pages(pages)
    if spans is None:
        # The reader keeps no manifest: the step records it on the one it
        # enriches, the copy the plan's executor returns included.
        manifest.extractor.configuration["inline_math_detection"] = "unavailable"
        return counts

    heights = {page.page_number: page.height for page in manifest.pages}
    overlays = [
        element for element in manifest.elements if is_detached_overlay(element.text)
    ]
    for table in tables:
        _splice_table_element(
            table, spans=spans, heights=heights, overlays=overlays, counts=counts
        )
        # The table has just been (re-)marked; a stale flag from the content
        # change that brought it here no longer applies.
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
    text_spans: _TextSpanReader,
    *,
    targets: frozenset[str] | None = None,
) -> dict[str, int]:
    """Mark the inline math of ``targets`` (``None``: every candidate): the
    prose, then the stale tables, whose flag is cleared once tried. Returns
    the sum of both steps' ``{elements, marked, unmatched}``.

    The run's text-span reader (``RunPorts.services``) is the one the table
    enrichment uses, so a page already fetched is not requested again and a
    capability that failed is not asked again.

    With the detection off the two mark functions do nothing, but an admitted
    legacy target still loses its ``inline_math_stale`` flag: it records that
    the attempt cannot mark this element again, not a typographic change. The
    element's content and the results already recorded stay untouched.
    """
    prose = await _mark_inline_math(manifest, source_path, document, text_spans, targets=targets)
    stale = frozenset(
        element.id for element in manifest.elements
        if element.metadata.get("inline_math_stale") and (targets is None or element.id in targets)
    )
    tables = (
        await _mark_table_inline_math(manifest, source_path, document, text_spans, targets=stale)
        if stale else {"elements": 0, "marked": 0, "unmatched": 0}
    )
    for element in manifest.elements:
        if element.id in stale:
            element.metadata.pop("inline_math_stale", None)
    return {key: prose[key] + tables[key] for key in prose}


def _placements(element: ManifestElement) -> list[Placement]:
    """The element's pages and boxes, as ``docstruct.text.inline_math`` reads them."""
    return [(provenance.page_number, provenance.bbox) for provenance in element.provenance]


def _claim_negation_overlay(
    overlays: list[ManifestElement],
    host: ManifestElement,
    slash: tuple[float, float, float, float],
    page: int,
    spans: dict[int, dict[str, Any]],
    heights: dict[int, float | None],
) -> None:
    """Record the detached slash at ``slash`` as composed by the inline math of ``host``."""
    x, y = (slash[0] + slash[2]) / 2, (slash[1] + slash[3]) / 2
    for overlay in overlays:
        if "negation_overlay" in overlay.metadata:
            continue
        located = _bbox(overlay, page)
        if located is None:
            continue
        box = top_left_box(located[1], page, spans, heights)
        if box is None:
            continue
        if holds_point(box, x, y, _OVERLAY_HOST_TOLERANCE * 2):
            overlay.metadata["negation_overlay"] = {"outcome": "inline-math", "host": host.id}
            return
