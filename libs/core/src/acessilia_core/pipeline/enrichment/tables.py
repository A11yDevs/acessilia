"""The table enrichment stage: read each table's structure with the data agent.

Runs inside the plan, as the ``table-enrichment`` method (#640, M2), before
planning until 0.3.11. It chooses the tables to read (no structure, or a
structure that looks misread), backfills a structure from the text when it
can, asks the data agent for the rest one table at a time, keeps a new
reading only when it shares enough words with the old one, records why a table
was left unread, and retries the failures a second try may fix. Moved verbatim
from the PDDL orchestrator (#402, phase 3, step 6).

Since #1135 (C-10) the four table computations it needs -- the garble
assessment, the text backfill, the reread comparison and the normalization of a
model reading -- run in the Toolbox (``document.table.normalize@1``, provider
``docstruct-tables``) through :mod:`acessilia_core.manifest.toolbox_table_normalize`.
This module keeps the policy: which table is read again, which reading replaces
or keeps the old AST, the reread thresholds and attempts, and every degradation.
No local ``docstruct`` computation is left on these paths.

The agents it asks (the vision or the data agent) live in the core, in
``acessilia_core.agents`` (ADR-0016, step 2).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Coroutine, Mapping
from pathlib import Path
from typing import Any, Literal

from acessilia_core.agents.data_agent import DataAgent
from acessilia_core.agents.model_calls import ModelCallClosed, ModelCallRejected
from acessilia_core.agents.output_schemas import DataOutput
from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.blocking import run_blocking
from acessilia_core.config import ModelConfig, ToolboxConfig, VisionConfig
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    LOG_PDDL_TABLE_REREAD_ACCEPTED,
    LOG_PDDL_TABLE_REREAD_REJECTED,
    LOG_PDDL_TABLES_ENRICHED,
)
from acessilia_core.i18n.stage_messages import STAGE_RECOGNIZING_TABLE
from acessilia_core.logger import logger
from acessilia_core.manifest.derived import content_revision, invalidate_derived_results
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.manifest.table_normalize_wire import (
    BackfillAnswer,
    CompareAnswer,
    NormalizeAnswer,
)
from acessilia_core.manifest.toolbox_table_normalize import (
    TableAssessOutcome,
    TableCallOutcome,
    TableNormalizeFailure,
    assess_tables,
    backfill_table,
    compare_reread,
    normalize_reading,
)
from acessilia_core.pipeline.assembly_messages import TABLE_DETECTED
from acessilia_core.pipeline.elements import _table_element_has_structured_content
from acessilia_core.pipeline.enrichment.common import (
    _extract_picture_bytes,
    _retry_failed,
    element_crop_page,
    fallback_page_number,
    should_retry_vision_failure,
)
from acessilia_core.pipeline.enrichment.image_only_tables import (
    MAX_IMAGE_TABLE_REREADS,
    NO_TEXT_LAYER,
    was_read_as_image,
)
from acessilia_core.pipeline.enrichment.table_rows import (
    missing_rows,
    only_header,
    short_rows,
    with_empty_cells,
)
from acessilia_core.pipeline.page_labels import _pages_label
from acessilia_core.pipeline.toolbox import _source_artifact_id
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.clients.pdf import RENDER_MEDIA_TYPES

#: Longest side of a table crop: its cells are small text the model must copy, so
#: it keeps the size the readings were checked at, larger than a picture's.
_TABLE_MAX_SIDE = 2000

#: The same for an image-only table (#1364). On the staging CPU server, slide 6 of
#: 006.pdf took 176 s at this size and 299 s at 2000, with every power right in both.
_IMAGE_TABLE_MAX_SIDE = 1280


class _TableReader:
    """The state ``_enrich_table_structures`` shares across one document's tables."""

    def __init__(
        self,
        *,
        manifest: ProcessingManifest,
        source_file: Path,
        toolbox: ToolboxConfig,
        data_agent: DataAgent,
        breaker: ProviderBreaker,
        garbled: dict[str, str],
        total: int,
        status_callback: Callable[[str], Coroutine[Any, Any, None]] | None,
        on_progress: Callable[[], Awaitable[None]] | None,
        ports: RunPorts | None = None,
    ) -> None:
        self.manifest = manifest
        self.source_file = source_file
        self.toolbox = toolbox
        self.data_agent = data_agent
        self.breaker = breaker
        self.garbled = garbled
        self.total = total
        self.status_callback = status_callback
        self.on_progress = on_progress
        self.ports = ports

    async def read_and_notify(self, position: int, element: ManifestElement) -> bool:
        """Read one table, then let the caller persist its outcome (#407)."""
        try:
            return await self._read_one(position, element)
        finally:
            if self.on_progress is not None:
                await self.on_progress()

    async def _backfill(self, element: ManifestElement) -> bool | None:
        """Try the text backfill: True read, False failed, None nothing to do."""
        return await _backfill_table_from_existing_text(
            element, self.manifest, toolbox=self.toolbox, ports=self.ports
        )

    async def _normalize(
        self, element: ManifestElement, reading: DataOutput
    ) -> NormalizeAnswer | None:
        """The normalized AST of one accepted reading, or None when not applied.

        A reading the capability cannot normalize -- an invalid answer or a
        published limit (spec §5.7, D7) -- is not applied: the table keeps the
        AST it had and records why.
        """
        outcome = await normalize_reading(
            self.manifest,
            element_id=element.id,
            rows=[[cell.model_dump() for cell in row.cells] for row in reading.rows],
            caption=reading.caption,
            notes=reading.notes,
            warnings=reading.warnings,
            toolbox=self.toolbox,
            ports=self.ports,
        )
        answer = outcome.answer
        if outcome.failure is not None or answer is None or not answer.valid:
            outcome.settle(self.manifest, applied="degraded", ports=self.ports)
            failure = outcome.failure
            _record_table_read_failure(
                element,
                # A valid answer the Core does not apply is a deterministic
                # rejection of the input; a capability failure is classified by
                # its retryability (spec §8.2.1, D5.1).
                "normalization_rejected"
                if failure is None
                else _capability_failure_reason(failure),
            )
            return None
        outcome.settle(self.manifest, applied="adopted", ports=self.ports)
        return answer

    async def _report_progress(self, position: int, page_number: int | None) -> None:
        if self.status_callback:
            await self.status_callback(
                t(STAGE_RECOGNIZING_TABLE).format(
                    current=position,
                    total=self.total,
                    pages=_pages_label([page_number], len(self.manifest.pages)),
                )
            )

    async def _read_one(self, position: int, element: ManifestElement) -> bool:
        """Read one table from its image, or keep it as it is; True when enriched."""
        reason = self.garbled.get(element.id)
        if reason is None:
            backfilled = await self._backfill(element)
            if backfilled is not None:
                return backfilled

        fallback_page_number = element.page_number
        if fallback_page_number is None and len(self.manifest.pages) == 1:
            fallback_page_number = self.manifest.pages[0].page_number

        await self._report_progress(position, fallback_page_number)
        # The breaker is consulted before the crop: a provider the pictures
        # declared down must not cost one Toolbox render per remaining table.
        # The second pass calls this anyway for its probe, because the probe
        # is let through before any `_read_one` sees the breaker.
        if self.breaker.open:
            if reason is not None:
                _keep_misread_table(
                    element,
                    fallback_page_number or 0,
                    reason,
                    self.breaker.skip_detail(),
                    _table_review_attempts(element, 0),
                )
            _record_table_read_failure(element, "model_failed")
            return False
        image_bytes, page_number = await run_blocking(
            _extract_picture_bytes,
            self.source_file,
            element,
            fallback_page_number,
            _source_artifact_id(self.manifest),
            self.manifest.source.media_type,
            toolbox=self.toolbox,
            max_side=_IMAGE_TABLE_MAX_SIDE if reason == NO_TEXT_LAYER else _TABLE_MAX_SIDE,
        )
        if not image_bytes:
            _record_table_read_failure(element, "crop_unavailable")
            if reason is not None:
                _keep_misread_table(
                    element, page_number, reason, "no image of the table",
                    _table_review_attempts(element, 0),
                )
            return False

        table_output, answered, why, attempt, rejected = await _read_table(
            self, element, image_bytes, page_number, reason
        )
        if table_output is None:
            _record_unread_table(
                element, page_number, reason, answered, why, attempt,
                rejected=rejected,
            )
            return False
        normalized = await self._normalize(element, table_output)
        if normalized is None:
            if reason is not None:
                _keep_misread_table(
                    element, page_number, reason, "the new reading could not be normalized",
                    _table_review_attempts(element, attempt),
                )
            return False
        _fold_table_reading(element, table_output, normalized, page_number, reason, attempt)
        return True


