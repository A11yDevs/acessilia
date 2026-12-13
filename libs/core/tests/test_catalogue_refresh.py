"""#940 (PL-04): when a replan acquires a new Toolbox catalogue observation
(``planning.catalogue_refresh``).

A failure replan after a catalogue-relevant failure takes one new
observation; a material change makes the next plan use it, and the replaced
decision stays on record with the plan it explained. Admission refusals,
cancellations and discovery replans keep the plan's decision. Refreshes are
bounded by the failure budget; nothing polls per action.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from core_config_support import core_config, toolbox_config
from pddl_support import (
    build_element,
    build_manifest,
    build_obligation,
    build_orchestrator,
)

from acessilia_core.manifest.models import ObligationAttempt
from acessilia_core.planning import toolbox_gate
from acessilia_core.planning.catalogue_refresh import reacquire, refresh_trigger
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox import snapshot_from_payloads

CONTRACT = json.loads(
    (Path(__file__).parent / "fixtures" / "toolbox-contract.json").read_text(encoding="utf-8")
)
FUSE = "dual-provider-fusion"
SINGLE = "single-provider"
REVIEW = "human-review"


def _snapshot(*, without: str | None = None):
    capabilities = [item for item in CONTRACT["capabilities"] if item["id"] != without]
    return snapshot_from_payloads(capabilities, CONTRACT["providers"], fetched_at=0.0)


def _config(gate="enforce"):
    return replace(
        core_config(fusion={"secondary_provider": "mineru"}),
        toolbox=toolbox_config(providers={"toolbox_provider": "docling"}, availability_gate=gate),
    )


def _manifest():
    """Fused extraction preferred; ``single-provider`` is the next method."""
    obligation = build_obligation("fuse-providers", ["el-1"], [FUSE, SINGLE, REVIEW])
    obligation.method_costs = {FUSE: 5, SINGLE: 20, REVIEW: 100}
    obligation.selected = True
    return build_manifest(
        [build_element(
            "el-1", "paragraph",
            text="A paragraph with enough words to make the document read as text, not as a picture.",
        )],
        [obligation],
    )


def _decision(snapshot, manifest, config):
    return toolbox_gate.evaluate(
        toolbox_gate.requested_methods(manifest), snapshot, mode="enforce",
        config=config, manifest=manifest,
    )


def _failed_after(manifest, method=FUSE):
    """``method`` ran and failed; the executor left alternatives (pending)."""
    obligation = manifest.obligations[0]
    obligation.status = "pending"
    obligation.attempts.append(ObligationAttempt(
        method=method, status="failed",
        started_at="2026-12-12T00:00:00Z", completed_at="2026-12-12T00:00:01Z",
        message="ToolboxError: capability not offered",
    ))
    return SimpleNamespace(
        replan_required=True, status="replan-required",
        steps=[SimpleNamespace(
            status="failed", failure_kind=None, method=method, obligation_id=obligation.id,
        )],
    )


class _Catalogue:
    """The shared cache, counting reads; ``snapshots`` are served in order."""

    last_error = None

    def __init__(self, *snapshots):
        self.snapshots = list(snapshots)
        self.reads = 0

    async def get(self):
        self.reads += 1
        return self.snapshots[min(self.reads, len(self.snapshots)) - 1]


# -- The trigger -------------------------------------------------------------


def test_an_ordinary_toolbox_method_failure_triggers_a_refresh():
    manifest, config = _manifest(), _config()
    report = _failed_after(manifest)
    assert refresh_trigger(report.steps, manifest, _decision(_snapshot(), manifest, config)) == [FUSE]


def test_an_admission_refusal_does_not_trigger_a_refresh():
    manifest, config = _manifest(), _config()
    report = _failed_after(manifest)
    report.steps[0].failure_kind = "admission_rejected"
    assert refresh_trigger(report.steps, manifest, _decision(_snapshot(), manifest, config)) == []


def test_a_cancellation_does_not_trigger_a_refresh():
    """A cancellation leaves the obligation ``failed``, never ``pending``
    with alternatives (#1003): nothing replans from it."""
    manifest, config = _manifest(), _config()
    report = _failed_after(manifest)
    manifest.obligations[0].status = "failed"
    assert refresh_trigger(report.steps, manifest, _decision(_snapshot(), manifest, config)) == []


def test_a_local_method_failure_does_not_trigger_a_refresh():
    manifest, config = _manifest(), _config()
    report = _failed_after(manifest, method=REVIEW)
    assert refresh_trigger(report.steps, manifest, _decision(_snapshot(), manifest, config)) == []


def test_the_gate_off_never_refreshes():
    manifest = _manifest()
    report = _failed_after(manifest)
    off = toolbox_gate.AvailabilityDecision(mode="off", catalog_revision=None)
    assert refresh_trigger(report.steps, manifest, off) == []
    assert refresh_trigger(report.steps, manifest, None) == []


# -- Materiality and provenance ---------------------------------------------


@pytest.mark.asyncio
async def test_a_material_change_replaces_the_decision_and_keeps_the_old_one(monkeypatch):
    manifest, config = _manifest(), _config()
    old = _decision(_snapshot(), manifest, config)
    catalogue = _Catalogue(_snapshot(without="document.structure.extract"))
    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: catalogue)

    new = await reacquire(old, manifest, config, plan_id="plan-1", trigger=[FUSE])

    assert new is not old and new.catalog_revision != old.catalog_revision
    assert set(new.blocked) == {FUSE, SINGLE}
    assert new.superseded == ({
        "plan_id": "plan-1",
        "catalog_revision": old.catalog_revision,
        "offered_source": "catalogue_snapshot",
        "blocked_methods": {},
        "assumed_runnable_methods": [],
        "refresh_trigger": [FUSE],
    },)
    # The historical decision is untouched and survives the checkpoint.
    assert old.blocked == {} and old.superseded == ()
    restored = toolbox_gate.AvailabilityDecision.from_metadata(new.to_metadata(), config.toolbox)
    assert restored.superseded == new.superseded
    assert restored.catalogue_facts() == new.catalogue_facts()


