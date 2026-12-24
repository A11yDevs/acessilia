"""The suite's stand-in answers what the Toolbox answers (#804 F1a, G02/G03).

``fixtures/structure_arrange/recorded.json`` holds synthetic requests and the
answers ``document.structure.arrange@1`` gave them over HTTP, at the Toolbox
revision the file names. The stand-in of ``structure_arrange_support`` must
give the same document, facts and routing, and the Core must accept the
recorded answers as they are.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from structure_arrange_support import fake_structure_arrange

from acessilia_core.manifest.toolbox_extractor import (
    SecondaryExtraction,
    ToolboxExtraction,
)
from acessilia_core.manifest.toolbox_structure_arrange import adopt_arrangement

RECORDED = json.loads(
    (Path(__file__).parent / "fixtures/structure_arrange/recorded.json").read_text("utf-8")
)
CASES = [pytest.param(case, id=case["name"]) for case in RECORDED["cases"]]
NOW = datetime(2026, 12, 23, tzinfo=UTC)


def _without_versions(answer: dict[str, Any]) -> dict[str, Any]:
    """The answer without what only the installed Toolbox can say."""
    binding = {
        key: value for key, value in answer["binding"].items()
        if key not in {"versions", "request_fingerprint"}
    }
    return {**answer, "binding": binding}


@pytest.mark.parametrize("case", CASES)
def test_the_stand_in_answers_what_the_toolbox_answered(case):
    assert _without_versions(fake_structure_arrange(case["request"])) == _without_versions(
        case["answer"]
    )


@pytest.mark.parametrize("case", CASES)
def test_the_core_accepts_the_recorded_answer(case, tmp_path):
    request, answer = case["request"], case["answer"]
    routing = request["page_routing"]
    document: dict[str, Any] = {"status": "succeeded", "document": request["structure"]}
    if routing is not None:
        document["fusion_evidence"] = {"pages": routing["page_evidence"]}
    extraction = ToolboxExtraction(
        document=document,
        started_at=NOW,
        completed_at=NOW,
        duration_ms=1,
        version="test",
        configuration={},
        secondary=None if routing is None else SecondaryExtraction(
            provider=routing["secondary_provider"],
            payload={"document": routing["secondary"]},
            data_dir=tmp_path,
            route_pages=True,
        ),
    )

    arranged = adopt_arrangement(extraction, request, {"document": answer})

    adopted = arranged.extraction.document["document"]
    assert adopted["pages"] == answer["document"]["pages"]
    assert adopted["elements"] == answer["document"]["elements"]
    assert [
        {
            "element_id": gap.element_id,
            "previous_level": gap.previous_level,
            "current_level": gap.current_level,
        }
        for gap in arranged.heading_gaps
    ] == answer["facts"]["heading_gaps"]
