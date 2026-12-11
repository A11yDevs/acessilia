"""Tests for the core's Toolbox-backed math tools (libs/core/src/acessilia_core/toolbox/toolbox_math_tools.py).

Sync functions wrapping async calls via asyncio.run().
Uses respx for HTTP mocking.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest
import respx

from acessilia_core.toolbox import toolbox_math_tools
from acessilia_core.toolbox.toolbox_math_tools import (
    MathCapabilityUnavailable,
    toolbox_convert_latex,
    toolbox_recognize_formula,
    toolbox_verbalize_latex,
)
from acessilia_sdk.toolbox.errors import (
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
)
from backend.config.settings import settings
from tests.core_config_support import toolbox_config

TOOLBOX_URL = settings.toolbox_base_url.rstrip("/")

SAMPLE_MATH_CONVERT_RESPONSE = {
    "status": "succeeded",
    "capability": "math.convert",
    "provider": "math-speech",
    "document": {
        "latex": "E = mc^2",
        "mathml": "<math><mi>E</mi><mo>=</mo><mi>m</mi><msup><mi>c</mi><mn>2</mn></msup></math>",
        "direction": "latex-to-mathml",
    },
}

SAMPLE_MATH_VERBALIZE_RESPONSE = {
    "status": "succeeded",
    "capability": "math.verbalize",
    "provider": "math-speech",
    "document": {
        "latex": "E = mc^2",
        "verbalized": "E igual a m c elevado a 2",
        "language": "pt-BR",
    },
}


class TestMathTools:
    @respx.mock
    def test_convert_success(self):
        route = respx.post(
            f"{TOOLBOX_URL}/v1/capabilities/math.convert:execute"
        )
        route.return_value = httpx.Response(200, json=SAMPLE_MATH_CONVERT_RESPONSE)

        result = toolbox_convert_latex("E = mc^2", direction="latex-to-mathml", toolbox=toolbox_config())
        assert "<math>" in result

    @respx.mock
    def test_convert_back_to_latex_reads_the_latex(self):
        route = respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.convert:execute").mock(
            return_value=httpx.Response(200, json={
                **SAMPLE_MATH_CONVERT_RESPONSE,
                "document": {**SAMPLE_MATH_CONVERT_RESPONSE["document"], "direction": "mathml-to-latex"},
            })
        )

        assert toolbox_convert_latex("<math/>", direction="mathml-to-latex", toolbox=toolbox_config()) == "E = mc^2"
        assert b"mathml-to-latex" in route.calls.last.request.content

    @respx.mock
    @pytest.mark.parametrize(
        ("capability", "envelope"),
        [
            ("convert", {"document": None}),
            ("convert", {"document": []}),
            ("convert", {}),
            ("convert", {"document": {"mathml": None}}),
            ("convert", {"document": {"mathml": 5}}),
            ("verbalize", {"document": None}),
            ("verbalize", {"document": []}),
            ("verbalize", {}),
            ("verbalize", {"document": {"verbalized": None}}),
            ("verbalize", {"document": {"verbalized": ["x"]}}),
        ],
    )
    def test_an_answer_outside_the_contract_is_an_unavailable_capability(self, capability, envelope):
        """Not a formula without that text: the caller sees a broken provider (P6, #470 phase 3)."""
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.{capability}:execute").mock(
            return_value=httpx.Response(200, json={"status": "succeeded", **envelope})
        )
        call = toolbox_convert_latex if capability == "convert" else toolbox_verbalize_latex
        with pytest.raises(MathCapabilityUnavailable) as excinfo:
            call("x", toolbox=toolbox_config())
        assert excinfo.value.capability == f"math.{capability}"
        assert excinfo.value.reason == "ToolboxContractViolation"

    @respx.mock
    def test_convert_unavailable_is_explicit(self):
        """Toolbox unavailable → an error, never a silent local fallback (ADR-0007)."""
        respx.route().mock(side_effect=httpx.ConnectError("synthetic offline provider"))
        with pytest.raises(MathCapabilityUnavailable) as excinfo:
            toolbox_convert_latex("E = mc^2", toolbox=toolbox_config())
        assert excinfo.value.capability == "math.convert"
        assert excinfo.value.reason == "ToolboxProviderUnavailable"

    @respx.mock
    def test_convert_rejected_latex_is_empty(self):
        """Invalid input is a formula without MathML, not an outage."""
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.convert:execute").mock(
            return_value=httpx.Response(
                400, json={"code": "invalid_input", "message": "invalid_latex: MissingCloseBrace"}
            )
        )
        assert toolbox_convert_latex(r"\frac{a}{", toolbox=toolbox_config()) == ""

    @respx.mock
    def test_verbalize_success(self):
        route = respx.post(
            f"{TOOLBOX_URL}/v1/capabilities/math.verbalize:execute"
        )
        route.return_value = httpx.Response(200, json=SAMPLE_MATH_VERBALIZE_RESPONSE)

        result = toolbox_verbalize_latex("E = mc^2", language="pt-BR", toolbox=toolbox_config())
        assert "elevado" in result

    @respx.mock
    def test_verbalize_unavailable_is_explicit(self):
        respx.route().mock(side_effect=httpx.ConnectError("synthetic offline provider"))
        with pytest.raises(MathCapabilityUnavailable) as excinfo:
            toolbox_verbalize_latex("E = mc^2", toolbox=toolbox_config())
        assert excinfo.value.capability == "math.verbalize"

    @respx.mock
    def test_verbalize_rejected_latex_is_empty(self):
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.verbalize:execute").mock(
            return_value=httpx.Response(400, json={"code": "invalid_input", "message": "x"})
        )
        assert toolbox_verbalize_latex(r"\frac{a}{", toolbox=toolbox_config()) == ""

    @respx.mock
    def test_recognize_fallback(self):
        """Invalid image → empty list (Toolbox offline)."""
        respx.route().mock(side_effect=httpx.ConnectError("synthetic offline provider"))
        result = toolbox_recognize_formula(b"not-a-real-image", toolbox=toolbox_config())
        assert result == []

    @respx.mock
    def test_recognize_unavailable_can_be_explicit(self):
        """Batch callers opt into the error so an outage costs one timeout."""
        respx.route().mock(side_effect=httpx.ConnectError("synthetic offline provider"))
        with pytest.raises(MathCapabilityUnavailable) as excinfo:
            toolbox_recognize_formula(b"not-a-real-image", raise_on_unavailable=True, toolbox=toolbox_config())
        assert excinfo.value.capability == "math.recognize"
        assert excinfo.value.reason == "ToolboxProviderUnavailable"

    @respx.mock
    def test_recognize_reads_a_latex_document(self):
        """pp-formulanet and rapid-latex-ocr answer with one artifact/latex@1 expression."""
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.recognize:execute").mock(
            return_value=httpx.Response(200, json={
                "status": "succeeded",
                "capability": "math.recognize@1",
                "provider": "pp-formulanet",
                "document": {"latex": r"\frac{1}{2}a t^{2}", "bbox": [0, 0, 438, 78]},
            })
        )
        # The SDK step ranks the candidates: a missing confidence is None.
        assert toolbox_recognize_formula(b"png", raise_on_unavailable=True, toolbox=toolbox_config()) == [
            {"latex": r"\frac{1}{2}a t^{2}", "bbox": [0, 0, 438, 78], "confidence": None}
        ]

    @respx.mock
    def test_recognize_reads_a_formula_list(self):
        """docling-math lists the formulas of a page."""
        formulas = [{"latex": "x^2", "confidence": 0.9, "page": 1, "bbox": [0, 0, 1, 1]}]
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.recognize:execute").mock(
            return_value=httpx.Response(200, json={
                "status": "succeeded",
                "capability": "math.recognize@1",
                "provider": "docling-math",
                "document": {"formulas": formulas, "formula_count": 1, "raw_text": "x2"},
            })
        )
        assert toolbox_recognize_formula(b"png", toolbox=toolbox_config()) == formulas

    @respx.mock
    def test_recognize_returns_the_candidates_ranked_and_bare(self):
        """The SDK step ranks: best first, delimiters stripped, empty LaTeX left out."""
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.recognize:execute").mock(
            return_value=httpx.Response(200, json={
                "status": "succeeded",
                "capability": "math.recognize@1",
                "provider": "docling-math",
                "document": {"formulas": [
                    {"latex": "$a$", "confidence": 0.4, "page": 1},
                    {"latex": "  ", "confidence": 1.0},
                    {"latex": "$$b$$", "confidence": 0.9, "page": 1},
                    {"latex": "c"},
                ]},
            })
        )
        assert toolbox_recognize_formula(b"png", toolbox=toolbox_config()) == [
            {"latex": "b", "confidence": 0.9, "page": 1},
            {"latex": "a", "confidence": 0.4, "page": 1},
            {"latex": "c", "confidence": None},
        ]


