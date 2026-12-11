"""Test-only stand-in for ``document.fusion.compare@1`` (#1130, C-05).

ADR-0032: a Toolbox operation runs a local library within its deployment
family, and the capability's ``docstruct-fusion`` provider genuinely is
``docstruct.fusion.skeleton``, ``docstruct.fusion.similarity``,
``docstruct.fusion.noise``, ``docstruct.fusion.page_select`` and
``docstruct.tables.ast`` run as a service. This module reruns those same
functions over the wire request's plain-dict payloads, so a test can monkeypatch
``ToolboxFusionCompareClient.compare`` with a faithful stand-in instead of
hand-writing each expected answer -- the same role
``structure_repair_support.py`` plays for ``document.structure.repair@1``.

It also reproduces the published contract's own guards: the request's
``context.input_digest`` must be the digest of the ``pages`` it carries, every
``skeleton_order`` answer is an exact permutation of the page's primary ids, and
every ``rescue_omitted`` insertion resolves on the page it names. A violation
raises ``ValueError``, as the provider answers ``502 provider_output_invalid``.

The stand-in records every request it served, so a test can assert what the
Core actually sent: the strict projection, the page geometry, the two sides'
roles and reading order, and that no local computation ran instead.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import pytest
from core_config_support import toolbox_config

from acessilia_sdk.toolbox.clients import ToolboxFusionCompareClient
from acessilia_sdk.toolbox.errors import (
    ToolboxProviderUnavailable,
    ToolboxUploadTooLarge,
)
from docstruct.fusion.noise import is_legitimate_text
from docstruct.fusion.page_select import page_norm, ratio as page_ratio
from docstruct.fusion.similarity import Box, is_duplicate, ordered_box, pair_block
from docstruct.fusion.skeleton import skeleton_reading_order
from docstruct.geometry import OrientedBox
from docstruct.tables.ast import analyze_table_complexity

CONTRACT = "fusion-compare@1"
COMPOSITION = "fusion-compare/1.0.0"
PROVIDER_VERSION = "1.1.0"

#: The published bounds, enforced here as the Toolbox's own validators do.
MAX_REQUEST_BYTES = 12 * 1024 * 1024
MAX_ELEMENTS_PER_SIDE = 2_000
MAX_PAGES = 2_000

#: The ``default`` strategy's calibrated bundle.
STRATEGY = {
    "min_iou": 0.3,
    "min_text_ratio": 0.8,
    "min_skeleton_match": 0.5,
    "min_contained_text": 8,
    "max_ratio": 0.97,
}

RESCUABLE_TYPES = frozenset({"title", "heading", "paragraph", "list_item", "caption", "footnote"})
STRUCTURE_PARENTS = frozenset({"picture", "table", "group", "form"})


def canonical_json(value: Any) -> str:
    """The published canonical serialization the digest is taken over."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def binding(request: Mapping[str, Any]) -> dict[str, Any]:
    """The published ``binding``: fingerprint, echoed digest and versions."""
    versions = {
        "composition": COMPOSITION,
        "docstruct": "0.0.0-test",
        "provider": PROVIDER_VERSION,
        "strategy": "default/1",
    }
    return {
        "request_fingerprint": digest({"request": request, "versions": versions}),
        "input_digest": request["context"]["input_digest"],
        "versions": versions,
    }


# ── The provider's pure helpers ──────────────────────────────────────────────


def _size(page: Mapping[str, Any], side: str) -> dict[str, float] | None:
    value = page.get(f"{side}_size")
    return value if isinstance(value, dict) else None


def _normalised_box(bbox: Any, size: Mapping[str, Any] | None) -> Box | None:
    if not isinstance(bbox, Mapping) or size is None:
        return None
    fractions = OrientedBox(
        float(bbox["left"]),
        float(bbox["top"]),
        float(bbox["right"]),
        float(bbox["bottom"]),
        bbox.get("coord_origin"),
    ).page_fractions(float(size["width"]), float(size["height"]))
    return ordered_box(*fractions) if fractions is not None else None


