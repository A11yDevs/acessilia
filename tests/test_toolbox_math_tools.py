"""Tests for the core's Toolbox-backed math tools (libs/core/src/acessilia_core/toolbox/toolbox_math_tools.py).

Sync functions wrapping async calls via asyncio.run().
Uses respx for HTTP mocking.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from acessilia_core.planning import toolbox_gate
from acessilia_core.toolbox import toolbox_math_tools
from acessilia_core.toolbox.toolbox_math_tools import (
    MathCapabilityUnavailable,
    toolbox_convert_latex,
    toolbox_recognize_formula,
    toolbox_verbalize_latex,
)
from acessilia_sdk.toolbox.capabilities import provider_default
from acessilia_sdk.toolbox.errors import (
    ToolboxOperationCancelled,
    ToolboxProviderExecutionFailed,
    ToolboxProviderOutputInvalid,
)
from backend.config.core_config import core_config_from_settings
from backend.config.settings import Settings, settings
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


def _recognized(*, outcome: str = "recognized", candidates: list | None = None) -> dict:
    """A published ``artifact/math-recognition-result@2`` answer envelope."""
    return {
        "status": "succeeded",
        "capability": "math.recognize@2",
        "provider": "rapid-latex-ocr",
        "document": {
            "contract": "math-recognition@2",
            "outcome": outcome,
            "candidates": (
                candidates
                if candidates is not None
                else [
                    {
                        "latex": "E = mc^2",
                        "confidence": 0.9,
                        "text_layer_agreement": 0.0,
                    }
                ]
            ),
            "equation_number": (
                {"label": "", "stripped_latex": ""}
                if outcome == "legitimate_absence"
                else {"label": "1", "stripped_latex": "E = mc^2"}
            ),
            "provenance": {
                "capability": "math.recognize",
                "capability_version": 2,
                "provider": "rapid-latex-ocr",
                "provider_version": "1.0.4",
                "docstruct_version": "0.6.2",
                "cache_hit": False,
                "recognition_mode": "remote_ocr",
            },
        },
    }


RECOGNIZED_V2 = _recognized()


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
        """Toolbox offline → no recognition, not an exception (#1131)."""
        respx.route().mock(side_effect=httpx.ConnectError("synthetic offline provider"))
        assert (
            toolbox_recognize_formula(b"not-a-real-image", toolbox=toolbox_config())
            is None
        )

    @respx.mock
    def test_recognize_unavailable_can_be_explicit(self):
        """Batch callers opt into the error so an outage costs one timeout."""
        respx.route().mock(side_effect=httpx.ConnectError("synthetic offline provider"))
        with pytest.raises(MathCapabilityUnavailable) as excinfo:
            toolbox_recognize_formula(b"not-a-real-image", raise_on_unavailable=True, toolbox=toolbox_config())
        assert excinfo.value.capability == "math.recognize"
        assert excinfo.value.reason == "ToolboxProviderUnavailable"

    @respx.mock
    @pytest.mark.parametrize("status, code, error", [
        (502, "provider_execution_failed", ToolboxProviderExecutionFailed),
        (502, "", MathCapabilityUnavailable),
        (503, "provider_unavailable", MathCapabilityUnavailable),
        (504, "provider_timeout", MathCapabilityUnavailable),
        (401, "authorization_failed", MathCapabilityUnavailable),
        (409, "provider_not_bound", MathCapabilityUnavailable),
        (422, "", MathCapabilityUnavailable),
        (502, "provider_output_invalid", ToolboxProviderOutputInvalid),
        (409, "operation_cancelled", ToolboxOperationCancelled),
    ])
    def test_only_a_failure_on_the_image_is_not_an_outage(self, status, code, error):
        route = respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.recognize:execute").mock(
            return_value=httpx.Response(status, json={"code": code, "message": "x"})
        )
        with pytest.raises(error):
            toolbox_recognize_formula(
                b"png", raise_on_unavailable=True, toolbox=toolbox_config(retries=0)
            )
        assert route.call_count == 1

    @respx.mock
    def test_recognize_reads_the_published_document(self):
        """``math.recognize@2``: the outcome, the ranked candidates and the provenance."""
        route = respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.recognize:execute").mock(
            return_value=httpx.Response(200, json=RECOGNIZED_V2)
        )

        found = toolbox_recognize_formula(
            b"png", text_layer_hint="x2", raise_on_unavailable=True, toolbox=toolbox_config()
        )

        assert found is not None
        assert found.outcome == "recognized"
        assert [candidate.latex for candidate in found.candidates] == ["E = mc^2"]
        assert found.candidates[0].confidence == 0.9
        assert found.candidates[0].text_layer_agreement == 0.0
        assert found.equation_number == {"label": "1", "stripped_latex": "E = mc^2"}
        assert found.provenance.provider == "rapid-latex-ocr"
        assert found.provenance.cache_hit is False
        assert found.provenance.recognition_mode == "remote_ocr"
        # The version is the one the capability was written against, and the
        # text-layer hint travelled with the request (#1131). The upload is a
        # multipart form, so both are form fields of the body.
        body = route.calls.last.request.content
        assert b'name="version"' in body and b"\r\n\r\n2\r\n" in body
        assert b"text_layer_hint" in body

    @respx.mock
    def test_recognize_sends_the_image_by_artifact_reference(self):
        """The rendered region is never downloaded and re-uploaded (#1131)."""
        route = respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.recognize:execute").mock(
            return_value=httpx.Response(200, json=RECOGNIZED_V2)
        )

        toolbox_recognize_formula(
            artifact_id="sha256:" + "a" * 64, toolbox=toolbox_config()
        )

        body = route.calls.last.request.content
        assert b"artifact_id=sha256%3A" + b"a" * 64 in body
        assert b"filename=" not in body

    @pytest.mark.parametrize("configured", ["custom-recognizer", ""])
    @respx.mock
    def test_recognize_asks_the_provider_the_gate_checked(self, monkeypatch, configured):
        """``TOOLBOX_MATH_RECOGNIZE_V2_PROVIDER`` names both, and version 1's does not."""
        monkeypatch.setenv("TOOLBOX_MATH_RECOGNIZE_V2_PROVIDER", configured)
        monkeypatch.setenv("TOOLBOX_MATH_RECOGNIZE_PROVIDER", "version-1-provider")
        config = core_config_from_settings(Settings())
        route = respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.recognize:execute").mock(
            return_value=httpx.Response(200, json=RECOGNIZED_V2)
        )
        (checked,) = [
            call
            for call in toolbox_gate._formula_recognizer_calls(None, config)
            if call.capability_id == "math.recognize"
        ]

        toolbox_recognize_formula(
            artifact_id="sha256:" + "a" * 64,
            toolbox=replace(config.toolbox, base_url=TOOLBOX_URL, base_urls=""),
        )

        form = parse_qs(route.calls.last.request.content.decode())
        expected = configured or provider_default("toolbox_math_recognize_v2_provider")
        assert form["provider"] == [checked.provider] == [expected]

    @respx.mock
    def test_recognize_reads_legitimate_absence_as_an_answer(self):
        """No formula in the region is a successful answer with no candidate."""
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.recognize:execute").mock(
            return_value=httpx.Response(
                200, json=_recognized(outcome="legitimate_absence", candidates=[])
            )
        )

        found = toolbox_recognize_formula(b"png", toolbox=toolbox_config())

        assert found is not None
        assert found.outcome == "legitimate_absence"
        assert found.candidates == ()

    @respx.mock
    def test_an_answer_without_latex_and_without_an_outcome_is_invalid_output(self):
        """Empty LaTeX is never read as an inferred absence (#1131)."""
        respx.post(f"{TOOLBOX_URL}/v1/capabilities/math.recognize:execute").mock(
            return_value=httpx.Response(200, json=_recognized(candidates=[]))
        )

        with pytest.raises(ToolboxProviderOutputInvalid):
            toolbox_recognize_formula(b"png", toolbox=toolbox_config())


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

        async def broken(image_bytes, artifact_id, text_layer_hint, toolbox):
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
                self.calls: list[str] = []

            async def close(self):
                self.closed = True

            async def recognize_v2_result(self, **_kwargs):
                self.calls.append("recognize")
                return SimpleNamespace(candidates=())

            async def convert(self, _latex, *, direction):
                self.calls.append("convert")
                assert direction == "latex-to-mathml"
                return {"document": {"mathml": "converted"}}

            async def verbalize(self, _latex, *, language):
                self.calls.append("verbalize")
                assert language == "pt-BR"
                return {"document": {"verbalized": "spoken"}}

        created: list[FakeClient] = []

        def factory(*_args, **_kwargs):
            client = FakeClient()
            created.append(client)
            return client

        monkeypatch.setattr(toolbox_math_tools, "make_toolbox_client", factory)

        found = toolbox_recognize_formula(b"png", toolbox=toolbox_config())
        assert found is not None and found.candidates == ()
        assert toolbox_convert_latex("x", toolbox=toolbox_config()) == "converted"
        assert toolbox_verbalize_latex("x", toolbox=toolbox_config()) == "spoken"

        assert [call for client in created for call in client.calls] == [
            "recognize", "convert", "verbalize"
        ]
        assert all(client.closed for client in created)


if __name__ == "__main__":
    pytest.main([__file__])