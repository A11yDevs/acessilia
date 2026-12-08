"""Helpers for the published ``fusion-candidate@1`` fixtures (Toolbox PR #266).

The fixtures are copied unchanged from
``A11yDevs/acessilia-toolbox`` at
``27919d2b7178442fe04b4fb8df1f1887a52767fc`` (see the fixture README). The
helpers here only reproduce the envelope around the fixture's authoritative
``expected_candidate``; they do not reimplement the composition.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from acessilia_core.manifest import toolbox_fusion_candidate as fc

FIXTURES = Path(__file__).parent / "fixtures" / "fusion_candidate"


def load_positive() -> list[dict[str, Any]]:
    return json.loads((FIXTURES / "positive.json").read_text())["cases"]


def load_negative() -> list[dict[str, Any]]:
    return json.loads((FIXTURES / "negative.json").read_text())["cases"]


def case(name: str) -> dict[str, Any]:
    return next(case for case in load_positive() if case["name"] == name)


def request_for(case: dict[str, Any]) -> dict[str, Any]:
    return {
        "contract": fc.CONTRACT,
        "context": {
            "document_id": "fixture-document",
            "revision": "r1",
            "mode": case["mode"],
            "strategy": case["strategy"],
            "input_digest": fc.digest(
                {"primary": case["primary"], "secondary": case["secondary"]}
            ),
        },
        "primary": copy.deepcopy(case["primary"]),
        "secondary": copy.deepcopy(case["secondary"]),
    }


def _sources(case: dict[str, Any]) -> dict[str, Any]:
    return {
        "primary": {
            "provider": case["primary"]["provider"],
            "digest": fc.digest(case["primary"]["structure"]),
        },
        "secondary": (
            None
            if case["secondary"] is None
            else {
                "provider": case["secondary"]["provider"],
                "digest": fc.digest(case["secondary"]["structure"]),
            }
        ),
    }


def result_for(case: dict[str, Any], *, request: dict[str, Any]) -> dict[str, Any]:
    versions = {"composition": fc.REVISION, "docstruct": fc.DOCSTRUCT_VERSION}
    return {
        "contract": fc.CONTRACT,
        "binding": {
            "request_fingerprint": fc.digest({"request": request, "versions": versions}),
            "sources_digest": fc.digest(_sources(case)),
            "candidate_digest": fc.digest(case["expected_candidate"]),
            "versions": versions,
        },
        "mode": case["mode"],
        "sources": _sources(case),
        "candidate": copy.deepcopy(case["expected_candidate"]),
    }


def exchange_for(case: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
    request = request_for(case)
    result = result_for(case, request=request)
    encoded = fc.canonical_json(result).encode("utf-8")
    return request, encoded


def extraction_envelope(case: dict[str, Any], side: str = "primary") -> dict[str, Any]:
    return {
        "status": "succeeded",
        "document": copy.deepcopy(case[side]["structure"]),
    }