class TestProviderOutputInvalid:
    """A contract violation on the provider's own answer is a defect, not an
    outage (ADR-0040): it must never resolve as "no formula"/empty text
    (a decline) or as ``MathCapabilityUnavailable`` (which withdraws the
    capability), whatever ``raise_on_unavailable`` asks for.
    """

    @respx.mock
    @pytest.mark.parametrize("raise_on_unavailable", [False, True])
    def test_recognize_propagates_instead_of_a_decline_or_outage(
        self, raise_on_unavailable
    ):
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.recognize:execute").mock(
            return_value=httpx.Response(502, json={"code": "provider_output_invalid"})
        )
        with pytest.raises(ToolboxProviderOutputInvalid):
            toolbox_recognize_formula(
                b"png", raise_on_unavailable=raise_on_unavailable, toolbox=toolbox_config()
            )

    @respx.mock
    def test_convert_propagates_instead_of_unavailable(self):
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.convert:execute").mock(
            return_value=httpx.Response(502, json={"code": "provider_output_invalid"})
        )
        with pytest.raises(ToolboxProviderOutputInvalid):
            toolbox_convert_latex("E = mc^2", toolbox=toolbox_config())

    @respx.mock
    def test_verbalize_propagates_instead_of_unavailable(self):
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.verbalize:execute").mock(
            return_value=httpx.Response(502, json={"code": "provider_output_invalid"})
        )
        with pytest.raises(ToolboxProviderOutputInvalid):
            toolbox_verbalize_latex("E = mc^2", toolbox=toolbox_config())


