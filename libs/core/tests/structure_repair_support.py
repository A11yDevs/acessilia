"""Test-only stand-in for ``document.structure.repair@1`` (#1119, C-04).

ADR-0032: a Toolbox operation runs a local library within its deployment
family, and the capability's ``docstruct-structure`` provider genuinely is the
``docstruct.fusion.{xycut,verse,line_numbers,tailjoin}`` and
``docstruct.sections`` functions run as a service. This module reruns those
same functions over the wire request's plain-dict payloads, so a test can
monkeypatch ``ToolboxStructureRepairClient.repair_structure`` with a faithful
stand-in instead of hand-writing each expected response -- the same role
``unicode_repair_support.py`` plays for ``document.text.repair_unicode@1`` and
``fusion_candidate_support.py`` for ``document.fusion.candidate@1``.

The stand-in also records every request it served, so a test can assert what
the Core actually sent: the ``dry_run`` flag of a detection versus an applied
repair, the ids and boxes of one page, or that a handler never fell back to a
local computation.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import Any

import pytest
from core_config_support import toolbox_config

from acessilia_sdk.toolbox.clients import ToolboxStructureRepairClient
from acessilia_sdk.toolbox.errors import ToolboxInvalidInput
from docstruct.fusion.line_numbers import (
    extract_line_numbers as ds_extract_line_numbers,
)
from docstruct.fusion.tailjoin import (
    join_tail as ds_join_tail,
    page_number_position as ds_page_number_position,
    tailjoin3 as ds_tailjoin3,
)
from docstruct.fusion.types import DiffBlock
from docstruct.fusion.verse import verse_blocks as ds_verse_blocks
from docstruct.fusion.xycut import xycut_order as ds_xycut_order
from docstruct.sections import (
    find_heading_gaps as ds_find_heading_gaps,
    repair_heading_levels as ds_repair_heading_levels,
)

CONTRACT = "structure-repair@1"

#: The published per-request bounds, enforced here as the Toolbox's own request
#: validators do: an array of 5,000 entries, the same 5,000 blocks/items across
#: a page-scoped request's pages, and 8 MiB of JSON.
MAX_ITEMS = 5_000
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024
_BINDING = {
    "versions": {
        "composition": "structure-repair/1.0.0",
        "provider": "1.0.0",
        "docstruct": "0.0.0-test",
    }
}


def block_fingerprint(block: dict[str, Any]) -> str:
    """The published ``input_fingerprint`` of one ``BlockItem`` payload.

    Its own implementation here, not the Core's, so a test that accepts an
    answer proves the two agree instead of sharing one assumption: the
    capability fingerprints the model it parsed exactly this way (sorted keys,
    no whitespace, UTF-8, SHA-256).
    """
    canonical = json.dumps(
        block, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _reject_out_of_bounds(request: dict[str, Any]) -> None:
    """Refuse what the published request validators refuse, as HTTP 400 does."""
    if len(json.dumps(request, ensure_ascii=False).encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise ToolboxInvalidInput("structure repair request exceeds the payload bound")
    for field_name in ("blocks", "headings", "pages"):
        entries = request.get(field_name)
        if isinstance(entries, list) and len(entries) > MAX_ITEMS:
            raise ToolboxInvalidInput(f"{field_name} exceeds {MAX_ITEMS} entries")
    pages = request.get("pages") or []
    for page in pages:
        if len(page.get("blocks") or []) > MAX_ITEMS:
            raise ToolboxInvalidInput("a page carries too many blocks")
        if len(page.get("items") or []) > MAX_ITEMS:
            raise ToolboxInvalidInput("a page carries too many items")
    total_blocks = sum(len(page.get("blocks") or []) for page in pages)
    total_items = sum(len(page.get("items") or []) for page in pages)
    if total_blocks > MAX_ITEMS or total_items > MAX_ITEMS:
        raise ToolboxInvalidInput("the request carries too many blocks or items")


def _box(payload: dict[str, Any]) -> tuple[float, float, float, float] | None:
    bbox = payload.get("bbox")
    if not isinstance(bbox, dict):
        return None
    return (
        float(bbox["left"]),
        float(bbox["top"]),
        float(bbox["right"]),
        float(bbox["bottom"]),
    )


def _diff_block(payload: dict[str, Any]) -> DiffBlock:
    return DiffBlock(
        md=payload["text"],
        kind="text",
        box=_box(payload),
        text=payload["text"],
        type=payload["type"],
        role=payload.get("role"),
    )


def _envelope_document(request: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "contract": CONTRACT,
        "operation": request["operation"],
        "dry_run": request["dry_run"],
        "binding": dict(_BINDING),
        "changed": payload.pop("changed", False),
        **payload,
    }


def _repair_headings(request: dict[str, Any]) -> dict[str, Any]:
    headings = request["headings"]
    effective = [1 if item["type"] == "title" else item["hierarchy_level"] for item in headings]
    gaps = ds_find_heading_gaps(effective)
    repaired = ds_repair_heading_levels([item["hierarchy_level"] for item in headings])
    updates = []
    for index, (item, level) in enumerate(zip(headings, repaired, strict=True)):
        demote = index > 0 and item["type"] == "title"
        updates.append(
            {
                "id": item["id"],
                "new_level": level,
                "demote_title_to_heading": demote,
                "changed": level != item["hierarchy_level"] or demote,
            }
        )
    return _envelope_document(
        request,
        {
            "changed": any(update["changed"] for update in updates),
            "updates": updates,
            "gaps_before": [
                {
                    "element_id": headings[gap.index]["id"],
                    "previous_level": gap.previous_level,
                    "current_level": gap.current_level,
                }
                for gap in gaps
            ],
        },
    )


def _detect_heading_gaps(request: dict[str, Any]) -> dict[str, Any]:
    headings = request["headings"]
    effective = [1 if item["type"] == "title" else item["hierarchy_level"] for item in headings]
    gaps = ds_find_heading_gaps(effective)
    return _envelope_document(
        request,
        {
            "changed": bool(gaps),
            "heading_gaps": [
                {
                    "element_id": headings[gap.index]["id"],
                    "previous_level": gap.previous_level,
                    "current_level": gap.current_level,
                }
                for gap in gaps
            ],
        },
    )


def _extract_line_numbers(request: dict[str, Any]) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for block in request["blocks"]:
        stats: Counter[str] = Counter()
        out = ds_extract_line_numbers([_diff_block(block)], stats, "structure")
        source = out[0] if out else None
        numbers = [item.text for item in out[1:] if item.type == "line_number" and item.text]
        if source is not None and source.verse_nums and numbers:
            results.append(
                {
                    "id": block["id"],
                    "input_fingerprint": block_fingerprint(block),
                    "changed": True,
                    "text": source.md,
                    "line_numbers": numbers,
                }
            )
        else:
            results.append(
                {
                    "id": block["id"],
                    "input_fingerprint": block_fingerprint(block),
                    "changed": False,
                    "text": block["text"],
                    "line_numbers": [],
                }
            )
    return _envelope_document(
        request,
        {"changed": any(item["changed"] for item in results), "results": results},
    )


def _chunk_verse(request: dict[str, Any]) -> dict[str, Any]:
    splits: list[dict[str, Any]] = []
    for block in request["blocks"]:
        stats: Counter[str] = Counter()
        out = ds_verse_blocks(
            [_diff_block(block)],
            stats,
            "structure",
            request.get("max_chars", 300),
            request["kind"],
        )
        if len(out) <= 1:
            continue
        splits.append(
            {
                "id": block["id"],
                "input_fingerprint": block_fingerprint(block),
                "chunks": [
                    {
                        "text": part.md,
                        "line_count": part.md.count("\n") + 1,
                        "bbox": list(part.box) if part.box is not None else None,
                    }
                    for part in out
                ],
            }
        )
    return _envelope_document(
        request, {"changed": bool(splits), "splits": splits}
    )


def _join_tail(request: dict[str, Any]) -> dict[str, Any]:
    plans: list[dict[str, Any]] = []
    for page in request["pages"]:
        blocks = page["blocks"]
        texts = [block["text"] for block in blocks]
        position = (
            ds_page_number_position([_diff_block(block) for block in blocks])
            if request["position_mode"] == "auto"
            else None
        )
        if position not in ("top", "bot"):
            position = None
        if len(texts) < 2:
            plans.append(
                {
                    "page_number": page["page_number"],
                    "position": position,
                    "changed": False,
                    "survivor_id": None,
                    "removed_ids": [],
                    "joined_text": None,
                    "before_count": len(texts),
                    "after_count": len(texts),
                }
            )
            continue
        if position is not None:
            merged = ds_tailjoin3(
                texts, position, request["max_len"], request["k"], request["bot"]
            )
        else:
            merged = ds_join_tail(texts, request["mode"], request["max_len"], request["k"])
        if len(merged) >= len(texts):
            plans.append(
                {
                    "page_number": page["page_number"],
                    "position": position,
                    "changed": False,
                    "survivor_id": None,
                    "removed_ids": [],
                    "joined_text": None,
                    "before_count": len(texts),
                    "after_count": len(texts),
                }
            )
            continue
        survivor = blocks[len(merged) - 1]
        removed_ids = [block["id"] for block in blocks[len(merged) :]]
        target_ids = set(page["target_ids"])
        if survivor["id"] not in target_ids or not set(removed_ids) <= target_ids:
            raise ToolboxInvalidInput(
                "join_tail survivor and removed ids must all belong to target_ids"
            )
        plans.append(
            {
                "page_number": page["page_number"],
                "position": position,
                "changed": True,
                "survivor_id": survivor["id"],
                "removed_ids": removed_ids,
                "joined_text": merged[-1],
                "before_count": len(texts),
                "after_count": len(merged),
            }
        )
    return _envelope_document(
        request,
        {"changed": any(plan["changed"] for plan in plans), "page_plans": plans},
    )


def _xycut_order(request: dict[str, Any]) -> dict[str, Any]:
    page_orders: list[dict[str, Any]] = []
    for page in request["pages"]:
        items = page["items"]
        input_ids = [item["id"] for item in items]
        if len(items) <= 1:
            page_orders.append(
                {
                    "page_number": page["page_number"],
                    "changed": False,
                    "ordered_ids": input_ids,
                }
            )
            continue
        order = ds_xycut_order([tuple(item["bbox"]) for item in items])
        if sorted(order) != list(range(len(input_ids))):
            raise ValueError("xycut_order did not return a valid permutation")
        ordered_ids = [input_ids[index] for index in order]
        page_orders.append(
            {
                "page_number": page["page_number"],
                "changed": ordered_ids != input_ids,
                "ordered_ids": ordered_ids,
            }
        )
    return _envelope_document(
        request,
        {
            "changed": any(page["changed"] for page in page_orders),
            "page_orders": page_orders,
        },
    )


_OPERATIONS = {
    "repair_headings": _repair_headings,
    "detect_heading_gaps": _detect_heading_gaps,
    "extract_line_numbers": _extract_line_numbers,
    "chunk_verse": _chunk_verse,
    "join_tail": _join_tail,
    "xycut_order": _xycut_order,
}


def fake_structure_repair(request: dict[str, Any]) -> dict[str, Any]:
    """The ``structure-repair@1`` payload the capability answers with."""
    _reject_out_of_bounds(request)
    return _OPERATIONS[request["operation"]](request)


def fake_structure_repair_envelope(request: dict[str, Any]) -> dict[str, Any]:
    """Full Toolbox response envelope wrapping :func:`fake_structure_repair`."""
    return {
        "status": "succeeded",
        "capability": "document.structure.repair@1",
        "provider": "docstruct-structure",
        "document": fake_structure_repair(request),
        "provenance": {
            "capability": "document.structure.repair",
            "capability_version": 1,
            "provider": "docstruct-structure",
            "provider_version": "1.0.0",
        },
        "artifacts": [],
    }


class StructureRepairRecorder:
    """The capability's stand-in, recording what the Core sent.

    ``fail_with`` makes every call raise that exception, so a test can prove a
    handler's refusal policy without a local fallback; ``fail_operations``
    fails only the named operations, so a test can prove one refused detection
    does not silence the others. ``mutate`` rewrites each answer before it is
    returned, for the contract-violation cases. ``requests`` keeps every wire
    request in order, decoded, for assertions on ``dry_run`` and payloads.
    """

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.fail_with: BaseException | None = None
        self.fail_operations: dict[str, BaseException] = {}
        self.mutate: Any = None

    def install(self, monkeypatch: pytest.MonkeyPatch) -> "StructureRepairRecorder":
        recorder = self

        async def repair_structure(
            self: Any, request: dict[str, Any], *, use_remote_cache: bool = True
        ) -> dict[str, Any]:
            recorder.requests.append(request)
            if recorder.fail_with is not None:
                raise recorder.fail_with
            failure = recorder.fail_operations.get(request["operation"])
            if failure is not None:
                raise failure
            envelope = fake_structure_repair_envelope(request)
            if recorder.mutate is not None:
                recorder.mutate(envelope["document"])
            return envelope

        monkeypatch.setattr(
            ToolboxStructureRepairClient, "repair_structure", repair_structure
        )
        return recorder

    def operations(self, operation: str) -> list[dict[str, Any]]:
        return [item for item in self.requests if item["operation"] == operation]

    def dry_runs(self) -> list[bool]:
        return [bool(item["dry_run"]) for item in self.requests]


@pytest.fixture
def structure_repair(monkeypatch: pytest.MonkeyPatch) -> StructureRepairRecorder:
    """The capability's recorded stand-in, for tests that call it."""
    return StructureRepairRecorder().install(monkeypatch)


def structure_toolbox(**fields: Any):
    """The test ``ToolboxConfig`` the capability clients read."""
    return toolbox_config(**fields)


__all__ = [
    "CONTRACT",
    "StructureRepairRecorder",
    "fake_structure_repair",
    "fake_structure_repair_envelope",
    "structure_repair",
    "structure_toolbox",
]
