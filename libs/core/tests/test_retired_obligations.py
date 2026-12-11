"""Retired obligation kinds leave older manifests before planning (#804, #986, #993).

The generic retirement and checkpoint migration are exercised for every
retired kind; the kind-specific checks follow them. A method that left the
catalogue while its kind stayed (``table-specialist``, #1138) is covered at
the end: the saved manifest stays valid and the method is never planned.
"""

from __future__ import annotations

import json

import pytest
from core_config_support import default_core_config
from pddl_support import (
    NOW,
    build_element,
    build_manifest,
    build_obligation,
    build_orchestrator,
)

from acessilia_core.manifest.builder import (
    DEFAULT_METHOD_COSTS,
    OBLIGATION_BY_TYPE,
    TYPE_BOUND_V23_KINDS,
    V23_OBLIGATION_BY_KIND,
    _derive_processing_needs,
    inspect_document_needs,
)
from acessilia_core.manifest.detectors import detect_page_fusion_needs
from acessilia_core.manifest.detectors.types import NeedCandidate, materialize_needs
from acessilia_core.manifest.models import (
    ObligationAttempt,
    Observation,
    ProcessingManifest,
    validate_obligation_graph,
)
from acessilia_core.manifest.reconciliation import (
    build_element_obligation,
    reconcile_reclassified_element,
)
from acessilia_core.manifest.retired import (
    LEGACY_V23_METHODS,
    RETIRED_OBLIGATION_KINDS,
    RETIREMENT_POLICY_VERSION,
    RetiredObligationsAudit,
    retire_obligations,
    retired_kinds,
)
from acessilia_core.pipeline.document_obligations import reconcile_document_steps
from acessilia_core.pipeline.handlers.registry import METHOD_HANDLERS
from acessilia_core.pipeline.obligations import _formula_has_readable_content
from acessilia_core.pipeline.retired_checkpoints import (
    migrate_plan_checkpoint,
    resumed_without_retired,
)
from acessilia_core.planning.models import DomainIdentity, NominalPlan, PlanStep
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.planning.toolbox_gate import LOCAL_METHODS
from acessilia_core.ports import PHASE_ENRICHED, PHASE_EXECUTION, PHASE_PLAN, RunOutcome

#: Retired kind -> (target type, legacy text, legacy methods, metadata it wrote).
RETIRED = {
    "normalize-formula": (
        "formula", "$ x + y $", ["latex-normalizer", "mathml", "human-review"],
        ("latex_normalized", "x + y"),
    ),
    "guard-repetition": (
        "paragraph", "5 fim", ["rep-guard", "human-review"],
        ("repetition_guard", {"tokens_cut": 9}),
    ),
    # Wrote no metadata of its own; any unrelated metadata must survive.
    "preserve-code-semantics": (
        "code", "\t\t", ["pandoc-code", "human-review"], ("keep", 1),
    ),
}
RETIRED_METHODS = {
    "latex-normalizer": "normalize-formula",
    "rep-guard": "guard-repetition",
    "pandoc-code": "preserve-code-semantics",
}
retired = pytest.mark.parametrize("kind", sorted(RETIRED))


def _legacy_manifest(status: str = "candidate", kind: str = "normalize-formula") -> ProcessingManifest:
    """An older Core's manifest: a ``kind`` obligation in ``status``, its
    observation and metadata, and a live obligation that depends on it."""
    element_type, text, methods, (key, value) = RETIRED[kind]
    target = build_element("t1", element_type, text=text)
    target.metadata[key] = value
    paragraph = build_element("p1", "paragraph", text="Text.", reading_order=2)
    legacy = build_obligation(kind, ["t1"], methods)
    legacy.id = "legacy-t1"
    legacy.status = status
    other = build_obligation("join-tail-blocks", ["p1"], ["tailjoin", "human-review"])
    other.id = "tail-p1"
    other.dependencies = ["legacy-t1"]
    manifest = build_manifest([target, paragraph], [legacy, other])
    manifest.observations = [
        Observation(
            id="observation-t1", kind=f"{kind}-detected", severity="info",
            message="evidence", target_ids=["t1"], evidence={"before": text},
        )
    ]
    manifest.summary.observation_count = len(manifest.observations)
    return manifest


