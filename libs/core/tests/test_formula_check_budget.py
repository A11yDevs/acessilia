"""A model stuck repeating itself costs a formula check a bounded time.

006.pdf in the staging run of 2026-12-28: the check of the formula of page 38
looped until the general 4096-token budget cut its JSON off, twice, and held the
job for 16.7 minutes. These tests run the real ``VisionAgent`` with a scripted
model, from the check to the recognition.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from core_config_support import (
    core_config,
    document_config,
    model_config,
    toolbox_config,
    vision_config,
)
from pddl_support import (
    build_element,
    build_manifest,
    build_obligation,
    install_formula_recognizer,
)

from acessilia_core.agents import vision_agent as vision_module
from acessilia_core.agents.model_calls import ModelCallTimeout
from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.agents.salvage import ANSWER_CUT_OFF, SALVAGE_WARNING, RegionOwner
from acessilia_core.pipeline.enrichment import formulas as formula_stage
from acessilia_core.pipeline.formula_crop import FormulaCrop
from acessilia_core.pipeline.visual_failures import _visual_failures
from acessilia_core.run_identity import stage_identity

CAP = 321
MODELS = model_config(formula_check_max_tokens=CAP)
SOURCE = Path("source.pdf")

LATEX = (
    r"\text{Massa percentual do elemento} = "
    r"\frac{\text{massa do elemento na amostra}}{\text{massa total da amostra}} \times 100\%"
)
#: The answer of page 38: valid until a token repeats up to the budget.
LOOP = '{"classification_uncertain": false, "kind": "formula", "formula_latex": "' + r"\\text{massa} " * 400
MATH = json.dumps(
    {"kind": "formula", "formula_latex": LATEX, "language": "pt-BR", "confidence": 0.9}
)
DRAWING = "A ring of six carbon atoms with one hydroxyl group on the right."


def _cut_drawing(uncertain: bool) -> str:
    return (
        f'{{"classification_uncertain": {json.dumps(uncertain)}, "kind": "description", '
        f'"description": "{DRAWING}", "language": "en", "confidence": 0.9, '
        '"mentioned_elements": [' + '"carbon", ' * 400
    )


@pytest.fixture
def script(monkeypatch):
    """Answer the model calls in order; returns the output budget of each."""

    def install(answers: list[object]) -> list[int | None]:
        budgets: list[int | None] = []
        pending = iter(answers)

        class ScriptedAgent:
            def __init__(self, **_kwargs):
                pass

            def run(self, **_kwargs):
                answer = next(pending)
                if isinstance(answer, Exception):
                    raise answer
                return type("Response", (), {"content": answer})()

        def factory(_models, _toolbox, *, max_tokens, **_kwargs):
            budgets.append(max_tokens)
            return object()

        monkeypatch.setattr(vision_module, "Agent", ScriptedAgent)
        monkeypatch.setattr(vision_module, "get_agno_model", factory)
        monkeypatch.setattr(
            formula_stage,
            "_formula_recognition_crop",
            lambda *_a, **_k: (FormulaCrop(b"crop", 1, artifact_id="sha256:" + "a" * 64), 1),
        )
        return budgets

    return install


def _manifest(count: int = 1):
    elements = [build_element(f"element-{i}", "formula", text="m = 1") for i in range(count)]
    return build_manifest(elements, [
        build_obligation("verbalize-formula", [element.id], ["mathml", "human-review"])
        .model_copy(update={"id": f"verbalize-{element.id}"})
        for element in elements
    ])


async def _check(manifest, breaker=None) -> None:
    await formula_stage._classify_formula_regions(
        manifest, SOURCE, mode="medio", breaker=breaker or ProviderBreaker(3),
        vision=vision_config(concurrency=1), toolbox=toolbox_config(), models=MODELS,
        region_cache=None,
    )


async def _recognize(manifest) -> None:
    await formula_stage._enrich_formula_latex(
        manifest, SOURCE, mode="medio", document=document_config(), breaker=ProviderBreaker(3),
        vision=vision_config(), toolbox=toolbox_config(), models=MODELS, region_cache=None,
    )


@pytest.mark.asyncio
async def test_a_looping_check_stops_at_two_capped_tries_and_decides_nothing(script) -> None:
    budgets = script([LOOP, LOOP])
    manifest = _manifest()

    await _check(manifest)

    assert budgets == [CAP, CAP]
    element = manifest.elements[0]
    assert (element.type, element.text) == ("formula", "m = 1")
    classification = element.metadata["formula_classification"]
    assert classification["status"] == "unclassified"
    assert classification["reason"] == "answer_truncated"
    assert classification["warnings"][0].startswith(ANSWER_CUT_OFF)
    # The run says it is degraded, so its result is not stored as a good one.
    assert _visual_failures(manifest) == {"formulas": {"answer_truncated": 1}}


@pytest.mark.asyncio
async def test_a_formula_whose_check_looped_is_still_recognized(script, monkeypatch) -> None:
    script([LOOP, LOOP])
    manifest = _manifest()
    install_formula_recognizer(
        monkeypatch, lambda *_a, **_k: [{"latex": r"m=\frac{1}{1}", "confidence": 0.9}]
    )

    await _check(manifest)
    await _recognize(manifest)

    element = manifest.elements[0]
    assert (element.type, element.text) == ("formula", r"m=\frac{1}{1}")


@pytest.mark.asyncio
async def test_a_second_try_that_answers_is_taken(script) -> None:
    budgets = script([LOOP, MATH])
    manifest = _manifest()

    await _check(manifest)

    assert budgets == [CAP, CAP]
    assert manifest.elements[0].metadata["formula_classification"]["status"] == "math"
    assert _visual_failures(manifest) is None


@pytest.mark.asyncio
async def test_a_legitimate_formula_costs_one_try(script) -> None:
    budgets = script([MATH])
    manifest = _manifest()

    await _check(manifest)

    assert budgets == [CAP]
    assert manifest.elements[0].metadata["formula_classification"] == {
        "status": "math", "reason": None, "confidence": 0.9, "warnings": [],
    }


@pytest.mark.asyncio
async def test_a_loop_does_not_reach_the_next_formula(script) -> None:
    script([LOOP, LOOP, MATH])
    manifest = _manifest(2)

    await _check(manifest)

    assert [e.metadata["formula_classification"]["status"] for e in manifest.elements] == [
        "unclassified", "math",
    ]


@pytest.mark.asyncio
async def test_loops_in_a_row_stop_the_check_of_the_rest(script) -> None:
    """The breaker bounds the whole document, not only each region."""
    budgets = script([LOOP] * 8)
    manifest = _manifest(5)

    await _check(manifest, ProviderBreaker(3))

    # Three regions looped twice each. Of the two nobody asked about, the
    # second pass asks one, whose loop opens the breaker again (#1341).
    assert len(budgets) == 8
    assert [e.metadata["formula_classification"]["reason"] for e in manifest.elements] == [
        "answer_truncated"] * 4 + ["provider_blocked"]


@pytest.mark.asyncio
async def test_a_timeout_and_a_loop_cost_three_capped_calls_at_most(script) -> None:
    budgets = script([ModelCallTimeout("no answer"), LOOP, LOOP])
    manifest = _manifest()

    await _check(manifest)

    assert budgets == [CAP] * 3
    assert manifest.elements[0].metadata["formula_classification"]["reason"] == "answer_truncated"


@pytest.mark.asyncio
async def test_an_invalid_answer_that_was_not_cut_keeps_its_own_reason(script) -> None:
    # Two tries, and two more in the second pass, which a cut answer does not get.
    script(['{"kind": "formula"}'] * 4)
    manifest = _manifest()

    await _check(manifest)

    assert manifest.elements[0].metadata["formula_classification"]["reason"] == "model_failed"


@pytest.mark.asyncio
async def test_a_cut_drawing_is_kept_with_its_warning(script, visual_context) -> None:
    script([_cut_drawing(uncertain=False)] * 2)
    manifest = _manifest()

    await _check(manifest)

    element = manifest.elements[0]
    assert (element.type, element.text) == ("picture", DRAWING)
    classification = element.metadata["formula_classification"]
    assert classification["confidence"] == 0.0
    assert classification["warnings"] == [SALVAGE_WARNING]


@pytest.mark.asyncio
async def test_a_cut_answer_that_was_unsure_goes_to_review(script, visual_context) -> None:
    script([_cut_drawing(uncertain=True)] * 2)
    manifest = _manifest()

    await _check(manifest)

    element = manifest.elements[0]
    assert (element.type, element.text) == ("formula", "m = 1")
    classification = element.metadata["formula_classification"]
    assert (classification["status"], classification["reason"]) == (
        "unresolved", "classification_uncertain",
    )
    assert manifest.obligations[0].admissible_methods == ["human-review"]


#: What each answer holds before the cut, when the doubt is not in it.
_NO_DOUBT_STATED = {
    "field_never_sent": '"description": "' + DRAWING + '", "mentioned_elements": [',
    "field_cut_in_its_value": '"description": "' + DRAWING + '", "classification_uncertain": tr',
    "field_only_quoted_in_the_text": (
        '"description": "' + DRAWING + r' It reads \"classification_uncertain\": false. ", '
        '"mentioned_elements": ['
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("fields", _NO_DOUBT_STATED.values(), ids=_NO_DOUBT_STATED)
async def test_a_cut_answer_that_did_not_say_if_it_was_sure_stays_a_formula(
    script, visual_context, monkeypatch, fields
) -> None:
    """The model may send the doubt after the description: its absence is no evidence."""
    script(['{"kind": "description", "language": "en", ' + fields] * 2)
    manifest = _manifest()

    await _check(manifest)

    element = manifest.elements[0]
    assert (element.type, element.text) == ("formula", "m = 1")
    assert "vision_description_complete" not in element.metadata
    classification = element.metadata["formula_classification"]
    assert (classification["status"], classification["reason"]) == (
        "unclassified", "answer_truncated",
    )
    assert manifest.obligations[0].admissible_methods == ["mathml", "human-review"]

    install_formula_recognizer(
        monkeypatch, lambda *_a, **_k: [{"latex": r"m=\frac{1}{1}", "confidence": 0.9}]
    )
    await _recognize(manifest)
    assert (element.type, element.text) == ("formula", r"m=\frac{1}{1}")


@pytest.mark.asyncio
@pytest.mark.parametrize(("uncertain", "expected"), [(True, "unresolved"), (False, "picture")])
async def test_a_doubt_sent_after_the_description_counts(
    script, visual_context, uncertain, expected
) -> None:
    script([
        f'{{"kind": "description", "description": "{DRAWING}", "language": "en", '
        f'"classification_uncertain": {json.dumps(uncertain)}, "mentioned_elements": ["carbon", '
    ] * 2)
    manifest = _manifest()

    await _check(manifest)

    assert manifest.elements[0].metadata["formula_classification"]["status"] == expected


@pytest.mark.asyncio
async def test_another_region_is_salvaged_without_stating_a_doubt(script, visual_context) -> None:
    """Only the formula check asks for the doubt, so only it needs the field."""
    script(['{"kind": "description", "language": "en", ' + _NO_DOUBT_STATED["field_never_sent"]] * 2)
    agent = vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=MODELS)

    output = await agent.describe_region(
        b"image", "embedded_image", owner=RegionOwner(_manifest(), "element-0"),
    )

    assert output is not None
    assert (output.description, output.warnings) == (DRAWING, [SALVAGE_WARNING])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("classification", "full_budget", "expected"),
    [("formula", True, None), ("table", True, None), ("embedded_image", False, 2000)],
)
async def test_the_other_regions_keep_their_budget(
    script, classification, full_budget, expected
) -> None:
    budgets = script([MATH])
    agent = vision_module.VisionAgent(region_cache=None, toolbox=toolbox_config(), models=MODELS)

    await agent.describe_region(b"image", classification, full_budget=full_budget)

    assert budgets == [expected]


def test_a_stored_result_depends_on_the_budget() -> None:
    before, after = core_config(), core_config(models={"formula_check_max_tokens": CAP})
    assert stage_identity(before, "enrichment") != stage_identity(after, "enrichment")
    assert stage_identity(before, "extraction") == stage_identity(after, "extraction")
