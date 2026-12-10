"""Live ``document.structure.repair@1`` calls (#804 F2, C-04, issue #1119).

Since #1119 the Toolbox computes the structural repairs the Core used to run
over ``docstruct.fusion.{xycut,verse,line_numbers,tailjoin}`` and
``docstruct.sections.repair_heading_levels``, in one capability per ``D-F2-1``
Option A. This module is the Core's only seam to it: it builds the bounded
requests, runs them synchronously for the detectors and the plan-method
handlers, and parses the published result shape into typed values. It never
computes a repair itself and never falls back to a local one.

Division of work (ADR-0032, ``D-F2-1``):

- **The capability computes.** All six operations are pure and stateless, so
  ``dry_run=True`` runs the exact same engine as ``dry_run=False``: detection
  feeds the plan with ``dry_run=True`` and the handlers apply with
  ``dry_run=False``. Each response echoes the flag it was asked for and it is
  verified, so a probe can never be mistaken for an applied result.
- **The Core adopts.** Which need a detection raises, which manifest element
  changes, which id survives a tail join, the provenance, the reading-order
  slots and the derived-result invalidation all stay in the Core
  (``manifest/detectors/layout.py``, ``pipeline/handlers/text.py``,
  ``pipeline/handlers/order.py``). :func:`join_tail` therefore declares the
  whole page group it sends as authorized, and the handler applies the
  obligation-target rule itself -- the capability's own atomic validation
  still refuses a plan that names an id outside the declared scope, which the
  consumer tests exercise with a narrowed scope.
- **Nothing local replaces it.** A page group that alone exceeds the published
  request bounds is refused (:class:`StructureRepairRequestTooLarge`), never
  split across batches -- ``xycut_order``'s permutation and ``join_tail``'s
  plan are per page, so a page is one atomic unit. For detection a refused or
  unavailable capability means "no evidence", so no need is emitted; for a
  handler it means the method's existing no-change result, never a local
  ``docstruct`` computation (fail closed, #804 MG-07).

``detect_heading_gaps`` is published by the same capability, but this phase
does not consume it: ``D-F2-1`` Option A keeps the Core's
``manifest/builder._local_heading_gaps`` fallback behind the F1a facts
correlation guard, unchanged.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal, TypeVar

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.detectors.layout import BlockInput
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

CONTRACT = "structure-repair@1"

Operation = Literal[
    "repair_headings",
    "extract_line_numbers",
    "chunk_verse",
    "join_tail",
    "xycut_order",
    "detect_heading_gaps",
]
VerseKind = Literal["records", "all"]
TailPositionMode = Literal["auto", "none"]
TailMode = Literal["end", "num", "any"]
TailBotMode = Literal["keep", "hdr"]

#: Published request bounds: ``properties.blocks.maxItems`` /
#: ``properties.pages.maxItems`` and the serialized byte cap, from
#: ``structure-repair-request@1.json`` at Toolbox ``8c452c27``. Hardcoded here
#: because no generated SDK model exists for this capability (the same rule
#: ``manifest/toolbox_unicode_repair.py`` follows).
MAX_ITEMS = 5_000
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024

#: Separator ``json.dumps`` writes between two array items (``", "``).
_JSON_ITEM_SEPARATOR_BYTES = 2

#: Detection defaults, the ones the retired local detectors used.
VERSE_MAX_CHARS = 300
VERSE_KIND: VerseKind = "records"
TAIL_MAX_LEN = 50
TAIL_K = 3
TAIL_MODE: TailMode = "end"
TAIL_BOT: TailBotMode = "keep"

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

BBox4 = tuple[float, float, float, float]


class StructureRepairRequestTooLarge(ValueError):
    """One atomic unit (a page, or a single block) exceeds the published bounds."""


# ── Typed results ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class HeadingInput:
    """One title/heading, in reading order, as ``repair_headings`` reads it."""

    id: str
    type: str
    hierarchy_level: int


@dataclass(frozen=True)
class HeadingUpdate:
    """The repaired level of one heading, and whether a title must be demoted."""

    id: str
    new_level: int
    demote_title_to_heading: bool
    changed: bool


@dataclass(frozen=True)
class LineNumbersResult:
    """``extract_line_numbers`` for one block."""

    id: str
    changed: bool
    text: str
    line_numbers: tuple[str, ...]


@dataclass(frozen=True)
class VerseSplitResult:
    """``chunk_verse`` for one block: its chunks, in order."""

    id: str
    chunks: tuple[str, ...]


@dataclass(frozen=True)
class TailJoinPagePlan:
    """``join_tail``'s plan for one page."""

    page_number: int
    position: str | None
    changed: bool
    survivor_id: str | None
    removed_ids: tuple[str, ...]
    joined_text: str | None
    before_count: int
    after_count: int


