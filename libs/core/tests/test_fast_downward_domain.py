"""Domain 2.4 (review of #781) and composed domains (#640, ADR-0038) under Fast Downward.

Opt-in: these tests carry the ``fast_downward`` marker, which the core's pytest
config deselects (CI rejects skipped tests). Select them with
``-m fast_downward`` and set ``ACESSILIA_FAST_DOWNWARD`` to ``fast-downward.py``
(or a wrapper around a build); selected without it, they skip.

On domain 2.4 they run the internal planner and Fast Downward on the same
problem and require the same plan, for a nominal case and for a cheaper method
whose capability is not offered. On composed domains they run Fast Downward
only: the internal planner interprets domain 2.4 alone (ADR-0037).

    ACESSILIA_FAST_DOWNWARD=/path/to/fast-downward.py \\
        uv run --extra dev pytest -m fast_downward tests/test_fast_downward_domain.py -v
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from test_pddl_state_projection import _manifest, _obligation

from acessilia_core.planning.pddl_processor import CatalogueFacts
from acessilia_core.planning.planner_agent import PlannerAgent

EXECUTABLE = os.environ.get("ACESSILIA_FAST_DOWNWARD")

pytestmark = [
    pytest.mark.fast_downward,
    pytest.mark.skipif(
        not EXECUTABLE, reason="ACESSILIA_FAST_DOWNWARD is not set: Fast Downward not verified"
    ),
]

_EXTRACT = ("document.structure.extract", "docling")
_RENDER = ("pdf.render", "pymupdf")


def _compare(manifest, catalogue):
    _, plans, report = PlannerAgent().compare(
        manifest, catalogue=catalogue, fast_downward=Path(EXECUTABLE)
    )
    return plans, report


def _methods(plan) -> list[str]:
    return [step.method for step in plan.steps if step.method]


@pytest.mark.parametrize(
    ("offered", "expected"),
    [
        pytest.param(None, ["m-b"], id="every-requirement-offered"),
        pytest.param(frozenset({_EXTRACT}), ["m-a"], id="cheaper-method-not-offered"),
    ],
)
def test_fast_downward_plans_like_the_internal_planner(offered, expected):
    catalogue = CatalogueFacts(
        requirements={"m-a": frozenset({_EXTRACT}), "m-b": frozenset({_EXTRACT, _RENDER})},
        offered=offered,
    )
    manifest = _manifest(_obligation("o-1", costs={"m-a": 9, "m-b": 1}))
    plans, report = _compare(manifest, catalogue)
    assert report.outcomes["fast-downward"].status == "solved"
    assert report.comparison.verdict in {"identical", "equivalent"}
    assert _methods(plans["fast-downward"]) == expected


def test_fast_downward_parses_symbols_shared_across_types():
    catalogue = CatalogueFacts(requirements={"docling": frozenset({("docling", "docling")})})
    manifest = _manifest(_obligation("test-kind", methods=("docling", "m-a")))
    _, report = _compare(manifest, catalogue)
    assert report.outcomes["fast-downward"].status == "solved"


def test_fast_downward_plans_without_a_catalogue():
    """No catalogue: the capability and provider types are empty, and the
    `forall` in `runnable` ranges over nothing."""
    manifest = _manifest(_obligation("o-1", costs={"m-a": 9, "m-b": 1}))
    plans, report = _compare(manifest, None)
    assert report.outcomes["fast-downward"].status == "solved"
    assert report.comparison.verdict in {"identical", "equivalent"}
    assert _methods(plans["fast-downward"]) == ["m-b"]


def test_fast_downward_orders_a_document_level_obligation_first():
    """#640, M2: the document's ``enrich-tables`` precedes the tables' own
    obligations, through ``depends-on``, under both planners."""
    from pddl_support import build_element, build_manifest, build_obligation

    from acessilia_core.pipeline.obligations import add_table_enrichment_obligation

    linearize = build_obligation("linearize-table", ["t-1"], ["pandoc-table", "human-review"])
    linearize.id = "o-linearize"
    # The manifest's real costs: equal ones would let the planners break the
    # tie differently, which is not what this case checks.
    linearize.method_costs = {"pandoc-table": 15, "human-review": 100}
    manifest = build_manifest([build_element("t-1", "table")], [linearize])
    enrich = add_table_enrichment_obligation(manifest)

    plans, report = _compare(manifest, None)

    assert report.outcomes["fast-downward"].status == "solved"
    assert report.comparison.verdict in {"identical", "equivalent"}
    order = [step.obligation_id for step in plans["fast-downward"].steps if step.method]
    assert order.index(enrich.id) < order.index("o-linearize")


def test_fast_downward_describes_the_pictures_before_it_validates_them():
    """#640, M1: the document's ``describe-images`` precedes the pictures'
    ``describe-image``, through ``depends-on``, under both planners."""
    from pddl_support import build_element, build_manifest, build_obligation

    from acessilia_core.pipeline.document_obligations import (
        PICTURE_DESCRIPTION,
        reconcile_document_step,
    )

    describe = build_obligation("describe-image", ["p-1"], ["vision-description", "human-review"])
    describe.id = "o-describe"
    # The manifest's real costs: equal ones would let the planners break the
    # tie differently, which is not what this case checks.
    describe.method_costs = {"vision-description": 20, "human-review": 100}
    manifest = build_manifest([build_element("p-1", "picture", text="")], [describe])
    enrichment = reconcile_document_step(manifest, PICTURE_DESCRIPTION)

    plans, report = _compare(manifest, None)

    assert report.outcomes["fast-downward"].status == "solved"
    assert report.comparison.verdict in {"identical", "equivalent"}
    order = [step.obligation_id for step in plans["fast-downward"].steps if step.method]
    assert order.index(enrichment.id) < order.index("o-describe")


def test_fast_downward_recognizes_the_formulas_before_it_verbalizes_them():
    """#640, M3: the document's ``recognize-formulas`` precedes the formulas'
    ``verbalize-formula``, through ``depends-on``, under both planners."""
    from pddl_support import build_element, build_manifest, build_obligation

    from acessilia_core.pipeline.document_obligations import (
        FORMULA_RECOGNITION,
        reconcile_document_step,
    )

    verbalize = build_obligation("verbalize-formula", ["f-1"], ["mathml", "human-review"])
    verbalize.id = "o-verbalize"
    # The manifest's real costs: equal ones would let the planners break the
    # tie differently, which is not what this case checks.
    verbalize.method_costs = {"mathml": 20, "human-review": 100}
    manifest = build_manifest([build_element("f-1", "formula", text="")], [verbalize])
    enrichment = reconcile_document_step(manifest, FORMULA_RECOGNITION)

    plans, report = _compare(manifest, None)

    assert report.outcomes["fast-downward"].status == "solved"
    assert report.comparison.verdict in {"identical", "equivalent"}
    order = [step.obligation_id for step in plans["fast-downward"].steps if step.method]
    assert order.index(enrichment.id) < order.index("o-verbalize")


def test_fast_downward_classifies_the_formula_regions_before_reading_them():
    """#640, M4: the document's ``classify-formula-regions`` precedes the
    ``recognize-formulas`` that shares its formula, and both precede the
    formula's ``verbalize-formula``, under both planners."""
    from pddl_support import build_element, build_manifest, build_obligation

    from acessilia_core.pipeline.document_obligations import reconcile_document_steps

    verbalize = build_obligation("verbalize-formula", ["f-1"], ["mathml", "human-review"])
    verbalize.id = "o-verbalize"
    # The manifest's real costs: equal ones would let the planners break the
    # tie differently, which is not what this case checks.
    verbalize.method_costs = {"mathml": 10, "human-review": 100}
    manifest = build_manifest([build_element("f-1", "formula", text="x plus y")], [verbalize])
    reconcile_document_steps(manifest)

    plans, report = _compare(manifest, None)

    assert report.outcomes["fast-downward"].status == "solved"
    assert report.comparison.verdict in {"identical", "equivalent"}
    order = [step.obligation_id for step in plans["fast-downward"].steps if step.method]
    assert (
        order.index("obligation-classify-formula-regions")
        < order.index("obligation-recognize-formulas")
        < order.index("o-verbalize")
    )


