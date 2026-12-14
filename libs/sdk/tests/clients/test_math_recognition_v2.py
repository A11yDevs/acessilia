"""The ``math.recognize@2`` success fixture and the contract edges around it (#1215).

``libs/sdk/tests/fixtures/math_recognition_v2.json`` holds published
``artifact/math-recognition-result@2`` answers: a recognized region with its
ranked candidates, equation number, echoed target and provenance; the same
answer served from the cache; and the explicit ``legitimate_absence``. The edge
cases are built from the recognized document by mutation, so each refusal is
tied to exactly one field and an empty or malformed answer can never be read as
"no formula".
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from acessilia_sdk.toolbox import ToolboxProviderOutputInvalid
from acessilia_sdk.toolbox.clients.math import (
    RECOGNIZE_LEGITIMATE_ABSENCE,
    RECOGNIZE_OUTCOMES,
    RECOGNIZE_RECOGNIZED,
    ToolboxMathClient,
    recognition_document,
    recognition_payload,
)

FIXTURE = json.loads(
    (Path(__file__).parent.parent / "fixtures" / "math_recognition_v2.json").read_text(
        encoding="utf-8"
    )
)
RECOGNIZED = FIXTURE["recognized"]
FROM_CACHE = FIXTURE["recognized_from_cache"]
ABSENT = FIXTURE["legitimate_absence"]

_DELETE = object()


def _document(envelope: dict[str, Any]) -> dict[str, Any]:
    return envelope["document"]


def _mutated(path: tuple[Any, ...], value: Any = _DELETE) -> dict[str, Any]:
    """The recognized document with one field replaced (or removed)."""
    document = copy.deepcopy(_document(RECOGNIZED))
    target = document
    for part in path[:-1]:
        target = target[part]
    if value is _DELETE:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return document


# --- the success fixture -----------------------------------------------------


def test_the_fixture_covers_every_published_outcome() -> None:
    outcomes = {_document(envelope)["outcome"] for envelope in FIXTURE.values()}
    assert outcomes == RECOGNIZE_OUTCOMES


def test_the_recognized_fixture_is_a_published_result() -> None:
    result = recognition_document(RECOGNIZED)

    assert result.outcome == RECOGNIZE_RECOGNIZED
    assert result.recognized is True
    assert [
        (c.latex, c.confidence, c.text_layer_agreement) for c in result.candidates
    ] == [
        ("E = mc^2", 0.97, 0.91),
        ("E = m c^{2}", 0.71, 0.84),
    ]
    assert result.equation_number == {"label": "1", "stripped_latex": "E = mc^2"}
    assert result.target is not None
    assert result.target["page"] == 3
    assert result.target["bbox"] == [100.0, 200.0, 300.0, 240.0]
    assert result.provenance.capability == "math.recognize"
    assert result.provenance.capability_version == 2
    assert result.provenance.provider == "rapid-latex-ocr"
    assert result.provenance.cache_hit is False
    assert result.provenance.recognition_mode == "remote_ocr"


def test_the_cached_fixture_names_the_stored_document() -> None:
    """A cache hit reports no target, no scores and the cache provenance."""
    result = recognition_document(FROM_CACHE)

    assert result.outcome == RECOGNIZE_RECOGNIZED
    assert result.target is None
    assert result.candidates[0].confidence is None
    assert result.candidates[0].text_layer_agreement is None
    assert result.provenance.cache_hit is True
    assert result.provenance.recognition_mode == "cache_only"


def test_legitimate_absence_is_the_explicit_empty_result() -> None:
    result = recognition_document(ABSENT)

    assert result.outcome == RECOGNIZE_LEGITIMATE_ABSENCE
    assert result.recognized is False
    assert result.candidates == ()
    assert result.equation_number == {"label": "", "stripped_latex": ""}


@pytest.mark.asyncio
async def test_the_client_reads_the_recognized_fixture(respx_mock) -> None:
    client = ToolboxMathClient(
        base_url="http://localhost:8002", recognize_v2_provider="rapid-latex-ocr"
    )
    try:
        respx_mock.post(
            "http://localhost:8002/v1/capabilities/math.recognize:execute"
        ).return_value = httpx.Response(200, json=RECOGNIZED)

        result = await client.recognize_v2_result(artifact_id="sha256:abc123")

        assert result.outcome == RECOGNIZE_RECOGNIZED
        assert result.candidates[0].latex == "E = mc^2"
        assert result.provenance.provider == "rapid-latex-ocr"
    finally:
        await client.close()


# --- the edges ---------------------------------------------------------------

OUTSIDE_THE_CONTRACT = [
    pytest.param(_mutated(("candidates",), []), id="recognized-without-candidate"),
    pytest.param(
        _mutated(("candidates", 0, "confidence"), 1.2), id="confidence-above-one"
    ),
    pytest.param(
        _mutated(("candidates", 0, "text_layer_agreement"), -0.1),
        id="agreement-below-zero",
    ),
    pytest.param(
        _mutated(("candidates", 0, "confidence"), "0.9"),
        id="confidence-not-a-number",
    ),
    pytest.param(
        _mutated(("candidates", 0, "confidence"), True),
        id="confidence-is-a-boolean",
    ),
    pytest.param(_mutated(("candidates", 0, "latex"), "   "), id="candidate-without-latex"),
    pytest.param(_mutated(("candidates",), ["E = mc^2"]), id="candidate-not-an-object"),
    pytest.param(_mutated(("candidates",), _DELETE), id="no-candidates-list"),
    pytest.param(
        _mutated(("outcome",), RECOGNIZE_LEGITIMATE_ABSENCE),
        id="absence-with-candidates",
    ),
    pytest.param(
        {**_document(ABSENT), "equation_number": {"label": "2", "stripped_latex": "x"}},
        id="absence-with-equation-number",
    ),
    pytest.param(_mutated(("outcome",), "uncertain"), id="unknown-outcome"),
    pytest.param(_mutated(("contract",), "math-recognition@1"), id="wrong-contract"),
    pytest.param(
        _mutated(("provenance", "capability_version"), _DELETE),
        id="provenance-without-version",
    ),
    pytest.param(
        _mutated(("provenance", "capability"), "math.convert"),
        id="provenance-of-another-capability",
    ),
    pytest.param(
        _mutated(("provenance", "capability_version"), 1),
        id="provenance-of-version-one",
    ),
    pytest.param(
        _mutated(("provenance", "capability_version"), True),
        id="provenance-version-is-a-boolean",
    ),
    pytest.param(_mutated(("provenance",), _DELETE), id="no-provenance"),
    pytest.param(_mutated(("target",), "page 3"), id="target-not-an-object"),
    pytest.param({}, id="empty-document"),
]


@pytest.mark.parametrize("document", OUTSIDE_THE_CONTRACT)
def test_the_reader_refuses_a_document_outside_the_contract(document) -> None:
    with pytest.raises(ToolboxProviderOutputInvalid):
        recognition_payload(document)


@pytest.mark.parametrize(
    "envelope", [{}, {"document": None}, {"document": []}, [], "answer"]
)
def test_the_reader_refuses_an_answer_without_a_document(envelope) -> None:
    with pytest.raises(ToolboxProviderOutputInvalid):
        recognition_document(envelope)