@pytest.mark.asyncio
async def test_the_same_facts_keep_the_decision(monkeypatch):
    manifest, config = _manifest(), _config()
    old = _decision(_snapshot(), manifest, config)
    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: _Catalogue(_snapshot()))
    assert await reacquire(old, manifest, config, plan_id="plan-1", trigger=[FUSE]) is old


@pytest.mark.asyncio
async def test_an_unreadable_catalogue_is_unknown_not_absent(monkeypatch):
    manifest, config = _manifest(), _config()
    old = _decision(_snapshot(), manifest, config)
    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: _Catalogue(None))
    assert await reacquire(old, manifest, config, plan_id="plan-1", trigger=[FUSE]) is old


def test_a_decision_without_history_keeps_its_metadata():
    manifest, config = _manifest(), _config()
    assert "superseded_decisions" not in _decision(_snapshot(), manifest, config).to_metadata()


# -- The replan loop ---------------------------------------------------------


class _Checkpoints:
    active = False

    def __init__(self):
        self.plans = []

    async def save_plan(self, plan, comparison, manifest, availability, *args, **kwargs):
        self.plans.append((plan, availability.to_metadata()))

    def remove(self, _phase):
        return None


async def _replan(monkeypatch, *, catalogue, report_for, max_replans=2, first_report=None):
    """Plan under the staging snapshot, fail ``dual-provider-fusion``, then run
    the real replan loop; ``report_for(plan, manifest)`` is each next run."""
    manifest, config = _manifest(), _config()
    initial = _decision(_snapshot(), manifest, config)
    _, plan = PlannerAgent().plan(manifest, catalogue=initial.catalogue_facts())
    assert [step.method for step in plan.steps if step.method] == [FUSE]
    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: catalogue)
    orchestrator = build_orchestrator(max_replans=max_replans)
    plans = []

    async def run_plan(next_plan, planning_manifest, *_args, **_kwargs):
        plans.append(next_plan)
        return planning_manifest, report_for(next_plan, planning_manifest)

    monkeypatch.setattr(orchestrator, "_run_plan", run_plan)
    checkpoints = _Checkpoints()
    _, _, last_plan, _, availability = await orchestrator._replan_until_done(
        manifest, first_report or _failed_after(manifest), plan, None, [], None,
        asyncio.get_running_loop(),
        checkpoints=checkpoints, planning_manifest=manifest, availability=initial,
        config=config, replans=0, executor=orchestrator._run_executor(config, RunPorts.none()),
    )
    return SimpleNamespace(
        first=plan, initial=initial, plans=plans, saved=checkpoints.plans,
        availability=availability, last_plan=last_plan,
    )