async def assess_table_garble(
    manifest: ProcessingManifest,
    *,
    visual_review: bool,
    targets: frozenset[str] | None,
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
) -> TableAssessOutcome:
    """Ask the capability which structured tables look misread, once per run.

    Only tables with structured content are sent (spec §5.3): a table without
    one is read whatever the answer. ``targets`` keeps only the obligation's
    tables; ``None`` keeps every table. With the review off nothing is asked
    and nothing is garbled, as before.
    """
    if not visual_review:
        return TableAssessOutcome()
    tables = [
        (element.id, element.metadata.get("table_ast"), element.text)
        for element in manifest.elements
        if element.type == "table"
        and (targets is None or element.id in targets)
        and _table_element_has_structured_content(element)
    ]
    if not tables:
        return TableAssessOutcome()
    return await assess_tables(
        manifest,
        tables,
        placeholder_text=TABLE_DETECTED,
        toolbox=toolbox,
        ports=ports,
    )


async def _enrich_table_structures(
    manifest: ProcessingManifest,
    source_file: Path,
    *,
    vision: VisionConfig,
    toolbox: ToolboxConfig,
    models: ModelConfig,
    status_callback: Callable[[str], Coroutine[Any, Any, None]] | None = None,
    breaker: ProviderBreaker | None = None,
    on_progress: Callable[[], Awaitable[None]] | None = None,
    targets: frozenset[str] | None = None,
    assessment: TableAssessOutcome | None = None,
    image_only: Mapping[str, str] | None = None,
    ports: RunPorts | None = None,
) -> int:
    """Read the tables without a usable structure, or garbled ones, from their
    image; returns how many were enriched. ``targets`` limits the reading to
    those tables (an obligation's, #832); ``None`` is the whole document.

    ``assessment`` is the garble answer the method already got, so one run
    asks the capability once (CA11); a direct call without it asks here.
    ``image_only`` names the structured tables with no text under them
    (``image_only_tables``), read again beside the garbled ones.
    """
    if assessment is None:
        assessment = await assess_table_garble(
            manifest,
            visual_review=vision.table_visual_review,
            targets=targets,
            toolbox=toolbox,
            ports=ports,
        )
    table_elements, garbled = _tables_to_read(
        manifest,
        visual_review=vision.table_visual_review,
        targets=targets,
        assessed={**(image_only or {}), **assessment.garbled},
    )
    garbled = _within_image_table_limit(manifest, table_elements, garbled)
    if not table_elements:
        return 0

    breaker = breaker or ProviderBreaker(vision.breaker_threshold)
    reader = _TableReader(
        manifest=manifest,
        source_file=source_file,
        toolbox=toolbox,
        data_agent=DataAgent(models=models, toolbox=toolbox),
        breaker=breaker,
        garbled=garbled,
        total=len(table_elements),
        status_callback=status_callback,
        on_progress=on_progress,
        ports=ports,
    )

    enriched = 0
    for position, element in enumerate(table_elements, start=1):
        enriched += await reader.read_and_notify(position, element)
    enriched += await _retry_failed(
        [
            (position, element)
            for position, element in enumerate(table_elements, start=1)
            if should_retry_vision_failure(element.metadata.get("table_read_failure"))
        ],
        reader.read_and_notify,
        kind="tables",
        breaker=breaker,
        delay_seconds=vision.retry_pass_delay_seconds,
    )

    if enriched:
        logger.info(t(LOG_PDDL_TABLES_ENRICHED).format(count=enriched))
    return enriched


