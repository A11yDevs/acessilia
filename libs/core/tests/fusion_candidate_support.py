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

import pytest
import toolbox_fingerprint_reference as independent

from acessilia_core.manifest import toolbox_fusion_candidate as fc
from acessilia_sdk.toolbox.clients import ToolboxFusionCandidateClient
from docstruct.fusion.payload import fuse_extraction_payloads


def refuse_writes(monkeypatch, prefix: str) -> list[str]:
    """Fail every ``Path.write_bytes`` to a file named ``prefix*``.

    Returns the fusion records written meanwhile, by name.
    """
    written: list[str] = []
    original = Path.write_bytes

    def write_bytes(self, data):
        if self.name.startswith(prefix):
            raise OSError(28, "No space left on device")
        if self.parent.name == "fusion":
            written.append(self.name)
        return original(self, data)

    monkeypatch.setattr(Path, "write_bytes", write_bytes)
    return written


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


def as_extraction(payload: dict[str, Any]) -> dict[str, Any]:
    """A test's loose blocks as the extraction envelope a provider answers.

    The contract accepts only manifest-shaped sources, so ids, labels, pages
    and membership are filled in; a zero-based ``page``, ``bbox`` and
    ``page_size`` become the manifest's fields.
    """
    pages: dict[int, dict[str, Any]] = {}
    elements = []
    for order, block in enumerate(payload["document"]["elements"], start=1):
        number = block.get("page_number") or block.get("page", 0) + 1
        identifier = f"e{order}"
        element = {
            "id": identifier,
            "type": block["type"],
            "raw_label": block["type"],
            "hierarchy_level": 0,
            "reading_order": order,
            "page_number": number,
            "text": block["text"],
        }
        if block.get("bbox"):
            left, top, right, bottom = (float(side) for side in block["bbox"])
            element["provenance"] = [{
                "page_number": number,
                "bbox": {"left": left, "top": top, "right": right, "bottom": bottom},
            }]
        elements.append(element)
        page = pages.setdefault(number, {"page_number": number, "element_ids": []})
        page["element_ids"].append(identifier)
        if block.get("page_size"):
            page["width"], page["height"] = (float(side) for side in block["page_size"])
    return {
        **payload,
        "document": {"pages": [pages[n] for n in sorted(pages)], "elements": elements},
    }


def candidate_result(request: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """The bound ``fusion-candidate@1`` result answering ``request`` with ``candidate``."""
    context = request["context"]
    item = {
        "mode": context["mode"],
        "primary": request["primary"],
        "secondary": request["secondary"],
        "expected_candidate": candidate,
    }
    return result_for(item, request=request)


def fake_fusion_candidate(request: dict[str, Any]) -> dict[str, Any]:
    """What ``docstruct-fusion`` answers: the fusion the Core used to compute.

    The provider composes with the same ``docstruct`` function, so the tests
    keep asserting on a real fusion (task 12D compared the two on the fixtures
    and on real documents). It is imported at module level on purpose: a test
    that forbids ``docstruct.fusion.payload.fuse_extraction_payloads`` to the
    Core still gets the Toolbox's answer.
    """
    primary, secondary = request["primary"], request["secondary"]
    fused = fuse_extraction_payloads(
        {"document": copy.deepcopy(primary["structure"])},
        {"document": copy.deepcopy(secondary["structure"])},
        primary_provider=primary["provider"],
        secondary_provider=secondary["provider"],
    )
    return candidate_result(request, {
        "status": "fused",
        "document": fused["document"],
        "fusion_stats": fused["fusion_stats"],
        "fusion_evidence": fused["fusion_evidence"],
    })


class FusionCandidateRecorder:
    """Answers ``document.fusion.candidate@1`` in process and keeps each request.

    ``evidence`` replaces the page evidence of the answer, for a test about
    what follows the fusion; ``error`` is raised instead of answering.
    """

    def __init__(
        self,
        *,
        evidence: list[dict[str, Any]] | None = None,
        error: BaseException | None = None,
    ) -> None:
        self.evidence = evidence
        self.error = error
        self.requests: list[dict[str, Any]] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> FusionCandidateRecorder:
        async def candidate(
            _client: Any, request: dict[str, Any], *, use_remote_cache: bool = True
        ) -> dict[str, Any]:
            self.requests.append(request)
            if self.error is not None:
                raise self.error
            document = fake_fusion_candidate(request)
            if self.evidence is not None:
                document = candidate_result(request, {
                    **document["candidate"],
                    "fusion_evidence": {"pages": copy.deepcopy(self.evidence)},
                })
            return {"status": "succeeded", "document": document}

        monkeypatch.setattr(ToolboxFusionCandidateClient, "candidate", candidate)
        return self


@pytest.fixture
def fusion_candidate(monkeypatch: pytest.MonkeyPatch) -> FusionCandidateRecorder:
    """The ``document.fusion.candidate@1`` stand-in, recording what the Core sent."""
    return FusionCandidateRecorder().install(monkeypatch)
