"""Testes para o ToolboxMathClient.

Usa resp HTTPX mockadas para validar URLs, parâmetros, timeout e parsing de erro.
"""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import jsonschema
import pytest

from acessilia_sdk.toolbox import ToolboxContractViolation, ToolboxTimeout
from acessilia_sdk.toolbox.clients.math import (
    ToolboxMathClient,
    conversion_text,
    recognized_formulas,
    verbalization_text,
)

FIXTURE_IMAGE = Path(__file__).parent / "fixtures" / "sample.pdf"
#: The published Toolbox schemas the SDK's result bindings are generated from.
TOOLBOX_SCHEMAS = (
    Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "toolbox-schemas"
)

# math.recognize@1 answers artifact/latex@1 for the chip models (pp-formulanet,
# rapid-latex-ocr): one expression, unlike docling-math's page listing.
SAMPLE_RECOGNIZE_RESPONSE = {
    "status": "succeeded",
    "capability": "math.recognize",
    "provider": "pp-formulanet",
    "document": {
        "latex": "E = mc^2",
        "confidence": 0.95,
        "page": 1,
        "bbox": [50, 50, 500, 100],
    },
    "provenance": {
        "duration_ms": 2500,
        "provider_version": "1.32.0",
    },
}

SAMPLE_CONVERT_RESPONSE = {
    "status": "succeeded",
    "capability": "math.convert",
    "provider": "math-speech",
    "document": {
        "latex": "E = mc^2",
        "mathml": '<math xmlns="http://www.w3.org/1998/Math/MathML" display="inline"><mrow><mi>E</mi><mo>=</mo><mi>m</mi><msup><mi>c</mi><mn>2</mn></msup></mrow></math>',
        "direction": "latex-to-mathml",
    },
    "provenance": {
        "duration_ms": 50,
        "provider_version": "1.0.0",
    },
}

SAMPLE_VERBALIZE_RESPONSE = {
    "status": "succeeded",
    "capability": "math.verbalize",
    "provider": "math-speech",
    "document": {
        "latex": "E = mc^2",
        "verbalized": "E igual a m c elevado a 2",
        "language": "pt-BR",
    },
    "provenance": {
        "duration_ms": 30,
        "provider_version": "1.0.0",
    },
}


@pytest.fixture
def client() -> ToolboxMathClient:
    return ToolboxMathClient(
        base_url="http://localhost:8002",
        provider="pp-formulanet",
        timeout_seconds=30,
    )


# ---------------------------------------------------------------------------
# recognize
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_recognize_direct_upload(respx_mock, client):
    route = respx_mock.post(
        "http://localhost:8002/v1/capabilities/math.recognize:execute"
    )
    route.return_value = httpx.Response(200, json=SAMPLE_RECOGNIZE_RESPONSE)

    result = await client.recognize(file_path=FIXTURE_IMAGE)

    assert result["status"] == "succeeded"
    assert result["document"]["latex"] == "E = mc^2"
    assert recognized_formulas(result["document"]) == [
        SAMPLE_RECOGNIZE_RESPONSE["document"]
    ]


def test_recognize_fixture_matches_the_published_v1_schema() -> None:
    """math.recognize@1 answers artifact/latex@1; the fixture cannot drift from it."""
    schema = json.loads((TOOLBOX_SCHEMAS / "latex@1.json").read_text(encoding="utf-8"))

    jsonschema.Draft7Validator(schema).validate(SAMPLE_RECOGNIZE_RESPONSE["document"])


@pytest.mark.asyncio
async def test_recognize_by_artifact_id(respx_mock, client):
    route = respx_mock.post(
        "http://localhost:8002/v1/capabilities/math.recognize:execute"
    )
    route.return_value = httpx.Response(200, json=SAMPLE_RECOGNIZE_RESPONSE)

    result = await client.recognize(artifact_id="sha256:abc123")

    assert result["status"] == "succeeded"


@pytest.mark.asyncio
async def test_recognize_raises_on_no_input(client):
    with pytest.raises(ValueError, match="file_path ou artifact_id"):
        await client.recognize()


@pytest.mark.asyncio
async def test_recognize_timeout(respx_mock, client):
    respx_mock.post(
        "http://localhost:8002/v1/capabilities/math.recognize:execute"
    ).side_effect = httpx.TimeoutException("timeout")

    with pytest.raises(ToolboxTimeout):
        await client.recognize(file_path=FIXTURE_IMAGE)