def _within_image_table_limit(
    manifest: ProcessingManifest,
    table_elements: list[ManifestElement],
    garbled: dict[str, str],
) -> dict[str, str]:
    """Drop, in place, the image-only tables over the document's limit.

    A table an earlier run of the method asked for counts too, and comes first when it
    is asked again. The ones left out keep their first reading, with why, so the reader
    is told."""
    asked = [element for element in table_elements if garbled.get(element.id) == NO_TEXT_LAYER]
    asked.sort(key=was_read_as_image, reverse=True)
    earlier = sum(
        was_read_as_image(element) for element in manifest.elements
        if garbled.get(element.id) != NO_TEXT_LAYER
    )
    over = asked[max(0, MAX_IMAGE_TABLE_REREADS - earlier):]
    for element in over:
        # Nothing is left to try: an old failure must not defer the method again.
        element.metadata.pop("table_read_failure", None)
        _keep_misread_table(
            element, element.page_number or 0, NO_TEXT_LAYER,
            f"over the limit of {MAX_IMAGE_TABLE_REREADS} tables per document",
            _table_review_attempts(element, 0),
        )
    left_out = {element.id for element in over}
    table_elements[:] = [e for e in table_elements if e.id not in left_out]
    return {key: reason for key, reason in garbled.items() if key not in left_out}