@retired
@pytest.mark.parametrize("status", ["candidate", "satisfied", "failed"])
def test_retire_removes_every_status_and_its_edges(status, kind) -> None:
    manifest = _legacy_manifest(status, kind)

    removed = retire_obligations(manifest)

    assert removed == ["legacy-t1"]
    assert [item.id for item in manifest.obligations] == ["tail-p1"]
    assert manifest.obligations[0].dependencies == []
    assert manifest.summary.obligation_count == 1
    validate_obligation_graph(manifest)


@retired
def test_retire_keeps_observations_text_and_written_metadata(kind) -> None:
    manifest = _legacy_manifest(kind=kind)
    _, text, _, (key, value) = RETIRED[kind]
    observations = list(manifest.observations)

    retire_obligations(manifest)

    assert manifest.observations == observations
    assert manifest.elements[0].text == text
    assert manifest.elements[0].metadata[key] == value


@retired
def test_retire_is_a_no_op_without_retired_kinds(kind) -> None:
    manifest = _legacy_manifest(kind=kind)
    retire_obligations(manifest)
    before = manifest.model_dump()

    assert retire_obligations(manifest) == []
    assert manifest.model_dump() == before


@retired
def test_the_reconciliation_retires_before_planning_and_is_idempotent(kind) -> None:
    manifest = _legacy_manifest(kind=kind)

    reconcile_document_steps(manifest)
    once = manifest.model_dump()
    reconcile_document_steps(manifest)

    assert all(item.kind not in RETIRED_OBLIGATION_KINDS for item in manifest.obligations)
    assert manifest.model_dump() == once
    validate_obligation_graph(manifest)


def test_both_retired_kinds_leave_one_manifest_together() -> None:
    manifest = _legacy_manifest(kind="normalize-formula")
    guard = build_obligation("guard-repetition", ["p1"], RETIRED["guard-repetition"][2])
    guard.id = "legacy-p1"
    guard.status = "failed"
    manifest.obligations[1].dependencies.append("legacy-p1")
    manifest.obligations.append(guard)

    assert retired_kinds(manifest) == ["guard-repetition", "normalize-formula"]
    assert retire_obligations(manifest) == ["legacy-t1", "legacy-p1"]
    assert [item.id for item in manifest.obligations] == ["tail-p1"]
    assert manifest.obligations[0].dependencies == []
    assert manifest.summary.obligation_count == 1
    validate_obligation_graph(manifest)


@pytest.mark.parametrize(("method", "kind"), sorted(RETIRED_METHODS.items()))
def test_the_retired_method_is_gone_from_every_catalogue(method, kind) -> None:
    assert RETIRED_OBLIGATION_KINDS.keys() == RETIRED.keys()
    assert method not in METHOD_HANDLERS
    assert method not in DEFAULT_METHOD_COSTS
    assert method not in LOCAL_METHODS
    specs = {kind: methods for kind, _, methods in OBLIGATION_BY_TYPE.values()}
    specs.update((name, methods) for name, (_, methods) in V23_OBLIGATION_BY_KIND.items())
    assert specs[kind] == []


def test_a_delimited_formula_is_neither_observed_nor_planned() -> None:
    formula = build_element("f1", "formula", text="$ x + y $")

    observations, obligations = inspect_document_needs([formula])

    assert observations == []
    assert obligations == []


def test_a_historical_manifest_with_normalize_formula_detected_still_validates() -> None:
    payload = _legacy_manifest(kind="normalize-formula").model_dump(mode="json", by_alias=True)

    manifest = ProcessingManifest.model_validate(payload)

    assert [item.kind for item in manifest.observations] == ["normalize-formula-detected"]


def test_an_observation_only_kind_refuses_to_plan() -> None:
    formula = build_element("f1", "formula", text="$x$")
    candidate = NeedCandidate("normalize-formula", [formula], {})

    with pytest.raises(ValueError, match="no admissible method"):
        materialize_needs(
            [candidate], obligation_specs=V23_OBLIGATION_BY_KIND, method_costs=DEFAULT_METHOD_COSTS
        )


