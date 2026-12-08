"""The causal loop's checkpoint store on a job's checkpoints (#934 PR 3c-3b, #1040)."""

from __future__ import annotations

import pytest
from causal_support import SearchPlanner
from pddl_support import build_element, build_manifest

from acessilia_core.execution.causal_actions import ActionOutcome, CausalActionRegistry
from acessilia_core.execution.causal_checkpoint_store import (
    ENVELOPE,
    CausalCheckpointConflict,
    CausalCheckpointStoreError,
    JobCausalCheckpointStore,
)
from acessilia_core.execution.causal_loop import run_causal_loop
from acessilia_core.pipeline.formula_conversions import (
    document_variables,
    record_conversion,
)
from acessilia_core.ports import CHECKPOINT_PHASES, PHASE_CAUSAL, STORED_PHASES

LATEX = r"a(b+c) = \frac{1}{2}"
OFFERED = frozenset({"math.convert@1", "math.verbalize@1"})


class MemoryCheckpoints:
    """A job's checkpoints, by phase, in memory; ``broken`` makes ``load`` raise as untrusted."""

    def __init__(self) -> None:
        self.job_id = "job-1"
        self.options: dict = {}
        self.phases: dict[str, dict] = {}
        self.saved: list[str] = []
        self.broken = False

    def load(self, phase):
        if self.broken and phase in self.phases:
            raise RuntimeError(f"{phase}: does not match its payload hash")
        return self.phases.get(phase)

    def save(self, phase, payload):
        self.saved.append(phase)
        self.phases[phase] = payload

    def remove(self, phase):
        self.phases.pop(phase, None)


class Stop(Exception):
    pass


def _writer(key, value):
    def handler(manifest, element_ids):
        variables = document_variables(manifest)
        for element in manifest.elements:
            if element.id in element_ids:
                element.metadata[key] = value
                record_conversion(element, key, value, variables)
        return ActionOutcome("succeeded")

    return handler


def _registry():
    return CausalActionRegistry({
        "math.convert@1": _writer("mathml", "<math><mi>a</mi></math>"),
        "math.verbalize@1": _writer("verbalization", "a vezes b"),
    })


def _manifest():
    return build_manifest([build_element("f1", "formula", text=LATEX, metadata={}, reading_order=1)], [])


def _run(manifest, store, **kwargs):
    return run_causal_loop(manifest, SearchPlanner(), _registry(), offered=OFFERED, allow_degraded_delivery=False,
                           checkpoint=store, **kwargs)


# --- the phase ---------------------------------------------------------------------


def test_the_causal_phase_is_stored_but_is_not_a_phase_of_the_2_4_run():
    assert PHASE_CAUSAL not in CHECKPOINT_PHASES
    assert STORED_PHASES == (*CHECKPOINT_PHASES, PHASE_CAUSAL)


# --- load and save -------------------------------------------------------------------


def test_a_job_without_a_causal_checkpoint_loads_none_and_saves_generation_one():
    checkpoints = MemoryCheckpoints()
    store = JobCausalCheckpointStore(checkpoints, writer="w1")
    assert store.load() is None and store.generation == 0
    store.save({"x": 1})
    stored = checkpoints.phases[PHASE_CAUSAL]
    assert stored == {
        "envelope": ENVELOPE, "generation": 1, "revision": store.revision, "writer": "w1", "checkpoint": {"x": 1},
    }
    assert len(stored["revision"]) == 32
    assert JobCausalCheckpointStore(checkpoints).load() == {"x": 1}


def _stored(checkpoints, checkpoint=None):
    store = JobCausalCheckpointStore(checkpoints, writer="w1")
    store.load()
    store.save(checkpoint or {"x": 1})
    return store


@pytest.mark.parametrize("incompatible", ["reject", "restart"])
def test_a_checkpoint_that_cannot_be_trusted_is_an_error_not_none_nor_a_restart(incompatible):
    checkpoints = MemoryCheckpoints()
    _stored(checkpoints)
    checkpoints.broken = True
    with pytest.raises(RuntimeError, match="payload hash"):
        JobCausalCheckpointStore(checkpoints).load()
    # Not an ``incompatible`` decision: a restart would discard paid work on what may be a transient failure.
    with pytest.raises(RuntimeError, match="payload hash"):
        _run(_manifest(), JobCausalCheckpointStore(checkpoints), incompatible=incompatible)
    assert checkpoints.phases[PHASE_CAUSAL]["generation"] == 1


VALID = {"envelope": ENVELOPE, "generation": 1, "revision": "r1", "writer": "w", "checkpoint": {}}


def test_the_valid_envelope_of_these_cases_is_a_causal_checkpoint():
    checkpoints = MemoryCheckpoints()
    checkpoints.phases[PHASE_CAUSAL] = VALID
    assert JobCausalCheckpointStore(checkpoints).load() == {}


