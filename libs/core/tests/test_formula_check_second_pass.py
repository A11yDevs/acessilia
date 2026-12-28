"""The check of the formula regions is tried again after an outage (#1341).

A model that restarts during the check fails the calls in progress and opens
the breaker for the rest. The regions get the second pass the pictures and the
tables have, and the reader learns which ones were never checked.
"""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from core_config_support import model_config, toolbox_config, vision_config
from pddl_support import build_element, build_manifest

from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.agents.salvage import ANSWER_CUT_OFF
from acessilia_core.pipeline.enrichment import (
    common as enrichment_common,
    formulas as formula_stage,
)
from acessilia_core.pipeline.formula_crop import FormulaCrop
from acessilia_core.pipeline.validators import reading_warnings
from acessilia_core.pipeline.visual_failures import unchecked_formulas

THRESHOLD = 2
PAGES = (21, 36, 38, 40, 41, 44)
MATH = VisionOutput(kind="formula", formula_latex="x", language="und", confidence=0.9)


def _manifest():
    return build_manifest(
        [
            build_element(f"f{page}", "formula", text="x", reading_order=order).model_copy(
                update={"page_number": page}
            )
            for order, page in enumerate(PAGES, start=1)
        ],
        [],
    )


async def _classify(monkeypatch, manifest, answer, **vision) -> list[int]:
    """Run the check; ``answer(call, errors)`` is the model. Returns the calls' numbers."""
    calls: list[int] = []

    class Vision:
        def __init__(self, mode, *, region_cache, toolbox, models):
            pass

        async def describe_region(self, *, errors, **_kwargs):
            calls.append(len(calls) + 1)
            return answer(calls[-1], errors)

    crop = FormulaCrop(b"crop", 1, (0.0, 0.0, 100.0, 40.0), artifact_id="sha256:" + "a" * 64)
    monkeypatch.setattr(formula_stage, "VisionAgent", Vision)
    monkeypatch.setattr(formula_stage, "_formula_recognition_crop", lambda *a, **k: (crop, 1))
    await formula_stage._classify_formula_regions(
        manifest, Path("source.pdf"), mode="medio", breaker=ProviderBreaker(THRESHOLD),
        vision=vision_config(concurrency=1, **vision), toolbox=toolbox_config(), models=model_config(),
        region_cache=None,
    )
    return calls


def _reasons(manifest) -> list[str | None]:
    return [element.metadata["formula_classification"]["reason"] for element in manifest.elements]


@pytest.mark.asyncio
async def test_a_model_back_before_the_second_pass_leaves_no_region_unchecked(monkeypatch):
    manifest = _manifest()

    calls = await _classify(
        monkeypatch, manifest, lambda call, _errors: MATH if call > THRESHOLD else None
    )

    # Two calls failed and opened the breaker; the pass asks about every region.
    assert len(calls) == THRESHOLD + len(PAGES)
    assert {e.metadata["formula_classification"]["status"] for e in manifest.elements} == {"math"}
    assert unchecked_formulas(manifest) is None


@pytest.mark.asyncio
async def test_a_model_still_down_costs_one_more_call(monkeypatch):
    manifest = _manifest()

    calls = await _classify(monkeypatch, manifest, lambda _call, _errors: None)

    assert len(calls) == THRESHOLD + 1
    assert unchecked_formulas(manifest) == {"count": len(PAGES), "pages": list(PAGES)}
    [warning] = reading_warnings(
        {"sections": [], "metadata": {"pddl_unchecked_formulas": unchecked_formulas(manifest)}}
    )
    assert "21, 36, 38, 40, 41, 44" in warning


@pytest.mark.asyncio
async def test_an_answer_cut_off_is_not_asked_again_and_is_reported(monkeypatch):
    manifest = _manifest()

    def answer(call, errors):
        if call == 3:
            errors.append(f"{ANSWER_CUT_OFF}: 1000 tokens")
            return None
        return MATH

    calls = await _classify(monkeypatch, manifest, answer)

    assert len(calls) == len(PAGES)
    assert _reasons(manifest)[2] == "answer_truncated"
    assert unchecked_formulas(manifest) == {"count": 1, "pages": [38]}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error, wait", [("ValidationError: kind: Field required", 0), ("TimeoutError: no answer", 5)]
)
async def test_an_invalid_answer_is_asked_again_without_a_wait(monkeypatch, error, wait):
    waits = []

    async def record_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(
        enrichment_common, "asyncio", SimpleNamespace(**(vars(asyncio) | {"sleep": record_sleep}))
    )

    def answer(call, errors):
        if call == 1:
            errors.append(error)
            return None
        return MATH

    calls = await _classify(monkeypatch, _manifest(), answer, retry_pass_delay_seconds=5)

    assert waits == [wait]
    assert len(calls) == len(PAGES) + 1


def test_a_region_the_model_read_later_is_not_reported():
    manifest = _manifest()
    for element in manifest.elements:
        element.metadata["formula_classification"] = {"status": "unclassified", "reason": "model_failed"}
        element.metadata["formula_recognition"] = {"method": "vision"}
    manifest.elements[0].metadata["formula_recognition"] = {"method": "math.recognize"}

    assert unchecked_formulas(manifest) == {"count": 1, "pages": [21]}
