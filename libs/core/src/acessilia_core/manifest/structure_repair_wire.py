"""The ``document.structure.repair@1`` wire contract, as the Core speaks it.

A pure module: the typed inputs and results, the published bounds, the request
builders, the response parsers and the correlation checks between them. It
imports no client and makes no call -- :mod:`acessilia_core.manifest.toolbox_structure_repair`
is the seam that sends what this module builds and reads what it parses -- and
that is what makes ``dry_run`` a single engine with two callers: detection and
application differ only in the flag the request carries.

Bounds (#1119, C-04 of the accepted F2/F3 design for #804, ``D-F2-1`` Option A;
the published ``structure-repair-request@1`` at Toolbox ``8c452c27``):

- an array (``blocks``, ``headings``, ``pages``) carries at most
  :data:`MAX_ITEMS` entries, and ``join_tail``/``xycut_order`` also cap the
  **total** blocks or items across their pages at the same 5,000;
- one request serializes to at most :data:`MAX_PAYLOAD_BYTES`.

:func:`bounded_requests` packs the atomic units of one logical operation into
as many requests as those bounds need, in order and never splitting a unit: a
page is atomic for ``xycut_order`` and ``join_tail``, and a block is atomic for
``extract_line_numbers`` and ``chunk_verse``. A unit that alone exceeds a bound
is *excluded* and reported to the caller, which decides what the exclusion
means -- detection degrades per page and says so, a handler refuses visibly.

Correlation: an answer is accepted only when it names exactly the units the
request carried (:func:`parse_extract_line_numbers`, :func:`parse_chunk_verse`,
:func:`parse_join_tail`, :func:`parse_xycut_order`, :func:`parse_repair_headings`),
carries the published ``input_fingerprint`` of the block it answers for
(:func:`block_fingerprint`), keeps to the published enumerations, and returns a
permutation for XY-cut. Anything else raises
:class:`~acessilia_sdk.toolbox.errors.ToolboxProviderOutputInvalid` instead of
being partially applied or silently ignored.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar

from acessilia_sdk.toolbox.errors import ToolboxProviderOutputInvalid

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
TailPosition = Literal["top", "bot"]
LimitKind = Literal["items", "bytes"]

#: The published array bound: ``blocks``, ``headings`` and ``pages`` each carry
#: at most this many entries, and the same number caps the *total* blocks
#: (``join_tail``) or items (``xycut_order``) across a request's pages.
MAX_ITEMS = 5_000

#: The published serialized UTF-8 byte cap for one request.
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

T = TypeVar("T")

BBox4 = tuple[float, float, float, float]


class StructureRepairRequestTooLarge(ValueError):
    """The Core cannot send this input within the published request bounds."""


# ── Typed inputs and results ─────────────────────────────────────────────────


@dataclass(frozen=True)
class BlockInput:
    """One text block as ``document.structure.repair@1`` receives it.

    ``bbox`` is already normalized to page fractions, the convention every
    structural algorithm in the capability reads.
    """

    id: str
    type: str
    role: str | None
    text: str
    bbox: BBox4 | None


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
class HeadingGap:
    """One heading whose level breaks the hierarchy, and the levels around it."""

    element_id: str
    previous_level: int
    current_level: int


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
    position: TailPosition | None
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


@dataclass(frozen=True)
class ExcludedUnit:
    """One unit the published bounds could not carry.

    ``element_ids`` are the manifest elements whose detection is lost with it,
    so the caller can report the degradation on the elements it affects;
    ``payload_bytes`` is the serialized size that broke the bound, kept as a
    number so a report never has to carry the content itself.
    """

    page_number: int | None
    element_ids: tuple[str, ...]
    items: int
    limit: LimitKind
    payload_bytes: int


@dataclass(frozen=True)
class BoundedRequests:
    """The requests one logical operation needs, and the units it excluded."""

    requests: tuple[dict[str, Any], ...] = ()
    excluded: tuple[ExcludedUnit, ...] = field(default=())


# ── Request builders ─────────────────────────────────────────────────────────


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


def block_fingerprint(block: BlockInput) -> str:
    """The capability's identity for one submitted block.

    The published ``input_fingerprint`` is the SHA-256 of the block's canonical
    JSON -- sorted keys, no whitespace, UTF-8 -- which is the algorithm the
    Toolbox's own ``core.fingerprint`` applies to the request model it parsed.
    Comparing it proves the answer describes the bytes this call sent: a
    capability that answers for another input, or that normalizes one
    differently, is contradicted instead of believed. A divergence is a
    contract change and fails closed.
    """
    canonical = json.dumps(
        block_payload(block), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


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


def detect_heading_gaps_request(headings: Sequence[HeadingInput], *, dry_run: bool) -> dict[str, Any]:
    """The heading-gap detection: the same heading sequence, no repair applied."""
    items = [{"id": h.id, "type": h.type, "hierarchy_level": h.hierarchy_level} for h in headings]
    return {**_base("detect_heading_gaps", dry_run=dry_run), "headings": items}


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


# ── Bounded packing ──────────────────────────────────────────────────────────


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
    weight: Callable[[T], int] = lambda unit: 1,
    page_of: Callable[[T], int | None] = lambda unit: None,
    ids_of: Callable[[T], tuple[str, ...]] = lambda unit: (),
) -> BoundedRequests:
    """Pack the atomic ``units`` of one operation into valid requests, in order.

    Three published bounds are enforced together: the array's entry count
    (:data:`MAX_ITEMS`), the total blocks or items the units carry
    (``weight``, also :data:`MAX_ITEMS` for ``join_tail``/``xycut_order``), and
    the serialized payload size (:data:`MAX_PAYLOAD_BYTES`). The result is as
    many requests as those bounds need, never fewer and never a unit split.

    A unit that alone exceeds a bound is excluded rather than refused: the
    caller decides what that means, because detection degrades per page while a
    handler must not apply a partial plan.
    """
    empty = serialized_bytes(build(()))
    requests: list[dict[str, Any]] = []
    excluded: list[ExcludedUnit] = []
    batch: list[T] = []
    batch_weight = 0
    inner_bytes = 0
    for unit in units:
        unit_weight = weight(unit)
        unit_bytes = serialized_bytes(item_payload(unit))
        limit: LimitKind | None = None
        if unit_weight > MAX_ITEMS:
            limit = "items"
        elif empty + unit_bytes > MAX_PAYLOAD_BYTES:
            limit = "bytes"
        if limit is not None:
            excluded.append(
                ExcludedUnit(
                    page_number=page_of(unit),
                    element_ids=ids_of(unit),
                    items=unit_weight,
                    limit=limit,
                    payload_bytes=empty + unit_bytes,
                )
            )
            continue
        if batch and (
            len(batch) + 1 > MAX_ITEMS
            or batch_weight + unit_weight > MAX_ITEMS
            or empty + inner_bytes + _JSON_ITEM_SEPARATOR_BYTES + unit_bytes
            > MAX_PAYLOAD_BYTES
        ):
            requests.append(build(batch))
            batch, batch_weight, inner_bytes = [], 0, 0
        inner_bytes = (
            inner_bytes + _JSON_ITEM_SEPARATOR_BYTES + unit_bytes
            if batch
            else unit_bytes
        )
        batch.append(unit)
        batch_weight += unit_weight
    if batch:
        requests.append(build(batch))
    return BoundedRequests(requests=tuple(requests), excluded=tuple(excluded))


def _atomic_heading_request(headings: Sequence[HeadingInput], document: dict[str, Any]) -> BoundedRequests:
    """The heading sequence's one request: document-global, so never split.

    A sequence that does not fit the published bounds is refused
    (:class:`StructureRepairRequestTooLarge`) instead of answered in silence
    with corrupted levels.
    """
    size = serialized_bytes(document)
    if len(headings) > MAX_ITEMS or size > MAX_PAYLOAD_BYTES:
        raise StructureRepairRequestTooLarge(
            "the heading sequence "
            f"({len(headings)} headings, {size} bytes) exceeds the published "
            "request bounds and is never split"
        )
    return BoundedRequests(requests=(document,))


def heading_requests(headings: Sequence[HeadingInput], *, dry_run: bool) -> BoundedRequests:
    """The heading repair's atomic request (see :func:`_atomic_heading_request`)."""
    return _atomic_heading_request(headings, repair_headings_request(headings, dry_run=dry_run))