@pytest.mark.parametrize(
    "stored",
    [
        pytest.param({"x": 1}, id="no-envelope"),
        pytest.param({"envelope": ENVELOPE, "generation": 0, "checkpoint": {}}, id="generation-zero"),
        pytest.param({"envelope": ENVELOPE, "generation": True, "checkpoint": {}}, id="generation-bool"),
        pytest.param({**VALID, "checkpoint": []}, id="checkpoint-not-an-object"),
        pytest.param({**VALID, "envelope": "other@1"}, id="other-envelope"),
        pytest.param({key: value for key, value in VALID.items() if key != "writer"}, id="no-writer"),
        pytest.param({**VALID, "writer": ""}, id="empty-writer"),
        pytest.param({**VALID, "writer": 7}, id="writer-not-a-string"),
        pytest.param({key: value for key, value in VALID.items() if key != "revision"}, id="no-revision"),
        pytest.param({**VALID, "revision": ""}, id="empty-revision"),
    ],
)
def test_a_phase_this_adapter_did_not_write_is_an_error(stored):
    checkpoints = MemoryCheckpoints()
    checkpoints.phases[PHASE_CAUSAL] = stored
    with pytest.raises(CausalCheckpointStoreError, match="not a causal checkpoint envelope"):
        JobCausalCheckpointStore(checkpoints).load()
    store = _loaded_before(checkpoints)
    with pytest.raises(CausalCheckpointStoreError, match="not a causal checkpoint envelope"):
        store.save({"x": 2})  # a conflict check on it is an error, never a KeyError


def _loaded_before(checkpoints):
    """A store that loaded an empty phase, before ``checkpoints`` got what it holds now."""
    stored = checkpoints.phases.pop(PHASE_CAUSAL)
    store = JobCausalCheckpointStore(checkpoints)
    store.load()
    checkpoints.phases[PHASE_CAUSAL] = stored
    return store


def test_a_failed_save_is_an_error():
    class Full(MemoryCheckpoints):
        def save(self, phase, payload):
            raise OSError("no space left on device")

    store = JobCausalCheckpointStore(Full())
    store.load()
    with pytest.raises(OSError, match="no space"):
        store.save({"x": 1})
    assert store.generation == 0 and store.saves == 0


# --- isolation ---------------------------------------------------------------------------


def test_two_runs_of_the_same_job_never_interleave_their_writes_unnoticed():
    checkpoints = MemoryCheckpoints()
    first, second = JobCausalCheckpointStore(checkpoints, writer="first"), JobCausalCheckpointStore(
        checkpoints, writer="second")
    first.load()
    second.load()
    first.save({"by": "first"})
    with pytest.raises(CausalCheckpointConflict, match="generation 1, revision \\w+ \\(written by first\\), not generation 0, revision None"):
        second.save({"by": "second"})
    assert checkpoints.phases[PHASE_CAUSAL]["checkpoint"] == {"by": "first"}


@pytest.mark.parametrize("action", ["save", "remove"])
def test_a_store_that_has_not_loaded_never_writes_over_a_checkpoint(action):
    checkpoints = MemoryCheckpoints()
    _stored(checkpoints)
    store = JobCausalCheckpointStore(checkpoints)
    with pytest.raises(CausalCheckpointStoreError, match=f"load the causal checkpoint before you {action} it"):
        store.save({"x": 2}) if action == "save" else store.remove()
    assert checkpoints.phases[PHASE_CAUSAL]["checkpoint"] == {"x": 1}


def test_an_older_store_never_removes_a_checkpoint_another_run_saved():
    checkpoints = MemoryCheckpoints()
    old = _stored(checkpoints)
    new = JobCausalCheckpointStore(checkpoints, writer="new")
    new.load()
    new.save({"by": "new"})
    with pytest.raises(CausalCheckpointConflict, match="generation 2, revision \\w+ \\(written by new\\), not generation 1"):
        old.remove()
    assert checkpoints.phases[PHASE_CAUSAL]["checkpoint"] == {"by": "new"}


@pytest.mark.parametrize("action", ["save", "remove"])
def test_a_checkpoint_removed_and_written_again_is_not_the_one_a_store_saw(action):
    # ABA: the generation alone would match again; the revision drawn for every write does not.
    checkpoints = MemoryCheckpoints()
    old = _stored(checkpoints)
    other = JobCausalCheckpointStore(checkpoints, writer="other")
    other.load()
    other.remove()
    other.save({"by": "other"})
    assert checkpoints.phases[PHASE_CAUSAL]["generation"] == old.generation == 1
    with pytest.raises(CausalCheckpointConflict, match="generation 1, revision \\w+ \\(written by other\\)"):
        old.save({"by": "old"}) if action == "save" else old.remove()
    assert checkpoints.phases[PHASE_CAUSAL]["checkpoint"] == {"by": "other"}


def test_the_same_store_writing_a_checkpoint_again_is_still_detected():
    # Comparing the writer would not do: the same store may write the checkpoint again after a removal.
    checkpoints = MemoryCheckpoints()
    first = _stored(checkpoints)
    seen = JobCausalCheckpointStore(checkpoints)
    seen.load()
    first.remove()
    first.save({"x": 2})
    with pytest.raises(CausalCheckpointConflict):
        seen.save({"x": 3})