# ---------------------------------------------------------------------------
# convert
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_convert_latex_to_mathml(respx_mock, client):
    route = respx_mock.post(
        "http://localhost:8002/v1/capabilities/math.convert:execute"
    )
    route.return_value = httpx.Response(200, json=SAMPLE_CONVERT_RESPONSE)

    result = await client.convert("E = mc^2", direction="latex-to-mathml")

    assert result["status"] == "succeeded"
    assert result["document"]["direction"] == "latex-to-mathml"
    assert "<math " in result["document"]["mathml"]


@pytest.mark.asyncio
async def test_convert_sends_multipart_form(respx_mock, client):
    """Provider, parameters and LaTeX use the REST multipart contract."""
    route = respx_mock.post(
        "http://localhost:8002/v1/capabilities/math.convert:execute"
    )
    route.return_value = httpx.Response(200, json=SAMPLE_CONVERT_RESPONSE)

    await client.convert("E = mc^2", direction="latex-to-mathml")

    request = route.calls.last.request
    assert request.url.query == b""
    assert b"math-speech" in request.content
    assert b'name="version"\r\n\r\n2' in request.content
    assert b"latex-to-mathml" in request.content
    assert b"formula.tex" in request.content
    assert b"E = mc^2" in request.content


@pytest.mark.asyncio
async def test_convert_sends_content_type_header(respx_mock):
    client = ToolboxMathClient(
        base_url="http://localhost:8002",
        api_key="test-key",
    )

    route = respx_mock.post(
        "http://localhost:8002/v1/capabilities/math.convert:execute"
    )
    route.return_value = httpx.Response(200, json=SAMPLE_CONVERT_RESPONSE)

    await client.convert("E = mc^2")

    assert route.calls.last.request.headers["Content-Type"].startswith(
        "multipart/form-data;"
    )
    assert b"Content-Type: text/plain" in route.calls.last.request.content


# ---------------------------------------------------------------------------
# verbalize
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_verbalize_latex(respx_mock, client):
    route = respx_mock.post(
        "http://localhost:8002/v1/capabilities/math.verbalize:execute"
    )
    route.return_value = httpx.Response(200, json=SAMPLE_VERBALIZE_RESPONSE)

    result = await client.verbalize("E = mc^2")

    assert result["status"] == "succeeded"
    assert result["document"]["verbalized"] == "E igual a m c elevado a 2"
    assert result["document"]["language"] == "pt-BR"


@pytest.mark.asyncio
async def test_verbalize_sends_multipart_form(respx_mock, client):
    """Provider, language and LaTeX use the REST multipart contract."""
    route = respx_mock.post(
        "http://localhost:8002/v1/capabilities/math.verbalize:execute"
    )
    route.return_value = httpx.Response(200, json=SAMPLE_VERBALIZE_RESPONSE)

    await client.verbalize("E = mc^2", language="pt-BR")

    request = route.calls.last.request
    assert request.url.query == b""
    assert b"math-speech" in request.content
    assert b'name="version"\r\n\r\n2' in request.content
    assert b"pt-BR" in request.content
    assert b"formula.tex" in request.content
    assert b"E = mc^2" in request.content


@pytest.mark.asyncio
async def test_verbalize_sends_content_type_header(respx_mock):
    client = ToolboxMathClient(
        base_url="http://localhost:8002",
        api_key="test-key",
    )

    route = respx_mock.post(
        "http://localhost:8002/v1/capabilities/math.verbalize:execute"
    )
    route.return_value = httpx.Response(200, json=SAMPLE_VERBALIZE_RESPONSE)

    await client.verbalize("E = mc^2")

    assert route.calls.last.request.headers["Content-Type"].startswith(
        "multipart/form-data;"
    )
    assert b"Content-Type: text/plain" in route.calls.last.request.content


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_health_returns_status(respx_mock, client):
    route = respx_mock.get("http://localhost:8002/v1/health")
    route.return_value = httpx.Response(200, json={"status": "ok"})

    result = await client.health()
    assert result["status"] == "ok"


# ---------------------------------------------------------------------------
# Auth headers
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_auth_header_is_sent_when_configured(respx_mock):
    client = ToolboxMathClient(
        base_url="http://localhost:8002",
        api_key="secret-key",
    )

    route = respx_mock.post(
        "http://localhost:8002/v1/capabilities/math.recognize:execute"
    )
    route.return_value = httpx.Response(200, json=SAMPLE_RECOGNIZE_RESPONSE)

    await client.recognize(file_path=FIXTURE_IMAGE)

    assert route.calls.last.request.headers["Authorization"] == "Bearer secret-key"

