"""Test-only stand-in for the ``document.text.repair_unicode@1`` capability (#1118 C-03).

ADR-0032: a Toolbox operation runs a local library within its deployment
family, and ``docstruct-text`` genuinely is
``docstruct.text.unicode_repair``/``docstruct.text.negation_overlay`` run as a
service. This module reruns those same functions over the wire request's
plain-dict elements, so a test can monkeypatch
``ToolboxUnicodeRepairClient.repair`` with a faithful stand-in instead of
hand-writing each expected response -- the same role
``fusion_candidate_support.py`` plays for ``document.fusion.candidate@1``,
except here the "fixture" is computed, not replayed, because the algorithm
itself (not just its envelope) is what the removed Core code used to run
in-process.
"""

from __future__ import annotations

import copy
from typing import Any

from acessilia_core.manifest.models import ManifestElement
from acessilia_core.manifest.toolbox_unicode_repair import build_request
from docstruct.geometry.boxes import OrientedBox, downward_edges
from docstruct.tables.ast import TABLE_SECTIONS
from docstruct.text.latex import has_latex_markup
from docstruct.text.negation_overlay import (
    compose_in_grid,
    compose_in_text,
    is_detached_overlay,
)
from docstruct.text.unicode_repair import (
    UnicodeRepairContext,
    detect_legacy_unicode,
    repair_legacy_unicode,
)

_REPAIR_ELIGIBLE = {"prose", "heading", "table"}
_FINGERPRINT = "sha256:" + "0" * 64


def _box(payload: dict[str, Any]) -> OrientedBox | None:
    bbox = payload.get("bbox")
    if bbox is None:
        return None
    return OrientedBox(**bbox)


def _find_hosts(
    elements: list[dict[str, Any]],
    overlay_id: str,
    *,
    page: int,
    x: float,
    y: float,
    tolerance: float,
) -> list[tuple[dict[str, Any], OrientedBox, float, float]]:
    hosts = []
    for payload in elements:
        if payload["id"] == overlay_id or is_detached_overlay(payload.get("text")):
            continue
        if payload["page_number"] != page:
            continue
        box = _box(payload)
        if box is None:
            continue
        top, bottom = downward_edges(box)
        if (
            box.left - tolerance <= x <= box.right + tolerance
            and top - tolerance <= y <= bottom + tolerance
        ):
            hosts.append((payload, box, top, bottom))
    return hosts


def _compose_in_host(
    host: dict[str, Any],
    x_fraction: float,
    y_fraction: float,
    height: float,
    slash_height: float,
) -> str:
    if host["block_type"] == "table":
        outcome = compose_in_grid(host.get("table_ast"), x_fraction, y_fraction)
        return outcome
    if host["block_type"] == "formula" and has_latex_markup(host.get("text")):
        return "host-is-latex"
    outcome, text = compose_in_text(
        host.get("text") or "", x_fraction, y_fraction, height, slash_height
    )
    if text is not None:
        host["text"] = text
    return outcome


def _resolve_overlay(
    overlay: dict[str, Any], elements: list[dict[str, Any]], *, tolerance: float
) -> tuple[str, str | None]:
    box = _box(overlay)
    if box is None:
        return "no-host", None
    page = overlay["page_number"]
    x = (box.left + box.right) / 2
    upper, lower = downward_edges(box)
    y = (upper + lower) / 2
    slash_height = (lower - upper) or 12.0
    hosts = _find_hosts(elements, overlay["id"], page=page, x=x, y=y, tolerance=tolerance)
    if len(hosts) > 1:
        return "ambiguous-host", None
    if not hosts:
        return "no-host", None
    host, host_box, top, bottom = hosts[0]
    height = max(bottom - top, 1e-6)
    width = max(host_box.right - host_box.left, 1e-6)
    y_fraction = min(max((y - top) / height, 0.0), 1.0)
    x_fraction = min(max((x - host_box.left) / width, 0.0), 1.0)
    outcome = _compose_in_host(host, x_fraction, y_fraction, height, slash_height)
    return outcome, host["id"]