def heading_gap_requests(headings: Sequence[HeadingInput], *, dry_run: bool = True) -> BoundedRequests:
    """Heading-gap detection's atomic request, over the same sequence."""
    return _atomic_heading_request(headings, detect_heading_gaps_request(headings, dry_run=dry_run))


def line_number_requests(
    blocks: Sequence[BlockInput], *, dry_run: bool
) -> BoundedRequests:
    """``extract_line_numbers`` requests: one block per array entry."""
    return bounded_requests(
        list(blocks),
        item_payload=block_payload,
        build=lambda batch: extract_line_numbers_request(batch, dry_run=dry_run),
        ids_of=lambda block: (block.id,),
    )


def verse_requests(
    blocks: Sequence[BlockInput],
    *,
    dry_run: bool,
    max_chars: int = VERSE_MAX_CHARS,
    kind: VerseKind = VERSE_KIND,
) -> BoundedRequests:
    """``chunk_verse`` requests: one block per array entry."""
    return bounded_requests(
        list(blocks),
        item_payload=block_payload,
        build=lambda batch: chunk_verse_request(
            batch, dry_run=dry_run, max_chars=max_chars, kind=kind
        ),
        ids_of=lambda block: (block.id,),
    )


def join_tail_requests(
    pages: Sequence[PageBlocksInput],
    *,
    dry_run: bool,
    position_mode: TailPositionMode = "auto",
    mode: TailMode = TAIL_MODE,
    max_len: int = TAIL_MAX_LEN,
    k: int = TAIL_K,
    bot: TailBotMode = TAIL_BOT,
) -> BoundedRequests:
    """``join_tail`` requests: one atomic page per entry, counted by blocks."""
    return bounded_requests(
        list(pages),
        item_payload=lambda page: {
            "page_number": page.page_number,
            "target_ids": list(page.target_ids),
            "blocks": [block_payload(block) for block in page.blocks],
        },
        build=lambda batch: join_tail_request(
            batch,
            dry_run=dry_run,
            position_mode=position_mode,
            mode=mode,
            max_len=max_len,
            k=k,
            bot=bot,
        ),
        weight=lambda page: len(page.blocks),
        page_of=lambda page: page.page_number,
        ids_of=lambda page: tuple(block.id for block in page.blocks),
    )