@dataclass(frozen=True)
class PageOrder:
    """``xycut_order``'s permutation for one page."""

    page_number: int
    changed: bool
    ordered_ids: tuple[str, ...]


@dataclass(frozen=True)
class PageBlocksInput:
    """One page group for ``join_tail``.

    ``target_ids`` is the scope the caller authorizes that page's plan to
    touch; ``blocks`` is the page's text, in reading order.
    """

    page_number: int
    target_ids: tuple[str, ...]
    blocks: tuple[BlockInput, ...]


@dataclass(frozen=True)
class PageItemsInput:
    """One page group for ``xycut_order``, in current reading order."""

    page_number: int
    items: tuple[tuple[str, BBox4], ...]


# ── Wire request builders (pure) ─────────────────────────────────────────────


def _bbox_payload(bbox: BBox4 | None) -> dict[str, Any] | None:
    """A page-fraction box in the capability's ``StructureBoundingBox`` shape.

    The values are already normalized top-down page fractions (the convention
    ``docstruct`` reads), so the coordinate origin the capability echoes is
    always ``TOPLEFT`` and never re-interprets them.
    """
    if bbox is None:
        return None
    left, top, right, bottom = bbox
    return {
        "left": float(left),
        "top": float(top),
        "right": float(right),
        "bottom": float(bottom),
        "coord_origin": "TOPLEFT",
    }


def block_payload(block: BlockInput) -> dict[str, Any]:
    """One ``BlockItem`` object."""
    return {
        "id": block.id,
        "type": block.type,
        "role": block.role,
        "text": block.text,
        "bbox": _bbox_payload(block.bbox),
    }


def _base(operation: Operation, *, dry_run: bool) -> dict[str, Any]:
    return {"contract": CONTRACT, "operation": operation, "dry_run": dry_run}


def repair_headings_request(
    headings: Sequence[HeadingInput], *, dry_run: bool
) -> dict[str, Any]:
    return {
        **_base("repair_headings", dry_run=dry_run),
        "headings": [
            {
                "id": heading.id,
                "type": heading.type,
                "hierarchy_level": heading.hierarchy_level,
            }
            for heading in headings
        ],
    }


def extract_line_numbers_request(
    blocks: Sequence[BlockInput], *, dry_run: bool
) -> dict[str, Any]:
    return {
        **_base("extract_line_numbers", dry_run=dry_run),
        "blocks": [block_payload(block) for block in blocks],
    }


def chunk_verse_request(
    blocks: Sequence[BlockInput],
    *,
    dry_run: bool,
    max_chars: int = VERSE_MAX_CHARS,
    kind: VerseKind = VERSE_KIND,
) -> dict[str, Any]:
    return {
        **_base("chunk_verse", dry_run=dry_run),
        "blocks": [block_payload(block) for block in blocks],
        "max_chars": max_chars,
        "kind": kind,
    }


def join_tail_request(
    pages: Sequence[PageBlocksInput],
    *,
    dry_run: bool,
    position_mode: TailPositionMode = "auto",
    mode: TailMode = TAIL_MODE,
    max_len: int = TAIL_MAX_LEN,
    k: int = TAIL_K,
    bot: TailBotMode = TAIL_BOT,
) -> dict[str, Any]:
    return {
        **_base("join_tail", dry_run=dry_run),
        "position_mode": position_mode,
        "mode": mode,
        "max_len": max_len,
        "k": k,
        "bot": bot,
        "pages": [
            {
                "page_number": page.page_number,
                "target_ids": list(page.target_ids),
                "blocks": [block_payload(block) for block in page.blocks],
            }
            for page in pages
        ],
    }


def xycut_order_request(
    pages: Sequence[PageItemsInput], *, dry_run: bool
) -> dict[str, Any]:
    return {
        **_base("xycut_order", dry_run=dry_run),
        "pages": [
            {
                "page_number": page.page_number,
                "items": [
                    {"id": element_id, "bbox": [float(value) for value in bbox]}
                    for element_id, bbox in page.items
                ],
            }
            for page in pages
        ],
    }


