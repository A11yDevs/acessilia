"""Checkpoints of the causal loop: identity, resume, migration and the incompatible policy (#934 PR 3c-1)."""

from __future__ import annotations

import copy
import dataclasses

import pytest
from causal_support import SearchPlanner
from pddl_support import build_element, build_manifest

from acessilia_core.execution import causal_checkpoint
from acessilia_core.execution.causal_actions import ActionOutcome, CausalActionRegistry
from acessilia_core.execution.causal_checkpoint import (
    CHECKPOINT_SCHEMA_ID,
    CausalCheckpoint,
    CausalCheckpointRejected,
    causal_job_identity,
    content_digest,
    decide_resume,
)
from acessilia_core.execution.causal_loop import run_causal_loop
from acessilia_core.hashing import json_sha256
from acessilia_core.pipeline.formula_conversions import (
    document_variables,
    record_conversion,
)
from acessilia_core.planning import causal_formulas

FULL = frozenset({"math.recognize@2", "math.convert@2", "math.verbalize@2"})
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

    def remove(self):
        self.payload = None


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
    handlers = {"math.convert@2": _writer("mathml", "<math/>", calls),
                "math.verbalize@2": _writer("verbalization", "fala", calls)}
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
        pytest.param({"offered": FULL - {"math.verbalize@2"}}, id="catalogue"),
        pytest.param({"registry": CausalActionRegistry({"math.convert@2": _writer("mathml", "<math/>")})},
                     id="bindings"),
        pytest.param({"allow_degraded_delivery": False}, id="policy"),
        pytest.param({"max_replans": 5}, id="replans"),
        pytest.param({"failure_budget": 1}, id="budget"),
    ],
)
def test_the_identity_changes_with_what_the_job_depends_on(change):
    assert _identity(**change).digest() != _identity().digest()


def test_the_identity_changes_with_a_fragment_revision(monkeypatch):
    before = _identity().digest()
    original = causal_formulas.compose_pilot_domain

    def revised(snapshot):
        domain = original(snapshot)
        first = dataclasses.replace(domain.fragments[0], revision=domain.fragments[0].revision + 1)
        return dataclasses.replace(domain, fragments=(first, *domain.fragments[1:]))

    monkeypatch.setattr(causal_checkpoint, "compose_pilot_domain", revised)
    assert _identity().digest() != before


# --- resume with the same identity ------------------------------------------------------


def test_a_job_resumes_after_a_crash_without_redoing_a_confirmed_effect():
    calls = []
    store = MemoryStore()
    with pytest.raises(Crash):
        _run(_manifest(), store, _registry(calls), on_step=_crash_after(1))
    assert calls == [("mathml", ("f1",))] and len(store.payload["history"]) == 1
    fresh = _manifest()  # what a restarted service would hand the job: the original manifest
    report = _run(fresh, store, _registry(calls))
    assert report.resume.kind == "resumed"
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert calls == [("mathml", ("f1",)), ("verbalization", ("f1",))]
    assert report.calls == {"math.convert@2": 1, "math.verbalize@2": 1}
    assert fresh.elements[0].metadata["mathml"] == "<math/>"
    assert len(report.history) == 2 and report.history[0].steps[0].status == "confirmed"


def test_budgets_and_withdrawals_survive_a_crash():
    store = MemoryStore()
    failing = {"math.verbalize@2": lambda manifest, ids: ActionOutcome("failed", "no")}
    with pytest.raises(Crash):
        _run(_manifest(), store, _registry(**failing), on_step=_crash_after(2), failure_budget=2)
    assert store.payload["failures"] == {"math.verbalize@2": 1}
    report = _run(_manifest(), store, _registry(**failing), failure_budget=2)
    assert report.resume.kind == "resumed"
    assert report.withdrawn["math.verbalize@2"] == "failures-exhausted"
    assert report.formulas == {"f1": "delivered-degraded"}