def _tables_to_read(
    manifest: ProcessingManifest,
    *,
    visual_review: bool,
    targets: frozenset[str] | None = None,
    assessed: dict[str, str] | None = None,
) -> tuple[list[ManifestElement], dict[str, str]]:
    """The tables to read from their image, and why each misread one is read again.

    A table without a usable structure is read. With ``visual_review``
    (``VisionConfig.table_visual_review``), so is a table read in the wrong shape
    (rows collapsed into one, cells doubled): it has structure but not the right
    one, and ``assessed`` maps its id to the reason the capability gave
    (``assess_garble``). The map comes from the remote assessment, never from a
    local computation, plus the image-only tables (``image_only_tables``);
    without one, a structured table is simply left alone.
    ``targets`` keeps only those tables; ``None`` keeps every table (an empty
    set keeps none).
    """
    tables = [
        element for element in manifest.elements
        if element.type == "table" and (targets is None or element.id in targets)
    ]
    garbled = dict(assessed or {}) if visual_review else {}
    table_elements = [
        element
        for element in tables
        if element.id in garbled or not _table_element_has_structured_content(element)
    ]
    return table_elements, garbled


def tables_for_enrichment(
    manifest: ProcessingManifest, *, visual_review: bool
) -> tuple[list[ManifestElement], list[ManifestElement]]:
    """The tables the step will read, and the ones it will crop.

    The first list is what ``_mark_table_inline_math`` may mark once the read
    writes the AST; the second excludes the tables with no page to render. The
    gate cannot ask the Toolbox (D3), so this is a local over-approximation:
    with ``visual_review`` every structured table is taken as possibly misread,
    and every table with a page is taken as possibly cropped, including the
    ones whose text may backfill. It changes what the gate **reports** as an
    optional call, never what the run does. A source ``pdf.render`` cannot open
    (a DOCX or HTML) has no page, so nothing is cropped there (#859)."""
    tables = [element for element in manifest.elements if element.type == "table"]
    to_read = [
        element
        for element in tables
        if visual_review or not _table_element_has_structured_content(element)
    ]
    if manifest.source.media_type not in RENDER_MEDIA_TYPES:
        return to_read, []
    to_crop = [
        element
        for element in to_read
        if element_crop_page(element, fallback_page_number(manifest, element)) >= 1
    ]
    return to_read, to_crop


