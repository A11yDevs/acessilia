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

import toolbox_fingerprint_reference as independent

from acessilia_core.manifest import toolbox_fusion_candidate as fc

FIXTURES = Path(__file__).parent / "fixtures" / "fusion_candidate"

#: The Docstruct version the current Toolbox publishes in ``binding.versions``.
PUBLISHED_DOCSTRUCT_VERSION = "0.6.4"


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


def result_for(
    case: dict[str, Any],
    *,
    request: dict[str, Any],
    docstruct: str = PUBLISHED_DOCSTRUCT_VERSION,
) -> dict[str, Any]:
    versions = {"composition": fc.REVISION, "docstruct": docstruct}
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


def exchange_for(
    case: dict[str, Any], *, docstruct: str = PUBLISHED_DOCSTRUCT_VERSION
) -> tuple[dict[str, Any], bytes]:
    request = request_for(case)
    result = result_for(case, request=request, docstruct=docstruct)
    encoded = fc.canonical_json(result).encode("utf-8")
    return request, encoded


def extraction_envelope(case: dict[str, Any], side: str = "primary") -> dict[str, Any]:
    return {
        "status": "succeeded",
        "document": copy.deepcopy(case[side]["structure"]),
    }


def independent_exchange_for(case: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
    """Build the wire envelope with ``toolbox_fingerprint_reference`` (RV-02).

    Same shape as :func:`exchange_for`, but every digest and the final
    canonical encoding use the literal copy of the Toolbox's own
    ``canonical_json``/``fingerprint_bytes`` instead of
    ``acessilia_core.manifest.toolbox_fusion_candidate``'s. A divergence in
    Core's encoding or fingerprint formula would make this fail even though
    every self-referential fixture test still passed.
    """
    request = {
        "contract": fc.CONTRACT,
        "context": {
            "document_id": "fixture-document",
            "revision": "r1",
            "mode": case["mode"],
            "strategy": case["strategy"],
            "input_digest": independent.digest(
                {"primary": case["primary"], "secondary": case["secondary"]}
            ),
        },
        "primary": copy.deepcopy(case["primary"]),
        "secondary": copy.deepcopy(case["secondary"]),
    }
    sources = {
        "primary": {
            "provider": case["primary"]["provider"],
            "digest": independent.digest(case["primary"]["structure"]),
        },
        "secondary": (
            None
            if case["secondary"] is None
            else {
                "provider": case["secondary"]["provider"],
                "digest": independent.digest(case["secondary"]["structure"]),
            }
        ),
    }
    versions = {"composition": fc.REVISION, "docstruct": PUBLISHED_DOCSTRUCT_VERSION}
    result = {
        "contract": fc.CONTRACT,
        "binding": {
            "request_fingerprint": independent.digest(
                {"request": request, "versions": versions}
            ),
            "sources_digest": independent.digest(sources),
            "candidate_digest": independent.digest(case["expected_candidate"]),
            "versions": versions,
        },
        "mode": case["mode"],
        "sources": sources,
        "candidate": copy.deepcopy(case["expected_candidate"]),
    }
    encoded = independent.canonical_json(result, allow_nan=False).encode("utf-8")
    return request, encoded
