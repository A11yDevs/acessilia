"""The formula chain runs its steps in order and decides nothing (ADR-0017, #1131).

Offline: respx answers ``pdf.render@3``, the PNG download, ``math.recognize@2``,
``math.convert`` and ``math.verbalize`` the way the Toolbox does.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import json
import os
import subprocess
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from acessilia_sdk.operations import formula
from acessilia_sdk.operations.formula import (
    FormulaChain,
    FormulaText,
    Step,
    convert_formula,
    crop_formula_region,
    formula_chain,
    recognize_formula,
    speak_formula,
    verbalize_formula,
)
from acessilia_sdk.toolbox import (
    ToolboxContractViolation,
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
)
from acessilia_sdk.toolbox.clients.math import ToolboxMathClient
from acessilia_sdk.toolbox.clients.pdf import ToolboxPdfClient

BASE = "http://toolbox.test"
SOURCE_ID = "sha256:" + "a" * 64
PNG = b"\x89PNG\r\n\x1a\nformula-crop"
PNG_ID = "sha256:" + hashlib.sha256(PNG).hexdigest()


@dataclass(frozen=True)
class Box:
    left: float
    top: float
    right: float
    bottom: float
    coord_origin: str | None = "TOPLEFT"


BOX = Box(100, 200, 300, 240)


def _render_answer(clip: dict[str, float]) -> dict:
    return {
        "status": "succeeded",
        "capability": "pdf.render@3",
        "provider": "pymupdf-pdf",
        "document": {
            "artifact_id": PNG_ID,
            "media_type": "image/png",
            "size_bytes": len(PNG),
            "page_number": 3,
            "page_count": 5,
            "page_width": 595,
            "page_height": 842,
            "clip": clip,
            "scale": 2.78,
            "dpi": 200.0,
            "width_px": 556,
            "height_px": 111,
            "source_media_type": "application/pdf",
            "source_filename": "doc.pdf",
            "applied": True,
            "binding": {
                "request_fingerprint": "sha256:" + "0" * 64,
                "input_digest": "sha256:" + "1" * 64,
                "versions": {"composition": "1", "provider": "1.25.0"},
            },
        },
    }


def _succeeded(capability: str, document: dict) -> dict:
    return {"status": "succeeded", "capability": capability, "provider": "p", "document": document}


def _recognition(outcome: str = "recognized", candidates: list | None = None) -> dict:
    """A published ``artifact/math-recognition-result@2`` document."""
    return {
        "contract": "math-recognition@2",
        "outcome": outcome,
        "candidates": (
            candidates
            if candidates is not None
            else [
                {"latex": "E = mc^2", "confidence": 0.9, "text_layer_agreement": None},
                {"latex": "x^2", "confidence": 0.4, "text_layer_agreement": 0.2},
            ]
        ),
        "equation_number": {"label": "", "stripped_latex": ""},
        "provenance": {
            "capability": "math.recognize",
            "capability_version": 2,
            "provider": "rapid-latex-ocr",
            "provider_version": "1.0.4",
            "docstruct_version": "0.6.2",
            "cache_hit": False,
            "recognition_mode": "remote_ocr",
        },
    }


RECOGNIZED = _succeeded("math.recognize", _recognition())


def _raw_clip_origin(request: httpx.Request) -> str:
    """The origin the request declares inside ``raw_clip``.

    The execute envelope carries ``parameters`` as JSON, so the value is read
    from the same place ``_parameters`` reads it.
    """
    value = _raw_clip(request)
    return value["coord_origin"]


def _raw_clip(request: httpx.Request) -> dict:
    return _parameters(request)["raw_clip"]


def _parameters(request: httpx.Request) -> dict:
    body = request.content
    if b"Content-Disposition" in body:
        part = body.split(b'name="parameters"', 1)[1].split(b"\r\n\r\n", 1)[1]
        return json.loads(part.split(b"\r\n", 1)[0])
    return json.loads(parse_qs(body.decode())["parameters"][0])


@pytest.fixture
def pdf() -> ToolboxPdfClient:
    return ToolboxPdfClient(base_url=BASE, provider="pymupdf-pdf", timeout_seconds=5)


@pytest.fixture
def math() -> ToolboxMathClient:
    return ToolboxMathClient(
        base_url=BASE,
        provider="pp-formulanet",
        recognize_v2_provider="rapid-latex-ocr",
        transform_provider="math-speech",
        timeout_seconds=5,
    )


def _mock_render(respx_mock, clip=None):
    clip = clip or {"left": 100, "top": 200, "right": 300, "bottom": 240}
    route = respx_mock.post(f"{BASE}/v1/capabilities/pdf.render:execute").mock(
        return_value=httpx.Response(200, json=_render_answer(clip))
    )
    respx_mock.get(f"{BASE}/v1/artifacts/{PNG_ID}").mock(
        return_value=httpx.Response(200, content=PNG)
    )
    return route


def _mock_math(respx_mock, recognized=RECOGNIZED):
    routes = {}
    routes["recognize"] = respx_mock.post(f"{BASE}/v1/capabilities/math.recognize:execute").mock(
        return_value=httpx.Response(200, json=recognized)
    )
    routes["convert"] = respx_mock.post(f"{BASE}/v1/capabilities/math.convert:execute").mock(
        return_value=httpx.Response(
            200, json=_succeeded("math.convert", {"latex": "E = mc^2", "mathml": "<math/>"})
        )
    )
    routes["verbalize"] = respx_mock.post(f"{BASE}/v1/capabilities/math.verbalize:execute").mock(
        return_value=httpx.Response(
            200,
            json=_succeeded("math.verbalize", {"latex": "E = mc^2", "verbalized": "E igual a m c ao quadrado"}),
        )
    )
    return routes


# --- crop ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_crop_renders_the_box_at_200_dpi(respx_mock, pdf) -> None:
    route = _mock_render(respx_mock)

    crop = await crop_formula_region(pdf, None, page_number=3, box=BOX, artifact_id=SOURCE_ID)

    assert crop.image == PNG
    assert crop.clip == (100.0, 200.0, 300.0, 240.0)
    assert crop.reason is None
    assert crop.artifact_id == PNG_ID
    # The box travels raw: the Toolbox applies the best-effort crop (#1131).
    parameters = {
        "page_number": 3,
        "dpi": 200,
        "raw_clip": {
            "left": 100.0,
            "top": 200.0,
            "right": 300.0,
            "bottom": 240.0,
            "coord_origin": "TOPLEFT",
        },
        "clip_min_side": 4.0,
        "clip_policy": "best_effort",
    }
    assert _parameters(route.calls.last.request) == parameters
    assert crop.step == Step("pdf.render", "pymupdf-pdf", parameters)


@pytest.mark.asyncio
async def test_crop_keeps_a_bottom_left_box_for_the_toolbox_to_convert(respx_mock, pdf) -> None:
    route = _mock_render(respx_mock)

    await crop_formula_region(
        pdf, None, page_number=3, box=Box(100, 642, 300, 602, "BOTTOMLEFT"), artifact_id=SOURCE_ID
    )

    assert _raw_clip_origin(route.calls.last.request) == "BOTTOMLEFT"


@pytest.mark.parametrize(
    ("page_number", "box", "reason"),
    [
        (0, BOX, "no page"),
        (3, None, "no usable box"),
        (3, Box(float("nan"), 200, 300, 240), "no usable box"),
    ],
)
@pytest.mark.asyncio
async def test_no_crop_without_a_request_never_the_whole_page(
    respx_mock, pdf, page_number, box, reason
) -> None:
    route = _mock_render(respx_mock)

    crop = await crop_formula_region(pdf, None, page_number=page_number, box=box, artifact_id=SOURCE_ID)

    assert (crop.image, crop.reason, crop.step) == (None, reason, None)
    assert not route.called


@pytest.mark.asyncio
async def test_a_crop_thinner_than_the_minimum_side_is_no_crop(respx_mock, pdf) -> None:
    _mock_render(respx_mock, {"left": 100, "top": 200, "right": 300, "bottom": 203})

    crop = await crop_formula_region(pdf, None, page_number=3, box=BOX, artifact_id=SOURCE_ID)

    assert crop.image is None
    assert crop.reason == "crop too small"
    assert crop.clip == (100.0, 200.0, 300.0, 203.0)
    assert crop.step is not None


@pytest.mark.asyncio
async def test_a_render_failure_is_raised_not_turned_into_no_crop(respx_mock, pdf) -> None:
    respx_mock.post(f"{BASE}/v1/capabilities/pdf.render:execute").mock(
        return_value=httpx.Response(503, json={"detail": "down"})
    )

    with pytest.raises(ToolboxProviderUnavailable):
        await crop_formula_region(pdf, None, page_number=3, box=BOX, artifact_id=SOURCE_ID)


# --- recognize -------------------------------------------------------------


@pytest.mark.asyncio
async def test_recognize_sends_the_artifact_and_reads_the_published_document(
    respx_mock, math
) -> None:
    routes = _mock_math(respx_mock)

    found = await recognize_formula(math, artifact_id=PNG_ID, text_layer_hint="x2")

    request = routes["recognize"].calls.last.request
    # The rendered region is never downloaded and re-uploaded (#1131).
    assert b'artifact_id=' in request.content
    assert b"filename=\"formula" not in request.content
    assert b"version=2" in request.content
    assert _parameters(request) == {
        "separate_equation_number": True,
        "text_layer_hint": "x2",
    }
    [candidate] = found.recognition.candidates[:1]
    assert candidate.latex == "E = mc^2"
    assert candidate.confidence == 0.9
    assert found.recognition.outcome == "recognized"
    assert found.recognition.provenance.cache_hit is False
    assert found.step == Step(
        "math.recognize",
        "rapid-latex-ocr",
        {"text_layer_hint": "x2", "separate_equation_number": True},
    )


@pytest.mark.asyncio
async def test_recognize_uploads_bytes_only_when_it_holds_no_reference(respx_mock, math) -> None:
    routes = _mock_math(respx_mock)

    found = await recognize_formula(math, image=PNG)

    request = routes["recognize"].calls.last.request
    assert b'filename="formula.png"' in request.content
    assert PNG in request.content
    assert [c.latex for c in found.recognition.candidates] == ["E = mc^2", "x^2"]


@pytest.mark.asyncio
async def test_recognize_requires_a_reference_or_bytes(math) -> None:
    with pytest.raises(ValueError, match="artifact_id or an image"):
        await recognize_formula(math)


@pytest.mark.asyncio
async def test_legitimate_absence_is_a_success_with_no_candidate(respx_mock, math) -> None:
    """The provider stating that the region holds no formula is not an error."""
    _mock_math(
        respx_mock,
        _succeeded("math.recognize", _recognition("legitimate_absence", [])),
    )

    found = await recognize_formula(math, artifact_id=PNG_ID)

    assert found.recognition.outcome == "legitimate_absence"
    assert found.recognition.candidates == ()
    assert found.recognition.equation_number == {"label": "", "stripped_latex": ""}


@pytest.mark.parametrize(
    "document",
    [
        {"outcome": "recognized", "candidates": []},
        {
            "outcome": "recognized",
            "candidates": [{"latex": "", "confidence": None, "text_layer_agreement": None}],
        },
        {"outcome": "legitimate_absence", "candidates": [{"latex": "x"}]},
        {"outcome": "unclear", "candidates": []},
    ],
    ids=["no-candidate", "empty-latex", "absence-with-candidate", "unknown-outcome"],
)
@pytest.mark.asyncio
async def test_an_answer_outside_the_contract_is_invalid_provider_output(
    respx_mock, math, document
) -> None:
    """An empty LaTeX without the explicit signal is never read as an absence."""
    answer = _recognition()
    answer.update(document)
    _mock_math(respx_mock, _succeeded("math.recognize", answer))

    with pytest.raises(ToolboxProviderOutputInvalid):
        await recognize_formula(math, artifact_id=PNG_ID)


@pytest.mark.asyncio
async def test_a_cancelled_recognition_is_terminal(respx_mock, math) -> None:
    respx_mock.post(f"{BASE}/v1/capabilities/math.recognize:execute").mock(
        return_value=httpx.Response(
            409, json={"code": "operation_cancelled", "message": "cancelled"}
        )
    )

    with pytest.raises(ToolboxOperationCancelled):
        await recognize_formula(math, artifact_id=PNG_ID)


@pytest.mark.asyncio
async def test_a_refused_crop_raises_invalid_input(respx_mock, math) -> None:
    respx_mock.post(f"{BASE}/v1/capabilities/math.recognize:execute").mock(
        return_value=httpx.Response(400, json={"code": "invalid_input", "message": "not an image"})
    )

    with pytest.raises(ToolboxInvalidInput):
        await recognize_formula(math, artifact_id=PNG_ID)


@pytest.mark.asyncio
async def test_the_temporary_crop_is_removed_even_when_recognition_fails(
    respx_mock, math, monkeypatch, tmp_path
) -> None:
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    respx_mock.post(f"{BASE}/v1/capabilities/math.recognize:execute").mock(
        return_value=httpx.Response(503, json={"detail": "down"})
    )

    with pytest.raises(ToolboxProviderUnavailable):
        await recognize_formula(math, image=PNG)
    assert list(tmp_path.iterdir()) == []


# --- speak -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_speak_converts_and_verbalizes_with_the_transform_provider(respx_mock, math) -> None:
    routes = _mock_math(respx_mock)

    speech = await speak_formula(math, "E = mc^2", language="en")

    assert speech.mathml == "<math/>"
    assert speech.verbalization == "E igual a m c ao quadrado"
    assert _parameters(routes["convert"].calls.last.request)["direction"] == "latex-to-mathml"
    assert b'name="language"\r\n\r\nen\r\n' in routes["verbalize"].calls.last.request.content
    assert [s.capability for s in speech.steps] == ["math.convert", "math.verbalize"]
    assert {s.provider for s in speech.steps} == {"math-speech"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("direction", "document", "expected"),
    [
        ("latex-to-mathml", {"latex": "x", "mathml": "<math/>"}, "<math/>"),
        ("mathml-to-latex", {"latex": "x^2", "mathml": "<math/>"}, "x^2"),
        ("latex-to-mathml", {"latex": "x"}, ""),
    ],
)
async def test_convert_reads_the_side_of_its_direction(
    respx_mock, math, direction, document, expected
) -> None:
    route = respx_mock.post(f"{BASE}/v1/capabilities/math.convert:execute").mock(
        return_value=httpx.Response(200, json=_succeeded("math.convert", document))
    )

    converted = await convert_formula(math, "x", direction=direction)

    assert converted == FormulaText(
        expected, Step("math.convert", "math-speech", {"direction": direction})
    )
    assert _parameters(route.calls.last.request)["direction"] == direction


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("capability", "document"),
    [
        ("convert", None),
        ("convert", []),
        ("convert", {"mathml": None}),
        ("convert", {"mathml": 5}),
        ("verbalize", None),
        ("verbalize", {"verbalized": ["a"]}),
    ],
)
async def test_an_answer_outside_the_contract_raises(respx_mock, math, capability, document) -> None:
    """Never a silent "": the caller decides what a broken answer means (P6)."""
    respx_mock.post(f"{BASE}/v1/capabilities/math.{capability}:execute").mock(
        return_value=httpx.Response(200, json=_succeeded(f"math.{capability}", document))
    )
    step = convert_formula if capability == "convert" else verbalize_formula

    with pytest.raises(ToolboxContractViolation, match=f"math.{capability}"):
        await step(math, "x")


@pytest.mark.asyncio
@pytest.mark.parametrize("document", [None, {"mathml": None}])
async def test_speak_raises_an_answer_outside_the_contract_and_stops(
    respx_mock, math, document
) -> None:
    routes = _mock_math(respx_mock)
    routes["convert"].mock(
        return_value=httpx.Response(200, json=_succeeded("math.convert", document))
    )

    with pytest.raises(ToolboxContractViolation):
        await speak_formula(math, "x")
    assert not routes["verbalize"].called


@pytest.mark.asyncio
async def test_an_unknown_direction_is_refused_before_any_request(respx_mock, math) -> None:
    route = respx_mock.post(f"{BASE}/v1/capabilities/math.convert:execute")

    with pytest.raises(ValueError, match="direction"):
        await convert_formula(math, "x", direction="latex-to-speech")
    assert not route.called


@pytest.mark.asyncio
async def test_an_envelope_without_a_document_raises(respx_mock, math) -> None:
    respx_mock.post(f"{BASE}/v1/capabilities/math.convert:execute").mock(
        return_value=httpx.Response(200, json={"status": "succeeded", "capability": "math.convert"})
    )

    with pytest.raises(ToolboxContractViolation):
        await convert_formula(math, "x")


@pytest.mark.asyncio
async def test_verbalize_reads_the_spoken_text(respx_mock, math) -> None:
    routes = _mock_math(respx_mock)

    spoken = await verbalize_formula(math, "E = mc^2")

    assert spoken == FormulaText(
        "E igual a m c ao quadrado", Step("math.verbalize", "math-speech", {"language": "pt-BR"})
    )
    assert not routes["convert"].called


@pytest.mark.asyncio
async def test_each_step_raises_a_refusal(respx_mock, math) -> None:
    for capability, step in (("convert", convert_formula), ("verbalize", verbalize_formula)):
        respx_mock.post(f"{BASE}/v1/capabilities/math.{capability}:execute").mock(
            return_value=httpx.Response(400, json={"code": "invalid_input", "message": "bad"})
        )
        with pytest.raises(ToolboxInvalidInput):
            await step(math, r"\frac{a}{")


# --- chain -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_chain_runs_every_step_in_order(respx_mock, pdf, math) -> None:
    _mock_render(respx_mock)
    _mock_math(respx_mock)

    chain = await formula_chain(pdf, math, None, page_number=3, box=BOX, artifact_id=SOURCE_ID)

    assert isinstance(chain, FormulaChain)
    assert chain.latex == "E = mc^2"
    assert chain.speech is not None and chain.speech.mathml == "<math/>"
    assert [s.capability for s in chain.steps] == [
        "pdf.render",
        "math.recognize",
        "math.convert",
        "math.verbalize",
    ]
    calls = [call.request.url.path for call in respx_mock.calls]
    assert calls == [
        "/v1/capabilities/pdf.render:execute",
        f"/v1/artifacts/{PNG_ID}",
        "/v1/capabilities/math.recognize:execute",
        "/v1/capabilities/math.convert:execute",
        "/v1/capabilities/math.verbalize:execute",
    ]


@pytest.mark.asyncio
async def test_the_chain_speaks_the_chosen_candidate(respx_mock, pdf, math) -> None:
    _mock_render(respx_mock)
    routes = _mock_math(respx_mock)

    chain = await formula_chain(
        pdf, math, None, page_number=3, box=BOX, artifact_id=SOURCE_ID, candidate=2
    )

    assert chain.latex == "x^2"
    assert b"x^2" in routes["convert"].calls.last.request.content


@pytest.mark.asyncio
async def test_the_chain_stops_without_a_crop_or_a_candidate(respx_mock, pdf, math) -> None:
    _mock_render(respx_mock)
    routes = _mock_math(respx_mock)

    no_crop = await formula_chain(pdf, math, None, page_number=3, box=None)
    third = await formula_chain(
        pdf, math, None, page_number=3, box=BOX, artifact_id=SOURCE_ID, candidate=3
    )

    assert (no_crop.latex, no_crop.recognition, no_crop.speech) == ("", None, None)
    assert no_crop.steps == ()
    assert third.latex == "" and third.speech is None
    assert [s.capability for s in third.steps] == ["pdf.render", "math.recognize"]
    assert routes["recognize"].call_count == 1
    assert not routes["convert"].called


@pytest.mark.asyncio
async def test_the_candidate_is_one_based(pdf, math) -> None:
    with pytest.raises(ValueError, match="1-based"):
        await formula_chain(pdf, math, None, page_number=3, box=BOX, candidate=0)


# --- deprecated alias (#1136) -----------------------------------------------

_ALIAS = "acessilia_sdk.operations.formula"


def _alias_warnings(caught) -> list[warnings.WarningMessage]:
    return [w for w in caught if str(w.message).startswith(_ALIAS)]


@pytest.mark.asyncio
async def test_each_function_of_the_alias_warns_its_caller_once(
    respx_mock, pdf, math
) -> None:
    """One ``DeprecationWarning`` per call, naming the function and the atomic
    client, attributed to the caller's file; the chain does not add one per step."""
    _mock_render(respx_mock)
    _mock_math(respx_mock)

    async def crop() -> None:
        await crop_formula_region(pdf, None, page_number=3, box=BOX, artifact_id=SOURCE_ID)

    async def recognize() -> None:
        await recognize_formula(math, artifact_id=SOURCE_ID)

    async def convert() -> None:
        await convert_formula(math, "E = mc^2")

    async def verbalize() -> None:
        await verbalize_formula(math, "E = mc^2")

    async def speak() -> None:
        await speak_formula(math, "E = mc^2")

    async def chain() -> None:
        await formula_chain(pdf, math, None, page_number=3, box=BOX, artifact_id=SOURCE_ID)

    for name, call, replacement in (
        ("crop_formula_region", crop, "ToolboxPdfClient.render"),
        ("recognize_formula", recognize, "ToolboxMathClient.recognize_v2_result"),
        ("convert_formula", convert, "ToolboxMathClient.convert, read with conversion_text"),
        ("verbalize_formula", verbalize, "ToolboxMathClient.verbalize, read with verbalization_text"),
        (
            "speak_formula",
            speak,
            "ToolboxMathClient.convert (read with conversion_text), "
            "then ToolboxMathClient.verbalize (read with verbalization_text)",
        ),
        (
            "formula_chain",
            chain,
            "ToolboxPdfClient.render, then ToolboxMathClient.recognize_v2_result, "
            "convert (read with conversion_text) and verbalize (read with verbalization_text)",
        ),
    ):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            await call()

        (warning,) = _alias_warnings(caught)
        assert warning.category is DeprecationWarning, name
        assert str(warning.message) == f"{_ALIAS}.{name} is deprecated; call {replacement}"
        assert warning.filename == __file__, name