@retired
def test_retired_kinds_names_what_a_manifest_still_holds(kind) -> None:
    manifest = _legacy_manifest(kind=kind)
    assert retired_kinds(manifest) == [kind]
    retire_obligations(manifest)
    assert retired_kinds(manifest) == []


def test_a_legacy_formula_whose_only_content_is_latex_normalized_is_not_readable() -> None:
    """#977 review, 2.6: no renderer shows ``latex_normalized``,
    so a formula with only that field keeps ``verbalize-formula`` critical."""
    formula = build_element("f1", "formula", text="")
    formula.metadata["latex_normalized"] = "x + y"
    verbalize = build_obligation("verbalize-formula", ["f1"], ["mathml", "human-review"])
    manifest = build_manifest([formula], [verbalize])

    assert not _formula_has_readable_content(verbalize, manifest)


@pytest.mark.parametrize(
    ("text", "mathml", "readable"),
    [
        pytest.param("", "<math><mi>x</mi></math>", True, id="valid-mathml-alone"),
        pytest.param("", "<p>not MathML</p>", False, id="invalid-mathml-alone"),
        pytest.param("", "   ", False, id="blank-mathml-alone"),
        pytest.param("x + y", "<p>not MathML</p>", True, id="invalid-mathml-with-text"),
        pytest.param("x + y", "<math><mi>x</mi></math>", True, id="valid-mathml-with-text"),
    ],
)
def test_the_2_4_readability_gate_counts_mathml_only_when_it_is_mathml(text, mathml, readable) -> None:
    """#1059 review: a non-empty value that is not MathML exports nothing readable, in the 2.4 profile too."""
    formula = build_element("f1", "formula", text=text)
    formula.metadata["mathml"] = mathml
    verbalize = build_obligation("verbalize-formula", ["f1"], ["mathml", "human-review"])
    manifest = build_manifest([formula], [verbalize])

    assert _formula_has_readable_content(verbalize, manifest) is readable


@pytest.mark.parametrize(
    ("text", "readable"),
    [
        pytest.param(r"\begin{equation}x + y\end{equation}", True, id="equation-env-with-content"),
        pytest.param(r"\begin{equation}   \end{equation}", False, id="equation-env-whitespace-only"),
    ],
)
def test_the_readability_gate_sees_through_an_equation_environment(text, readable) -> None:
    """#1121: bare_latex (the gate's normalize_latex) now strips one outer
    \\begin{equation} wrapper, so a whitespace-only one is no longer mistaken
    for readable LaTeX just because it still contains the wrapper's text."""
    formula = build_element("f1", "formula", text=text)
    verbalize = build_obligation("verbalize-formula", ["f1"], ["mathml", "human-review"])
    manifest = build_manifest([formula], [verbalize])

    assert _formula_has_readable_content(verbalize, manifest) is readable


def _plan_state(manifest: ProcessingManifest, selected: list[str], **recovery) -> dict:
    plan = NominalPlan(
        plan_id="plan-legacy",
        generated_at=NOW,
        manifest_id=manifest.manifest_id,
        manifest_revision=1,
        manifest_sha256="a" * 64,
        planner="heuristic",
        domain=DomainIdentity(
            name="acessilia", version="2.4", domain_sha256="b" * 64, description_sha256="c" * 64
        ),
        problem_name="prob-1",
        problem_sha256="d" * 64,
        selected_obligations=selected,
        expected_total_cost=0,
        steps=[PlanStep(index=0, action="complete-job")],
    )
    return {
        "plan": plan.model_dump(mode="json", by_alias=True),
        "manifest": manifest.model_dump(mode="json"),
        "availability": {"mode": "enforce"},
        "previous_signature": "signature-before-the-removal",
        **recovery,
    }


def _migrate(state: dict):
    saved = ProcessingManifest.model_validate(state["manifest"])
    return migrate_plan_checkpoint(state, saved, default_core_config().toolbox)


@retired
def test_a_plan_checkpoint_without_retired_kinds_is_not_migrated(kind) -> None:
    manifest = _legacy_manifest(kind=kind)
    retire_obligations(manifest)

    assert _migrate(_plan_state(manifest, ["tail-p1"])) is None