def _match_positions(
    sources: Sequence[Mapping[str, Any]],
    source_size: Mapping[str, Any] | None,
    candidates: Sequence[Mapping[str, Any]],
    candidate_size: Mapping[str, Any] | None,
) -> dict[int, int]:
    """Pair each source element with its best free candidate index."""
    candidate_boxes = [_normalised_box(item.get("bbox"), candidate_size) for item in candidates]
    candidate_texts = [item.get("text") for item in candidates]
    used: set[int] = set()
    matches: dict[int, int] = {}
    for index, element in enumerate(sources):
        box = _normalised_box(element.get("bbox"), source_size)
        boxes: list[Box | None] = (
            []
            if box is None
            else [
                None if position in used else other
                for position, other in enumerate(candidate_boxes)
            ]
        )
        match = pair_block(
            box,
            element.get("text") or "",
            boxes,
            candidate_texts,
            used,
            min_iou=STRATEGY["min_iou"],
            min_text_ratio=STRATEGY["min_text_ratio"],
        )
        if match is not None:
            used.add(match)
            matches[index] = match
    return matches


def _page_markdown(items: Iterable[tuple[str, str | None]]) -> str:
    parts: list[str] = []
    for kind, text in items:
        stripped = (text or "").strip()
        if kind == "table":
            parts.append(f"<table>{stripped}</table>")
        elif kind == "formula":
            parts.append(f"$${stripped}$$")
        elif stripped:
            parts.append(stripped)
    return "\n\n".join(parts)


def _contained(text: str, page_text: str) -> bool:
    if is_duplicate(text, [page_text], min_len=STRATEGY["min_contained_text"]):
        return True
    needle, haystack = (" ".join(value.casefold().split()) for value in (text, page_text))
    return bool(needle) and re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack) is not None


def _omitted(element: Mapping[str, Any], page_text: str, parent_types: Mapping[str, str]) -> bool:
    if element.get("type") not in RESCUABLE_TYPES:
        return False
    if parent_types.get(element.get("parent_id") or "") in STRUCTURE_PARENTS:
        return False
    text = element.get("text") or ""
    if not is_legitimate_text(text):
        return False
    return not _contained(text, page_text)


# ── The four operations ──────────────────────────────────────────────────────


def _skeleton_order(request: Mapping[str, Any]) -> list[dict[str, Any]]:
    pages = []
    for page in request["pages"]:
        primary = page["primary_elements"]
        matches = _match_positions(
            primary, _size(page, "primary"), page["secondary_elements"], _size(page, "secondary")
        )
        input_order = [element["id"] for element in primary]
        order = skeleton_reading_order(
            len(primary), matches, min_match_ratio=STRATEGY["min_skeleton_match"]
        )
        if order is None:
            status, ordered = "insufficient_match", list(input_order)
        else:
            ordered = [primary[index]["id"] for index in order]
            if len(ordered) != len(input_order) or set(ordered) != set(input_order):
                raise ValueError("skeleton_order output is not a permutation of the page's ids")
            status = "reordered" if ordered != input_order else "confirmed"
        pages.append(
            {
                "page_number": page["page_number"],
                "status": status,
                "ordered_ids": ordered,
                "matched_count": len(matches),
                "match_ratio": (len(matches) / len(primary)) if primary else 0.0,
            }
        )
    return pages