def test_rounds_count_toward_the_limit_across_resumes():
    store = MemoryStore()
    failing = {"math.verbalize@2": lambda manifest, ids: ActionOutcome("failed", "no")}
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
    # The round planned, before each of the 2 calls, after each of the 3
    # steps, and the round's end with the job's outcome, in one write.
    assert store.saves == 7
    assert store.payload["outcome"] == "completed" and store.payload["pending"] == []
    checkpoint = CausalCheckpoint.model_validate(store.payload)
    assert checkpoint.deliveries["f1"].action == "deliver-formula"
    assert [step.action for step in checkpoint.history[0].steps][-1] == "deliver-formula"


# --- migration ----------------------------------------------------------------------------


def test_a_changed_catalogue_migrates_and_offers_an_unavailable_capability_again():
    store = MemoryStore()
    down = {"math.verbalize@2": lambda manifest, ids: ActionOutcome("unavailable", "down")}
    with pytest.raises(Crash):
        _run(_manifest(), store, _registry(**down), on_step=_crash_after(2))
    assert store.payload["withdrawn"]["math.verbalize@2"] == "unavailable"
    calls = []
    report = _run(_manifest(), store, _registry(calls), offered=FULL - {"math.recognize@2"})
    assert report.resume.kind == "migrated" and "catalogue_sha256" in report.resume.reason
    assert "math.verbalize@2" not in report.withdrawn
    # The MathML accepted before the migration is reused, not converted again.
    assert calls == [("verbalization", ("f1",))]
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}


def test_a_domain_migration_keeps_exhausted_failures_and_drops_deliveries():
    payload = _saved()
    payload = _reseal(payload, withdrawn={"math.verbalize@2": "failures-exhausted", "math.convert@2": "unavailable"},
                      failures={"math.verbalize@2": 2})
    decision, kept = decide_resume(payload, _identity(offered=FULL - {"math.recognize@2"}), _manifest())
    assert decision.kind == "migrated" and "catalogue_sha256" in decision.reason
    assert kept.withdrawn == {"math.verbalize@2": "failures-exhausted"}
    assert kept.failures == {"math.verbalize@2": 2} and kept.deliveries == {}
    assert kept.outcome is None and kept.migrations[-1].kind == "domain"


def test_a_policy_migration_keeps_deliveries_and_does_not_deliver_again():
    store = MemoryStore()
    calls = []
    _run(_manifest(), store, _registry(calls), failure_budget=2)
    report = _run(_manifest(), store, _registry(calls), failure_budget=5)
    assert report.resume.kind == "migrated" and "failure_budget" in report.resume.reason
    assert report.outcome == "completed" and not report.rounds
    assert len(calls) == 2 and len(report.history) == 1
    assert store.payload["migrations"][-1]["kind"] == "policy"


def test_forbidding_degradation_drops_degraded_deliveries():
    payload = _saved()
    payload = _reseal(payload, deliveries={"f1": {"action": "deliver-formula-degraded", "revision": "r"}})
    _, kept = decide_resume(payload, _identity(allow_degraded_delivery=False), _manifest())
    assert kept.deliveries == {}


def test_a_lower_failure_budget_applies_to_the_restored_counts():
    payload = _reseal(_saved(), failures={"math.verbalize@2": 2})
    _, kept = decide_resume(payload, _identity(failure_budget=1), _manifest())
    assert kept.withdrawn["math.verbalize@2"] == "failures-exhausted"
    _, kept = decide_resume(payload, _identity(failure_budget=3), _manifest())
    assert "math.verbalize@2" not in kept.withdrawn


def _reseal(payload, **changes):
    payload = {**payload, **changes}
    payload["content_sha256"] = content_digest(payload)
    return payload


def _of_profile(payload, profile):
    """``payload`` as a sound checkpoint another profile wrote: its identity and digests consistent."""
    identity = {**payload["identity"], "profile": profile}
    return _reseal(payload, identity=identity, identity_sha256=json_sha256(identity))


# --- terminal state, document scope and interrupted calls --------------------------------


def test_a_finished_job_resumed_returns_its_outcome_without_planning():
    store = MemoryStore()
    calls = []
    first = _run(_manifest(), store, _registry(calls), max_replans=0)
    planner = SearchPlanner()
    second = run_causal_loop(_manifest(), planner, _registry(calls), offered=FULL, allow_degraded_delivery=True,
                             checkpoint=store, max_replans=0)
    assert first.outcome == second.outcome == "completed" and second.resume.kind == "resumed"
    assert not second.rounds and not planner.calls and len(calls) == 2


