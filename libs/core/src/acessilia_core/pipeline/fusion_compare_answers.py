"""The Core's verification of the ``fusion-compare@1`` answers (#1130, C-05).

What the capability answers is evidence, and it is applied only after the Core
has verified the envelope, the operation, the strategy, the binding (digest and
versions) and then every id, index, permutation and anchor of the answer. This
module holds those checks and the typed answers they produce; the projection
that feeds the request is :mod:`acessilia_core.pipeline.fusion_compare_wire`,
and the call itself is :mod:`acessilia_core.pipeline.toolbox_fusion_compare`.

A page the answer omits, a duplicated decision, an unknown element, a
permutation that is not one, an anchor that does not resolve, or a
recommendation that contradicts its own reason are a contract violation
(``ToolboxProviderOutputInvalid``), never a result to apply partially.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from acessilia_core.pipeline.fusion_compare_wire import (
    COMPOSITION,
    CONTRACT,
    STRATEGY,
    VERSION_KEYS,
    Operation,
    PageInput,
)
from acessilia_sdk.toolbox.errors import ToolboxProviderOutputInvalid


@dataclass(frozen=True)
class CompareBinding:
    """The evidence of one logical operation: what produced the answer.

    ``versions`` is the published ``binding.versions`` (composition, docstruct,
    provider and the strategy revision). ``request_fingerprint`` seals the
    request with those versions, and ``input_digest`` binds it to the pages.
    """

    request_fingerprint: str
    input_digest: str
    versions: dict[str, str]


# ── Typed answers ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class SkeletonPage:
    page_number: int
    status: Literal["reordered", "confirmed", "insufficient_match"]
    ordered_ids: tuple[str, ...]
    matched_count: int
    match_ratio: float


@dataclass(frozen=True)
class TableSelection:
    page_number: int
    primary_id: str
    matched_secondary_index: int | None
    recommended_source: Literal["primary", "secondary"]
    reason: str


@dataclass(frozen=True)
class RescueInsertion:
    after_primary_id: str | None
    secondary_source_index: int
    source_element_id: str


@dataclass(frozen=True)
class RescuePage:
    page_number: int
    insertions: tuple[RescueInsertion, ...]


@dataclass(frozen=True)
class JudgePage:
    page_number: int
    should_judge: bool
    reason: Literal["divergent", "agree", "no-comparable-text", "missing-transcription"]


# ── Projection ───────────────────────────────────────────────────────────────




# ── Answers ──────────────────────────────────────────────────────────────────


def verified_document(envelope: Any, operation: Operation) -> dict[str, Any]:
    """The ``fusion-compare@1`` payload of one response, verified."""
    document = envelope.get("document") if isinstance(envelope, Mapping) else None
    if not isinstance(document, dict):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered without a document object"
        )
    if document.get("contract") != CONTRACT:
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered with contract "
            f"{document.get('contract')!r}, not {CONTRACT!r}"
        )
    if document.get("operation") != operation:
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered operation "
            f"{document.get('operation')!r}, not {operation!r}"
        )
    if document.get("strategy") != STRATEGY:
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered strategy "
            f"{document.get('strategy')!r}, not {STRATEGY!r}"
        )
    return document


def verified_binding(document: Mapping[str, Any], request: Mapping[str, Any]) -> CompareBinding:
    """The answer's ``binding``, verified against the request it answers.

    A binding that does not echo the request's digest, that omits a published
    version, or that was produced by another composition is a contract
    violation, never a result to apply (ADR-0032 item 6).
    """
    binding = document.get("binding")
    if not isinstance(binding, Mapping):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered without a binding"
        )
    versions = binding.get("versions")
    if not isinstance(versions, Mapping):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered without binding.versions"
        )
    checked = {key: versions.get(key) for key in VERSION_KEYS}
    if not all(isinstance(value, str) and value for value in checked.values()):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered without the published "
            f"binding.versions ({', '.join(VERSION_KEYS)})"
        )
    context = request.get("context")
    expected = context.get("input_digest") if isinstance(context, Mapping) else None
    if binding.get("input_digest") != expected:
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered a binding whose "
            f"input_digest {binding.get('input_digest')!r} is not the request's {expected!r}"
        )
    fingerprint = binding.get("request_fingerprint")
    if not isinstance(fingerprint, str) or not fingerprint.startswith("sha256:"):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered without a request "
            f"fingerprint ({fingerprint!r})"
        )
    if checked["composition"] != COMPOSITION:
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered composition "
            f"{checked['composition']!r}, not {COMPOSITION!r}"
        )
    return CompareBinding(
        request_fingerprint=fingerprint,
        input_digest=str(expected),
        versions={key: str(value) for key, value in checked.items()},
    )


def _answered_pages(
    document: Mapping[str, Any], submitted: Sequence[PageInput]
) -> dict[int, Mapping[str, Any]]:
    """Each answer page by number, covering exactly the pages submitted.

    A page missing, repeated or outside the request is a contract violation:
    an answer that does not describe the whole batch cannot be applied.
    """
    pages = document.get("pages")
    if not isinstance(pages, list):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered without a pages list"
        )
    answered: dict[int, Mapping[str, Any]] = {}
    for item in pages:
        if not isinstance(item, Mapping) or type(item.get("page_number")) is not int:
            raise ToolboxProviderOutputInvalid(
                "The Toolbox fusion compare capability answered a page without "
                "an integer page_number"
            )
        number = int(item["page_number"])
        if number in answered:
            raise ToolboxProviderOutputInvalid(
                f"The Toolbox fusion compare capability answered page {number} twice"
            )
        answered[number] = item
    submitted_numbers = [page.page_number for page in submitted]
    if sorted(answered) != sorted(submitted_numbers):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered pages "
            f"{sorted(answered)}, not the submitted {sorted(submitted_numbers)}"
        )
    return answered


def _string_list(item: Mapping[str, Any], key: str) -> list[str]:
    value = item.get(key)
    if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value):
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox fusion compare capability answered a {key} that is not a list of ids"
        )
    return value


def _integer(item: Mapping[str, Any], key: str) -> int:
    value = item.get(key)
    if type(value) is not int:
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox fusion compare capability answered a non-integer {key}"
        )
    return value


def parse_skeleton(
    document: Mapping[str, Any], submitted: Sequence[PageInput]
) -> tuple[SkeletonPage, ...]:
    """``skeleton_order``'s pages, each an exact permutation of what it was sent."""
    answered = _answered_pages(document, submitted)
    pages: list[SkeletonPage] = []
    for page in submitted:
        item = answered[page.page_number]
        status = item.get("status")
        if status not in ("reordered", "confirmed", "insufficient_match"):
            raise ToolboxProviderOutputInvalid(
                f"The Toolbox fusion compare capability answered skeleton status {status!r}"
            )
        ordered = _string_list(item, "ordered_ids")
        if len(ordered) != len(page.primary_ids) or set(ordered) != set(page.primary_ids):
            raise ToolboxProviderOutputInvalid(
                "The Toolbox fusion compare capability answered an order that is not a "
                f"permutation of page {page.page_number}'s primary ids"
            )
        if status != "reordered" and tuple(ordered) != page.primary_ids:
            raise ToolboxProviderOutputInvalid(
                "The Toolbox fusion compare capability changed the order of page "
                f"{page.page_number} while reporting {status!r}"
            )
        match_ratio = item.get("match_ratio")
        if isinstance(match_ratio, bool) or not isinstance(match_ratio, (int, float)):
            raise ToolboxProviderOutputInvalid(
                "The Toolbox fusion compare capability answered a non-numeric match_ratio"
            )
        pages.append(
            SkeletonPage(
                page_number=page.page_number,
                status=status,
                ordered_ids=tuple(ordered),
                matched_count=_integer(item, "matched_count"),
                match_ratio=float(match_ratio),
            )
        )
    return tuple(pages)