def xycut_requests(
    pages: Sequence[PageItemsInput], *, dry_run: bool
) -> BoundedRequests:
    """``xycut_order`` requests: one atomic page per entry, counted by items."""
    return bounded_requests(
        list(pages),
        item_payload=lambda page: {
            "page_number": page.page_number,
            "items": [
                {"id": element_id, "bbox": [float(value) for value in bbox]}
                for element_id, bbox in page.items
            ],
        },
        build=lambda batch: xycut_order_request(batch, dry_run=dry_run),
        weight=lambda page: len(page.items),
        page_of=lambda page: page.page_number,
        ids_of=lambda page: tuple(element_id for element_id, _ in page.items),
    )


# ── Response parsing, with correlation ──────────────────────────────────────


def verified_document(envelope: Any, operation: Operation) -> dict[str, Any]:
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


def check_dry_run(document: dict[str, Any], *, dry_run: bool) -> None:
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


def _checked(item: Any, key: str, name: str, expected: type) -> Any:
    """``item[key]`` when its type is exactly ``expected``, or a violation.

    ``type(value) is expected`` on purpose: ``True`` is an ``int`` in Python,
    and a boolean where the contract publishes a count would otherwise pass.
    """
    value = item.get(key) if isinstance(item, dict) else None
    if type(value) is not expected:
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox structure repair {name} answered without a "
            f"{expected.__name__} {key}"
        )
    return value