def test_fast_downward_marks_the_inline_math_before_the_formula_conversions():
    """#640, M4b: the formula conversions wait for the document's
    ``mark-inline-math`` although they share no element, under both
    planners."""
    from pddl_support import build_element, build_manifest, build_obligation
    from test_inline_math_marking import _element

    from acessilia_core.pipeline.document_obligations import (
        INLINE_MATH,
        reconcile_document_step,
    )

    verbalize = build_obligation("verbalize-formula", ["f-1"], ["mathml", "human-review"])
    verbalize.id = "o-verbalize"
    # The manifest's real costs: equal ones would let the planners break the
    # tie differently, which is not what this case checks.
    verbalize.method_costs = {"mathml": 10, "human-review": 100}
    manifest = build_manifest(
        [_element("p-1", "paragraph", "s ( t ) = t 3", 210, 232),
         build_element("f-1", "formula", text=r"\frac{a}{b}")],
        [verbalize],
    )
    marking = reconcile_document_step(manifest, INLINE_MATH)

    plans, report = _compare(manifest, None)

    assert report.outcomes["fast-downward"].status == "solved"
    assert report.comparison.verdict in {"identical", "equivalent"}
    order = [step.obligation_id for step in plans["fast-downward"].steps if step.method]
    assert order.index(marking.id) < order.index("o-verbalize")


