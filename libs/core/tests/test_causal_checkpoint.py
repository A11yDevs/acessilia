"""Checkpoints of the causal loop: identity, resume, migration and the incompatible policy (#934 PR 3c-1)."""

from __future__ import annotations

import copy
import dataclasses

import pytest
from causal_support import SearchPlanner
from pddl_support import build_element, build_manifest

from acessilia_core.execution.causal_actions import ActionOutcome, CausalActionRegistry
from acessilia_core.execution.causal_checkpoint import (
    CHECKPOINT_SCHEMA_ID,
    CausalCheckpoint,
    CausalCheckpointRejected,
    causal_job_identity,
    decide_resume,
)
from acessilia_core.execution.causal_loop import run_causal_loop
from acessilia_core.pipeline.formula_conversions import (
    document_variables,
    record_conversion,
)
from acessilia_core.planning import causal_formulas

FULL = frozenset({"math.recognize@1", "math.convert@1", "math.verbalize@1"})
LATEX = r"a(b+c) = \frac{1}{2}"


class MemoryStore:
    def __init__(self, payload=None):
        self.payload = payload
        self.saves = 0

    def load(self):
        return copy.deepcopy(self.payload)

    def save(self, payload):
        self.payload = copy.deepcopy(payload)
        self.saves += 1


class Crash(Exception):
    pass


def _crash_after(count):
    seen = []

    def journal(step):
        seen.append(step)
        if len(seen) == count:
            raise Crash(f"stopped after {count} steps")

    return journal


def _writer(key, value, calls=None):
    def handler(manifest, element_ids):
        if calls is not None:
            calls.append((key, element_ids))
        variables = document_variables(manifest)
        for element in manifest.elements:
            if element.id in element_ids:
                element.metadata[key] = value
                record_conversion(element, key, value, variables)
        return ActionOutcome("succeeded")

    return handler


def _registry(calls=None, **overrides):
    handlers = {"math.convert@1": _writer("mathml", "<math/>", calls),
                "math.verbalize@1": _writer("verbalization", "fala", calls)}
    handlers.update(overrides)
    return CausalActionRegistry(handlers)


def _manifest():
    return build_manifest([build_element("f1", "formula", text=LATEX, metadata={}, reading_order=1)], [])


def _run(manifest, store, registry=None, *, offered=FULL, **kwargs):
    return run_causal_loop(manifest, SearchPlanner(), registry or _registry(), offered=offered,
                           allow_degraded_delivery=True, checkpoint=store, **kwargs)


def _identity(offered=FULL, registry=None, **kwargs):
    arguments = {"allow_degraded_delivery": True, "max_replans": 2, "failure_budget": 2, **kwargs}
    return causal_job_identity(offered=offered, registry=registry or _registry(), **arguments)


# --- identity ------------------------------------------------------------------------------


def test_the_identity_is_deterministic_and_ignores_ref_order():
    assert _identity().digest() == _identity(offered=sorted(FULL, reverse=True)).digest()
    assert _identity().profile == "causal@1" and _identity().checkpoint_schema == CHECKPOINT_SCHEMA_ID


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"offered": FULL - {"math.verbalize@1"}}, id="catalogue"),
        pytest.param({"registry": CausalActionRegistry({"math.convert@1": _writer("mathml", "<math/>")})},
                     id="bindings"),
        pytest.param({"allow_degraded_delivery": False}, id="policy"),
        pytest.param({"max_replans": 5}, id="replans"),
        pytest.param({"failure_budget": 1}, id="budget"),
    ],
)
def test_the_identity_changes_with_what_the_job_depends_on(change):
    assert _identity(**change).digest() != _identity().digest()


def test_the_identity_changes_with_a_fragment_revision(monkeypatch):
    import acessilia_core.execution.causal_checkpoint as module

    before = _identity().digest()
    original = causal_formulas.compose_pilot_domain

    def revised(snapshot):
        domain = original(snapshot)
        first = dataclasses.replace(domain.fragments[0], revision=domain.fragments[0].revision + 1)
        return dataclasses.replace(domain, fragments=(first, *domain.fragments[1:]))

    monkeypatch.setattr(module, "compose_pilot_domain", revised)
    assert _identity().digest() != before


# --- resume with the same identity ------------------------------------------------------


def test_a_job_resumes_after_a_crash_without_redoing_a_confirmed_effect():
    calls = []
    store = MemoryStore()
    with pytest.raises(Crash):
        _run(_manifest(), store, _registry(calls), on_step=_crash_after(1))
    assert calls == [("mathml", ("f1",))] and store.payload["rounds_used"] == 1
    fresh = _manifest()  # what a restarted service would hand the job: the original manifest
    report = _run(fresh, store, _registry(calls))
    assert report.resume.kind == "resumed"
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert calls == [("mathml", ("f1",)), ("verbalization", ("f1",))]
    assert report.calls == {"math.convert@1": 1, "math.verbalize@1": 1}
    assert fresh.elements[0].metadata["mathml"] == "<math/>"
    assert len(report.history) == 2 and report.history[0].steps[0].status == "confirmed"


