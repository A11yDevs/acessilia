"""Characterization tests for export/pandoc_exporter.py, pipeline/enrichment/{inline_math,formulas}.py, pipeline/handlers/inspection.py, and agents/vision_agent.py (#612, PR 10).

Pins key boundaries of the decomposed helpers so ``core alone`` exercises them
directly alongside the root export/vision/formula/inspection suites.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from core_config_support import (
    document_config,
    model_config,
    toolbox_config,
    vision_config,
)
from pddl_support import build_element, build_manifest

from acessilia_core.agents import vision_agent
from acessilia_core.agents.output_schemas import RunIncompleteError, VisionOutput
from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.agents.vision_agent import VisionAgent
from acessilia_core.export import pandoc_exporter
from acessilia_core.manifest.models import BoundingBox, Provenance
from acessilia_core.pipeline.enrichment import formulas as formula_enrichment
from acessilia_core.pipeline.enrichment.inline_math import (
    _is_prose_inline_math_candidate,
    _is_table_inline_math_candidate,
)
from acessilia_core.pipeline.handlers.inspection import (
    _resolve_region_page_number,
    _validated_region_clip,
)
from acessilia_sdk.toolbox.errors import ToolboxInvalidInput


def _crop(image: bytes = b"png", artifact_id: str = "sha256:" + "a" * 64):
    """The crop the stage reads: bytes for the vision fallback and an artifact."""
    from acessilia_core.pipeline.formula_crop import FormulaCrop

    return FormulaCrop(image, 1, (0.0, 0.0, 100.0, 40.0), artifact_id=artifact_id)


def _no_reading():
    """What the seam answers for an image the Toolbox refused."""
    return None


def _recognizer_of(enrichment):
    """A ``_MathRecognizer`` that resolves the step's seam on every call."""
    from acessilia_core.pipeline.enrichment import formulas as formula_enrichment

    return formula_enrichment._MathRecognizer(
        enrichment.toolbox,
        lambda *args, **kwargs: formula_enrichment.toolbox_recognize_formula(
            *args, **kwargs
        ),
    )


def _recognition(outcome: str = "recognized"):
    """A published ``math-recognition@2`` answer, read by the seam."""
    from acessilia_sdk.toolbox.clients.math import (
        MathRecognition,
        RecognitionCandidate,
        RecognitionProvenance,
    )

    candidates = (
        ()
        if outcome == "legitimate_absence"
        else (RecognitionCandidate("x", 0.9, None),)
    )
    return MathRecognition(
        outcome=outcome,
        candidates=candidates,
        equation_number={"label": "", "stripped_latex": ""},
        provenance=RecognitionProvenance(
            capability="math.recognize",
            capability_version=2,
            provider="rapid-latex-ocr",
            provider_version="1.0.4",
            docstruct_version="0.6.2",
            cache_hit=False,
            recognition_mode="remote_ocr",
        ),
    )