def test_the_public_functions_keep_their_signatures() -> None:
    functions = {
        crop_formula_region: (
            "(pdf, source, *, page_number, box, artifact_id=None, dpi=200, "
            "min_side=4.0, use_remote_cache=None)"
        ),
        recognize_formula: (
            "(math, *, artifact_id=None, image=None, text_layer_hint=None, "
            "region_target=None, separate_equation_number=True, use_remote_cache=None)"
        ),
        convert_formula: (
            "(math, expression, *, direction='latex-to-mathml', use_remote_cache=None)"
        ),
        verbalize_formula: "(math, latex, *, language='pt-BR', use_remote_cache=None)",
        speak_formula: "(math, latex, *, language='pt-BR', use_remote_cache=None)",
        formula_chain: (
            "(pdf, math, source, *, page_number, box, artifact_id=None, candidate=1, "
            "dpi=200, min_side=4.0, language='pt-BR', text_layer_hint=None, "
            "use_remote_cache=None)"
        ),
    }
    for function, expected in functions.items():
        signature = inspect.signature(function)
        bare = signature.replace(
            parameters=[
                p.replace(annotation=inspect.Parameter.empty)
                for p in signature.parameters.values()
            ],
            return_annotation=inspect.Signature.empty,
        )
        assert inspect.iscoroutinefunction(function), function.__name__
        assert str(bare) == expected, function.__name__