# --- Composed domains (#640 PR 2, ADR-0038) ---------------------------------
# Only Fast Downward runs a composed domain: the internal planner interprets
# domain 2.4 alone (ADR-0037). The fragments are test fixtures, not the
# production causal base (#934 PR 2).

_FRAGMENTS = Path(__file__).parent / "fixtures" / "fragments"


def _solve(domain_text: str, problem_text: str, tmp_path: Path) -> list[str] | None:
    """The action names of Fast Downward's plan, or ``None`` when it finds none."""
    import subprocess
    import sys

    domain = tmp_path / "domain.pddl"
    domain.write_text(domain_text, encoding="utf-8")
    problem_path = tmp_path / "problem.pddl"
    problem_path.write_text(problem_text, encoding="utf-8")
    executable = Path(EXECUTABLE).resolve()
    command = [sys.executable, str(executable)] if executable.suffix == ".py" else [str(executable)]
    completed = subprocess.run(
        [*command, str(domain), str(problem_path), "--search", "astar(blind())"],
        cwd=tmp_path, capture_output=True, text=True, timeout=300, check=False,
    )
    plans = sorted(tmp_path.glob("sas_plan*"))
    # Fast Downward's exit codes for a task proved unsolvable (translator or
    # search) or left unsolved; any other failure is an error, not "no plan".
    if completed.returncode in {10, 11, 12} and not plans:
        return None
    assert completed.returncode == 0 and plans, (completed.stderr or completed.stdout)[-2000:]
    return [
        line.strip("()").split()[0]
        for line in plans[-1].read_text(encoding="utf-8").splitlines()
        if line.startswith("(")
    ]


def _composed_plan(problem: str, tmp_path: Path) -> list[str]:
    from acessilia_core.planning.fragments import DomainFragment, compose

    base = DomainFragment.load(_FRAGMENTS / "core-workflow-test.json")
    fragments = [
        DomainFragment.load(_FRAGMENTS / f"math-{name}-1.json")
        for name in ("recognize", "convert", "verbalize")
    ]
    # The catalogue snapshot is explicit, as on any production path. These are
    # the fixtures' own fragments, at the versions they declare.
    snapshot = {"math.recognize@1", "math.convert@1", "math.verbalize@1"}
    domain_text = compose(base, fragments, offered=snapshot).text
    actions = _solve(domain_text, (_FRAGMENTS / f"problem-{problem}.pddl").read_text(encoding="utf-8"), tmp_path)
    assert actions is not None, f"no plan for {problem}"
    return actions


def test_fast_downward_composes_and_recognizes_a_formula_without_latex(tmp_path):
    actions = _composed_plan("no-latex", tmp_path)
    assert actions[0] == "recognize-formula"
    assert sorted(actions[1:3]) == ["convert-formula-to-mathml", "verbalize-formula"]
    assert actions[3:] == ["record-accessible-formula"]


