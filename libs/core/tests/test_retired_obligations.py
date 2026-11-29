"""Retired obligation kinds leave older manifests before planning (#804)."""

from __future__ import annotations

import pytest
from core_config_support import default_core_config
from pddl_support import NOW, build_element, build_manifest, build_obligation

from acessilia_core.manifest.builder import (
    DEFAULT_METHOD_COSTS,
    V23_OBLIGATION_BY_KIND,
    inspect_document_needs,
)
from acessilia_core.manifest.detectors.types import NeedCandidate, materialize_needs
from acessilia_core.manifest.models import ProcessingManifest, validate_obligation_graph
from acessilia_core.manifest.retired import (
    RETIRED_OBLIGATION_KINDS,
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
from acessilia_core.planning.toolbox_gate import LOCAL_METHODS


def _legacy_manifest(status: str = "candidate") -> ProcessingManifest:
    """A Core 0.3.36 manifest: a delimited formula with ``normalize-formula``."""
    formula = build_element("f1", "formula", text="$ x + y $")
    paragraph = build_element("p1", "paragraph", text="Text.", reading_order=2)
    legacy = build_obligation("normalize-formula", ["f1"], ["latex-normalizer", "mathml", "human-review"])
    legacy.id = "normalize-f1"
    legacy.status = status
    other = build_obligation("join-tail-blocks", ["p1"], ["tailjoin", "human-review"])
    other.id = "tail-p1"
    other.dependencies = ["normalize-f1"]
    return build_manifest([formula, paragraph], [legacy, other])


@pytest.mark.parametrize("status", ["candidate", "satisfied", "failed"])
def test_retire_removes_every_status_and_its_edges(status) -> None:
    manifest = _legacy_manifest(status)

    removed = retire_obligations(manifest)

    assert removed == ["normalize-f1"]
    assert [item.id for item in manifest.obligations] == ["tail-p1"]
    assert manifest.obligations[0].dependencies == []
    assert manifest.summary.obligation_count == 1
    validate_obligation_graph(manifest)


def test_retire_keeps_observations_and_written_metadata() -> None:
    manifest = _legacy_manifest()
    manifest.elements[0].metadata["latex_normalized"] = "x + y"
    observations = list(manifest.observations)

    retire_obligations(manifest)

    assert manifest.observations == observations
    assert manifest.elements[0].metadata["latex_normalized"] == "x + y"


def test_retire_is_a_no_op_without_retired_kinds() -> None:
    manifest = _legacy_manifest()
    retire_obligations(manifest)
    before = manifest.model_dump()

    assert retire_obligations(manifest) == []
    assert manifest.model_dump() == before


def test_the_reconciliation_retires_before_planning() -> None:
    manifest = _legacy_manifest()

    reconcile_document_steps(manifest)

    assert all(item.kind not in RETIRED_OBLIGATION_KINDS for item in manifest.obligations)
    validate_obligation_graph(manifest)


def test_the_retired_method_is_gone_from_every_catalogue() -> None:
    assert "latex-normalizer" not in METHOD_HANDLERS
    assert "latex-normalizer" not in DEFAULT_METHOD_COSTS
    assert "latex-normalizer" not in LOCAL_METHODS
    for kind in RETIRED_OBLIGATION_KINDS:
        assert V23_OBLIGATION_BY_KIND[kind][1] == []


def test_a_delimited_formula_is_observed_but_not_planned() -> None:
    formula = build_element("f1", "formula", text="$ x + y $")

    observations, obligations = inspect_document_needs([formula])

    assert [item.kind for item in observations] == ["normalize-formula-detected"]
    assert observations[0].evidence == {"before": "$ x + y $", "after": "x + y"}
    assert obligations == []


def test_an_observation_only_kind_refuses_to_plan() -> None:
    formula = build_element("f1", "formula", text="$x$")
    candidate = NeedCandidate("normalize-formula", [formula], {})

    with pytest.raises(ValueError, match="no admissible method"):
        materialize_needs(
            [candidate], obligation_specs=V23_OBLIGATION_BY_KIND, method_costs=DEFAULT_METHOD_COSTS
        )


def test_retired_kinds_names_what_a_manifest_still_holds() -> None:
    manifest = _legacy_manifest()
    assert retired_kinds(manifest) == ["normalize-formula"]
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


def test_a_plan_checkpoint_without_retired_kinds_is_not_migrated() -> None:
    manifest = _legacy_manifest()
    retire_obligations(manifest)

    assert _migrate(_plan_state(manifest, ["tail-p1"])) is None


@pytest.mark.parametrize(("replans", "discoveries"), [(1, 1), (3, 5)], ids=["partial", "spent"])
def test_a_migrated_plan_keeps_its_recovery_budgets(replans, discoveries) -> None:
    """#977 review, 2.2: the migration spends no budget and grants none."""
    state = _plan_state(
        _legacy_manifest(),
        ["normalize-f1", "tail-p1"],
        replans=replans,
        discoveries=discoveries,
        admission_deferred_ids=["tail-p1", "normalize-f1"],
        gated=["latex-normalizer", "tailjoin"],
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


def test_a_resumed_execution_manifest_loses_its_retired_obligations() -> None:
    manifest = _legacy_manifest("satisfied")

    resumed = resumed_without_retired(manifest)

    assert retired_kinds(resumed) == []
    validate_obligation_graph(resumed)


def test_a_legacy_guard_repetition_is_retired_with_its_edges() -> None:
    """#986: the fusion already guarded the text, so a saved
    ``guard-repetition`` is removed in every status, and its evidence stays."""
    paragraph = build_element("p1", "paragraph", text="5 fim")
    guard = build_obligation("guard-repetition", ["p1"], ["rep-guard", "human-review"])
    guard.id = "guard-p1"
    tail = build_obligation("join-tail-blocks", ["p1"], ["tailjoin", "human-review"])
    tail.dependencies = ["guard-p1"]
    manifest = build_manifest([paragraph], [guard, tail])

    assert retired_kinds(manifest) == ["guard-repetition"]
    assert retire_obligations(manifest) == ["guard-p1"]
    assert [item.kind for item in manifest.obligations] == ["join-tail-blocks"]
    assert manifest.obligations[0].dependencies == []
    validate_obligation_graph(manifest)


def test_the_retired_repetition_guard_is_gone_from_every_catalogue() -> None:
    assert "rep-guard" not in METHOD_HANDLERS
    assert "rep-guard" not in DEFAULT_METHOD_COSTS
    assert "rep-guard" not in LOCAL_METHODS
    assert V23_OBLIGATION_BY_KIND["guard-repetition"][1] == []