def _answer_names_exactly(
    answered: Sequence[str], expected: Sequence[str], name: str
) -> None:
    """The answer names exactly the submitted ids, each once.

    A missing id would be read as "nothing to do" and a duplicated or extra one
    as a result nobody asked for; both are contract violations, not empty
    answers.
    """
    if len(set(answered)) != len(answered):
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox structure repair answered {name} with duplicate ids"
        )
    if set(answered) != set(expected):
        missing = sorted(set(expected) - set(answered))
        extra = sorted(set(answered) - set(expected))
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox structure repair answered {name} for another id set "
            f"(missing {missing}, unexpected {extra})"
        )


def _fingerprint_checked(item: Any, block: BlockInput, name: str) -> None:
    """The answer's ``input_fingerprint`` is the one of the block it answers."""
    answered = _checked(item, "input_fingerprint", name, str)
    expected = block_fingerprint(block)
    if answered != expected:
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox structure repair {name} answered for a different "
            f"input (fingerprint {answered!r}, expected {expected!r})"
        )


def parse_repair_headings(
    document: dict[str, Any], headings: Sequence[HeadingInput]
) -> tuple[HeadingUpdate, ...]:
    updates: list[HeadingUpdate] = []
    for item in _list_field(document, "updates"):
        updates.append(
            HeadingUpdate(
                id=_checked(item, "id", "heading update", str),
                new_level=_checked(item, "new_level", "heading update", int),
                demote_title_to_heading=_checked(
                    item, "demote_title_to_heading", "heading update", bool
                ),
                changed=_checked(item, "changed", "heading update", bool),
            )
        )
    _answer_names_exactly(
        [update.id for update in updates],
        [heading.id for heading in headings],
        "a heading update",
    )
    return tuple(updates)


def parse_detect_heading_gaps(
    document: dict[str, Any], headings: Sequence[HeadingInput]
) -> tuple[HeadingGap, ...]:
    """The gaps, each naming a submitted heading at most once (a subset, not all)."""
    submitted = {heading.id for heading in headings}
    gaps = [
        HeadingGap(
            element_id=_checked(item, "element_id", "heading gap", str),
            previous_level=_checked(item, "previous_level", "heading gap", int),
            current_level=_checked(item, "current_level", "heading gap", int),
        )
        for item in _list_field(document, "heading_gaps")
    ]
    unknown = sorted({gap.element_id for gap in gaps} - submitted)
    if unknown:
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox structure repair answered heading gaps for ids this call did not send ({unknown})"
        )
    if len({gap.element_id for gap in gaps}) != len(gaps):
        raise ToolboxProviderOutputInvalid("The Toolbox structure repair answered duplicate heading gaps")
    return tuple(gaps)


def parse_extract_line_numbers(
    document: dict[str, Any], blocks: Sequence[BlockInput]
) -> tuple[LineNumbersResult, ...]:
    by_id = {block.id: block for block in blocks}
    results: list[LineNumbersResult] = []
    for item in _list_field(document, "results"):
        element_id = _checked(item, "id", "line-number result", str)
        block = by_id.get(element_id)
        if block is not None:
            _fingerprint_checked(item, block, "line-number result")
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
                id=element_id,
                changed=_checked(item, "changed", "line-number result", bool),
                text=_checked(item, "text", "line-number result", str),
                line_numbers=tuple(numbers),
            )
        )
    _answer_names_exactly(
        [result.id for result in results],
        [block.id for block in blocks],
        "a line-number result",
    )
    return tuple(results)


def parse_chunk_verse(
    document: dict[str, Any], blocks: Sequence[BlockInput]
) -> tuple[VerseSplitResult, ...]:
    by_id = {block.id: block for block in blocks}
    splits: list[VerseSplitResult] = []
    for item in _list_field(document, "splits"):
        element_id = _checked(item, "id", "verse split", str)
        block = by_id.get(element_id)
        if block is None:
            raise ToolboxProviderOutputInvalid(
                "The Toolbox structure repair answered a verse split for an id "
                f"this call did not send ({element_id!r})"
            )
        _fingerprint_checked(item, block, "verse split")
        chunks = item.get("chunks") if isinstance(item, dict) else None
        if not isinstance(chunks, list) or not chunks:
            raise ToolboxProviderOutputInvalid(
                "The Toolbox structure repair verse split answered without a chunks list"
            )
        splits.append(
            VerseSplitResult(
                id=element_id,
                chunks=tuple(
                    _checked(chunk, "text", "verse chunk", str) for chunk in chunks
                ),
            )
        )
    if len({split.id for split in splits}) != len(splits):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox structure repair answered duplicate verse splits"
        )
    return tuple(splits)