def test_a_run_that_resumed_after_another_saved_may_write_and_the_older_one_may_not():
    checkpoints = MemoryCheckpoints()
    old = JobCausalCheckpointStore(checkpoints, writer="old")
    old.load()
    old.save({"by": "old"})
    new = JobCausalCheckpointStore(checkpoints, writer="new")
    assert new.load() == {"by": "old"}
    new.save({"by": "new"})
    with pytest.raises(CausalCheckpointConflict):
        old.save({"by": "old again"})


def test_the_loop_stops_when_another_run_of_its_job_saved_meanwhile():
    checkpoints = MemoryCheckpoints()
    intruder = JobCausalCheckpointStore(checkpoints, writer="intruder")

    def another_run_writes(step):
        intruder.load()
        intruder.save(dict(checkpoints.phases[PHASE_CAUSAL]["checkpoint"]))

    with pytest.raises(CausalCheckpointConflict):
        _run(_manifest(), JobCausalCheckpointStore(checkpoints, writer="loop"), on_step=another_run_writes)


# --- rollback and cost ---------------------------------------------------------------


def test_a_rollback_to_the_2_4_profile_removes_only_the_causal_phase():
    checkpoints = MemoryCheckpoints()
    checkpoints.phases["execution"] = {"kept": True}
    store = JobCausalCheckpointStore(checkpoints)
    store.load()
    store.save({"x": 1})
    store.remove()
    assert checkpoints.phases == {"execution": {"kept": True}} and store.generation == 0
    store.save({"x": 2})  # a later run of the causal profile starts again


def test_a_rollback_that_leaves_the_checkpoint_is_an_error_not_a_later_conflict():
    class Stuck(MemoryCheckpoints):
        def remove(self, phase):
            pass  # the service's remove is best effort: it logs an OSError and returns

    checkpoints = Stuck()
    store = _stored(checkpoints)
    with pytest.raises(CausalCheckpointStoreError, match="was not removed"):
        store.remove()
    assert store.generation == 1 and store.revision == checkpoints.phases[PHASE_CAUSAL]["revision"]
    store.save({"x": 2})  # the store still knows the checkpoint it did not remove


def test_only_a_forced_rollback_drops_a_checkpoint_that_cannot_be_trusted():
    checkpoints = MemoryCheckpoints()
    _stored(checkpoints)
    checkpoints.broken = True
    store = JobCausalCheckpointStore(checkpoints)
    with pytest.raises(RuntimeError, match="payload hash"):
        store.load()
    with pytest.raises(CausalCheckpointStoreError, match="load the causal checkpoint before"):
        store.remove()
    store.remove(force=True)
    assert PHASE_CAUSAL not in checkpoints.phases and store.load() is None


def test_the_store_counts_saves_and_measures_bytes_only_when_asked():
    checkpoints = MemoryCheckpoints()
    plain, measured = JobCausalCheckpointStore(checkpoints), JobCausalCheckpointStore(MemoryCheckpoints(),
                                                                                       measure=True)
    report = _run(_manifest(), plain)
    _run(_manifest(), measured)
    assert report.outcome == "completed" and plain.saves == measured.saves > 0
    assert plain.bytes_written == plain.bytes_read == 0
    # Each save reads the stored envelope back first: the read costs about what the previous write did.
    assert measured.bytes_written > measured.bytes_read > 0


# --- the closed loop on the store ------------------------------------------------------


def test_the_loop_resumes_from_the_job_checkpoints_and_writes_only_the_causal_phase():
    checkpoints = MemoryCheckpoints()

    def stop_after_the_first_step(step):
        raise Stop

    manifest = _manifest()
    with pytest.raises(Stop):
        _run(manifest, JobCausalCheckpointStore(checkpoints), on_step=stop_after_the_first_step)
    report = _run(manifest, JobCausalCheckpointStore(checkpoints))
    assert report.resume.kind == "resumed" and report.outcome == "completed"
    assert report.formulas == {"f1": "delivered"}
    assert set(checkpoints.saved) == {PHASE_CAUSAL}
    # Each call ran once across the stop: the first step was journaled before it.
    assert report.calls == {"math.convert@1": 1, "math.verbalize@1": 1}


def test_an_untrusted_checkpoint_that_stays_after_a_forced_rollback_keeps_its_cause():
    class Stuck(MemoryCheckpoints):
        def remove(self, phase):
            pass

    checkpoints = Stuck()
    _stored(checkpoints)
    checkpoints.broken = True
    with pytest.raises(CausalCheckpointStoreError, match="was not removed") as raised:
        JobCausalCheckpointStore(checkpoints).remove(force=True)
    assert "payload hash" in str(raised.value.__cause__)


def test_an_untrusted_checkpoint_is_the_adapters_error_with_the_services_as_its_cause():
    checkpoints = MemoryCheckpoints()
    _stored(checkpoints)
    checkpoints.broken = True
    with pytest.raises(CausalCheckpointStoreError, match="cannot be trusted: .*payload hash") as raised:
        JobCausalCheckpointStore(checkpoints).load()
    assert isinstance(raised.value.__cause__, RuntimeError)