@retired
@pytest.mark.parametrize(("replans", "discoveries"), [(1, 1), (3, 5)], ids=["partial", "spent"])
def test_a_migrated_plan_keeps_its_recovery_budgets(replans, discoveries, kind) -> None:
    """#977 review, 2.2: the migration spends no budget and grants none."""
    method = RETIRED[kind][2][0]
    state = _plan_state(
        _legacy_manifest(kind=kind),
        ["legacy-t1", "tail-p1"],
        replans=replans,
        discoveries=discoveries,
        admission_deferred_ids=["tail-p1", "legacy-t1"],
        gated=[method, "tailjoin"],
    )

    seed = _migrate(state)

    assert seed is not None
    assert (seed.replans, seed.discoveries) == (replans, discoveries)
    assert seed.admission_deferred_ids == ("tail-p1",)
    # Only the work the saved plan had admitted, without the retired one.
    assert seed.roots == ["tail-p1"]
    assert seed.gated == ["tailjoin"]
    assert [item.id for item in seed.manifest.obligations] == ["tail-p1"]
    assert seed.manifest.obligations[0].dependencies == []
    assert seed.availability.mode == "enforce"


@retired
def test_a_resumed_execution_manifest_loses_its_retired_obligations(kind) -> None:
    manifest = _legacy_manifest("satisfied", kind)

    resumed = resumed_without_retired(manifest)

    assert retired_kinds(resumed) == []
    validate_obligation_graph(resumed)


def test_a_code_block_is_observed_but_not_planned() -> None:
    """#993: the payload builder normalizes every code block, so the code
    observation stays and no ``preserve-code-semantics`` is planned."""
    code = build_element("c1", "code", text="public class A { int x; }")

    observations, obligations = _derive_processing_needs([code])

    assert [item.kind for item in observations] == ["code-requires-processing"]
    assert obligations == []


def test_reclassifying_a_picture_as_code_plans_nothing_and_drops_its_edges() -> None:
    """#993: a picture read as code loses ``describe-image``; the code kind
    is observation only, so no obligation replaces it and edges on the
    removed one are dropped instead of pointing at a missing id."""
    element = build_element("x1", "picture", text="")
    describe = build_element_obligation(
        element, kind="describe-image", methods=["vision-description", "human-review"],
        method_costs=DEFAULT_METHOD_COSTS, rationale="picture",
    )
    tail = build_obligation("join-tail-blocks", ["x1"], ["tailjoin", "human-review"])
    tail.dependencies = [describe.id]
    manifest = build_manifest([element], [describe, tail])
    element.type = "code"

    reconcile_reclassified_element(
        manifest, element, previous_type="picture", obligation_by_type=OBLIGATION_BY_TYPE,
        type_bound_v23_kinds=TYPE_BOUND_V23_KINDS, method_costs=DEFAULT_METHOD_COSTS,
    )

    assert [item.kind for item in manifest.obligations] == ["join-tail-blocks"]
    assert manifest.obligations[0].dependencies == []
    assert [item.kind for item in manifest.observations] == ["code-requires-processing"]
    validate_obligation_graph(manifest)


def test_observation_only_kinds_are_exactly_the_retired_ones() -> None:
    """#997 review: an empty method list means observation only. Every such
    kind is retired, and every retired kind plans nothing, so a list emptied
    by mistake fails here instead of silently stopping a type's planning."""
    element_kinds = {kind for kind, _, methods in OBLIGATION_BY_TYPE.values() if not methods}
    v23_kinds = {kind for kind, (_, methods) in V23_OBLIGATION_BY_KIND.items() if not methods}

    assert element_kinds | v23_kinds == set(RETIRED_OBLIGATION_KINDS)


def _attempt(method: str, status: str, message: str) -> ObligationAttempt:
    return ObligationAttempt(
        method=method,
        status=status,  # type: ignore[arg-type]
        started_at=NOW,
        completed_at=NOW,
        message=message,
    )