# ── Response parsing (pure) ──────────────────────────────────────────────────


def _document(envelope: Any, operation: Operation) -> dict[str, Any]:
    """The ``structure-repair@1`` payload of one response, verified."""
    document = envelope.get("document") if isinstance(envelope, dict) else None
    if not isinstance(document, dict):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox structure repair capability answered without a document object"
        )
    if document.get("contract") != CONTRACT:
        raise ToolboxProviderOutputInvalid(
            "The Toolbox structure repair capability answered with contract "
            f"{document.get('contract')!r}, not {CONTRACT!r}"
        )
    if document.get("operation") != operation:
        raise ToolboxProviderOutputInvalid(
            "The Toolbox structure repair capability answered operation "
            f"{document.get('operation')!r}, not {operation!r}"
        )
    return document


def _check_dry_run(document: dict[str, Any], *, dry_run: bool) -> None:
    """Refuse a probe presented as an applied result, or the reverse."""
    value = document.get("dry_run")
    if not isinstance(value, bool) or value is not dry_run:
        raise ToolboxProviderOutputInvalid(
            "The Toolbox structure repair capability answered dry_run="
            f"{value!r} for a request with dry_run={dry_run!r}"
        )


def _list_field(document: dict[str, Any], field_name: str) -> list[Any]:
    value = document.get(field_name)
    if not isinstance(value, list):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox structure repair capability answered without a "
            f"{field_name} list"
        )
    return value


def _value(item: Any, key: str, name: str) -> Any:
    """``item[key]``, or a contract violation naming what was missing."""
    value = item.get(key) if isinstance(item, dict) else None
    if value is None:
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox structure repair {name} answered without {key}"
        )
    return value


def _text(item: Any, key: str, name: str) -> str:
    value = _value(item, key, name)
    if not isinstance(value, str):
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox structure repair {name} answered with a non-string {key}"
        )
    return value


def _integer(item: Any, key: str, name: str) -> int:
    value = _value(item, key, name)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox structure repair {name} answered with a non-integer {key}"
        )
    return value


def _flag(item: Any, key: str, name: str) -> bool:
    value = _value(item, key, name)
    if not isinstance(value, bool):
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox structure repair {name} answered with a non-boolean {key}"
        )
    return value


def parse_repair_headings(document: dict[str, Any]) -> tuple[HeadingUpdate, ...]:
    updates: list[HeadingUpdate] = []
    for item in _list_field(document, "updates"):
        updates.append(
            HeadingUpdate(
                id=_text(item, "id", "heading update"),
                new_level=_integer(item, "new_level", "heading update"),
                demote_title_to_heading=_flag(
                    item, "demote_title_to_heading", "heading update"
                ),
                changed=_flag(item, "changed", "heading update"),
            )
        )
    return tuple(updates)


def parse_extract_line_numbers(
    document: dict[str, Any],
) -> tuple[LineNumbersResult, ...]:
    results: list[LineNumbersResult] = []
    for item in _list_field(document, "results"):
        numbers = item.get("line_numbers") if isinstance(item, dict) else None
        if not isinstance(numbers, list) or not all(
            isinstance(number, str) for number in numbers
        ):
            raise ToolboxProviderOutputInvalid(
                "The Toolbox structure repair line-number result answered without "
                "a line_numbers list"
            )
        results.append(
            LineNumbersResult(
                id=_text(item, "id", "line-number result"),
                changed=_flag(item, "changed", "line-number result"),
                text=_text(item, "text", "line-number result"),
                line_numbers=tuple(numbers),
            )
        )
    return tuple(results)


def parse_chunk_verse(document: dict[str, Any]) -> tuple[VerseSplitResult, ...]:
    splits: list[VerseSplitResult] = []
    for item in _list_field(document, "splits"):
        chunks = item.get("chunks") if isinstance(item, dict) else None
        if not isinstance(chunks, list) or not chunks:
            raise ToolboxProviderOutputInvalid(
                "The Toolbox structure repair verse split answered without a chunks list"
            )
        splits.append(
            VerseSplitResult(
                id=_text(item, "id", "verse split"),
                chunks=tuple(_text(chunk, "text", "verse chunk") for chunk in chunks),
            )
        )
    return tuple(splits)


