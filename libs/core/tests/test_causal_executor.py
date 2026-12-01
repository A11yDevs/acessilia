"""Actions by binding and the execution of a causal plan, confirmed by observation (#934 PR 3b)."""

from __future__ import annotations

import pytest
from causal_support import SearchPlanner
from core_config_support import default_core_config
from pddl_support import build_element, build_manifest

from acessilia_core.execution.causal_actions import (
    ActionOutcome,
    CausalActionRegistry,
    formula_action_registry,
)
from acessilia_core.execution.causal_executor import execute_causal_plan
from acessilia_core.pipeline.formula_conversions import (
    document_variables,
    record_conversion,
)
from acessilia_core.pipeline.handlers import formula as formula_handlers
from acessilia_core.planning.causal_plan import CausalPlanError
from acessilia_core.toolbox.toolbox_math_tools import MathCapabilityUnavailable
from acessilia_sdk.toolbox.errors import ToolboxError

FULL = frozenset({"math.recognize@1", "math.convert@1", "math.verbalize@1"})
LATEX = r"a(b+c) = \frac{1}{2}"


def _manifest(*texts):
    return build_manifest(
        [build_element(f"f{index}", "formula", text=text, metadata={}, reading_order=index)
         for index, text in enumerate(texts or (LATEX,), start=1)],
        [],
    )


def _writer(key, value="x"):
    """A handler that records ``key`` on each formula, as the real ones do."""

    def handler(manifest, element_ids):
        variables = document_variables(manifest)
        for element in manifest.elements:
            if element.id in element_ids:
                element.metadata[key] = value
                record_conversion(element, key, value, variables)
        return ActionOutcome("succeeded", key)

    return handler


def _registry(**overrides):
    handlers = {"math.convert@1": _writer("mathml", "<math/>"), "math.verbalize@1": _writer("verbalization", "fala")}
    handlers.update(overrides)
    return CausalActionRegistry(handlers)


def _planned(manifest, offered=FULL - {"math.recognize@1"}, allow=True):
    result = SearchPlanner().plan(manifest, offered=offered, allow_degraded_delivery=allow)
    assert result.plan is not None
    return result.plan, result.problem


# --- the registry and the production actions ----------------------------------------


def test_handlers_are_registered_by_capability_version():
    with pytest.raises(ValueError, match="capability@version"):
        CausalActionRegistry({"convert-formula-to-mathml": _writer("mathml")})
    assert formula_action_registry(default_core_config()).refs() == {"math.convert@1", "math.verbalize@1"}


def test_the_production_actions_record_results_and_provenance(monkeypatch):
    monkeypatch.setattr(formula_handlers, "toolbox_convert_latex", lambda latex, **_: f"<math>{latex}</math>")
    monkeypatch.setattr(formula_handlers, "toolbox_verbalize_latex", lambda latex, **_: "a vezes b")
    manifest = _manifest()
    registry = formula_action_registry(default_core_config())
    for ref in ("math.convert@1", "math.verbalize@1"):
        assert registry.get(ref)(manifest, ("f1",)).status == "succeeded"
    metadata = manifest.elements[0].metadata
    assert metadata["mathml"].startswith("<math>") and metadata["verbalization"]
    assert {"mathml", "verbalization"} <= set(metadata["formula_conversion"])


def test_an_unavailable_capability_and_a_rejected_formula_are_told_apart(monkeypatch):
    def down(latex, **_):
        raise MathCapabilityUnavailable("math.convert", ToolboxError("down"))

    registry = formula_action_registry(default_core_config())
    monkeypatch.setattr(formula_handlers, "toolbox_convert_latex", down)
    assert registry.get("math.convert@1")(_manifest(), ("f1",)) == ActionOutcome("unavailable", "MathML: ToolboxError")
    monkeypatch.setattr(formula_handlers, "toolbox_convert_latex", lambda latex, **_: "")
    assert registry.get("math.convert@1")(_manifest(), ("f1",)).status == "failed"
    assert registry.get("math.convert@1")(_manifest(), ("f9",)).status == "failed"


# --- execution ----------------------------------------------------------------------------


