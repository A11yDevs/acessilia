"""RV-01 guard: dual page routing must not let stale bootstrap facts survive.

``ToolboxManifestExtractor._fuse_dual_extractions`` (#804 F1a) may return a
``bootstrap_facts`` block the primary provider's response carried. Review
6225633444 on PR 1104 found that when ``apply_page_routes`` adopts the
secondary provider's elements for a page, that block still describes the
primary-only document: it was computed before routing replaced any element,
so it no longer correlates with the document actually being returned.

These tests exercise the real ``apply_page_routes`` (``docstruct.fusion.payload.route_pages``)
against small, controllable primary/secondary payloads, mirroring
``test_apply_page_routes_merges_routed_pages_unpaged_elements_and_summary``
in ``test_core_simplification_characterization.py``. ``fuse_extraction_payloads``
is monkeypatched so the result's ``fusion_evidence`` is exactly the page
routing decisions each test cares about, without needing a full docstruct
fusion computation unrelated to this guard.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from core_config_support import fusion_config, toolbox_config

import acessilia_core.pipeline.fusion as fusion_module
from acessilia_core.manifest.toolbox_bootstrap_facts import BOOTSTRAP_FACTS_KEY
from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor

_BOOTSTRAP_FACTS = {
    "version": 1,
    "structural_identity": {"ids_normalized": True, "algorithm_version": "docstruct-1"},
}


def _primary_result(*, with_bootstrap_facts: bool) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": "succeeded",
        "document": {
            "pages": [
                {"page_number": 1, "width": 600.0, "height": 800.0, "element_ids": ["p-1"]},
                {"page_number": 2, "width": 600.0, "height": 800.0, "element_ids": ["p-2"]},
            ],
            "elements": [
                {"id": "p-1", "type": "paragraph", "text": "P1", "page_number": 1, "reading_order": 1},
                {"id": "p-2", "type": "paragraph", "text": "P2 primary", "page_number": 2, "reading_order": 2},
            ],
            "summary": {"page_count": 2, "element_count": 2, "element_types": {"paragraph": 2}},
        },
    }
    if with_bootstrap_facts:
        result[BOOTSTRAP_FACTS_KEY] = _BOOTSTRAP_FACTS
    return result


def _secondary_result(*, page_2_elements: bool) -> dict[str, Any]:
    elements = (
        [{"id": "s-2", "type": "table", "text": "P2 secondary", "page_number": 2, "reading_order": 1}]
        if page_2_elements
        else []
    )
    pages = [{"page_number": 2, "width": 600.0, "height": 800.0, "element_ids": [e["id"] for e in elements]}]
    return {"status": "succeeded", "document": {"pages": pages, "elements": elements}}


def _fuse(monkeypatch, *, evidence: list[dict[str, Any]]) -> None:
    """Stand in for ``fuse_extraction_payloads``: only the routing decisions
    in ``evidence`` matter to this guard, not a real fusion computation.
    """

    def _fake(primary_res, secondary_res, *, primary_provider, secondary_provider, policy=None):
        return {
            "document": primary_res["document"],
            "fusion_stats": {},
            "fusion_evidence": {"pages": evidence},
        }

    monkeypatch.setattr(fusion_module, "fuse_extraction_payloads", _fake)


def test_fuse_dual_extractions_strips_stale_bootstrap_facts_when_a_page_is_routed(
    tmp_path: Path, monkeypatch
) -> None:
    _fuse(monkeypatch, evidence=[{"page_number": 2, "stats": {"route": "mineru"}}])
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.4")

    result = ToolboxManifestExtractor()._fuse_dual_extractions(
        _primary_result(with_bootstrap_facts=True),
        _secondary_result(page_2_elements=True),
        source_path=source,
        primary_provider="docling",
        secondary_provider="mineru",
        fusion_config=fusion_config(mode="dual", secondary_provider="mineru", apply_page_routes=True),
        toolbox_config=toolbox_config(use_artifact_store=False),
        data_dir=tmp_path,
    )

    assert result["fusion"]["status"] == "complete"
    assert [e["text"] for e in result["document"]["elements"]] == ["P1", "P2 secondary"]
    assert BOOTSTRAP_FACTS_KEY not in result, (
        "bootstrap_facts described the pre-routing primary document and must "
        "not survive a routing pass that actually replaced an element"
    )


def test_fuse_dual_extractions_keeps_bootstrap_facts_when_no_page_is_routed(
    tmp_path: Path, monkeypatch
) -> None:
    # The router prefers mineru for page 2, but the secondary has no element
    # there, so apply_page_routes keeps the primary unchanged (missing page).
    _fuse(monkeypatch, evidence=[{"page_number": 2, "stats": {"route": "mineru"}}])
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.4")

    result = ToolboxManifestExtractor()._fuse_dual_extractions(
        _primary_result(with_bootstrap_facts=True),
        _secondary_result(page_2_elements=False),
        source_path=source,
        primary_provider="docling",
        secondary_provider="mineru",
        fusion_config=fusion_config(mode="dual", secondary_provider="mineru", apply_page_routes=True),
        toolbox_config=toolbox_config(use_artifact_store=False),
        data_dir=tmp_path,
    )

    assert [e["text"] for e in result["document"]["elements"]] == ["P1", "P2 primary"]
    assert result[BOOTSTRAP_FACTS_KEY] == _BOOTSTRAP_FACTS, (
        "no element was actually replaced, so the primary's bootstrap_facts "
        "still describe this document and must be preserved"
    )


def test_fuse_dual_extractions_keeps_bootstrap_facts_when_routing_is_disabled(
    tmp_path: Path, monkeypatch
) -> None:
    _fuse(monkeypatch, evidence=[{"page_number": 2, "stats": {"route": "mineru"}}])
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.4")

    result = ToolboxManifestExtractor()._fuse_dual_extractions(
        _primary_result(with_bootstrap_facts=True),
        _secondary_result(page_2_elements=True),
        source_path=source,
        primary_provider="docling",
        secondary_provider="mineru",
        fusion_config=fusion_config(mode="dual", secondary_provider="mineru", apply_page_routes=False),
        toolbox_config=toolbox_config(use_artifact_store=False),
        data_dir=tmp_path,
    )

    assert result[BOOTSTRAP_FACTS_KEY] == _BOOTSTRAP_FACTS