def _repair_table(
    table_ast: dict[str, Any] | None, context: UnicodeRepairContext
) -> tuple[bool, set[str], int, bool, dict[str, Any] | None]:
    if not isinstance(table_ast, dict):
        return False, set(), 0, False, table_ast

    edited = False
    rules: set[str] = set()
    edits = 0
    review = False

    def repair_text(current: str) -> str:
        nonlocal edited, edits, review
        decision = repair_legacy_unicode(current, context=context)
        if decision.repaired != current:
            edited = True
        rules.update(edit.rule for edit in decision.edits)
        edits += len(decision.edits)
        review = review or decision.needs_review
        return decision.repaired

    caption = table_ast.get("caption")
    if isinstance(caption, str) and caption:
        table_ast["caption"] = repair_text(caption)
    for section_name in TABLE_SECTIONS:
        section = table_ast.get(section_name)
        if not isinstance(section, list):
            continue
        for row in section:
            if not isinstance(row, dict):
                continue
            cells = row.get("cells")
            if not isinstance(cells, list):
                continue
            for cell in cells:
                if not isinstance(cell, dict):
                    continue
                text = cell.get("text")
                if isinstance(text, str) and text:
                    cell["text"] = repair_text(text)
    return edited, rules, edits, review, table_ast


def fake_repair(request: dict[str, Any]) -> dict[str, Any]:
    """The ``document.text.repair_unicode@1`` response for ``request``.

    Mirrors the removed ``pipeline/handlers/unicode_repair.py``: negation
    overlays resolve first, against the request's own element set (every
    element sent, not only the ones being repaired), then detection and
    (``mode == "repair"``) rewriting run on the post-overlay text.
    """
    # Deep-copy ``table_ast``: the real capability runs across a serialized
    # wire boundary, so its mutations (overlay composition, cell repair)
    # never alias back into the caller's own ``element.metadata["table_ast"]``
    # until the response is applied. ``build_request`` passes that dict by
    # reference, so without this copy the fake would mutate it too early,
    # masking content-revision changes (#1118, found by
    # ``test_unicode_repair_drops_the_mark_of_a_table_it_rewrote``).
    elements: list[dict[str, Any]] = []
    for item in request["elements"]:
        copied = dict(item)
        if copied.get("table_ast") is not None:
            copied["table_ast"] = copy.deepcopy(copied["table_ast"])
        elements.append(copied)
    mode = request["mode"]
    language = request.get("language") or "pt-BR"
    policy = request["policy"]
    tolerance = policy.get("overlay_host_tolerance", 1.5)

    overlays_out: list[dict[str, Any]] = []
    composed_counts: dict[str, int] = {}
    if mode == "repair":
        for payload in elements:
            if not is_detached_overlay(payload.get("text")):
                continue
            if payload.get("overlay_already_resolved"):
                continue
            outcome, host_id = _resolve_overlay(payload, elements, tolerance=tolerance)
            overlays_out.append({"overlay_id": payload["id"], "outcome": outcome, "host_id": host_id})
            if outcome == "composed" and host_id is not None:
                composed_counts[host_id] = composed_counts.get(host_id, 0) + 1

    evidence = {
        "elements_with_signal": 0,
        "combining_runs": 0,
        "combining_marks": 0,
        "dotless": 0,
        "spacing_diacritics": 0,
        "spacing_word_internal": 0,
        "replacement_characters": 0,
        "allow_standalone_applied": False,
    }
    detections: dict[str, Any] = {}
    for payload in elements:
        if is_detached_overlay(payload.get("text")):
            continue
        text = payload.get("text") if payload["block_type"] != "table" else _table_plain_text(payload.get("table_ast"))
        if not text:
            continue
        detection = detect_legacy_unicode(text)
        detections[payload["id"]] = detection
        if (
            detection.combining_runs
            or detection.dotless
            or detection.spacing_diacritics
            or detection.spacing_word_internal
            or detection.replacement_characters
        ):
            evidence["elements_with_signal"] += 1
        evidence["combining_runs"] += detection.combining_runs
        evidence["combining_marks"] += detection.combining_marks
        evidence["dotless"] += detection.dotless
        evidence["spacing_diacritics"] += detection.spacing_diacritics
        evidence["spacing_word_internal"] += detection.spacing_word_internal
        evidence["replacement_characters"] += detection.replacement_characters

    override = policy.get("allow_standalone_override")
    allow_standalone = (
        bool(override)
        if override is not None
        else evidence["spacing_word_internal"] >= policy["standalone_spacing_min"]
    )
    evidence["allow_standalone_applied"] = allow_standalone

    results: list[dict[str, Any]] = []
    if mode == "repair":
        for payload in elements:
            composed = composed_counts.get(payload["id"], 0)
            block_type = payload["block_type"]
            if is_detached_overlay(payload.get("text")) or block_type not in _REPAIR_ELIGIBLE:
                results.append(
                    {
                        "id": payload["id"],
                        "input_fingerprint": _FINGERPRINT,
                        "edited": bool(composed),
                        "text": payload.get("text"),
                        "table_ast": payload.get("table_ast"),
                        "rules": [],
                        "edits": 0,
                        "needs_review": False,
                        "confidence": None,
                        "negation_overlays_composed": composed,
                    }
                )
                continue

            detection = detections.get(payload["id"])
            allow_spacing = bool(detection and detection.spacing_diacritics > 0)
            context = UnicodeRepairContext(
                language=language,
                block_type="prose" if block_type == "table" else block_type,
                page=payload["page_number"],
                allow_spacing_diacritics=allow_spacing,
                allow_standalone_spacing_diacritics=allow_spacing and allow_standalone,
                allow_legacy_tex_artifacts=allow_standalone,
            )
            if block_type == "table":
                edited, rules, edits, needs_review, table_ast = _repair_table(
                    payload.get("table_ast"), context
                )
                results.append(
                    {
                        "id": payload["id"],
                        "input_fingerprint": _FINGERPRINT,
                        "edited": edited or bool(composed),
                        "text": None,
                        "table_ast": table_ast,
                        "rules": sorted(rules),
                        "edits": edits,
                        "needs_review": needs_review,
                        "confidence": None,
                        "negation_overlays_composed": composed,
                    }
                )
            else:
                original = payload.get("text") or ""
                decision = repair_legacy_unicode(original, context=context)
                edited = decision.repaired != original
                results.append(
                    {
                        "id": payload["id"],
                        "input_fingerprint": _FINGERPRINT,
                        "edited": edited or bool(composed),
                        "text": decision.repaired if (edited or composed) else None,
                        "table_ast": None,
                        "rules": sorted({edit.rule for edit in decision.edits}),
                        "edits": len(decision.edits),
                        "needs_review": decision.needs_review,
                        "confidence": decision.confidence,
                        "negation_overlays_composed": composed,
                    }
                )

    return {
        "contract": "unicode-repair@1",
        "mode": mode,
        "binding": {"request_fingerprint": _FINGERPRINT, "versions": {"docstruct": "test"}},
        "document_evidence": evidence,
        "overlays": overlays_out,
        "results": results,
    }