async def _read_table(
    reader: _TableReader,
    element: ManifestElement,
    image_bytes: bytes,
    page_number: int,
    reason: str | None,
) -> tuple[DataOutput | None, bool, str, int, bool]:
    """Ask the data agent for a table: ``(reading, answered, why, attempts, rejected)``.

    A misread table (``reason``) gets a few readings: the model may drop
    columns or rows on one try and read the table whole on the next, and a
    reading that is not the same table read better is refused
    (``_table_reread_disqualified``). ``reading`` is ``None`` when none was
    kept; ``answered`` says whether the model answered at all, ``why`` why
    nothing was kept, ``attempts`` how many readings were made, and
    ``rejected`` that a local admission rejection stopped the reads (#590).
    """
    data_agent = reader.data_agent
    breaker = reader.breaker
    attempts = _READING_ATTEMPTS.get(reason, _TABLE_REREAD_ATTEMPTS)
    table_output = None
    answered = False
    rejected = False
    why = "no table was read"
    attempt = 0
    for attempt in range(1, attempts + 1):
        if breaker.open:
            why = breaker.skip_detail()
            attempt -= 1  # this try was not made
            break
        try:
            candidate = await data_agent.process_region(
                image_bytes=image_bytes,
                classification="table",
                page_num=page_number,
                fallback_text=element.text or "",
            )
        except ModelCallClosed:
            raise  # shutdown aborts the stage instead of degrading the table
        except ModelCallRejected as error:
            # Local admission pressure, not the provider: stop the rereads,
            # do not count it toward the breaker, and record a reason a later
            # pass can retry (#590).
            rejected = True
            why = str(error) or "model-call admission rejected"
            attempt -= 1  # this try made no reading
            break
        # The data agent returns None for any failure, an unusable answer
        # included, so the breaker may count one of those too.
        breaker.record(candidate is not None)
        answered = answered or isinstance(candidate, DataOutput)
        if not isinstance(candidate, DataOutput) or candidate.kind != "table":
            if reason == NO_TEXT_LAYER:
                break  # the retry pass asks again when there was no answer
            continue
        candidate, disqualified, another = await _judge_reading(reader, element, candidate, reason)
        if disqualified:
            why = disqualified
            if not another:
                break
            continue
        table_output = candidate
        break
    return table_output, answered, why, attempt, rejected


def _record_unread_table(
    element: ManifestElement,
    page_number: int,
    reason: str | None,
    answered: bool,
    why: str,
    attempt: int,
    *,
    rejected: bool = False,
) -> None:
    """Record that no reading of a table was kept.

    A reading refused as worse than the table, or an answer that it is not a
    table, is the model's answer; only no answer at all is a failure a rerun
    may not repeat. A local admission rejection is a third case: the provider
    was never asked, so it must not count against it and the table may be read
    on a later pass (#590). A misread table stays as it was, with why.
    """
    if rejected:
        # The provider was never asked for the reread that might have read the
        # table better, so the run is not cacheable and a later pass may retry.
        _record_table_read_failure(element, "admission_rejected")
    elif answered:
        # The provider is up and answered; a failure an earlier pass
        # recorded on this element is no longer true. A capability failure of
        # this pass is not the provider's and stays (RC-1, spec §8.2.2).
        if element.metadata.get("table_read_failure") not in _CAPABILITY_FAILURES:
            element.metadata.pop("table_read_failure", None)
    else:
        _record_table_read_failure(element, "model_failed")
    if reason is not None:
        _keep_misread_table(
            element, page_number, reason, why, _table_review_attempts(element, attempt)
        )


