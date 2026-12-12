"""``aep.yml`` is well formed and stays in step with the G01 documents.

``aep.yml`` carries the checkable rules of ``docs/aep/G01-01.md`` to
``G01-05.md`` (the G01 gate documents under AEP-0002, Core #735). This guard
keeps the machine-readable copy and the prose copy from drifting: every rule id
in the YAML must be cited by at least one of the documents, the counting rules
must keep the ratified distinction between materialized cells and logical grid
cells, a transport limit must not claim a processing dimension, and a
provisional value must say what it is pending on.

It validates the file's internal contract only. The capability manifest and its
schema remain the source of truth for any published limit (ADR-0004,
constitution P7).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
AEP_FILE = REPO_ROOT / "aep.yml"
DOCS_DIR = REPO_ROOT / "docs" / "aep"

RULE_ID = re.compile(r"^[A-Z]{2}-\d{2}$")
RULE_SECTIONS = ("cell_counting", "limits", "cascade", "visibility", "measurement")
LIMIT_KINDS = frozenset({"transport", "structural", "processing"})


@pytest.fixture(scope="module")
def aep() -> dict[str, Any]:
    return yaml.safe_load(AEP_FILE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def documents() -> str:
    return "\n".join(
        path.read_text(encoding="utf-8") for path in sorted(DOCS_DIR.glob("G01-*.md"))
    )


def _rules(aep: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        rule
        for section in RULE_SECTIONS
        for rule in aep["constraints"][section]["rules"]
    ]


def test_schema_and_documents_exist(aep: dict[str, Any]) -> None:
    assert aep["schema"] == "aep-constraints@1"
    assert aep["gate"] == "G01"
    assert aep["aep"] == "AEP-0002"
    assert aep["documents"], "no documents listed"
    for name in aep["documents"]:
        assert (REPO_ROOT / name).is_file(), name


def test_every_rule_is_complete_and_unique(aep: dict[str, Any]) -> None:
    ids = [rule["id"] for rule in _rules(aep)]
    assert len(ids) == len(set(ids)), "duplicate rule id"
    for rule in _rules(aep):
        assert RULE_ID.match(rule["id"]), rule["id"]
        assert rule.get("rule") or rule.get("name"), rule["id"]
        assert rule.get("source"), rule["id"]


def test_every_rule_is_cited_by_a_document(aep: dict[str, Any], documents: str) -> None:
    missing = [rule["id"] for rule in _rules(aep) if rule["id"] not in documents]
    assert not missing, f"rules not cited by any G01 document: {missing}"


def test_limit_kinds_are_present_and_separated(aep: dict[str, Any]) -> None:
    limits = [rule for rule in aep["constraints"]["limits"]["rules"] if "kind" in rule]
    kinds = {limit["kind"] for limit in limits}
    assert kinds == LIMIT_KINDS
    for limit in limits:
        assert limit["dimension"], limit["id"]
        assert limit["scope"], limit["id"]
        if limit["kind"] == "transport":
            assert limit["dimension"] == "bytes", limit["id"]
        if limit["kind"] == "processing":
            assert limit["dimension"] != "bytes", limit["id"]
    assert set(aep["constraints"]["limits"]["kinds"]) == LIMIT_KINDS


def test_a_provisional_limit_declares_what_it_awaits(aep: dict[str, Any]) -> None:
    processing = [
        rule
        for rule in aep["constraints"]["limits"]["rules"]
        if rule.get("kind") == "processing" and "value" in rule
    ]
    assert processing, "no processing limit with a value"
    for limit in processing:
        if limit.get("provisional"):
            assert limit.get("pending"), limit["id"]


def test_materialized_cells_exclude_span_positions(aep: dict[str, Any]) -> None:
    counting = aep["constraints"]["cell_counting"]
    materialized = counting["materialized_cell"]
    grid = counting["logical_grid_cell"]
    assert "span_implied_grid_position" in materialized["excludes"]
    assert "virtual_rows_from_trailing_rowspan" in materialized["excludes"]
    assert grid["never_counted_as"] == "materialized_cell"
    assert grid["never_charged_to"] == "execution_budget"
    assert "virtual_rows_from_trailing_rowspan" in grid["includes"]
    assert not set(materialized["includes"]) & set(grid["includes"])


def test_cascade_is_overlap_only_and_every_category_has_a_recorded_owner(
    aep: dict[str, Any],
) -> None:
    cascade = aep["constraints"]["cascade"]
    assert cascade["overlap"] == "overlap-only"
    for key, entry in cascade["ownership"].items():
        if entry.get("status") == "OPEN":
            assert "owner" in entry, key
        else:
            assert entry.get("owner"), key
    visual = cascade["ownership"]["visual_ownership"]
    assert visual["owner"] == "A11yDevs/acessilia#1131"
    assert visual["reassigned_from"] == "A11yDevs/acessilia#1135"


def test_open_items_are_complete(aep: dict[str, Any]) -> None:
    items = aep["open_items"]
    assert items
    ids = [item["id"] for item in items]
    assert len(ids) == len(set(ids))
    for item in items:
        assert item["question"], item["id"]
        assert item["owner"], item["id"]
        assert item["source"], item["id"]