def parse_join_tail(
    document: dict[str, Any], pages: Sequence[PageBlocksInput]
) -> tuple[TailJoinPagePlan, ...]:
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
        if position is not None and position not in ("top", "bot"):
            raise ToolboxProviderOutputInvalid(
                "The Toolbox structure repair tail-join plan answered position "
                f"{position!r}, not one of 'top', 'bot' or null"
            )
        survivor = item.get("survivor_id") if isinstance(item, dict) else None
        joined_text = item.get("joined_text") if isinstance(item, dict) else None
        plans.append(
            TailJoinPagePlan(
                page_number=_checked(item, "page_number", "tail-join plan", int),
                position=position,
                changed=_checked(item, "changed", "tail-join plan", bool),
                survivor_id=survivor if isinstance(survivor, str) else None,
                removed_ids=tuple(removed),
                joined_text=joined_text if isinstance(joined_text, str) else None,
                before_count=_checked(item, "before_count", "tail-join plan", int),
                after_count=_checked(item, "after_count", "tail-join plan", int),
            )
        )
    _answer_names_exactly(
        [str(plan.page_number) for plan in plans],
        [str(page.page_number) for page in pages],
        "a tail-join plan",
    )
    return tuple(plans)


def parse_xycut_order(
    document: dict[str, Any], pages: Sequence[PageItemsInput]
) -> tuple[PageOrder, ...]:
    submitted = {page.page_number: [element_id for element_id, _ in page.items] for page in pages}
    orders: list[PageOrder] = []
    for item in _list_field(document, "page_orders"):
        page_number = _checked(item, "page_number", "reading-order result", int)
        ordered = item.get("ordered_ids") if isinstance(item, dict) else None
        if not isinstance(ordered, list) or not all(
            isinstance(element_id, str) for element_id in ordered
        ):
            raise ToolboxProviderOutputInvalid(
                "The Toolbox structure repair reading-order result answered "
                "without an ordered_ids list"
            )
        expected = submitted.get(page_number)
        if expected is not None and (
            len(ordered) != len(expected) or sorted(ordered) != sorted(expected)
        ):
            raise ToolboxProviderOutputInvalid(
                "The Toolbox structure repair reading-order result for page "
                f"{page_number} is not a permutation of the ids this call sent"
            )
        orders.append(
            PageOrder(
                page_number=page_number,
                changed=_checked(item, "changed", "reading-order result", bool),
                ordered_ids=tuple(ordered),
            )
        )
    _answer_names_exactly(
        [str(order.page_number) for order in orders],
        [str(page.page_number) for page in pages],
        "a reading-order result",
    )
    return tuple(orders)


__all__ = [
    "BBox4",
    "CONTRACT",
    "MAX_ITEMS",
    "MAX_PAYLOAD_BYTES",
    "TAIL_BOT",
    "TAIL_K",
    "TAIL_MAX_LEN",
    "TAIL_MODE",
    "VERSE_KIND",
    "VERSE_MAX_CHARS",
    "BlockInput",
    "BoundedRequests",
    "ExcludedUnit",
    "HeadingGap",
    "HeadingInput",
    "HeadingUpdate",
    "LimitKind",
    "LineNumbersResult",
    "Operation",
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
    "chunk_verse_request",
    "check_dry_run",
    "detect_heading_gaps_request",
    "extract_line_numbers_request",
    "heading_gap_requests",
    "heading_requests",
    "join_tail_request",
    "join_tail_requests",
    "line_number_requests",
    "parse_chunk_verse",
    "parse_detect_heading_gaps",
    "parse_extract_line_numbers",
    "parse_join_tail",
    "parse_repair_headings",
    "parse_xycut_order",
    "repair_headings_request",
    "serialized_bytes",
    "verse_requests",
    "xycut_order_request",
    "verified_document",
    "xycut_requests",
]
