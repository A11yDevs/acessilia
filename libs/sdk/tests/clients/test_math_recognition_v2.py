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

import asyncio
import copy
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from acessilia_sdk.toolbox import (
    PROVIDER_DEFAULTS,
    ToolboxClientConfig,
    ToolboxProviderOutputInvalid,
    make_client,
)
from acessilia_sdk.toolbox.clients.math import (
    RECOGNIZE_LEGITIMATE_ABSENCE,
    RECOGNIZE_MAX_CANDIDATES,
    RECOGNIZE_OUTCOMES,
    RECOGNIZE_RECOGNITION_MODES,
    RECOGNIZE_RECOGNIZED,
    RecognitionProvenance,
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
BOUNDARIES = FIXTURE["recognized_at_score_boundaries"]
ABSENT = FIXTURE["legitimate_absence"]

# The closed objects of the published artifact/math-recognition-result@2
# schema; a fixture or a mutation adding a key is outside the contract.
DOCUMENT_FIELDS = {
    "contract",
    "outcome",
    "target",
    "candidates",
    "equation_number",
    "provenance",
}
CANDIDATE_FIELDS = {"latex", "confidence", "text_layer_agreement"}
EQUATION_NUMBER_FIELDS = {"label", "stripped_latex"}
PROVENANCE_FIELDS = {
    "capability",
    "capability_version",
    "provider",
    "provider_version",
    "docstruct_version",
    "cache_hit",
    "recognition_mode",
}
TARGET_FIELDS = {
    "document_id",
    "revision",
    "page",
    "bbox",
    "media_type",
    "scale",
    "input_digest",
}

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


def _extended(path: tuple[Any, ...], key: str, value: Any) -> dict[str, Any]:
    """The recognized document with one extra field added below ``path``."""
    document = copy.deepcopy(_document(RECOGNIZED))
    target = document
    for part in path:
        target = target[part]
    target[key] = value
    return document


def _with_candidates(count: int) -> dict[str, Any]:
    """The recognized document repeated to exactly ``count`` candidates."""
    document = copy.deepcopy(_document(RECOGNIZED))
    document["candidates"] = [
        copy.deepcopy(document["candidates"][0]) for _ in range(count)
    ]
    return document


# --- the success fixture -----------------------------------------------------


def test_the_fixture_covers_every_published_outcome() -> None:
    outcomes = {_document(envelope)["outcome"] for envelope in FIXTURE.values()}
    assert outcomes == RECOGNIZE_OUTCOMES


@pytest.mark.parametrize("name", sorted(FIXTURE))
def test_every_fixture_answer_stays_within_the_published_schema(name: str) -> None:
    """The success fixtures satisfy the clauses the reader has to enforce."""
    document = _document(FIXTURE[name])

    assert set(document) <= DOCUMENT_FIELDS
    assert len(document["candidates"]) <= RECOGNIZE_MAX_CANDIDATES
    for candidate in document["candidates"]:
        assert set(candidate) == CANDIDATE_FIELDS
        for score in (candidate["confidence"], candidate["text_layer_agreement"]):
            assert score is None or 0 <= score <= 1
    assert set(document["equation_number"]) == EQUATION_NUMBER_FIELDS
    assert set(document["provenance"]) == PROVENANCE_FIELDS
    assert document["provenance"]["recognition_mode"] in RECOGNIZE_RECOGNITION_MODES
    if "target" in document:
        assert set(document["target"]) == TARGET_FIELDS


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
    assert result.target == {
        "document_id": "doc-1215",
        "revision": "rev-7",
        "page": 3,
        "bbox": [100.0, 200.0, 300.0, 240.0],
        "media_type": "image/png",
        "scale": 2.78,
        "input_digest": "sha256:" + "1" * 64,
    }
    assert result.provenance == RecognitionProvenance(
        capability="math.recognize",
        capability_version=2,
        provider="rapid-latex-ocr",
        provider_version="1.0.4",
        docstruct_version="0.6.2",
        cache_hit=False,
        recognition_mode="remote_ocr",
    )


def test_the_cached_fixture_names_the_stored_document() -> None:
    """A cache hit reports no target, no scores and the cache provenance."""
    result = recognition_document(FROM_CACHE)

    assert result.outcome == RECOGNIZE_RECOGNIZED
    assert result.target is None
    assert result.candidates[0].confidence is None
    assert result.candidates[0].text_layer_agreement is None
    assert result.provenance.cache_hit is True
    assert result.provenance.recognition_mode == "cache_only"


def test_the_fixture_locks_both_ends_of_the_score_range() -> None:
    result = recognition_document(BOUNDARIES)

    assert [
        (candidate.confidence, candidate.text_layer_agreement)
        for candidate in result.candidates
    ] == [(0.0, 1.0), (1.0, 0.0)]


def test_legitimate_absence_is_the_explicit_empty_result() -> None:
    result = recognition_document(ABSENT)

    assert result.outcome == RECOGNIZE_LEGITIMATE_ABSENCE
    assert result.recognized is False
    assert result.candidates == ()
    assert result.equation_number == {"label": "", "stripped_latex": ""}


V1_KEY = "toolbox_math_recognize_provider"
V2_KEY = "toolbox_math_recognize_v2_provider"


@pytest.mark.parametrize(
    ("providers", "option", "expected"),
    [
        ({V2_KEY: "configured"}, None, "configured"),
        ({}, None, PROVIDER_DEFAULTS[V2_KEY]),
        ({V2_KEY: ""}, None, PROVIDER_DEFAULTS[V2_KEY]),
        ({V2_KEY: "configured"}, "explicit", "explicit"),
        ({V1_KEY: "version-1", V2_KEY: "configured"}, None, "configured"),
        ({V1_KEY: "version-1"}, None, PROVIDER_DEFAULTS[V2_KEY]),
    ],
    ids=["set", "missing", "empty", "explicit-option", "both-keys", "only-version-1-key"],
)
@pytest.mark.asyncio
async def test_the_configured_provider_is_the_one_requested(
    respx_mock, providers, option, expected
) -> None:
    route = respx_mock.post("http://localhost:8002/v1/capabilities/math.recognize:execute")
    route.return_value = httpx.Response(200, json=RECOGNIZED)
    config = ToolboxClientConfig(endpoints="http://localhost:8002", providers=providers)
    client = make_client(ToolboxMathClient, config, recognize_v2_provider=option)
    try:
        await client.recognize_v2_result(artifact_id="sha256:abc123")
    finally:
        await client.close()

    form = parse_qs(route.calls.last.request.content.decode())
    assert (form["provider"], form["version"]) == ([expected], ["2"])


def test_the_version_2_key_does_not_move_the_version_1_provider() -> None:
    config = ToolboxClientConfig(
        endpoints="http://localhost:8002", providers={V2_KEY: "configured"}
    )

    client = make_client(ToolboxMathClient, config)

    assert client.provider == PROVIDER_DEFAULTS[V1_KEY]
    asyncio.run(client.close())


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
        _mutated(("candidates", 0, "confidence"), -0.1), id="confidence-below-zero"
    ),
    pytest.param(
        _mutated(("candidates", 0, "text_layer_agreement"), 1.1),
        id="agreement-above-one",
    ),
    pytest.param(
        _mutated(("candidates", 0, "confidence"), float("nan")),
        id="confidence-not-finite",
    ),
    pytest.param(
        _mutated(("candidates", 0, "text_layer_agreement"), float("inf")),
        id="agreement-not-finite",
    ),
    pytest.param(
        _mutated(("candidates", 0, "text_layer_agreement"), True),
        id="agreement-is-a-boolean",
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
    pytest.param(
        _extended(("candidates", 0), "rank", 1), id="candidate-with-extra-field"
    ),
    pytest.param(_with_candidates(17), id="seventeen-candidates"),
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
        _extended(("equation_number",), "tag", "1"),
        id="equation-number-with-extra-field",
    ),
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
    pytest.param(
        _mutated(("provenance", "recognition_mode"), "crop_only"),
        id="recognition-mode-of-the-caller",
    ),
    pytest.param(
        _mutated(("provenance", "recognition_mode"), "vlm_fallback"),
        id="recognition-mode-of-a-vision-fallback",
    ),
    pytest.param(
        _mutated(("provenance", "recognition_mode"), "remote"),
        id="unknown-recognition-mode",
    ),
    pytest.param(
        _extended(("provenance",), "duration_ms", 12), id="provenance-with-extra-field"
    ),
    pytest.param(_mutated(("target",), "page 3"), id="target-not-an-object"),
    pytest.param(_mutated(("target",), None), id="target-is-null"),
    pytest.param(
        _extended(("target",), "rotation", 0), id="target-with-extra-field"
    ),
    pytest.param({}, id="empty-document"),
    pytest.param(_extended((), "spans", []), id="root-with-extra-field"),
]


def test_the_reader_accepts_the_candidate_maximum_and_refuses_one_more() -> None:
    assert len(recognition_payload(_with_candidates(16)).candidates) == 16

    with pytest.raises(ToolboxProviderOutputInvalid):
        recognition_payload(_with_candidates(17))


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