class TestOperationCancelled:
    """Cancellation is a terminal outcome (ADR-0035, #1003), not an outage: it
    must never resolve as "no formula"/empty text (a decline) or as
    ``MathCapabilityUnavailable`` (which withdraws the capability), whatever
    ``raise_on_unavailable`` asks for (#1082).
    """

    @respx.mock
    @pytest.mark.parametrize("raise_on_unavailable", [False, True])
    def test_recognize_propagates_instead_of_a_decline_or_outage(
        self, raise_on_unavailable
    ):
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.recognize:execute").mock(
            return_value=httpx.Response(409, json={"code": "operation_cancelled"})
        )
        with pytest.raises(ToolboxOperationCancelled):
            toolbox_recognize_formula(
                b"png", raise_on_unavailable=raise_on_unavailable, toolbox=toolbox_config()
            )

    @respx.mock
    def test_convert_propagates_instead_of_unavailable(self):
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.convert:execute").mock(
            return_value=httpx.Response(409, json={"code": "operation_cancelled"})
        )
        with pytest.raises(ToolboxOperationCancelled):
            toolbox_convert_latex("E = mc^2", toolbox=toolbox_config())

    @respx.mock
    def test_verbalize_propagates_instead_of_unavailable(self):
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.verbalize:execute").mock(
            return_value=httpx.Response(409, json={"code": "operation_cancelled"})
        )
        with pytest.raises(ToolboxOperationCancelled):
            toolbox_verbalize_latex("E = mc^2", toolbox=toolbox_config())