def test_a_job_stopped_after_its_last_delivery_completes_without_a_new_round():
    store = MemoryStore()
    with pytest.raises(Crash):
        _run(_manifest(), store, on_step=_crash_after(3))
    assert store.payload["outcome"] is None and store.payload["deliveries"]
    planner = SearchPlanner()
    report = run_causal_loop(_manifest(), planner, _registry(), offered=FULL, allow_degraded_delivery=True,
                             checkpoint=store)
    assert report.outcome == "completed" and not planner.calls


def test_a_partial_delivery_is_not_delivered_again_after_a_resume():
    manifest = build_manifest([build_element("f1", "formula", text=LATEX, metadata={}, reading_order=1),
                               build_element("f2", "formula", text=r"\sqrt{y}", metadata={}, reading_order=2)], [])
    store = MemoryStore()
    with pytest.raises(Crash):
        _run(manifest, store, on_step=_crash_after(4))
    delivered_before = set(store.payload["deliveries"])
    assert delivered_before
    resumed = build_manifest([build_element("f1", "formula", text=LATEX, metadata={}, reading_order=1),
                              build_element("f2", "formula", text=r"\sqrt{y}", metadata={}, reading_order=2)], [])
    report = _run(resumed, store)
    redelivered = {argument for step in report.history[-1].steps if step.binding is None for argument in step.arguments}
    assert report.outcome == "completed" and not (redelivered & delivered_before)


def test_a_checkpoint_of_another_document_is_never_adopted():
    store = MemoryStore()
    _run(_manifest(), store)
    other = _manifest()
    other.manifest_id = "manifest-B"
    other.elements[0].id = "f2"
    with pytest.raises(CausalCheckpointRejected, match="another document"):
        _run(other, store)
    assert other.manifest_id == "manifest-B" and [element.id for element in other.elements] == ["f2"]


def test_a_newer_manifest_is_not_replaced_by_an_older_checkpoint():
    store = MemoryStore()
    _run(_manifest(), store)
    newer = _manifest()
    newer.revision = 9
    with pytest.raises(CausalCheckpointRejected, match="newer"):
        _run(newer, store)
    assert newer.revision == 9


def test_a_call_interrupted_before_its_step_was_journaled_is_counted_and_planned_again():
    class Killed(BaseException):
        pass

    def killed(manifest, ids):
        raise Killed

    store = MemoryStore()
    with pytest.raises(Killed):
        _run(_manifest(), store, _registry(**{"math.verbalize@2": killed}))
    assert [call["binding"] for call in store.payload["pending"]] == ["math.verbalize@2"]
    calls = []
    report = _run(_manifest(), store, _registry(calls))
    assert [call.binding for call in report.interrupted] == ["math.verbalize@2"]
    assert report.calls["math.verbalize@2"] == 2 and calls == [("verbalization", ("f1",))]
    assert report.outcome == "completed" and store.payload["pending"] == []


def test_the_incompatible_policy_is_checked():
    with pytest.raises(ValueError, match="'reject' or 'restart'"):
        decide_resume(_saved(), _identity(), _manifest(), incompatible="ignore")  # type: ignore[arg-type]


def test_the_replan_limit_says_why():
    failing = {"math.verbalize@2": lambda manifest, ids: ActionOutcome("failed", "no")}
    report = _run(_manifest(), MemoryStore(), _registry(**failing), failure_budget=9, max_replans=0)
    assert report.outcome == "replan-limit" and "1 rounds counted (1 run), max_replans=0" in report.message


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
        pytest.param(lambda p: _of_profile(p, "obligations@2.4"), "profile", id="profile"),
        pytest.param(lambda p: p.update({"failures": "many"}), "corrupted", id="corrupted"),
        pytest.param(lambda p: _reseal(p, failures={"math.convert@2": -1}), "unreadable", id="negative-count"),
        pytest.param(lambda p: _reseal(p, manifest={}), "unreadable", id="invalid-manifest"),
        pytest.param(lambda p: _reseal(p, identity_sha256="0" * 64), "identity does not match", id="identity"),
    ],
)
def test_an_incompatible_checkpoint_is_rejected_by_default(change, reason):
    payload = _saved()
    payload = change(payload) or payload
    with pytest.raises(CausalCheckpointRejected, match=reason):
        _run(_manifest(), MemoryStore(payload))