def _completed(_plan, manifest):
    manifest.obligations[0].status = "satisfied"
    return SimpleNamespace(replan_required=False, status="completed", steps=[])


@pytest.mark.asyncio
async def test_a_material_change_between_plan_and_replan_changes_the_next_plan(monkeypatch):
    """The snapshot changes between planning and replanning: the capability
    both extraction methods need is gone. The replan reads it once and plans
    the remaining valid alternative, not the stale ``single-provider``."""
    catalogue = _Catalogue(_snapshot(without="document.structure.extract"))
    run = await _replan(monkeypatch, catalogue=catalogue, report_for=_completed)

    assert catalogue.reads == 1
    assert [[step.method for step in plan.steps if step.method] for plan in run.plans] == [[REVIEW]]
    assert set(run.availability.blocked) == {FUSE, SINGLE}
    (saved_plan, metadata), = run.saved
    history, = metadata["superseded_decisions"]
    assert history["plan_id"] == run.first.plan_id
    assert history["catalog_revision"] == run.initial.catalog_revision
    assert history["blocked_methods"] == {} and history["refresh_trigger"] == [FUSE]
    assert metadata["catalog_revision"] != run.initial.catalog_revision
    assert saved_plan.plan_id == run.last_plan.plan_id


@pytest.mark.asyncio
async def test_an_unchanged_catalogue_replans_under_the_same_decision(monkeypatch):
    catalogue = _Catalogue(_snapshot())
    run = await _replan(monkeypatch, catalogue=catalogue, report_for=_completed)

    assert catalogue.reads == 1
    assert [[step.method for step in plan.steps if step.method] for plan in run.plans] == [[SINGLE]]
    assert run.availability.catalog_revision == run.initial.catalog_revision
    assert "superseded_decisions" not in run.saved[0][1]


@pytest.mark.asyncio
async def test_an_admission_refusal_replans_without_reading_the_catalogue(monkeypatch):
    manifest = _manifest()
    report = _failed_after(manifest)
    report.steps[0].failure_kind = "admission_rejected"
    catalogue = _Catalogue(_snapshot(without="document.structure.extract"))
    run = await _replan(
        monkeypatch, catalogue=catalogue, report_for=_completed, first_report=report,
    )
    assert catalogue.reads == 0
    assert run.availability.catalog_revision == run.initial.catalog_revision


@pytest.mark.asyncio
async def test_refreshes_are_bounded_by_the_failure_budget(monkeypatch):
    """Every replan fails again: at most ``max_replans`` reads, then the loop
    stops with an explicit failed report, not more polling."""
    catalogue = _Catalogue(_snapshot())

    def fail_again(plan, manifest):
        method = next(step.method for step in plan.steps if step.method)
        return _failed_after(manifest, method=method)

    run = await _replan(monkeypatch, catalogue=catalogue, report_for=fail_again, max_replans=2)
    assert len(run.plans) == 2
    assert catalogue.reads <= 2
