"""Live ``document.structure.repair@1`` calls (#804 F2, C-04, issue #1119).

Since #1119 the Toolbox computes the structural repairs the Core used to run
over ``docstruct.fusion.{xycut,verse,line_numbers,tailjoin}`` and
``docstruct.sections.repair_heading_levels``, in one capability per ``D-F2-1``
Option A. This module is the Core's only seam to it: it sends what
:mod:`acessilia_core.manifest.structure_repair_wire` builds, verifies the
answers it parses, and hands the plan-method handlers typed values. It never
computes a repair itself and never falls back to a local one.

Division of work (ADR-0032, ``D-F2-1``):

- **The capability computes.** All six operations are pure and stateless, so
  ``dry_run=True`` runs the exact same engine as ``dry_run=False``: detection
  feeds the plan with ``dry_run=True``
  (:mod:`acessilia_core.manifest.toolbox_layout_detection`) and the handlers
  apply with ``dry_run=False``. Each response echoes the flag it was asked for
  and it is verified, so a probe can never be mistaken for an applied result.
- **The Core adopts.** Which need a detection raises, which manifest element
  changes, which id survives a tail join, the provenance, the reading-order
  slots and the derived-result invalidation all stay in the Core
  (``manifest/detectors/layout.py``, ``pipeline/handlers/text.py``,
  ``pipeline/handlers/order.py``).
- **Nothing local replaces it.** A refused or unavailable capability is the
  method's existing no-change result through :func:`call_operation`, never a
  local computation (fail closed, #804 MG-07). Authority, cancellation,
  wait-timeout and contract-violation errors propagate unconverted.

Batching bounds and atomicity ride on the wire module: one request per array
bound, one page per request for the page-scoped operations, and the heading
sequence in a single request because it is document-global. A handler refuses
(:class:`StructureRepairRequestTooLarge`) rather than send a partial plan or a
split sequence.

``join_tail``'s ``target_ids``: the request declares **the whole page group**
it sends, not the obligation's targets, because the algorithm needs the block
before the tail to recognize it and the Core must keep the pre-migration
user-facing message, which names the survivor and the removed ids the plan
would touch -- ids the capability does not report back on a refusal. The
obligation-target rule is therefore applied by the handler that owns adoption
(``pipeline/handlers/text.py::_plan_page_tailjoin``), newest-answer-wins, and
the capability's own atomic validation stays a contract guard exercised at the
consumer seam. Residual risk: on the production path a plan outside the
obligation's targets is rejected by the Core, not by the capability, so the two
guards cannot fail independently.

``detect_heading_gaps`` is consumed by
:mod:`acessilia_core.manifest.heading_gaps`: the manifest builder projects its
answer only when the F1a ``heading_gaps`` facts are absent or no longer
correlate with the document's elements (``D-F2-1`` Option A, #1119 follow-on).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any, TypeVar

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.structure_repair_wire import (
    CONTRACT as CONTRACT,
    MAX_ITEMS as MAX_ITEMS,
    MAX_PAYLOAD_BYTES as MAX_PAYLOAD_BYTES,
    TAIL_BOT as TAIL_BOT,
    TAIL_K as TAIL_K,
    TAIL_MAX_LEN as TAIL_MAX_LEN,
    TAIL_MODE as TAIL_MODE,
    VERSE_KIND as VERSE_KIND,
    VERSE_MAX_CHARS as VERSE_MAX_CHARS,
    BBox4 as BBox4,
    BlockInput as BlockInput,
    BoundedRequests,
    ExcludedUnit as ExcludedUnit,
    HeadingGap as HeadingGap,
    HeadingInput as HeadingInput,
    HeadingUpdate as HeadingUpdate,
    LimitKind as LimitKind,
    LineNumbersResult as LineNumbersResult,
    Operation,
    PageBlocksInput as PageBlocksInput,
    PageItemsInput as PageItemsInput,
    PageOrder as PageOrder,
    StructureRepairRequestTooLarge,
    TailBotMode as TailBotMode,
    TailJoinPagePlan as TailJoinPagePlan,
    TailMode as TailMode,
    TailPosition as TailPosition,
    TailPositionMode as TailPositionMode,
    VerseKind as VerseKind,
    VerseSplitResult as VerseSplitResult,
    block_fingerprint as block_fingerprint,
    block_payload as block_payload,
    bounded_requests as bounded_requests,
    check_dry_run,
    heading_gap_requests,
    heading_requests,
    join_tail_requests,
    line_number_requests,
    parse_chunk_verse,
    parse_detect_heading_gaps,
    parse_extract_line_numbers,
    parse_join_tail,
    parse_repair_headings,
    parse_xycut_order,
    serialized_bytes as serialized_bytes,
    verified_document,
    verse_requests,
    xycut_requests,
)
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox.clients import ToolboxStructureRepairClient
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxError,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
)

#: Errors the handlers treat as "the capability declined": an ordinary
#: :class:`ToolboxError` (unavailable instance, timeout, provider failure,
#: invalid input, capability absent from the catalogue) or a :class:`ValueError`
#: from the transport. Authority, cancellation, wait-timeout and
#: contract-violation errors are never in this tuple: they must abort the run
#: unconverted, because an uncertain operation is not a refusal (ADR-0040).
PROPAGATING_ERRORS: tuple[type[Exception], ...] = (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
)

T = TypeVar("T")
T2 = TypeVar("T2")


# ── The client ───────────────────────────────────────────────────────────────


@asynccontextmanager
async def _client(toolbox: ToolboxConfig) -> AsyncIterator[ToolboxStructureRepairClient]:
    """One capability client for one logical operation, closed afterwards."""
    client = make_toolbox_client(ToolboxStructureRepairClient, toolbox)
    try:
        yield client
    finally:
        await client.close()


async def _answer(toolbox: ToolboxConfig, request: dict[str, Any]) -> Any:
    """One response envelope, from a client this call opens and closes."""
    async with _client(toolbox) as client:
        return await client.repair_structure(
            request, use_remote_cache=toolbox.use_remote_cache
        )


def _verified_binding(documents: Sequence[dict[str, Any]]) -> dict[str, str]:
    """The ``binding.versions`` one logical operation ran under.

    Every batch of one call family must report the same binding, or the parsed
    answers do not describe one execution (ADR-0032 item 6: the cache key and
    the provenance carry them). Raises
    :class:`~acessilia_sdk.toolbox.errors.ToolboxProviderOutputInvalid` when a
    document omits them or two disagree.
    """
    seen: dict[str, str] = {}
    for index, document in enumerate(documents):
        binding = document.get("binding")
        versions = binding.get("versions") if isinstance(binding, dict) else None
        if (
            not isinstance(versions, dict)
            or not versions
            or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in versions.items()
            )
        ):
            raise ToolboxProviderOutputInvalid(
                "The Toolbox structure repair capability answered without valid "
                f"binding.versions (response {index + 1} of {len(documents)})"
            )
        if index == 0:
            seen = versions
        elif versions != seen:
            raise ToolboxProviderOutputInvalid(
                "The Toolbox structure repair batches returned inconsistent "
                f"binding.versions: {seen!r} != {versions!r}"
            )
    return seen


def execute_requests(
    toolbox: ToolboxConfig,
    requests: Sequence[dict[str, Any]],
    *,
    operation: Operation,
    dry_run: bool,
    parse: Callable[[dict[str, Any], dict[str, Any]], T],
) -> list[T]:
    """Run every packed request of one logical operation, in order.

    ``parse`` receives the verified payload **and** the request it answers, so
    a logical operation split into several requests is verified batch by batch:
    each answer names exactly the units its own request carried, never the
    whole logical operation's.

    Returns the parsed payloads. Raises the SDK's typed errors unconverted: a
    refused, cancelled or contract-violating call is never answered with an
    empty result here, because the caller's policy differs -- a detector emits
    no need, a handler reports its own no-change result through
    :func:`call_operation`, and authority or cancellation aborts the run.
    """
    documents: list[dict[str, Any]] = []
    for index, request in enumerate(requests, start=1):
        logger.debug(
            "Structure repair {}/{}: operation={}, dry_run={}, bytes={}",
            index,
            len(requests),
            operation,
            dry_run,
            serialized_bytes(request),
        )
        documents.append(_verified_payload(request, operation, dry_run, toolbox))
    _verified_binding(documents)
    return [parse(document, request) for document, request in zip(documents, requests)]


def _verified_payload(
    request: dict[str, Any],
    operation: Operation,
    dry_run: bool,
    toolbox: ToolboxConfig,
) -> dict[str, Any]:
    """One verified payload: the right document, for the flag that was asked."""
    document = verified_document(run_sync(_answer(toolbox, request)), operation)
    check_dry_run(document, dry_run=dry_run)
    return document


# ── Application operations (plan-method handlers) ────────────────────────────


def _submitted_ids(request: dict[str, Any]) -> set[str]:
    """The unit ids one request carries, in the key its parser compares on."""
    pages = request.get("pages")
    if isinstance(pages, list):
        return {str(page["page_number"]) for page in pages}
    for field_name in ("blocks", "headings"):
        entries = request.get(field_name)
        if isinstance(entries, list):
            return {str(entry["id"]) for entry in entries}
    return set()


def parser_for_request(units: Sequence[T], key: Callable[[T], str], parse: Callable[..., T2]) -> Callable[[dict[str, Any], dict[str, Any]], T2]:
    """A parser bound to the units of whichever batch it is answering.

    The same logical operation may take several requests; each answer is
    verified against the units of its own request, so the coverage check stays
    exact without pretending one batch answered for all of them.
    """
    by_key = {key(unit): unit for unit in units}

    def parse_answer(document: dict[str, Any], request: dict[str, Any]) -> T2:
        submitted = [by_key[item] for item in _submitted_ids(request) if item in by_key]
        return parse(document, submitted)

    return parse_answer


def call_operation(
    operation: Callable[[], T],
) -> T | None:
    """Run one capability operation for a handler: ``None`` when it declined.

    An ordinary :class:`ToolboxError` or :class:`ValueError` means the
    capability refused or could not be reached, so the method keeps its
    existing no-change result and never a local ``docstruct`` computation.
    Authority, cancellation, wait-timeout and contract-violation errors
    propagate unconverted: an uncertain operation is not a refusal (ADR-0040).
    """
    try:
        return operation()
    except PROPAGATING_ERRORS:
        raise
    except (ToolboxError, ValueError) as exc:
        logger.warning("Structure repair refused: {}", exc)
        return None


def _refuse_excluded(operation: Operation, bounded: BoundedRequests) -> None:
    """A handler never applies a partial operation: an excluded unit refuses."""
    if bounded.excluded:
        units = ", ".join(
            f"page {unit.page_number} ({unit.items} {unit.limit})"
            if unit.page_number is not None
            else f"{len(unit.element_ids)} block(s) ({unit.items} {unit.limit})"
            for unit in bounded.excluded
        )
        raise StructureRepairRequestTooLarge(
            f"{operation} cannot carry {units} within the published request bounds"
        )


def repair_headings(
    headings: Sequence[HeadingInput], *, toolbox: ToolboxConfig
) -> tuple[HeadingUpdate, ...]:
    """``repair_headings`` over the document's whole heading sequence, atomically.

    One request: the sequence is document-global, and the capability has no way
    to carry its state between calls (see
    :func:`acessilia_core.manifest.structure_repair_wire.heading_requests`).
    """
    expected = tuple(headings)
    bounded = heading_requests(expected, dry_run=False)
    parsed = execute_requests(
        toolbox,
        bounded.requests,
        operation="repair_headings",
        dry_run=False,
        parse=parser_for_request(expected, lambda heading: heading.id, parse_repair_headings),
    )
    return tuple(update for updates in parsed for update in updates)


def detect_heading_gaps(
    headings: Sequence[HeadingInput], *, toolbox: ToolboxConfig
) -> tuple[HeadingGap, ...]:
    """``detect_heading_gaps`` over the document's whole heading sequence.

    Detection only -- it mutates nothing -- so it probes the same engine the
    heading repair applies with ``dry_run=True``. The sequence is atomic for
    the same reason ``repair_headings`` is
    (:func:`acessilia_core.manifest.structure_repair_wire.heading_gap_requests`).
    """
    expected = tuple(headings)
    bounded = heading_gap_requests(expected)
    parsed = execute_requests(
        toolbox,
        bounded.requests,
        operation="detect_heading_gaps",
        dry_run=True,
        parse=parser_for_request(expected, lambda heading: heading.id, parse_detect_heading_gaps),
    )
    return tuple(gap for gaps in parsed for gap in gaps)


def extract_line_numbers(
    blocks: Sequence[BlockInput], *, toolbox: ToolboxConfig
) -> tuple[LineNumbersResult, ...]:
    """``extract_line_numbers`` over the given blocks, in bounded batches."""
    expected = tuple(blocks)
    bounded = line_number_requests(expected, dry_run=False)
    _refuse_excluded("extract_line_numbers", bounded)
    parsed = execute_requests(
        toolbox,
        bounded.requests,
        operation="extract_line_numbers",
        dry_run=False,
        parse=parser_for_request(expected, lambda block: block.id, parse_extract_line_numbers),
    )
    return tuple(result for results in parsed for result in results)


def chunk_verse(
    blocks: Sequence[BlockInput],
    *,
    toolbox: ToolboxConfig,
    max_chars: int = VERSE_MAX_CHARS,
    kind: VerseKind = VERSE_KIND,
) -> tuple[VerseSplitResult, ...]:
    """``chunk_verse`` over the given blocks, in bounded batches."""
    expected = tuple(blocks)
    bounded = verse_requests(
        expected, dry_run=False, max_chars=max_chars, kind=kind
    )
    _refuse_excluded("chunk_verse", bounded)
    parsed = execute_requests(
        toolbox,
        bounded.requests,
        operation="chunk_verse",
        dry_run=False,
        parse=parser_for_request(expected, lambda block: block.id, parse_chunk_verse),
    )
    return tuple(split for splits in parsed for split in splits)


def join_tail(
    pages: Sequence[PageBlocksInput],
    *,
    toolbox: ToolboxConfig,
    position_mode: TailPositionMode = "auto",
    mode: TailMode = TAIL_MODE,
    max_len: int = TAIL_MAX_LEN,
    k: int = TAIL_K,
    bot: TailBotMode = TAIL_BOT,
) -> tuple[TailJoinPagePlan, ...]:
    """``join_tail`` over the given page groups, one atomic plan per page."""
    expected = tuple(pages)
    bounded = join_tail_requests(
        expected,
        dry_run=False,
        position_mode=position_mode,
        mode=mode,
        max_len=max_len,
        k=k,
        bot=bot,
    )
    _refuse_excluded("join_tail", bounded)
    parsed = execute_requests(
        toolbox,
        bounded.requests,
        operation="join_tail",
        dry_run=False,
        parse=parser_for_request(expected, lambda page: str(page.page_number), parse_join_tail),
    )
    return tuple(plan for plans in parsed for plan in plans)


def xycut_order(
    pages: Sequence[PageItemsInput], *, toolbox: ToolboxConfig
) -> tuple[PageOrder, ...]:
    """``xycut_order`` over the given page groups, a permutation per page."""
    expected = tuple(pages)
    bounded = xycut_requests(expected, dry_run=False)
    _refuse_excluded("xycut_order", bounded)
    parsed = execute_requests(
        toolbox,
        bounded.requests,
        operation="xycut_order",
        dry_run=False,
        parse=parser_for_request(expected, lambda page: str(page.page_number), parse_xycut_order),
    )
    return tuple(order for orders in parsed for order in orders)


__all__ = [
    "CONTRACT",
    "MAX_ITEMS",
    "MAX_PAYLOAD_BYTES",
    "PROPAGATING_ERRORS",
    "TAIL_BOT",
    "TAIL_K",
    "TAIL_MAX_LEN",
    "TAIL_MODE",
    "VERSE_KIND",
    "VERSE_MAX_CHARS",
    "BBox4",
    "BlockInput",
    "BoundedRequests",
    "ExcludedUnit",
    "HeadingGap",
    "HeadingInput",
    "HeadingUpdate",
    "LimitKind",
    "LineNumbersResult",
    "PageBlocksInput",
    "PageItemsInput",
    "PageOrder",
    "StructureRepairRequestTooLarge",
    "TailBotMode",
    "TailJoinPagePlan",
    "TailMode",
    "TailPosition",
    "TailPositionMode",
    "VerseKind",
    "VerseSplitResult",
    "block_fingerprint",
    "block_payload",
    "bounded_requests",
    "call_operation",
    "chunk_verse",
    "detect_heading_gaps",
    "execute_requests",
    "extract_line_numbers",
    "join_tail",
    "parse_chunk_verse",
    "parse_detect_heading_gaps",
    "parse_extract_line_numbers",
    "parse_join_tail",
    "parse_repair_headings",
    "parse_xycut_order",
    "parser_for_request",
    "repair_headings",
    "serialized_bytes",
    "xycut_order",
]