def parse_tables(
    document: Mapping[str, Any], submitted: Sequence[PageInput]
) -> tuple[TableSelection, ...]:
    """``table_select``'s recommendations, each pointing at what it was sent.

    ``table_select`` answers one item per primary table rather than one entry
    per page, so its coverage is checked on the items: every primary table the
    request carried, and only those.
    """
    by_number = {page.page_number: page for page in submitted}
    tables = document.get("tables")
    if not isinstance(tables, list):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered without a tables list"
        )
    seen: set[tuple[int, str]] = set()
    selections = tuple(
        _table_selection(item, by_number, seen) for item in tables
    )
    _verify_table_coverage(submitted, selections)
    return selections


def _table_selection(
    item: Any,
    by_number: Mapping[int, PageInput],
    seen: set[tuple[int, str]],
) -> TableSelection:
    """One recommendation, verified against the page it names."""
    if not isinstance(item, Mapping):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered a table that is not an object"
        )
    number = item.get("page_number")
    page = by_number.get(number) if type(number) is int else None
    primary_id = item.get("primary_id")
    if page is None or not isinstance(primary_id, str) or primary_id not in page.primary_ids:
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered a table that is not a "
            f"primary element of a submitted page ({primary_id!r})"
        )
    if (page.page_number, primary_id) in seen:
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox fusion compare capability answered {primary_id!r} twice"
        )
    seen.add((page.page_number, primary_id))
    source = item.get("recommended_source")
    reason = item.get("reason")
    if source not in ("primary", "secondary"):
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox fusion compare capability answered source {source!r}"
        )
    if (source == "secondary") != (reason == "preference-secondary"):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability recommends the secondary table "
            f"with reason {reason!r}, or the primary with {reason!r}"
        )
    index = _matched_index(item.get("matched_secondary_index"), page, source)
    return TableSelection(
        page_number=page.page_number,
        primary_id=primary_id,
        matched_secondary_index=index,
        recommended_source=source,
        reason=str(reason),
    )