def parse_join_tail(document: dict[str, Any]) -> tuple[TailJoinPagePlan, ...]:
    plans: list[TailJoinPagePlan] = []
    for item in _list_field(document, "page_plans"):
        removed = item.get("removed_ids") if isinstance(item, dict) else None
        if not isinstance(removed, list) or not all(
            isinstance(element_id, str) for element_id in removed
        ):
            raise ToolboxProviderOutputInvalid(
                "The Toolbox structure repair tail-join plan answered without a "
                "removed_ids list"
            )
        position = item.get("position") if isinstance(item, dict) else None
        if position is not None and not isinstance(position, str):
            raise ToolboxProviderOutputInvalid(
                "The Toolbox structure repair tail-join plan answered with an "
                "invalid position"
            )
        survivor = item.get("survivor_id") if isinstance(item, dict) else None
        joined_text = item.get("joined_text") if isinstance(item, dict) else None
        plans.append(
            TailJoinPagePlan(
                page_number=_integer(item, "page_number", "tail-join plan"),
                position=position,
                changed=_flag(item, "changed", "tail-join plan"),
                survivor_id=survivor if isinstance(survivor, str) else None,
                removed_ids=tuple(removed),
                joined_text=joined_text if isinstance(joined_text, str) else None,
                before_count=_integer(item, "before_count", "tail-join plan"),
                after_count=_integer(item, "after_count", "tail-join plan"),
            )
        )
    return tuple(plans)


def parse_xycut_order(document: dict[str, Any]) -> tuple[PageOrder, ...]:
    orders: list[PageOrder] = []
    for item in _list_field(document, "page_orders"):
        ordered = item.get("ordered_ids") if isinstance(item, dict) else None
        if not isinstance(ordered, list) or not all(
            isinstance(element_id, str) for element_id in ordered
        ):
            raise ToolboxProviderOutputInvalid(
                "The Toolbox structure repair reading-order result answered "
                "without an ordered_ids list"
            )
        orders.append(
            PageOrder(
                page_number=_integer(item, "page_number", "reading-order result"),
                changed=_flag(item, "changed", "reading-order result"),
                ordered_ids=tuple(ordered),
            )
        )
    return tuple(orders)


# ── Requests to the wire ─────────────────────────────────────────────────────


async def _answer(toolbox: ToolboxConfig, request: dict[str, Any]) -> Any:
    """One response envelope, from a client this call opens and closes."""
    async with _client(toolbox) as client:
        return await client.repair_structure(
            request, use_remote_cache=toolbox.use_remote_cache
        )


@asynccontextmanager
async def _client(toolbox: ToolboxConfig) -> AsyncIterator[ToolboxStructureRepairClient]:
    """One capability client for one logical operation, closed afterwards."""
    client = make_toolbox_client(ToolboxStructureRepairClient, toolbox)
    try:
        yield client
    finally:
        await client.close()


def serialized_bytes(payload: dict[str, Any]) -> int:
    """Exact size, in UTF-8 bytes, of the JSON the capability client uploads.

    Byte size, never character count: the request's cap is published in bytes,
    and an accented document serializes to more of them than of characters.
    """
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return len(encoded)