def test_restart_is_an_explicit_policy_and_is_recorded():
    store = MemoryStore(_of_profile(_saved(), "obligations@2.4"))
    report = _run(_manifest(), store, incompatible="restart")
    assert report.resume.kind == "restarted" and "profile" in report.resume.reason
    assert report.outcome == "completed" and len(report.history) == 1
    assert store.payload["identity"]["profile"] == "causal@1"


# --- the terminal outcome is saved with the round that decided it (second review) --------


class CrashingStore(MemoryStore):
    """Saves, then stops the job at the first payload ``when`` matches (after the write is durable)."""

    def __init__(self, when):
        super().__init__()
        self.when = when
        self.crashed = False

    def save(self, payload):
        super().save(payload)
        if not self.crashed and self.when(payload):
            self.crashed = True
            raise Crash("stopped right after a save")


class Unsolvable(SearchPlanner):
    def plan(self, manifest, *, offered, allow_degraded_delivery, delivered=(), review_allowed=False):
        result = super().plan(manifest, offered=offered, allow_degraded_delivery=allow_degraded_delivery,
                              delivered=delivered)
        return dataclasses.replace(result, outcome="unsolvable", plan=None, message="proved unsolvable")


def _rounds_recorded(count):
    return lambda payload: len(payload["history"]) == count


@pytest.mark.parametrize("max_replans", [0, 2])
def test_a_terminal_planning_outcome_survives_a_stop_right_after_its_round(max_replans):
    store = CrashingStore(_rounds_recorded(1))
    with pytest.raises(Crash):
        run_causal_loop(_manifest(), Unsolvable(), _registry(), offered=FULL, allow_degraded_delivery=True,
                        checkpoint=store, max_replans=max_replans)
    assert store.payload["outcome"] == "unsolvable" and store.payload["message"] == "proved unsolvable"
    planner = SearchPlanner()
    report = run_causal_loop(_manifest(), planner, _registry(), offered=FULL, allow_degraded_delivery=True,
                             checkpoint=store, max_replans=max_replans)
    assert report.outcome == "unsolvable" and report.message == "proved unsolvable"
    assert not planner.calls and not report.rounds and len(report.history) == 1


def test_a_handler_defect_stays_an_error_after_a_stop_right_after_its_round():
    def broken(manifest, ids):
        raise RuntimeError("bug")

    store = CrashingStore(lambda payload: payload["outcome"] is not None)
    with pytest.raises(Crash):
        _run(_manifest(), store, _registry(**{"math.verbalize@2": broken}))
    planner = SearchPlanner()
    report = run_causal_loop(_manifest(), planner, _registry(), offered=FULL, allow_degraded_delivery=True,
                             checkpoint=store)
    assert report.outcome == "error" and "RuntimeError: bug" in report.message
    assert not planner.calls


def test_a_round_only_started_stays_recoverable():
    # Stopped right after the round was planned and saved, before any call.
    store = CrashingStore(lambda payload: len(payload["history"]) == 1 and not payload["history"][0]["steps"]
                          and payload["outcome"] is None)
    with pytest.raises(Crash):
        _run(_manifest(), store, max_replans=1)
    report = _run(_manifest(), store, max_replans=1)
    assert report.outcome == "completed" and len(report.history) == 2


def _has_error_step(payload):
    return any(step["status"] == "error" for record in payload["history"] for step in record["steps"])