def test_fast_downward_reuses_latex_already_present(tmp_path):
    actions = _composed_plan("latex-present", tmp_path)
    assert "recognize-formula" not in actions
    assert sorted(actions) == ["convert-formula-to-mathml", "record-accessible-formula", "verbalize-formula"]


def test_fast_downward_calls_no_capability_when_every_representation_holds(tmp_path):
    assert _composed_plan("all-valid", tmp_path) == ["record-accessible-formula"]


# --- The causal formula pilot (#934 PR 2) ----------------------------------
# Problems compiled from manifests by planning.causal_formulas, over the
# production fragments: no obligation, no imposed order.

_FULL = frozenset({"pdf.render@3", "math.recognize@2", "math.convert@2", "math.verbalize@2"})
_PARTIAL = frozenset({"pdf.render@3", "math.recognize@2", "math.convert@2"})
_READERS = _FULL | {"vision.formula@1"}


def _pilot_result(elements, *, offered=_FULL, allow=True, review=False):
    from pddl_support import build_manifest

    from acessilia_core.planning.causal_engine import CausalPlanningEngine

    # The production engine: Fast Downward under explicit limits, the plan
    # read back and checked by the independent validator (#934 PR 3a).
    engine = CausalPlanningEngine(fast_downward=Path(EXECUTABLE))
    return engine.plan(build_manifest(list(elements), []), offered=offered, allow_degraded_delivery=allow,
                       review_allowed=review)


def _pilot_plan(elements, tmp_path, *, offered=_FULL, allow=True, review=False) -> list[str] | None:
    """The actions of the validated plan, or ``None`` when the task is unsolvable."""
    from acessilia_core.planning.causal_plan import validate_causal_plan

    result = _pilot_result(elements, offered=offered, allow=allow, review=review)
    if result.outcome == "unsolvable":
        return None
    assert result.outcome == "solved" and result.plan is not None, (result.outcome, result.message)
    validate_causal_plan(result.plan, result.problem)
    return [step.action for step in result.plan.steps]


def _pilot_formula(element_id="f1", text=r"a(b+c) = \frac{1}{2}", *, box=True, reading_order=1, **metadata):
    from pddl_support import build_element

    from acessilia_core.manifest.models import BoundingBox, Provenance

    formula = build_element(element_id, "formula", text=text, metadata=metadata, reading_order=reading_order)
    if box:
        formula.provenance = [
            Provenance(page_number=1, bbox=BoundingBox(left=10, top=10, right=90, bottom=40, coord_origin="TOPLEFT"))
        ]
    return formula


def _pilot_converted(formula, key, value):
    from pddl_support import build_manifest

    from acessilia_core.pipeline.formula_conversions import (
        document_variables,
        record_conversion,
    )

    formula.metadata[key] = value
    record_conversion(formula, key, value, document_variables(build_manifest([formula], [])))
    return formula


def test_fast_downward_pilot_recognizes_converts_and_verbalizes_a_formula_without_latex(tmp_path):
    actions = _pilot_plan([_pilot_formula(text="a mais b")], tmp_path)
    assert actions is not None and actions[:2] == ["crop-formula-region", "recognize-formula"]
    assert sorted(actions[2:4]) == ["convert-formula-to-mathml", "verbalize-formula"]
    assert actions[4:] == ["deliver-formula"]


def test_fast_downward_pilot_prefers_math_recognize_to_the_vision_reader(tmp_path):
    actions = _pilot_plan([_pilot_formula(text="a mais b")], tmp_path, offered=_READERS)
    assert actions is not None and actions[:2] == ["crop-formula-region", "recognize-formula"]


def test_fast_downward_pilot_reads_by_vision_once_math_recognize_refused(tmp_path):
    # #934 PR 3c-2: the saved crop is read again, by the other reader; it is not rendered twice.
    from reading_support import refuse, with_crop

    refused = refuse(with_crop(_pilot_formula(text="a mais b"), tmp_path, write=False), "math.recognize")
    actions = _pilot_plan([refused], tmp_path, offered=_READERS)
    assert actions is not None and actions[0] == "read-formula-by-vision"
    assert "crop-formula-region" not in actions and "recognize-formula" not in actions