def test_budgets_and_withdrawals_survive_a_crash():
    store = MemoryStore()
    failing = {"math.verbalize@1": lambda manifest, ids: ActionOutcome("failed", "no")}
    with pytest.raises(Crash):
        _run(_manifest(), store, _registry(**failing), on_step=_crash_after(2), failure_budget=2)
    assert store.payload["failures"] == {"math.verbalize@1": 1}
    report = _run(_manifest(), store, _registry(**failing), failure_budget=2)
    assert report.resume.kind == "resumed"
    assert report.withdrawn["math.verbalize@1"] == "failures-exhausted"
    assert report.formulas == {"f1": "delivered-degraded"}


def test_rounds_count_toward_the_limit_across_resumes():
    store = MemoryStore()
    failing = {"math.verbalize@1": lambda manifest, ids: ActionOutcome("failed", "no")}
    with pytest.raises(Crash):
        _run(_manifest(), store, _registry(**failing), on_step=_crash_after(3), failure_budget=9, max_replans=2)
    report = _run(_manifest(), store, _registry(**failing), failure_budget=9, max_replans=2)
    assert report.outcome == "replan-limit" and len(report.history) == 3
    assert len(report.rounds) == 1


def test_without_a_store_nothing_is_saved_and_the_job_is_fresh():
    report = run_causal_loop(_manifest(), SearchPlanner(), _registry(), offered=FULL, allow_degraded_delivery=True)
    assert report.resume.kind == "fresh" and report.outcome == "completed" and len(report.history) == 1


def test_the_checkpoint_is_saved_after_each_step_and_round():
    store = MemoryStore()
    _run(_manifest(), store)
    # One save when the round is planned, one per step (3), one when it ends.
    assert store.saves == 5
    checkpoint = CausalCheckpoint.model_validate(store.payload)
    assert checkpoint.deliveries["f1"].action == "deliver-formula"
    assert [step.action for step in checkpoint.history[0].steps][-1] == "deliver-formula"


# --- migration ----------------------------------------------------------------------------


def test_a_changed_catalogue_migrates_and_offers_an_unavailable_capability_again():
    store = MemoryStore()
    down = {"math.verbalize@1": lambda manifest, ids: ActionOutcome("unavailable", "down")}
    with pytest.raises(Crash):
        _run(_manifest(), store, _registry(**down), on_step=_crash_after(2))
    assert store.payload["withdrawn"]["math.verbalize@1"] == "unavailable"
    calls = []
    report = _run(_manifest(), store, _registry(calls), offered=FULL - {"math.recognize@1"})
    assert report.resume.kind == "migrated" and "catalogue_sha256" in report.resume.reason
    assert "math.verbalize@1" not in report.withdrawn
    # The MathML accepted before the migration is reused, not converted again.
    assert calls == [("verbalization", ("f1",))]
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}


def test_a_migration_keeps_exhausted_failures_and_drops_deliveries():
    identity = _identity()
    payload = {
        "$schema": CHECKPOINT_SCHEMA_ID, "identity": identity.model_dump(mode="json"),
        "identity_sha256": identity.digest(), "manifest": _manifest().model_dump(mode="json", by_alias=True),
        "withdrawn": {"math.verbalize@1": "failures-exhausted", "math.convert@1": "unavailable",
                      "math.recognize@1": "no-handler"},
        "failures": {"math.verbalize@1": 2}, "deliveries": {"f1": {"action": "deliver-formula", "revision": "r"}},
        "rounds_used": 1, "history": [{"offered": [], "planning_outcome": "solved"}],
    }
    decision, kept = decide_resume(payload, _identity(failure_budget=3))
    assert decision.kind == "migrated" and "failure_budget" in decision.reason
    assert kept.withdrawn == {"math.verbalize@1": "failures-exhausted"}
    assert kept.failures == {"math.verbalize@1": 2} and kept.deliveries == {} and len(kept.history) == 1


# --- incompatible checkpoints -------------------------------------------------------------


def _saved():
    store = MemoryStore()
    _run(_manifest(), store)
    return store.payload


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        pytest.param(lambda p: p.update({"$schema": "urn:a11y-devs:schema:causal-checkpoint:2.0.0"}),
                     "unknown checkpoint schema", id="schema"),
        pytest.param(lambda p: p["identity"].update({"profile": "obligations@2.4"}), "profile", id="profile"),
        pytest.param(lambda p: p.update({"failures": "many"}), "unreadable", id="unreadable"),
        pytest.param(lambda p: p.update({"identity_sha256": "0" * 64}), "digest", id="tampered-identity"),
    ],
)
def test_an_incompatible_checkpoint_is_rejected_by_default(change, reason):
    payload = _saved()
    change(payload)
    with pytest.raises(CausalCheckpointRejected, match=reason):
        _run(_manifest(), MemoryStore(payload))


def test_restart_is_an_explicit_policy_and_is_recorded():
    payload = _saved()
    payload["identity"]["profile"] = "obligations@2.4"
    store = MemoryStore(payload)
    report = _run(_manifest(), store, incompatible="restart")
    assert report.resume.kind == "restarted" and "profile" in report.resume.reason
    assert report.outcome == "completed" and len(report.history) == 1
    assert store.payload["identity"]["profile"] == "causal@1"