@pytest.mark.parametrize("max_replans", [0, 2])
def test_a_handler_defect_survives_a_stop_right_after_its_step_is_journaled(max_replans):
    calls = []

    def broken(manifest, ids):
        calls.append(ids)
        raise RuntimeError("bug")

    store = CrashingStore(_has_error_step)
    with pytest.raises(Crash):
        _run(_manifest(), store, _registry(**{"math.verbalize@2": broken}), max_replans=max_replans)
    assert store.payload["outcome"] == "error" and "RuntimeError: bug" in store.payload["message"]
    planner = SearchPlanner()
    report = run_causal_loop(_manifest(), planner, _registry(**{"math.verbalize@2": broken}), offered=FULL,
                             allow_degraded_delivery=True, checkpoint=store, max_replans=max_replans)
    assert report.outcome == "error" and "RuntimeError: bug" in report.message
    assert not planner.calls and not report.rounds and len(calls) == 1
    assert [step.status for step in report.history[-1].steps][-1] == "error"
    assert report.calls == {"math.convert@2": 1, "math.verbalize@2": 1}


def test_a_pending_call_is_not_read_as_a_terminal_error():
    class Killed(BaseException):
        pass

    def killed(manifest, ids):
        raise Killed

    store = MemoryStore()
    with pytest.raises(Killed):
        _run(_manifest(), store, _registry(**{"math.verbalize@2": killed}), max_replans=1)
    assert store.payload["outcome"] is None and store.payload["pending"]
    report = _run(_manifest(), store, max_replans=1)
    assert report.outcome == "completed"


# --- the 1.1.0 upgrade (#1059 reviews) -------------------------------------------------------------


def _core_0_3_59():
    """The checkpoint Core 0.3.59 wrote (schema 1.1.0, core fragment revision 2), and its manifest."""
    import json
    from pathlib import Path

    from acessilia_core.manifest.models import ProcessingManifest

    fixture = json.loads((Path(__file__).parent / "fixtures/causal-checkpoint-core-0.3.59.json").read_text())
    return fixture["checkpoint"], ProcessingManifest.model_validate(fixture["manifest"])


def _current_identity(**policy):
    from acessilia_core.execution.causal_checkpoint import causal_job_identity

    registry = CausalActionRegistry({"math.convert@2": None, "math.verbalize@2": None})
    return causal_job_identity(offered={"math.convert@2", "math.verbalize@2"}, registry=registry,
                               allow_degraded_delivery=True, max_replans=2, failure_budget=2, **policy)


def _resealed(payload):
    from acessilia_core.execution.causal_checkpoint import content_digest

    payload["content_sha256"] = content_digest(payload)
    return payload


def test_a_checkpoint_core_0_3_59_wrote_is_upgraded_and_migrated():
    payload, manifest = _core_0_3_59()
    assert payload["$schema"].endswith(":1.1.0")
    decision, kept = decide_resume(payload, _current_identity(strict_evidence=True, review_allowed=True), manifest)
    # The core fragment went from revision 2 to 3: a domain migration, which also records the policy fields.
    assert decision.kind == "migrated" and kept is not None
    assert "fragments" in decision.reason and "strict_evidence" in decision.reason
    assert kept.migrations[-1].kind == "domain"


@pytest.mark.parametrize(
    "corrupt",
    [
        pytest.param(lambda p: p.update(identity_sha256="0" * 64), id="wrong-identity-digest"),
        pytest.param(lambda p: p["identity"].update(checkpoint_schema="urn:a11y-devs:schema:causal-checkpoint:1.2.0"),
                     id="identity-states-another-schema"),
        pytest.param(lambda p: p["identity"].update(strict_evidence=True), id="a-later-field"),
        pytest.param(lambda p: p["identity"].update(review_allowed=False), id="a-later-field-even-false"),
    ],
)
def test_an_inconsistent_1_1_0_checkpoint_follows_the_incompatible_policy(corrupt):
    payload, manifest = _core_0_3_59()
    corrupt(payload)
    _resealed(payload)  # the content digest is coherent: only the old identity is not
    with pytest.raises(CausalCheckpointRejected):
        decide_resume(payload, _current_identity(), manifest)
    decision, kept = decide_resume(payload, _current_identity(), manifest, incompatible="restart")
    assert decision.kind == "restarted" and kept is None