def test_fast_downward_pilot_does_not_reuse_results_recognition_replaces(tmp_path):
    # The extractor's MathML belongs to the old content. Speech needs LaTeX, so
    # the formula is recognized, and recognition drops that MathML, as the
    # handler does: it is converted again instead of being reused.
    stale = _pilot_formula(text="a mais b", mathml="<math>old</math>")
    actions = _pilot_plan([stale], tmp_path)
    assert actions is not None and actions[:2] == ["crop-formula-region", "recognize-formula"]
    assert sorted(actions[2:]) == ["convert-formula-to-mathml", "deliver-formula", "verbalize-formula"]


def test_fast_downward_pilot_does_not_recognize_a_formula_with_latex(tmp_path):
    actions = _pilot_plan([_pilot_formula()], tmp_path)
    assert actions is not None
    assert sorted(actions) == ["convert-formula-to-mathml", "deliver-formula", "verbalize-formula"]


def test_fast_downward_pilot_only_delivers_when_every_result_is_current(tmp_path):
    formula = _pilot_converted(_pilot_formula(), "mathml", "<math/>")
    _pilot_converted(formula, "verbalization", "a vezes b mais c")
    assert _pilot_plan([formula], tmp_path) == ["deliver-formula"]


def test_fast_downward_pilot_reuses_the_current_result_and_redoes_the_stale_one(tmp_path):
    from pddl_support import READ

    formula = _pilot_converted(_pilot_formula(), "verbalization", "a vezes b mais c")
    formula.metadata["mathml"] = "<math/>"  # unknown origin: kept
    variable = _pilot_formula(
        "f2", text="a = 3", reading_order=2, mathml="<math/>", verbalization="a igual a 3", **READ
    )
    # The new variable a changes the LaTeX the speech was made from.
    actions = _pilot_plan([formula, variable], tmp_path)
    assert actions is not None
    assert sorted(actions) == ["deliver-formula", "deliver-formula", "verbalize-formula"]


def test_fast_downward_pilot_degrades_only_when_the_full_route_is_not_offered(tmp_path):
    assert _pilot_plan([_pilot_formula()], tmp_path, offered=_PARTIAL - {"math.recognize@2"}) == [
        "deliver-formula-degraded"
    ]


def test_fast_downward_pilot_recognizes_then_degrades_without_the_full_route(tmp_path):
    assert _pilot_plan([_pilot_formula(text="a mais b")], tmp_path, offered=_PARTIAL) == [
        "crop-formula-region",
        "recognize-formula",
        "deliver-formula-degraded",
    ]


def test_fast_downward_pilot_finds_no_plan_when_the_policy_forbids_degradation(tmp_path):
    assert _pilot_plan([_pilot_formula(text="a mais b")], tmp_path, offered=_PARTIAL, allow=False) is None


def test_fast_downward_pilot_finds_no_plan_without_latex_or_a_crop(tmp_path):
    no_crop = _pilot_formula(text="a mais b", box=False)
    no_crop.page_number = None
    assert _pilot_plan([no_crop], tmp_path) is None


def test_fast_downward_pilot_routes_only_the_formula_without_a_route_to_review(tmp_path):
    # Under the review policy, a formula with no route left is reviewed, the
    # other is still delivered in full, and the review never wins over a route.
    no_crop = _pilot_formula("f2", text="a plus b", box=False, reading_order=2)
    no_crop.page_number = None
    plan = _pilot_plan([_pilot_formula(), no_crop], tmp_path, review=True)
    assert plan is not None and sorted(plan) == sorted([
        "convert-formula-to-mathml", "verbalize-formula", "deliver-formula", "route-formula-to-review",
    ])
    assert _pilot_plan([_pilot_formula()], tmp_path, review=True) == [
        "convert-formula-to-mathml", "verbalize-formula", "deliver-formula",
    ]


def test_fast_downward_pilot_solves_a_document_without_formulas(tmp_path):
    from pddl_support import build_element

    assert _pilot_plan([build_element("p", "paragraph", text="Texto.")], tmp_path) == []


def test_fast_downward_pilot_plans_under_explicit_limits_with_statistics():
    result = _pilot_result([_pilot_formula()])
    assert result.outcome == "solved" and result.plan is not None
    assert result.statistics["return_code"] == 0
    assert result.statistics["reported_plan_cost"] == result.plan.expected_total_cost == 30
    assert sorted(step.binding or "symbolic" for step in result.plan.steps) == [
        "math.convert@2", "math.verbalize@2", "symbolic"
    ]