def _fold_table_reading(
    element: ManifestElement,
    table_output: DataOutput,
    normalized: NormalizeAnswer,
    page_number: int,
    reason: str | None,
    attempt: int,
) -> None:
    """Write a kept table reading into ``element``, keeping the first replaced misread AST.

    The AST and the column count are the capability's (``normalized``): the
    Core no longer builds them. The row count and the header flag stay local,
    from the reading's own rows (spec §5.7).

    ``table_ast_replaced`` is the first AST a review replaced: once set, later
    replacements keep it instead of overwriting it with the previous accepted
    reading (#685). ``table_review`` is not a snapshot of the same pass: it
    describes the latest review (reason, outcome, attempts), so a table
    replaced more than once pairs the first AST with the last verdict.
    """
    before = content_revision(element)
    element.metadata.pop("table_read_failure", None)
    rows = table_output.table_rows()
    table_ast = normalized.table_ast
    if reason is not None:
        # A corrupt value from a hand-edited or restored manifest is not
        # evidence; keep only a real replaced AST.
        if not isinstance(element.metadata.get("table_ast_replaced"), dict):
            element.metadata["table_ast_replaced"] = element.metadata["table_ast"]
        element.metadata["table_review"] = {
            "reason": reason, "outcome": "replaced",
            "attempts": _table_review_attempts(element, attempt),
        }
        logger.info(
            t(LOG_PDDL_TABLE_REREAD_ACCEPTED).format(
                element_id=element.id, page=page_number, reason=reason,
                attempts=element.metadata["table_review"]["attempts"],
            )
        )

    element.metadata["table_ast"] = table_ast
    element.metadata["table_linearization_hint"] = "data-agent-structured"
    element.metadata["table_row_count"] = len(rows)
    element.metadata["table_column_count"] = normalized.column_count
    element.metadata["table_has_header"] = any(
        cell.header or cell.scope != "none"
        for row in table_output.rows
        for cell in row.cells
    )
    element.metadata["data_language"] = table_output.language
    element.metadata["data_confidence"] = table_output.confidence
    # Always overwrite the previous reading's warnings (#682): a replacement
    # reading with none must clear the list, not keep the replaced AST's.
    element.metadata["data_warnings"] = list(table_output.warnings)
    element.text = ""
    invalidate_derived_results(element, before=before)
    if element.page_number is None and page_number >= 1:
        element.page_number = page_number


#: Why a table was left unread, recorded in metadata["table_read_failure"]: the
#: crop could not be rendered, the data agent returned no answer at all, the
#: local model-call runner had no admission capacity (#590), or the Toolbox
#: capability failed (transiently, or by rejecting the input: D5.1, #1135).
TableReadFailure = Literal[
    "crop_unavailable",
    "model_failed",
    "admission_rejected",
    "normalization_failed",
    "normalization_rejected",
]

#: The reasons a capability, not the model provider, left: a rerun may answer
#: them differently (``normalization_failed``) or would answer the same
#: (``normalization_rejected``), so only the first keeps the run uncached.
_CAPABILITY_FAILURES = frozenset({"normalization_failed", "normalization_rejected"})


def _record_table_read_failure(element: ManifestElement, reason: TableReadFailure) -> None:
    """Mark ``element`` as a table no reading came back for, and say why."""
    element.metadata["table_read_failure"] = reason


def _capability_failure_reason(failure: TableNormalizeFailure) -> TableReadFailure:
    """The read-failure reason of one capability outcome (spec §8.2.1).

    A transient or capability-side failure may come out differently on a
    rerun; a deterministic rejection of the input would not.
    """
    return "normalization_failed" if failure.retryable else "normalization_rejected"


def _table_review_attempts(element: ManifestElement, attempts: int) -> int:
    """How many readings a table has had, with ``attempts`` more.

    Every pass that reads a table again stores the count it made, so the
    metadata says how many readings the table got in total (3 on one pass, 1
    more on the next), not only the last pass's.
    """
    review = element.metadata.get("table_review")
    previous = review.get("attempts", 0) if isinstance(review, dict) else 0
    return previous + attempts