def _table_plain_text(table_ast: dict[str, Any] | None) -> str:
    if not isinstance(table_ast, dict):
        return ""
    chunks: list[str] = []
    caption = table_ast.get("caption")
    if isinstance(caption, str):
        chunks.append(caption)
    for section_name in TABLE_SECTIONS:
        section = table_ast.get(section_name)
        if not isinstance(section, list):
            continue
        for row in section:
            if not isinstance(row, dict):
                continue
            for cell in row.get("cells") or []:
                if isinstance(cell, dict) and isinstance(cell.get("text"), str):
                    chunks.append(cell["text"])
    return " ".join(chunks)


def fake_repair_envelope(request: dict[str, Any]) -> dict[str, Any]:
    """Full Toolbox response envelope wrapping :func:`fake_repair` under ``document``."""
    return {
        "status": "succeeded",
        "capability": "document.text.repair_unicode@1",
        "provider": "docstruct-text",
        "document": fake_repair(request),
        "provenance": {
            "capability": "document.text.repair_unicode",
            "capability_version": 1,
            "provider": "docstruct-text",
            "provider_version": "1.0.0",
        },
        "artifacts": [],
    }


async def fake_repair_client(self: Any, request: dict[str, Any], *, use_remote_cache: bool = True) -> dict[str, Any]:
    """Drop-in for ``ToolboxUnicodeRepairClient.repair`` via ``monkeypatch.setattr``."""
    return fake_repair_envelope(request)


def evidence_for(elements: list[ManifestElement], *, language: str = "pt-BR") -> dict[str, Any]:
    """The ``document_evidence`` a live ``mode="detect"`` call would return.

    For tests of ``inspect_document_needs``/``detect_legacy_unicode_needs``,
    which (#1118) take ``unicode_repair_evidence`` as an explicit plain-data
    parameter rather than making their own Toolbox call.
    """
    request = build_request(elements, mode="detect", language=language)
    return fake_repair(request)["document_evidence"]