def test_a_plan_runs_and_each_effect_is_confirmed_by_observation():
    manifest = _manifest()
    plan, problem = _planned(manifest)
    journal = []
    execution = execute_causal_plan(manifest, plan, problem, _registry(), on_step=journal.append)
    assert execution.outcome == "completed" and execution.deliveries == {"f1": "deliver-formula"}
    assert [step.status for step in execution.steps] == ["confirmed"] * 3
    assert journal == list(execution.steps) and {step.plan_sha256 for step in journal} == {plan.plan_sha256}
    assert ("f1", ("has-latex", "has-mathml", "has-speech")) in execution.steps[-1].observed


def test_a_handler_that_claims_success_without_the_result_is_not_believed():
    manifest = _manifest()
    plan, problem = _planned(manifest)
    liar = _registry(**{"math.convert@1": lambda manifest, ids: ActionOutcome("succeeded", "done")})
    execution = execute_causal_plan(manifest, plan, problem, liar)
    assert execution.outcome == "replan-required"
    assert execution.failed_step.status == "effect-not-observed" and execution.failed_step.binding == "math.convert@1"
    assert len(execution.steps) == [step.action for step in plan.steps].index("convert-formula-to-mathml") + 1


@pytest.mark.parametrize(
    ("handler", "status"),
    [
        pytest.param(lambda manifest, ids: ActionOutcome("unavailable", "down"), "unavailable", id="unavailable"),
        pytest.param(lambda manifest, ids: ActionOutcome("failed", "rejected"), "failed", id="failed"),
        pytest.param(lambda manifest, ids: 1 / 0, "failed", id="raises"),
    ],
)
def test_a_step_that_does_not_succeed_stops_the_run(handler, status):
    manifest = _manifest()
    plan, problem = _planned(manifest)
    execution = execute_causal_plan(manifest, plan, problem, _registry(**{"math.verbalize@1": handler}))
    assert execution.outcome == "replan-required" and execution.failed_step.status == status
    assert "deliver-formula" not in [step.action for step in execution.steps]


def test_a_binding_without_a_handler_is_unavailable():
    manifest = _manifest()
    plan, problem = _planned(manifest)
    execution = execute_causal_plan(manifest, plan, problem, CausalActionRegistry({"math.convert@1": _writer("mathml")}))
    assert execution.failed_step.status == "unavailable" and "no handler" in execution.failed_step.message


def test_a_plan_for_an_older_manifest_runs_nothing():
    manifest = _manifest()
    plan, problem = _planned(manifest)
    manifest.elements[0].metadata["note"] = "changed"
    execution = execute_causal_plan(manifest, plan, problem, _registry())
    assert execution.outcome == "stale-plan" and not execution.steps


def test_a_tampered_plan_is_refused_before_any_call():
    manifest = _manifest()
    plan, problem = _planned(manifest)
    calls = []
    registry = _registry(**{"math.convert@1": lambda manifest, ids: calls.append(ids) or ActionOutcome("succeeded")})
    with pytest.raises(CausalPlanError):
        execute_causal_plan(manifest, plan.model_copy(update={"expected_total_cost": 0}), problem, registry)
    assert not calls


def test_a_degraded_delivery_is_confirmed_by_its_preconditions():
    manifest = _manifest()
    plan, problem = _planned(manifest, offered=frozenset({"math.convert@1"}))
    assert [step.action for step in plan.steps] == ["deliver-formula-degraded"]
    execution = execute_causal_plan(manifest, plan, problem, _registry())
    assert execution.outcome == "completed" and execution.deliveries == {"f1": "deliver-formula-degraded"}


def test_a_content_change_during_a_step_invalidates_the_old_results():
    # #840: a step that rewrites a formula drops the results made from the
    # old content, so the next step's observation does not see them.
    manifest = _manifest()
    plan, problem = _planned(manifest)
    def verbalize_then_rewrite(manifest, ids):
        outcome = _writer("verbalization", "fala")(manifest, ids)
        manifest.elements[0].text = r"x = \frac{3}{4}"
        return outcome

    registry = _registry(**{"math.verbalize@1": verbalize_then_rewrite})
    execution = execute_causal_plan(manifest, plan, problem, registry)
    assert execution.outcome == "replan-required" and execution.failed_step.status == "effect-not-observed"
    assert "verbalization" not in manifest.elements[0].metadata