def test_retire_records_policy_version_ids_and_attempt_history_without_messages() -> None:
    """#979: removing satisfied/failed obligations records policy version, ids
    and attempt outcomes at the audit boundary without leaking free-text messages."""
    manifest = _legacy_manifest("satisfied", kind="normalize-formula")
    manifest.obligations[0].attempts = [
        _attempt("latex-normalizer", "succeeded", "private user formula $x+y$")
    ]
    failed_guard = build_obligation(
        "guard-repetition", ["p1"], RETIRED["guard-repetition"][2]
    )
    failed_guard.id = "legacy-p1"
    failed_guard.status = "failed"
    failed_guard.attempts = [
        _attempt("rep-guard", "failed", "sensitive paragraph text"),
    ]
    manifest.obligations.append(failed_guard)
    manifest.summary.obligation_count = len(manifest.obligations)

    baseline = manifest.model_copy(deep=True)
    retire_obligations(baseline)

    recorded: list[RetiredObligationsAudit] = []
    removed = retire_obligations(manifest, on_retired=recorded.append, phase=PHASE_PLAN)

    assert removed == ["legacy-t1", "legacy-p1"]
    assert manifest.model_dump() == baseline.model_dump()
    assert len(recorded) == 1
    payload = recorded[0].to_dict()
    assert payload == {
        "policy_version": RETIREMENT_POLICY_VERSION,
        "removed_ids": ["legacy-t1", "legacy-p1"],
        "obligations": [
            {
                "id": "legacy-t1",
                "kind": "normalize-formula",
                "status": "satisfied",
                "attempts": [{"method": "latex-normalizer", "status": "succeeded"}],
                "phase": PHASE_PLAN,
            },
            {
                "id": "legacy-p1",
                "kind": "guard-repetition",
                "status": "failed",
                "attempts": [{"method": "rep-guard", "status": "failed"}],
                "phase": PHASE_PLAN,
            },
        ],
    }
    assert "private user formula" not in str(payload)
    assert "sensitive paragraph text" not in str(payload)


def test_retire_does_not_emit_audit_record_when_nothing_is_retired() -> None:
    manifest = _legacy_manifest(kind="normalize-formula")
    retire_obligations(manifest)
    recorded: list[RetiredObligationsAudit] = []

    assert retire_obligations(manifest, on_retired=recorded.append, phase=PHASE_ENRICHED) == []
    assert recorded == []


def test_run_outcome_accumulates_retired_obligations_across_phases() -> None:
    outcome = RunOutcome()
    assert outcome.retired_obligations is None

    outcome.record_retired_obligations(
        policy_version=RETIREMENT_POLICY_VERSION,
        removed_ids=["legacy-t1"],
        obligations=[
            {
                "id": "legacy-t1",
                "kind": "normalize-formula",
                "status": "candidate",
                "attempts": [],
                "phase": PHASE_ENRICHED,
            }
        ],
    )
    # Later phase sees the same obligation closed with a recorded attempt.
    outcome.record_retired_obligations(
        policy_version=RETIREMENT_POLICY_VERSION,
        removed_ids=["legacy-t1", "legacy-p1"],
        obligations=[
            {
                "id": "legacy-t1",
                "kind": "normalize-formula",
                "status": "satisfied",
                "attempts": [{"method": "latex-normalizer", "status": "succeeded"}],
                "phase": PHASE_PLAN,
            },
            {
                "id": "legacy-p1",
                "kind": "guard-repetition",
                "status": "failed",
                "attempts": [{"method": "rep-guard", "status": "failed"}],
                "phase": PHASE_PLAN,
            },
        ],
    )
    # Replaying the exact same entry is idempotent.
    outcome.record_retired_obligations(
        policy_version=RETIREMENT_POLICY_VERSION,
        removed_ids=["legacy-t1"],
        obligations=[
            {
                "id": "legacy-t1",
                "kind": "normalize-formula",
                "status": "candidate",
                "attempts": [],
                "phase": PHASE_ENRICHED,
            }
        ],
    )

    assert outcome.retired_obligations == {
        "policy_version": RETIREMENT_POLICY_VERSION,
        "removed_ids": ["legacy-t1", "legacy-p1"],
        "obligations": [
            {
                "id": "legacy-t1",
                "kind": "normalize-formula",
                "status": "candidate",
                "attempts": [],
                "phase": PHASE_ENRICHED,
            },
            {
                "id": "legacy-t1",
                "kind": "normalize-formula",
                "status": "satisfied",
                "attempts": [{"method": "latex-normalizer", "status": "succeeded"}],
                "phase": PHASE_PLAN,
            },
            {
                "id": "legacy-p1",
                "kind": "guard-repetition",
                "status": "failed",
                "attempts": [{"method": "rep-guard", "status": "failed"}],
                "phase": PHASE_PLAN,
            },
        ],
    }

    with pytest.raises(ValueError, match="conflicting retirement policy versions"):
        outcome.record_retired_obligations(
            policy_version="retired-obligations@999",
            removed_ids=["legacy-x"],
        )

    outcome.mark_cached()
    assert outcome.result_origin == "cache"
    assert outcome.reused_phases == []
    assert outcome.retired_obligations is None