class TestRecognizeUnexpectedErrors:
    """An error that is not a Toolbox error is raised, never "no formula" (P6).

    On develop both cases below returned ``[]`` with a warning (#402 step 7).
    Toolbox errors keep their handling: a rejected image is no formula, and an
    outage is ``[]`` or ``MathCapabilityUnavailable`` (tests above).
    """

    @pytest.mark.parametrize("raise_on_unavailable", [False, True])
    def test_an_unusable_toolbox_url_is_raised(self, monkeypatch, raise_on_unavailable):
        monkeypatch.setattr(settings, "toolbox_base_urls", "not-a-url")
        with pytest.raises(ValueError, match="absolute http"):
            toolbox_recognize_formula(b"png", raise_on_unavailable=raise_on_unavailable, toolbox=toolbox_config())

    @pytest.mark.parametrize("raise_on_unavailable", [False, True])
    def test_a_bug_is_raised(self, monkeypatch, raise_on_unavailable):
        from acessilia_core.toolbox import toolbox_math_tools

        async def broken(image_bytes, toolbox):
            raise TypeError("a bug in the call")

        monkeypatch.setattr(toolbox_math_tools, "_recognize_formula_async", broken)
        with pytest.raises(TypeError, match="a bug in the call"):
            toolbox_recognize_formula(b"png", raise_on_unavailable=raise_on_unavailable, toolbox=toolbox_config())


class TestSharedMathClient:
    """The three operations share one lifecycle, including the close."""

    def test_the_client_is_closed_after_success_and_failure(self, monkeypatch):
        closed: list[bool] = []

        class FakeClient:
            async def close(self):
                closed.append(True)

        monkeypatch.setattr(
            toolbox_math_tools, "make_toolbox_client", lambda *_args, **_kwargs: FakeClient()
        )

        async def succeed(client):
            return "ok"

        async def fail(_client):
            raise RuntimeError("boom")

        assert asyncio.run(toolbox_math_tools._with_math_client(toolbox_config(), succeed)) == "ok"
        assert closed == [True]

        closed.clear()
        with pytest.raises(RuntimeError, match="boom"):
            asyncio.run(toolbox_math_tools._with_math_client(toolbox_config(), fail))
        assert closed == [True]

    def test_each_operation_closes_the_client_it_used(self, monkeypatch):
        """The wrappers route through the helper, which closes their own client."""
        class FakeClient:
            def __init__(self):
                self.closed = False

            async def close(self):
                self.closed = True

        created: list[FakeClient] = []
        seen: list[tuple[str, FakeClient]] = []

        def factory(*_args, **_kwargs):
            client = FakeClient()
            created.append(client)
            return client

        async def fake_recognize(client, _image_bytes):
            seen.append(("recognize", client))
            return SimpleNamespace(candidates=[{"latex": "x"}])

        async def fake_convert(client, _latex, *, direction):
            seen.append(("convert", client))
            assert direction == "latex-to-mathml"
            return SimpleNamespace(text="converted")

        async def fake_verbalize(client, _latex, *, language):
            seen.append(("verbalize", client))
            assert language == "pt-BR"
            return SimpleNamespace(text="spoken")

        monkeypatch.setattr(toolbox_math_tools, "make_toolbox_client", factory)
        monkeypatch.setattr(toolbox_math_tools, "recognize_formula", fake_recognize)
        monkeypatch.setattr(toolbox_math_tools, "convert_formula", fake_convert)
        monkeypatch.setattr(toolbox_math_tools, "verbalize_formula", fake_verbalize)

        assert toolbox_recognize_formula(b"png", toolbox=toolbox_config()) == [
            {"latex": "x"}
        ]
        assert toolbox_convert_latex("x", toolbox=toolbox_config()) == "converted"
        assert toolbox_verbalize_latex("x", toolbox=toolbox_config()) == "spoken"

        assert [name for name, _client in seen] == ["recognize", "convert", "verbalize"]
        assert [client for _name, client in seen] == created
        assert all(client.closed for client in created)


if __name__ == "__main__":
    pytest.main([__file__])