def _keep_misread_table(
    element: ManifestElement, page_number: int, reason: str, why: str, attempts: int
) -> None:
    """Record that a misread table stays as it was read, and why."""
    element.metadata["table_review"] = {
        "reason": reason, "outcome": "kept", "why": why, "attempts": attempts,
    }
    logger.warning(
        t(LOG_PDDL_TABLE_REREAD_REJECTED).format(
            element_id=element.id, page=page_number, reason=reason, why=why, attempts=attempts,
        )
    )


#: Share of the words two readings of a table must share, each way, for the
#: new one to replace the misread one: it is the same table read better, so
#: most of its words were there, misplaced (a crop of the wrong region, or an
#: invented table, shares few), and it must keep most of the misread one's
#: words (on 006.pdf the model once returned only the header row).
_TABLE_REREAD_MIN_SHARED = 0.5

#: The same limit for an image-only table. Here the words themselves are what was
#: misread ("S2O32 2-" for S₂O₃²⁻), so fewer match: the right reading of 006.pdf,
#: slide 33, shares 42%.
_IMAGE_TABLE_MIN_SHARED = 0.3


#: Readings asked for a misread table before it is kept as it is.
_TABLE_REREAD_ATTEMPTS = 3

#: The same for the other tables, in one pass of the stage. One without a structure is
#: read once. An image-only table has a usable reading already: one more is asked, and up
#: to two others only when that one lost rows or cells (``_image_reading_disqualified``).
#: Two in all were not enough: for slide 4 of 006.pdf the hosted model answered only the
#: header in 5 of 16 tries (#370). The retry pass reads again only a table that got no
#: answer, so an image-only table costs at most four readings: one with no answer, then
#: three in the retry pass.
_READING_ATTEMPTS: dict[str | None, int] = {None: 1, NO_TEXT_LAYER: 3}


async def _judge_reading(
    reader: _TableReader, element: ManifestElement, candidate: DataOutput, reason: str | None
) -> tuple[DataOutput, str | None, bool]:
    """The reading to use, why it must not be used, and whether to ask for another.

    A table without a structure (no ``reason``) takes any reading.
    """
    if reason is None:
        return candidate, None, True
    if reason != NO_TEXT_LAYER:
        return candidate, *await _table_reread_disqualified(reader, element, candidate)
    candidate = with_empty_cells(element.metadata["table_ast"], candidate)
    return candidate, *await _image_reading_disqualified(reader, element, candidate)


async def _image_reading_disqualified(
    reader: _TableReader, element: ManifestElement, candidate: DataOutput
) -> tuple[str | None, bool]:
    """``_table_reread_disqualified`` for an image-only table, which must keep its rows.

    The words decide first. A reading they refuse is not asked for again, whether or not
    it lost rows too: nothing says that it is this table, and the table keeps a usable
    reading. One that shares the words and lost rows is this table, read short, and is
    asked for again. The words alone do not see one missing row, because the limit is low
    for an image-only table: on 006.pdf, slide 8, the reading skipped the row whose first
    cell is empty, and the bond length in it was lost (#1364). A row still short after
    ``with_empty_cells`` would put its values under the wrong columns: it is asked for
    again too.

    A reading with only the header is asked for again before the words are compared: it
    has too few of them to pass, and on 006.pdf, slide 4, the table kept units without
    their exponents ("m m" for m² and m³) when the next reading had them right.
    """
    if only_header(element.metadata["table_ast"], candidate):
        return "the new reading has only the header of the table", True
    disqualified, _ = await _table_reread_disqualified(
        reader, element, candidate, min_shared=_IMAGE_TABLE_MIN_SHARED
    )
    if disqualified:
        return disqualified, False
    missing = missing_rows(element.metadata["table_ast"], candidate)
    if missing:
        return "the new reading has {} row(s) with text, the table {}".format(*missing), True
    if short := short_rows(candidate):
        return f"{short} row(s) of the new reading have cells missing", True
    return None, True