def test_checkpoint_retirement_helpers_forward_audit_records() -> None:
    manifest = _legacy_manifest("satisfied", kind="normalize-formula")
    manifest.obligations[0].attempts = [
        _attempt("latex-normalizer", "succeeded", "normalized")
    ]
    state = _plan_state(manifest, ["legacy-t1", "tail-p1"])
    plan_records: list[RetiredObligationsAudit] = []

    seed = migrate_plan_checkpoint(
        state,
        ProcessingManifest.model_validate(state["manifest"]),
        default_core_config().toolbox,
        on_retired=plan_records.append,
    )

    assert seed is not None
    assert len(plan_records) == 1
    assert plan_records[0].policy_version == RETIREMENT_POLICY_VERSION
    assert plan_records[0].removed_ids == ("legacy-t1",)
    assert plan_records[0].obligations[0].phase == PHASE_PLAN
    assert plan_records[0].obligations[0].status == "satisfied"
    assert [a.to_dict() for a in plan_records[0].obligations[0].attempts] == [
        {"method": "latex-normalizer", "status": "succeeded"}
    ]

    exec_records: list[RetiredObligationsAudit] = []
    resumed_without_retired(
        ProcessingManifest.model_validate(state["manifest"]),
        on_retired=exec_records.append,
    )
    assert len(exec_records) == 1
    assert exec_records[0].policy_version == RETIREMENT_POLICY_VERSION
    assert exec_records[0].removed_ids == ("legacy-t1",)
    assert exec_records[0].obligations[0].phase == PHASE_EXECUTION

    replan_records: list[RetiredObligationsAudit] = []
    reconcile_document_steps(
        ProcessingManifest.model_validate(state["manifest"]),
        replan=True,
        on_retired=replan_records.append,
        phase="replan",
    )
    assert len(replan_records) == 1
    assert replan_records[0].policy_version == RETIREMENT_POLICY_VERSION
    assert replan_records[0].removed_ids == ("legacy-t1",)
    assert replan_records[0].obligations[0].phase == "replan"