def _table_select(request: Mapping[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for page in sorted(request["pages"], key=lambda item: item["page_number"]):
        secondary = page["secondary_elements"]
        table_positions = [
            index for index, element in enumerate(secondary) if element["type"] == "table"
        ]
        candidates = [secondary[index] for index in table_positions]
        primary_tables = [item for item in page["primary_elements"] if item["type"] == "table"]
        for element in primary_tables:
            matches = _match_positions(
                [element], _size(page, "primary"), candidates, _size(page, "secondary")
            )
            position = matches.get(0)
            if (
                position is None
                and len(candidates) == 1
                and len(primary_tables) == 1
                and (
                    _normalised_box(element.get("bbox"), _size(page, "primary")) is None
                    or _normalised_box(candidates[0].get("bbox"), _size(page, "secondary")) is None
                )
            ):
                position = 0
            chosen = candidates[position] if position is not None else None
            has_spans = (
                analyze_table_complexity(element["table_ast"]).has_spans
                if element.get("table_ast") is not None
                else False
            )
            empty = chosen is not None and not (chosen.get("text") or chosen.get("table_ast"))
            if has_spans:
                source, reason = "primary", "primary-has-spans"
            elif not candidates:
                source, reason = "primary", "no-secondary-table"
            elif chosen is None:
                source, reason = "primary", "no-secondary-match"
            elif empty:
                source, reason = "primary", "secondary-table-empty"
            else:
                source, reason = "secondary", "preference-secondary"
            items.append(
                {
                    "page_number": page["page_number"],
                    "primary_id": element["id"],
                    "matched_secondary_index": (
                        table_positions[position] if position is not None else None
                    ),
                    "primary_has_spans": has_spans,
                    "secondary_empty": empty,
                    "recommended_source": source,
                    "reason": reason,
                }
            )
    return items


def _rescue_omitted(request: Mapping[str, Any]) -> list[dict[str, Any]]:
    pages = []
    for page in request["pages"]:
        current = page["primary_elements"]
        donors = page["secondary_elements"]
        page_text = "\n".join(element.get("text") or "" for element in current)
        parent_types = {element["id"]: element["type"] for element in donors}
        matches = _match_positions(
            donors, _size(page, "secondary"), current, _size(page, "primary")
        )
        insertions: list[dict[str, Any]] = []
        anchor = -1
        for index, donor in enumerate(donors):
            matched = matches.get(index)
            if matched is not None:
                anchor = matched
                continue
            if not _omitted(donor, page_text, parent_types):
                continue
            insertions.append(
                {
                    "after_primary_id": current[anchor]["id"] if anchor >= 0 else None,
                    "secondary_source_index": index,
                    "source_element_id": donor["id"],
                }
            )
        pages.append({"page_number": page["page_number"], "insertions": insertions})
    return pages


def _judge_prefilter(request: Mapping[str, Any]) -> list[dict[str, Any]]:
    pages = []
    for page in request["pages"]:
        primary_md = _page_markdown(
            (element["type"], element.get("text")) for element in page["primary_elements"]
        )
        secondary_md = _page_markdown(
            (element["type"], element.get("text")) for element in page["secondary_elements"]
        )
        if not primary_md.strip() or not secondary_md.strip():
            pages.append(
                {"page_number": page["page_number"], "should_judge": False, "reason": "missing-transcription"}
            )
            continue
        primary_norm, secondary_norm = page_norm(primary_md), page_norm(secondary_md)
        if not primary_norm or not secondary_norm:
            should, reason = False, "no-comparable-text"
        elif page_ratio(primary_norm, secondary_norm) < STRATEGY["max_ratio"]:
            should, reason = True, "divergent"
        else:
            should, reason = False, "agree"
        pages.append(
            {"page_number": page["page_number"], "should_judge": should, "reason": reason}
        )
    return pages


OPERATIONS = {
    "skeleton_order": _skeleton_order,
    "table_select": _table_select,
    "rescue_omitted": _rescue_omitted,
    "judge_prefilter": _judge_prefilter,
}

#: The field each operation answers with.
ANSWER_FIELD = {
    "skeleton_order": "pages",
    "table_select": "tables",
    "rescue_omitted": "pages",
    "judge_prefilter": "pages",
}


def _checked(request: Any) -> dict[str, Any]:
    """The published request validators, as HTTP 400 would refuse them."""
    if not isinstance(request, dict):
        raise ValueError("fusion-compare request must be an object")
    if request.get("contract") != CONTRACT:
        raise ValueError(f"unsupported fusion-compare contract: {request.get('contract')!r}")
    operation = request.get("operation")
    if operation not in OPERATIONS:
        raise ValueError(f"unsupported fusion-compare operation: {operation!r}")
    if request.get("strategy") != "default":
        raise ValueError(f"unsupported fusion-compare strategy: {request.get('strategy')!r}")
    if len(canonical_json(request).encode("utf-8")) > MAX_REQUEST_BYTES:
        raise ValueError("fusion-compare request exceeds the published byte bound")
    pages = request.get("pages")
    if not isinstance(pages, list) or not 1 <= len(pages) <= MAX_PAGES:
        raise ValueError("fusion-compare request carries no pages")
    numbers = [page["page_number"] for page in pages]
    if len(set(numbers)) != len(numbers):
        raise ValueError("page_number values must be unique")
    primary = [element["id"] for page in pages for element in page["primary_elements"]]
    secondary = [element["id"] for page in pages for element in page["secondary_elements"]]
    if len(set(primary)) != len(primary) or len(set(secondary)) != len(secondary):
        raise ValueError("element ids must be unique per side")
    if len(primary) > MAX_ELEMENTS_PER_SIDE or len(secondary) > MAX_ELEMENTS_PER_SIDE:
        raise ValueError("total elements exceed the published bound")
    if digest(pages) != request["context"]["input_digest"]:
        raise ValueError("fusion compare pages do not match context.input_digest")
    return request


def fake_fusion_compare(request: Any) -> dict[str, Any]:
    """One ``fusion-compare@1`` payload, computed by the stand-in."""
    checked = _checked(request)
    operation = checked["operation"]
    document: dict[str, Any] = {
        "contract": CONTRACT,
        "operation": operation,
        "strategy": "default",
        "binding": binding(checked),
        ANSWER_FIELD[operation]: OPERATIONS[operation](checked),
    }
    return document


def fake_fusion_compare_envelope(request: Any) -> dict[str, Any]:
    """The HTTP answer the SDK client returns: the payload under ``document``."""
    return {"document": fake_fusion_compare(request)}


class FusionCompareRecorder:
    """The capability's stand-in, recording what the Core sent.

    ``fail_with`` makes every call raise that exception, so a test can prove a
    handler's refusal policy without a local fallback; ``fail_over_pages``
    answers ``413 upload_too_large`` to a request carrying more pages than it
    names, so a test can prove the Core retries in smaller batches;
    ``fail_pages`` makes a request that carries any of those pages fail, so a
    test can prove a failed batch applies nothing. ``mutate`` rewrites each
    answer before it is returned, for the contract-violation cases.
    ``requests`` keeps every wire request in order, decoded.
    """

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.fail_with: BaseException | None = None
        self.fail_over_pages: int | None = None
        self.fail_pages: set[int] = set()
        self.mutate: Any = None

    def install(self, monkeypatch: pytest.MonkeyPatch) -> "FusionCompareRecorder":
        recorder = self

        async def compare(
            self: Any, request: dict[str, Any], *, use_remote_cache: bool = True
        ) -> dict[str, Any]:
            recorder.requests.append(request)
            if recorder.fail_with is not None:
                raise recorder.fail_with
            # The size bound is an upload decision, so it comes first: a
            # request too large never reaches the provider that would fail.
            if (
                recorder.fail_over_pages is not None
                and len(request["pages"]) > recorder.fail_over_pages
            ):
                raise ToolboxUploadTooLarge(
                    f"fusion compare input exceeds {MAX_REQUEST_BYTES} bytes; "
                    f"max_bytes={MAX_REQUEST_BYTES}"
                )
            numbers = {page["page_number"] for page in request["pages"]}
            if recorder.fail_pages & numbers:
                raise ToolboxProviderUnavailable("provider unavailable on purpose")
            envelope = fake_fusion_compare_envelope(request)
            if recorder.mutate is not None:
                recorder.mutate(envelope["document"])
            return envelope

        monkeypatch.setattr(ToolboxFusionCompareClient, "compare", compare)
        return recorder

    def operations(self, operation: str) -> list[dict[str, Any]]:
        return [item for item in self.requests if item["operation"] == operation]


@pytest.fixture
def fusion_compare(monkeypatch: pytest.MonkeyPatch) -> FusionCompareRecorder:
    """The capability's recorded stand-in, for tests that call it."""
    return FusionCompareRecorder().install(monkeypatch)


def fusion_toolbox(**fields: Any):
    """The test ``ToolboxConfig`` the capability clients read."""
    return toolbox_config(**fields)


__all__ = [
    "COMPOSITION",
    "CONTRACT",
    "MAX_ELEMENTS_PER_SIDE",
    "MAX_PAGES",
    "MAX_REQUEST_BYTES",
    "PROVIDER_VERSION",
    "STRATEGY",
    "ANSWER_FIELD",
    "OPERATIONS",
    "FusionCompareRecorder",
    "binding",
    "canonical_json",
    "digest",
    "fake_fusion_compare",
    "fake_fusion_compare_envelope",
    "fusion_toolbox",
]