def bounded_requests(
    units: Sequence[T],
    *,
    item_payload: Callable[[T], dict[str, Any]],
    build: Callable[[Sequence[T]], dict[str, Any]],
) -> list[dict[str, Any]]:
    """Greedy, order-preserving packing of atomic ``units`` into bounded requests.

    Each unit is one JSON array item of the request. A unit that alone exceeds
    the published bounds is refused (:class:`StructureRepairRequestTooLarge`)
    instead of being split: ``xycut_order``'s permutation and ``join_tail``'s
    plan are per page, so the page is the smallest splittable unit, and a
    single block is never divided.
    """
    empty = serialized_bytes(build(()))
    requests: list[dict[str, Any]] = []
    batch: list[T] = []
    inner_bytes = 0
    for unit in units:
        unit_bytes = serialized_bytes(item_payload(unit))
        if not batch:
            if empty + unit_bytes > MAX_PAYLOAD_BYTES:
                raise StructureRepairRequestTooLarge(
                    "one unit alone exceeds the published request payload bound"
                )
        elif (
            empty + inner_bytes + _JSON_ITEM_SEPARATOR_BYTES + unit_bytes
            > MAX_PAYLOAD_BYTES
            or len(batch) + 1 > MAX_ITEMS
        ):
            requests.append(build(batch))
            batch, inner_bytes = [], 0
        inner_bytes = (
            inner_bytes + _JSON_ITEM_SEPARATOR_BYTES + unit_bytes
            if batch
            else unit_bytes
        )
        batch.append(unit)
        if len(batch) > MAX_ITEMS:
            raise StructureRepairRequestTooLarge(
                "one unit alone exceeds the published request item bound"
            )
    if batch:
        requests.append(build(batch))
    return requests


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
            or not all(isinstance(key, str) and isinstance(value, str) for key, value in versions.items())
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
    parse: Callable[[dict[str, Any]], T],
) -> list[T]:
    """Run every packed request of one logical operation, in order.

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
        document = _document(run_sync(_answer(toolbox, request)), operation)
        _check_dry_run(document, dry_run=dry_run)
        documents.append(document)
    _verified_binding(documents)
    return [parse(document) for document in documents]


# ── Application operations (plan-method handlers) ────────────────────────────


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


def repair_headings(
    headings: Sequence[HeadingInput], *, toolbox: ToolboxConfig
) -> tuple[HeadingUpdate, ...]:
    """``repair_headings`` over every heading of the document, applied in order."""
    requests = bounded_requests(
        list(headings),
        item_payload=lambda heading: repair_headings_request([heading], dry_run=False)[
            "headings"
        ][0],
        build=lambda batch: repair_headings_request(batch, dry_run=False),
    )
    parsed = execute_requests(
        toolbox,
        requests,
        operation="repair_headings",
        dry_run=False,
        parse=parse_repair_headings,
    )
    return tuple(update for updates in parsed for update in updates)


def extract_line_numbers(
    blocks: Sequence[BlockInput], *, toolbox: ToolboxConfig
) -> tuple[LineNumbersResult, ...]:
    """``extract_line_numbers`` over the given blocks."""
    requests = bounded_requests(
        list(blocks),
        item_payload=block_payload,
        build=lambda batch: extract_line_numbers_request(batch, dry_run=False),
    )
    parsed = execute_requests(
        toolbox,
        requests,
        operation="extract_line_numbers",
        dry_run=False,
        parse=parse_extract_line_numbers,
    )
    return tuple(result for results in parsed for result in results)


def chunk_verse(
    blocks: Sequence[BlockInput],
    *,
    toolbox: ToolboxConfig,
    max_chars: int = VERSE_MAX_CHARS,
    kind: VerseKind = VERSE_KIND,
) -> tuple[VerseSplitResult, ...]:
    """``chunk_verse`` over the given blocks."""
    requests = bounded_requests(
        list(blocks),
        item_payload=block_payload,
        build=lambda batch: chunk_verse_request(
            batch, dry_run=False, max_chars=max_chars, kind=kind
        ),
    )
    parsed = execute_requests(
        toolbox,
        requests,
        operation="chunk_verse",
        dry_run=False,
        parse=parse_chunk_verse,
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
    requests = bounded_requests(
        list(pages),
        item_payload=lambda page: {
            "page_number": page.page_number,
            "target_ids": list(page.target_ids),
            "blocks": [block_payload(block) for block in page.blocks],
        },
        build=lambda batch: join_tail_request(
            batch,
            dry_run=False,
            position_mode=position_mode,
            mode=mode,
            max_len=max_len,
            k=k,
            bot=bot,
        ),
    )
    parsed = execute_requests(
        toolbox,
        requests,
        operation="join_tail",
        dry_run=False,
        parse=parse_join_tail,
    )
    return tuple(plan for plans in parsed for plan in plans)


def xycut_order(
    pages: Sequence[PageItemsInput], *, toolbox: ToolboxConfig
) -> tuple[PageOrder, ...]:
    """``xycut_order`` over the given page groups, a permutation per page."""
    requests = bounded_requests(
        list(pages),
        item_payload=lambda page: {
            "page_number": page.page_number,
            "items": [
                {"id": element_id, "bbox": [float(value) for value in bbox]}
                for element_id, bbox in page.items
            ],
        },
        build=lambda batch: xycut_order_request(batch, dry_run=False),
    )
    parsed = execute_requests(
        toolbox,
        requests,
        operation="xycut_order",
        dry_run=False,
        parse=parse_xycut_order,
    )
    return tuple(order for orders in parsed for order in orders)