# recognized_formulas: both math.recognize@1 document shapes as one list.
# The first and last two cases were the core's tests of the same function
# (now tests/test_toolbox_math_tools.py) before it moved here (#402).


def test_recognized_formulas_reads_one_latex_expression() -> None:
    """pp-formulanet and rapid-latex-ocr answer with one artifact/latex@1 expression."""
    document = {"latex": r"\frac{1}{2}", "confidence": 0.8, "bbox": [0, 0, 4, 2], "extra": 1}
    assert recognized_formulas(document) == [
        {"latex": r"\frac{1}{2}", "confidence": 0.8, "bbox": [0, 0, 4, 2]}
    ]


def test_recognized_formulas_reads_a_formula_list() -> None:
    """docling-math lists the formulas of a page; each entry is kept as it is."""
    formulas = [{"latex": "x^2", "confidence": 0.9, "page": 1, "bbox": [0, 0, 1, 1], "k": 2}]
    assert recognized_formulas({"formulas": formulas, "formula_count": 1}) == formulas


def test_the_formula_list_wins_over_a_top_level_expression() -> None:
    document = {"formulas": [{"latex": "a"}], "latex": "b"}
    assert recognized_formulas(document) == [{"latex": "a"}]


def test_recognized_formulas_without_latex_is_empty() -> None:
    assert recognized_formulas({"latex": "  "}) == []
    assert recognized_formulas({"formulas": [], "formula_count": 0}) == []
    assert recognized_formulas(None) == []


def test_listed_entries_without_latex_are_left_out() -> None:
    """Both shapes apply the same rule: no LaTeX, no formula."""
    document = {"formulas": [{"latex": "  "}, {"page": 1}, "x", {"latex": "y^2", "page": 2}]}
    assert recognized_formulas(document) == [{"latex": "y^2", "page": 2}]


def test_math_registry_pins_v2_for_convert_and_verbalize_and_keeps_recognize_v1() -> None:
    """#1112: math.convert and math.verbalize require contract v2; math.recognize stays v1."""
    from acessilia_sdk.toolbox.capabilities import TOOLBOX_CAPABILITIES

    assert TOOLBOX_CAPABILITIES["math.convert"].contract_version == 2
    assert TOOLBOX_CAPABILITIES["math.convert"].output_schema == "mathml@1"
    assert TOOLBOX_CAPABILITIES["math.verbalize"].contract_version == 2
    assert TOOLBOX_CAPABILITIES["math.verbalize"].output_schema == "verbalized@1"
    assert TOOLBOX_CAPABILITIES["math.recognize"].contract_version == 1
    assert TOOLBOX_CAPABILITIES["pdf.render"].contract_version == 2


# conversion_text / verbalization_text: the answers the formula alias and the core
# both read, kept here so neither owns the reading (#1136).


@pytest.mark.parametrize(
    ("document", "direction", "expected"),
    [
        ({"mathml": "<math/>", "latex": "x"}, "latex-to-mathml", "<math/>"),
        ({"mathml": "<math/>", "latex": "x"}, "mathml-to-latex", "x"),
        ({"mathml": "<math/>"}, "mathml-to-latex", ""),
        ({}, "latex-to-mathml", ""),
    ],
)
def test_conversion_text_reads_the_side_of_its_direction(document, direction, expected) -> None:
    assert conversion_text({"document": document}, direction) == expected


@pytest.mark.parametrize(
    "envelope",
    [{}, {"document": None}, {"document": []}, {"document": {"mathml": None}}, {"document": {"mathml": 5}}],
)
def test_conversion_text_refuses_an_answer_outside_the_contract(envelope) -> None:
    """Not a formula without that text: a broken answer is reported as one."""
    with pytest.raises(ToolboxContractViolation):
        conversion_text(envelope)


def test_conversion_text_refuses_an_unknown_direction() -> None:
    with pytest.raises(ValueError, match="direction"):
        conversion_text({"document": {"mathml": "x"}}, "sideways")


def test_verbalization_text_reads_the_spoken_text() -> None:
    assert verbalization_text({"document": {"verbalized": "x ao quadrado"}}) == "x ao quadrado"


@pytest.mark.parametrize(
    "envelope", [{}, {"document": None}, {"document": {"verbalized": None}}, {"document": {"verbalized": ["x"]}}]
)
def test_verbalization_text_refuses_an_answer_outside_the_contract(envelope) -> None:
    with pytest.raises(ToolboxContractViolation):
        verbalization_text(envelope)