# --- The causal closed loop (#934 PR 3b) ------------------------------------
# The production engine plans every round; the handlers are deterministic
# stand-ins for the Toolbox, so each scenario is reproducible.


def _loop(handlers, *, allow=True, formula=None, offered=_FULL, **kwargs):
    from pddl_support import build_manifest

    from acessilia_core.execution.causal_actions import CausalActionRegistry
    from acessilia_core.execution.causal_loop import run_causal_loop
    from acessilia_core.planning.causal_engine import CausalPlanningEngine

    manifest = build_manifest([formula or _pilot_formula()], [])
    engine = CausalPlanningEngine(fast_downward=Path(EXECUTABLE))
    return run_causal_loop(
        manifest, engine, CausalActionRegistry(handlers), offered=offered, allow_degraded_delivery=allow, **kwargs
    )


def _recording(key, value):
    from acessilia_core.execution.causal_actions import ActionOutcome

    def handler(manifest, element_ids):
        for element in manifest.elements:
            if element.id in element_ids:
                _pilot_converted(element, key, value)
        return ActionOutcome("succeeded")

    return handler


def _refusing(status):
    from acessilia_core.execution.causal_actions import ActionOutcome

    return lambda manifest, element_ids: ActionOutcome(status, "stand-in")


def test_fast_downward_loop_completes_a_formula():
    report = _loop({"math.convert@2": _recording("mathml", "<math/>"),
                    "math.verbalize@2": _recording("verbalization", "a vezes b mais c")})
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert report.calls == {"math.convert@2": 1, "math.verbalize@2": 1}


def test_fast_downward_loop_degrades_after_the_budget_is_spent():
    report = _loop({"math.convert@2": _recording("mathml", "<math/>"), "math.verbalize@2": _refusing("failed")},
                   failure_budget=2)
    assert report.withdrawn["math.verbalize@2"] == "failures-exhausted"
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered-degraded"}


def test_fast_downward_loop_proves_unsolvable_without_the_route_or_the_policy():
    report = _loop({"math.convert@2": _recording("mathml", "<math/>"), "math.verbalize@2": _refusing("unavailable")},
                   allow=False)
    assert report.withdrawn["math.verbalize@2"] == "unavailable"
    assert report.outcome == "unsolvable" and report.formulas == {"f1": "pending"}


def test_fast_downward_loop_reads_by_vision_after_math_recognize_refuses(tmp_path):
    """#934 PR 3c-2: the region is cropped once; math.recognize's refusal is observed
    and the next round plans the vision reader on the same crop."""
    from reading_support import refuse as record_refusal, with_crop

    from acessilia_core.execution.causal_actions import ActionOutcome

    def crop(manifest, element_ids):
        # As pdf.render records a crop: a reference still about the formula (#1048).
        for element in manifest.elements:
            if element.id in element_ids:
                with_crop(element, tmp_path)
        return ActionOutcome("succeeded")

    def refuse(manifest, element_ids):
        for element in manifest.elements:
            if element.id in element_ids:
                record_refusal(element, "math.recognize", {"math.recognize": 0.1})
        return ActionOutcome("declined", "stand-in")

    def read(manifest, element_ids):
        for element in manifest.elements:
            if element.id in element_ids:
                # As the real readers record an accepted reading (formula_readers).
                element.text = r"a + b"
                element.metadata["latex_markup"] = True
                element.metadata["formula_recognition"] = {"method": "vision", "confidence": 0.8}
        return ActionOutcome("succeeded")

    report = _loop(
        {"pdf.render@3": crop, "math.recognize@2": refuse, "vision.formula@1": read,
         "math.convert@2": _recording("mathml", "<math/>"), "math.verbalize@2": _recording("verbalization", "a mais b")},
        formula=_pilot_formula(text="a mais b"), offered=_READERS,
    )
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert report.calls["pdf.render@3"] == 1 and report.calls["vision.formula@1"] == 1
    # The refusal is local: nothing is withdrawn, and math.recognize spent no budget.
    assert report.replans == 1 and report.withdrawn == {}