def test_the_alias_imports_no_docstruct() -> None:
    tree = ast.parse(Path(formula.__file__).read_text(encoding="utf-8"))
    imported = {
        name
        for node in ast.walk(tree)
        for name in (
            [alias.name for alias in node.names]
            if isinstance(node, ast.Import)
            else [node.module or ""]
            if isinstance(node, ast.ImportFrom)
            else []
        )
    }

    assert imported, "the imports were read"
    assert not [name for name in imported if name.split(".")[0] == "docstruct"]


@pytest.mark.parametrize(
    ("origin", "top", "bottom"),
    [
        ("TOPLEFT", 10.0, 90.0),
        ("BOTTOMLEFT", 90.0, 10.0),
        ("UNKNOWN", 90.0, 10.0),
        ("UNKNOWN", 10.0, 90.0),
        (None, 5.0, 5.0),
        ("topleft", 1.0, 2.0),
    ],
)
def test_the_origin_rule_agrees_with_docstruct(origin, top, bottom) -> None:
    """The alias keeps docstruct's shared comparison without importing it."""
    from docstruct.geometry.boxes import is_bottom_left

    assert formula._is_bottom_left(origin, top, bottom) == is_bottom_left(
        origin, top, bottom
    )


def test_importing_the_alias_and_the_command_line_does_not_warn() -> None:
    """The warning belongs to a call: a script that only imports the module, or
    runs another command, sees nothing."""
    probe = (
        "import warnings\n"
        "with warnings.catch_warnings(record=True) as caught:\n"
        "    warnings.simplefilter('always')\n"
        "    import acessilia_sdk.cli, acessilia_sdk.operations.formula\n"
        f"print([str(w.message) for w in caught if {_ALIAS!r} in str(w.message)])\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PYTHONPATH": str(Path(formula.__file__).parents[2])},
    )

    assert result.stdout.strip() == "[]"