async def _table_reread_disqualified(
    reader: _TableReader,
    element: ManifestElement,
    candidate: DataOutput,
    *,
    min_shared: float = _TABLE_REREAD_MIN_SHARED,
) -> tuple[str | None, bool]:
    """Why a new reading of a misread table must not replace it, and whether
    another reading may be tried.

    The capability computes the metrics (``compare_reread``); the thresholds
    (``min_shared``), the precedence and the messages below are
    the Core's, unchanged (spec §5.5). A capability that cannot compare keeps
    the previous table and stops the rereads of this pass: a new execution may
    ask again.
    """
    outcome = await compare_reread(
        reader.manifest,
        element_id=element.id,
        misread_ast=element.metadata["table_ast"],
        candidate_rows=candidate.table_rows(),
        toolbox=reader.toolbox,
        ports=reader.ports,
    )
    answer: CompareAnswer | None = outcome.answer
    if answer is None:
        outcome.settle(reader.manifest, applied="degraded", ports=reader.ports)
        failure = outcome.failure
        return (
            f"the new reading could not be compared: {failure.reason if failure else 'no answer'}",
            False,
        )
    outcome.settle(reader.manifest, applied="adopted", ports=reader.ports)
    if answer.candidate_garble_reason:
        return f"the new reading is misread too: {answer.candidate_garble_reason}", True
    if answer.candidate_columns < answer.misread_columns:
        return (
            f"the new reading has {answer.candidate_columns} column(s), "
            f"the table {answer.misread_columns}",
            True,
        )
    if not answer.candidate_has_text:
        return "the new reading has no text", True
    if answer.shared_word_ratio < min_shared:
        return (
            f"only {answer.shared_word_ratio:.0%} of its words are in the table it would replace",
            True,
        )
    if answer.kept_word_ratio < min_shared:
        return (
            f"it keeps only {answer.kept_word_ratio:.0%} of the words of the table it would replace",
            True,
        )
    return None, True


async def _backfill_table_from_existing_text(
    element: ManifestElement,
    manifest: ProcessingManifest,
    *,
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
) -> bool | None:
    """Parse a table out of the element's own text through the capability.

    Returns True when a table was read, False when the capability failed (the
    table is preserved, an explicit reason is recorded, and it is neither
    cropped nor sent to the model), and None when there is nothing to parse,
    in which case the caller goes on to the crop (#859: this is asked before
    any ``pdf.render``).
    """
    text = (element.text or "").strip()
    if not text:
        return None
    outcome: TableCallOutcome[BackfillAnswer] = await backfill_table(
        manifest,
        element_id=element.id,
        text=text,
        toolbox=toolbox,
        ports=ports,
    )
    answer = outcome.answer
    if outcome.failure is not None:
        outcome.settle(manifest, applied="degraded", ports=ports)
        _record_table_read_failure(element, _capability_failure_reason(outcome.failure))
        return False
    if answer is None or not answer.backfilled:
        outcome.settle(manifest, applied="not_applied", ports=ports)
        return None
    outcome.settle(manifest, applied="adopted", ports=ports)
    _apply_backfill(element, answer)
    return True


def _apply_backfill(element: ManifestElement, answer: BackfillAnswer) -> None:
    """Write the capability's backfilled table into ``element`` (spec §5.6).

    The counts are the answer's, not recomputed here: the Core no longer parses
    the text. ``table_will_backfill`` and its local parse left with the
    migration; ``_read_one`` still asks the backfill before any crop, which is
    what preserves #859.
    """
    before = content_revision(element)
    element.metadata["table_ast"] = answer.table_ast
    element.metadata["table_linearization_hint"] = "text-heuristic"
    element.metadata["table_row_count"] = answer.row_count
    element.metadata["table_column_count"] = answer.column_count
    element.metadata["table_has_header"] = answer.has_header
    element.text = ""
    invalidate_derived_results(element, before=before)