class TestPdfUaMathBisectorCharacterization:
    def test_recovers_single_bad_formula_using_suspect_partition(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        math_nodes = [
            {"t": "Math", "c": [{"t": "InlineMath"}, f"x_{i}"]} for i in range(4)
        ]
        ast = {"blocks": [{"t": "Para", "c": math_nodes}]}
        calls: list[int] = []

        def fake_export(candidate_ast: dict, output_path: Path, **_kw) -> dict:
            remaining = pandoc_exporter.count_math_nodes(candidate_ast)
            calls.append(remaining)
            # Only formula index 2 is bad: once degraded, render succeeds.
            c = candidate_ast["blocks"][0]["c"]
            if c[2]["t"] == "Math":
                raise ToolboxInvalidInput("bad latex")
            output_path.write_bytes(b"%PDF")
            return {}

        monkeypatch.setattr(pandoc_exporter, "toolbox_export_pdf_ua", fake_export)
        monkeypatch.setattr(
            pandoc_exporter, "unconverted_math_indices", lambda _ast, **_kw: {2}
        )

        out = tmp_path / "out.pdf"
        pandoc_exporter._recover_pdf_ua_math(
            ast,
            out,
            lang="en",
            toolbox=toolbox_config(),
            initial_error=ToolboxInvalidInput("initial"),
            max_bisect_attempts=4,
        )
        assert out.read_bytes() == b"%PDF"
        # Suspect partition isolates index 2 in a single retry render.
        assert calls == [3]

    def test_zero_budget_or_no_math_reraises_initial_error(self, tmp_path: Path) -> None:
        err = ToolboxInvalidInput("no math")
        with pytest.raises(ToolboxInvalidInput, match="no math"):
            pandoc_exporter._recover_pdf_ua_math(
                {"blocks": []},
                tmp_path / "out.pdf",
                lang="en",
                toolbox=toolbox_config(),
                initial_error=err,
            )


class TestInlineMathAndInspectionHelpersCharacterization:
    def test_inline_math_candidate_predicates_and_table_cells(self) -> None:
        boxed = Provenance(
            page_number=1,
            bbox=BoundingBox(left=0, top=0, right=10, bottom=10, coord_origin="TOPLEFT"),
        )
        prose_ok = build_element("p1", "paragraph", text="a + b").model_copy(
            update={"provenance": [boxed]}
        )
        prose_done = prose_ok.model_copy(
            update={"metadata": {"inline_math_detection": {"marked": 0, "unmatched": 0}}}
        )
        assert _is_prose_inline_math_candidate(prose_ok) is True
        assert _is_prose_inline_math_candidate(prose_done) is False

        table = build_element(
            "t1",
            "table",
            text="",
            metadata={
                "table_ast": {
                    "header": [{"cells": [{"text": "H1"}, {"text": None}]}],
                    "body": ["bad-row", {"cells": [{"text": "B1"}]}],
                }
            },
        ).model_copy(update={"provenance": [boxed]})
        assert _is_table_inline_math_candidate(table) is True
        assert [
            cell["text"]
            for section in table.metadata["table_ast"].values() if isinstance(section, list)
            for row in section if isinstance(row, dict)
            for cell in row.get("cells") or []
            if isinstance(cell, dict) and isinstance(cell.get("text"), str)
        ] == ["H1", "B1"]

    def test_region_page_and_clip_validators_reject_invalid_inputs(self) -> None:
        inconsistent = build_element("u1", "unknown", text="").model_copy(
            update={
                "page_number": 2,
                "provenance": [Provenance(page_number=1)],
            }
        )
        with pytest.raises(ValueError, match="inconsistent"):
            _resolve_region_page_number(inconsistent)

        unknown_origin = build_element("u2", "unknown", text="").model_copy(
            update={
                "page_number": 1,
                "provenance": [
                    Provenance(
                        page_number=1,
                        bbox=BoundingBox(
                            left=0, top=0, right=10, bottom=10, coord_origin="UNKNOWN"
                        ),
                    )
                ],
            }
        )
        with pytest.raises(ValueError, match="origin is unknown"):
            _validated_region_clip(unknown_origin)

        non_finite = build_element("u3", "unknown", text="").model_copy(
            update={
                "page_number": 1,
                "provenance": [
                    Provenance(
                        page_number=1,
                        bbox=BoundingBox(
                            left=float("nan"),
                            top=0,
                            right=10,
                            bottom=10,
                            coord_origin="TOPLEFT",
                        ),
                    )
                ],
            }
        )
        with pytest.raises(ValueError, match="finite"):
            _validated_region_clip(non_finite)


class TestFormulaEnrichmentAndVisionRetryCharacterization:
    @pytest.mark.asyncio
    async def test_enrich_formula_latex_falls_back_to_vision_and_reclassifies_drawing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        f_el = build_element("element-f1", "formula", text="").model_copy(
            update={"page_number": 1}
        )
        manifest = build_manifest([f_el], [])

        monkeypatch.setattr(
            formula_enrichment,
            "_formula_recognition_crop",
            lambda *_a, **_kw: (_crop(), 1),
        )
        monkeypatch.setattr(
            formula_enrichment,
            "toolbox_recognize_formula",
            lambda *_a, **_kw: _no_reading(),
        )

        class FakeVision:
            def __init__(self, **_kw) -> None:
                pass

            async def describe_region(self, **_kw) -> VisionOutput:
                return VisionOutput(
                    kind="description",
                    description="Molecular diagram of benzene ring.",
                    language="en",
                    confidence=0.95,
                )

        monkeypatch.setattr(formula_enrichment, "VisionAgent", FakeVision)
        await formula_enrichment._enrich_formula_latex(
            manifest,
            tmp_path / "doc.pdf",
            mode="medio",
            document=document_config(),
            vision=vision_config(),
            toolbox=toolbox_config(),
            models=model_config(),
            region_cache=None,
            breaker=ProviderBreaker(3),
        )
        assert f_el.type == "picture"
        assert f_el.text == "Molecular diagram of benzene ring."
        assert f_el.metadata["formula_classification"]["reason"] == "recognition_fallback"

    @pytest.mark.asyncio
    async def test_vision_retry_runner_retries_timeout_and_rate_limit_without_spending_attempts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = 0

        class FakeAgent:
            def __init__(self, **_kw) -> None:
                pass

            def run(self, **_kw):
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise TimeoutError("stalled")
                if calls == 2:
                    raise RunIncompleteError("error", "HTTP 429 rate limit exceeded")
                return SimpleNamespace(
                    content=VisionOutput(
                        kind="description",
                        description="A clear chart showing steady growth.",
                        language="en",
                        confidence=0.9,
                    )
                )

        async def no_sleep(_delay: float) -> None:
            pass

        monkeypatch.setattr(vision_agent, "Agent", FakeAgent)
        monkeypatch.setattr(vision_agent, "get_agno_model", lambda *_a, **_kw: object())
        monkeypatch.setattr(vision_agent.asyncio, "sleep", no_sleep)

        class InlineRunner:
            async def run(self, fn, **_kw):
                return fn()

        agent = VisionAgent(
            mode="medio",
            region_cache=None,
            toolbox=toolbox_config(),
            models=model_config(),
            model_calls=InlineRunner(),
        )
        result = await agent.describe_region(
            image_bytes=b"img", classification="embedded_image", page_num=1, total_pages=1
        )
        assert result is not None
        assert result.description == "A clear chart showing steady growth."
        assert calls == 3

    @pytest.mark.asyncio
    async def test_vision_retry_runner_retries_run_incomplete_from_validate_structured_run(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = 0

        class FakeAgent:
            def __init__(self, **_kw) -> None:
                pass

            def run(self, **_kw):
                nonlocal calls
                calls += 1
                if calls == 1:
                    # Non-completed, non-error status makes validate_structured_run raise RunIncompleteError.
                    return SimpleNamespace(
                        status="cancelled", content="HTTP 429 rate limit exceeded"
                    )
                return SimpleNamespace(
                    content=VisionOutput(
                        kind="description",
                        description="Recovered chart description after 429.",
                        language="en",
                        confidence=0.88,
                    )
                )

        async def no_sleep(_delay: float) -> None:
            pass

        monkeypatch.setattr(vision_agent, "Agent", FakeAgent)
        monkeypatch.setattr(vision_agent, "get_agno_model", lambda *_a, **_kw: object())
        monkeypatch.setattr(vision_agent.asyncio, "sleep", no_sleep)

        class InlineRunner:
            async def run(self, fn, **_kw):
                return fn()

        agent = VisionAgent(
            mode="medio",
            region_cache=None,
            toolbox=toolbox_config(),
            models=model_config(),
            model_calls=InlineRunner(),
        )
        result = await agent.describe_region(
            image_bytes=b"img", classification="embedded_image", page_num=1, total_pages=1
        )
        assert result is not None
        assert result.description == "Recovered chart description after 429."
        assert calls == 2

    @pytest.mark.asyncio
    async def test_formula_recognition_records_unavailable_empty_and_vision_failures(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import asyncio

        from acessilia_core.toolbox.toolbox_math_tools import MathCapabilityUnavailable

        f1 = build_element("element-f1", "formula", text="").model_copy(
            update={"page_number": 1}
        )
        f2 = build_element("element-f2", "formula", text="").model_copy(
            update={"page_number": 1}
        )
        manifest = build_manifest([f1, f2], [])

        class FailingVision:
            async def describe_region(self, **_kw):
                return None

        breaker = ProviderBreaker(1)
        enrichment = formula_enrichment._FormulaEnrichment(
            manifest=manifest,
            source_file=tmp_path / "doc.pdf",
            mode="medio",
            status_callback=None,
            vision=FailingVision(),
            breaker=breaker,
            slots=asyncio.Semaphore(1),
            total=2,
            recognize_provider="pp-formulanet",
            toolbox=toolbox_config(),
            agreement_min=0.5,
        )
        gate = formula_enrichment._TextLayerGate("", 0.5)

        # An image the Toolbox refused: no answer while the recognizer is up
        # increments empty_answers (#1131).
        monkeypatch.setattr(
            formula_enrichment, "toolbox_recognize_formula", lambda *_a, **_kw: _no_reading()
        )
        # The recognizer resolves the seam on every call, so a stand-in
        # installed later in the test is the one it calls.
        enrichment.recognizer = _recognizer_of(enrichment)
        empty_reading = await enrichment._recognize_by_math(f1, _crop(), 1, gate)
        assert empty_reading.latex == ""
        assert enrichment.empty_answers == 1

        # The provider's explicit absence is an answer: no candidate, and no
        # vision fallback offered.
        absent = _recognition(outcome="legitimate_absence")
        monkeypatch.setattr(
            formula_enrichment, "toolbox_recognize_formula", lambda *_a, **_kw: absent
        )
        absent_reading = await enrichment._recognize_by_math(f2, _crop(), 1, gate)
        assert (absent_reading.latex, absent_reading.absent) == ("", True)

        # Vision returning None records model_failed and trips breaker (threshold=1).
        vision_fail = await enrichment._fallback_to_vision(f1, b"img", 1, gate)
        assert vision_fail.reclassified is False
        assert f1.metadata["formula_recognition_failure"] == "model_failed"

        # Subsequent fallback with open breaker records provider_blocked.
        vision_blocked = await enrichment._fallback_to_vision(f2, b"img", 1, gate)
        assert vision_blocked.reclassified is False
        assert f2.metadata["formula_recognition_failure"] == "provider_blocked"

        # Recognizer outage marks recognizer_unavailable and turns recognizer off.
        def raise_unavailable(*_a, **_kw):
            raise MathCapabilityUnavailable("math.recognize", RuntimeError("down"))

        enrichment.recognizer = _recognizer_of(enrichment)
        monkeypatch.setattr(
            formula_enrichment, "toolbox_recognize_formula", raise_unavailable
        )
        unavail_reading = await enrichment._recognize_by_math(f1, _crop(), 1, gate)
        assert unavail_reading.latex == ""
        assert enrichment.recognizer.available is False
        assert f1.metadata["formula_recognition_failure"] == "recognizer_unavailable"

    @pytest.mark.asyncio
    async def test_enrich_formula_latex_separates_equation_numbers_on_non_renderable_media(
        self, tmp_path: Path
    ) -> None:
        f_el = build_element("element-f1", "formula", text=r"x = y \tag{3}").model_copy(
            update={"page_number": 1}
        )
        manifest = build_manifest([f_el], [])
        manifest.source.media_type = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )

        await formula_enrichment._enrich_formula_latex(
            manifest,
            tmp_path / "doc.docx",
            mode="medio",
            document=document_config(),
            vision=vision_config(),
            toolbox=toolbox_config(),
            models=model_config(),
            region_cache=None,
        )
        assert f_el.text == "x = y"
        assert f_el.metadata["equation_number"] == "3"