def _matched_index(index: Any, page: PageInput, source: str) -> int | None:
    """The secondary table index, when it names one of the page's tables."""
    if index is None:
        if source == "secondary":
            raise ToolboxProviderOutputInvalid(
                "The Toolbox fusion compare capability recommends a secondary table "
                "without naming it"
            )
        return None
    if type(index) is not int or not 0 <= index < len(page.secondary_ids):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered a "
            f"matched_secondary_index outside page {page.page_number}"
        )
    if page.secondary_types[index] != "table":
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered a "
            "matched_secondary_index that is not a secondary table"
        )
    return index


def _verify_table_coverage(
    submitted: Sequence[PageInput], selections: Sequence[TableSelection]
) -> None:
    """Every primary table sent, and only those, gets one recommendation.

    A missing decision would leave a table unranked, and the Core would have to
    guess; an extra one names a table the request did not carry.
    """
    expected = {
        (page.page_number, identifier)
        for page in submitted
        for identifier, kind in zip(page.primary_ids, page.primary_types)
        if kind == "table"
    }
    answered = {(item.page_number, item.primary_id) for item in selections}
    if answered != expected:
        raise ToolboxProviderOutputInvalid(
            "The Toolbox fusion compare capability answered decisions "
            f"{sorted(answered)} for the tables {sorted(expected)}"
        )


def parse_rescue(
    document: Mapping[str, Any], submitted: Sequence[PageInput]
) -> tuple[RescuePage, ...]:
    """``rescue_omitted``'s insertions, each resolving on the page it names."""
    answered = _answered_pages(document, submitted)
    pages: list[RescuePage] = []
    for page in submitted:
        item = answered[page.page_number]
        insertions = item.get("insertions")
        if not isinstance(insertions, list):
            raise ToolboxProviderOutputInvalid(
                f"The Toolbox fusion compare capability answered page {page.page_number} "
                "without an insertions list"
            )
        parsed: list[RescueInsertion] = []
        previous = -1
        for insertion in insertions:
            if not isinstance(insertion, Mapping):
                raise ToolboxProviderOutputInvalid(
                    "The Toolbox fusion compare capability answered an insertion that "
                    "is not an object"
                )
            index = insertion.get("secondary_source_index")
            anchor = insertion.get("after_primary_id")
            source_id = insertion.get("source_element_id")
            if type(index) is not int or not 0 <= index < len(page.secondary_ids):
                raise ToolboxProviderOutputInvalid(
                    "The Toolbox fusion compare capability answered a "
                    f"secondary_source_index outside page {page.page_number}"
                )
            if page.secondary_ids[index] != source_id:
                raise ToolboxProviderOutputInvalid(
                    "The Toolbox fusion compare capability answered a source_element_id "
                    f"that is not secondary element {index} of page {page.page_number}"
                )
            if anchor is not None and anchor not in page.primary_ids:
                raise ToolboxProviderOutputInvalid(
                    "The Toolbox fusion compare capability answered an anchor that is "
                    f"not a primary id of page {page.page_number}"
                )
            if index <= previous:
                raise ToolboxProviderOutputInvalid(
                    "The Toolbox fusion compare capability answered insertions out of "
                    f"donor order on page {page.page_number}"
                )
            previous = index
            parsed.append(
                RescueInsertion(
                    after_primary_id=None if anchor is None else str(anchor),
                    secondary_source_index=index,
                    source_element_id=str(source_id),
                )
            )
        pages.append(RescuePage(page_number=page.page_number, insertions=tuple(parsed)))
    return tuple(pages)


def parse_judge(
    document: Mapping[str, Any], submitted: Sequence[PageInput]
) -> tuple[JudgePage, ...]:
    """``judge_prefilter``'s decision per page, with the published reasons."""
    answered = _answered_pages(document, submitted)
    pages: list[JudgePage] = []
    for page in submitted:
        item = answered[page.page_number]
        should_judge = item.get("should_judge")
        reason = item.get("reason")
        if not isinstance(should_judge, bool):
            raise ToolboxProviderOutputInvalid(
                "The Toolbox fusion compare capability answered a non-boolean should_judge"
            )
        if reason not in ("divergent", "agree", "no-comparable-text", "missing-transcription"):
            raise ToolboxProviderOutputInvalid(
                f"The Toolbox fusion compare capability answered prefilter reason {reason!r}"
            )
        if should_judge != (reason == "divergent"):
            raise ToolboxProviderOutputInvalid(
                "The Toolbox fusion compare capability answered should_judge="
                f"{should_judge} with reason {reason!r}"
            )
        pages.append(
            JudgePage(
                page_number=page.page_number, should_judge=should_judge, reason=reason
            )
        )
    return tuple(pages)


#: One parser per operation: the typed answer of the pages one request carried.
PARSERS = {
    "skeleton_order": parse_skeleton,
    "table_select": parse_tables,
    "rescue_omitted": parse_rescue,
    "judge_prefilter": parse_judge,
}


__all__ = [
    "PARSERS",
    "CompareBinding",
    "JudgePage",
    "RescueInsertion",
    "RescuePage",
    "SkeletonPage",
    "TableSelection",
    "parse_judge",
    "parse_rescue",
    "parse_skeleton",
    "parse_tables",
    "verified_binding",
    "verified_document",
]