def _saved_table_manifest(tmp_path, *, smart_fusion_failed: bool) -> ProcessingManifest:
    """A manifest saved before #1138, written to disk and loaded again."""
    manifest = build_manifest(
        [build_element("t1", "table")],
        [build_obligation("select-table-source", ["t1"], ["human-review"])],
    )
    payload = manifest.model_dump(mode="json", by_alias=True)
    saved = payload["obligations"][0]
    saved["admissible_methods"] = ["table-smart-fusion", "table-specialist", "human-review"]
    saved["method_costs"] = {"table-smart-fusion": 20, "table-specialist": 45, "human-review": 100}
    if smart_fusion_failed:
        saved["attempts"] = [{
            "method": "table-smart-fusion", "status": "failed",
            "started_at": NOW.isoformat(), "completed_at": NOW.isoformat(),
        }]
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return ProcessingManifest.model_validate_json(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("unavailable", [[], ["table-specialist"]])
@pytest.mark.parametrize(
    ("smart_fusion_failed", "planned"),
    # Once the cheaper method failed, the retired one (45) would beat
    # human review (100) if it were available.
    [(False, "table-smart-fusion"), (True, "human-review")],
)
def test_a_saved_manifest_with_a_retired_method_plans_without_it(
    tmp_path, smart_fusion_failed, planned, unavailable
) -> None:
    manifest = _saved_table_manifest(tmp_path, smart_fusion_failed=smart_fusion_failed)

    compiled, plan = PlannerAgent().plan(manifest, unavailable_methods=unavailable)

    assert "table-specialist" in manifest.obligations[0].admissible_methods
    assert "table-specialist" not in compiled.projection.available_methods
    assert "table-specialist" not in compiled.projection.runnable_methods
    assert [step.method for step in plan.steps if step.obligation_id] == [planned]


def test_the_orchestrator_still_reports_the_retired_method_as_unavailable(tmp_path) -> None:
    manifest = _saved_table_manifest(tmp_path, smart_fusion_failed=False)
    assert build_orchestrator()._unavailable_methods(manifest) == ["table-specialist"]


def test_a_new_manifest_never_proposes_a_retired_method() -> None:
    for kind, methods in LEGACY_V23_METHODS.items():
        assert not methods & set(V23_OBLIGATION_BY_KIND[kind][1])
        assert not methods & set(DEFAULT_METHOD_COSTS)
        assert not methods & set(METHOD_HANDLERS)

    elements = [build_element("p1", "paragraph", text="Text."), build_element("t1", "table")]
    candidates = detect_page_fusion_needs(elements, {"table_divergence": True}, 1, judge=False)
    table = [item for item in candidates if item.kind == "select-table-source"]
    _, obligations = materialize_needs(
        table, obligation_specs=V23_OBLIGATION_BY_KIND, method_costs=DEFAULT_METHOD_COSTS
    )

    assert [item.admissible_methods for item in obligations] == [
        ["table-smart-fusion", "human-review"]
    ]


def _saved_adjudication_manifest(tmp_path) -> ProcessingManifest:
    """A checkpoint saved before #1130, written to disk and loaded again.

    Its ``adjudicate-page`` obligation still declares ``agreement-rule``, the
    router method ``D-F2-3`` retired: the method must stay legal in the saved
    manifest and never be planned, while the kind and its remaining methods
    (the VLM judge and review) keep serving it.
    """
    manifest = build_manifest(
        [build_element("p1", "paragraph", text="Text.")],
        [build_obligation("adjudicate-page", ["p1"], ["human-review"])],
    )
    payload = manifest.model_dump(mode="json", by_alias=True)
    saved = payload["obligations"][0]
    saved["admissible_methods"] = ["vlm-pairwise-judge", "agreement-rule", "human-review"]
    saved["method_costs"] = {
        "vlm-pairwise-judge": 40,
        "agreement-rule": 5,
        "human-review": 100,
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return ProcessingManifest.model_validate_json(path.read_text(encoding="utf-8"))


def test_a_saved_manifest_with_agreement_rule_stays_valid_and_is_never_planned(
    tmp_path,
) -> None:
    manifest = _saved_adjudication_manifest(tmp_path)

    compiled, plan = PlannerAgent().plan(manifest)

    assert "agreement-rule" in manifest.obligations[0].admissible_methods
    assert "agreement-rule" not in compiled.projection.available_methods
    assert "agreement-rule" not in compiled.projection.runnable_methods
    # The judge is the plan; the retired method never runs, and nothing turns
    # the obligation into a silent routing decision or a false success.
    assert [step.method for step in plan.steps if step.obligation_id] == [
        "vlm-pairwise-judge"
    ]
    assert build_orchestrator()._unavailable_methods(manifest) == ["agreement-rule"]


def test_the_retired_router_never_becomes_a_routing_decision() -> None:
    """No ``agreement_route`` replaces it: the retired method writes nothing."""
    from acessilia_core.pipeline.handlers.registry import METHOD_HANDLERS

    assert "agreement-rule" not in METHOD_HANDLERS
    assert "agreement_route" not in METHOD_HANDLERS
    assert "agreement_route" not in DEFAULT_METHOD_COSTS