@pytest.mark.parametrize(
    "identity",
    [
        pytest.param({"$schema": "urn:a11y-devs:schema:core-planning-manifest:1.0.0", "schema_version": "1.0.0"},
                     id="another-contract-than-the-job"),
        pytest.param({"$schema": "urn:a11y-devs:schema:core-planning-manifest:9.0.0"}, id="unknown-contract"),
    ],
)
def test_a_saved_manifest_of_another_contract_is_kept_for_diagnosis(identity):
    """#908: never adopted, and never restarted over by the ``incompatible`` policy."""
    payload, manifest = _core_0_3_59()
    payload["manifest"].update(identity)
    _resealed(payload)
    with pytest.raises(CausalCheckpointRejected, match="contract|the job uses"):
        decide_resume(payload, _current_identity(), manifest, incompatible="restart", corrupted="reject")


# --- integrity apart from incompatibility (#1063 review) -----------------------------------------


@pytest.mark.parametrize(
    "corrupt",
    [
        pytest.param(lambda p: p.update(identity_sha256="0" * 64), id="identity-digest"),
        pytest.param(lambda p: p.update(identity="garbled"), id="unreadable-identity"),
        pytest.param(lambda p: p.update(content_sha256="0" * 64), id="content-digest"),
    ],
)
def test_a_corrupted_checkpoint_has_its_own_policy(corrupt):
    from acessilia_core.execution.causal_checkpoint import content_digest

    payload = _saved()
    corrupt(payload)
    if payload["content_sha256"] != "0" * 64:
        payload["content_sha256"] = content_digest(payload)  # resealed: only the inside is wrong
    with pytest.raises(CausalCheckpointRejected):
        decide_resume(payload, _identity(), _manifest(), incompatible="restart", corrupted="reject")
    # Unless stated, it follows the incompatible policy, as before.
    decision, kept = decide_resume(payload, _identity(), _manifest(), incompatible="restart")
    assert decision.kind == "restarted" and kept is None


def test_a_sound_checkpoint_for_an_older_manifest_still_restarts():
    payload = _saved()
    newer = _manifest()
    newer.revision += 1
    decision, kept = decide_resume(payload, _identity(), newer, incompatible="restart", corrupted="reject")
    assert decision.kind == "restarted" and "newer" in decision.reason and kept is None


# --- integrity before what the checkpoint states (#1063 review) ---------------------------------


def _identity_without(payload, field):
    identity = {key: value for key, value in payload["identity"].items() if key != field}
    return {**payload, "identity": identity}


@pytest.mark.parametrize(
    "corrupt",
    [
        # The content digest is the original one: the identity was changed after it was sealed.
        pytest.param(lambda p: {**p, "identity": {**p["identity"], "profile": "obligations@2.4"}},
                     id="profile-changed"),
        pytest.param(lambda p: _identity_without(p, "profile"), id="profile-missing"),
        # Content resealed, identity digest not: the identity is still not what its writer recorded.
        pytest.param(lambda p: _reseal(p, identity={**p["identity"], "profile": "obligations@2.4"}),
                     id="profile-changed-content-resealed"),
        pytest.param(lambda p: _reseal(_identity_without(p, "profile")), id="profile-missing-content-resealed"),
        # A saved manifest that is not the document the checkpoint's scope records.
        pytest.param(lambda p: _reseal(p, manifest={**p["manifest"], "source": {**p["manifest"]["source"],
                                                                             "sha256": "b" * 64}}),
                     id="manifest-against-its-scope"),
    ],
)
def test_what_a_corrupted_checkpoint_states_is_never_read_as_an_incompatibility(corrupt):
    payload = corrupt(_saved())
    with pytest.raises(CausalCheckpointRejected):
        decide_resume(payload, _identity(), _manifest(), incompatible="restart", corrupted="reject")


def test_a_sound_checkpoint_of_another_profile_or_document_still_restarts():
    other_profile = _of_profile(_saved(), "obligations@2.4")
    decision, _ = decide_resume(other_profile, _identity(), _manifest(), incompatible="restart", corrupted="reject")
    assert decision.kind == "restarted" and "profile" in decision.reason
    other_document = _manifest()
    other_document.source.sha256 = "b" * 64
    decision, _ = decide_resume(_saved(), _identity(), other_document, incompatible="restart", corrupted="reject")
    assert decision.kind == "restarted" and "another document" in decision.reason
