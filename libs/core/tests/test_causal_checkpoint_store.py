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
        if self.broken:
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
    assert checkpoints.phases[PHASE_CAUSAL] == {
        "envelope": ENVELOPE, "generation": 1, "writer": "w1", "checkpoint": {"x": 1},
    }
    assert JobCausalCheckpointStore(checkpoints).load() == {"x": 1}


def test_a_checkpoint_that_cannot_be_trusted_is_an_error_not_none():
    checkpoints = MemoryCheckpoints()
    checkpoints.broken = True
    with pytest.raises(RuntimeError, match="payload hash"):
        JobCausalCheckpointStore(checkpoints).load()
    with pytest.raises(RuntimeError, match="payload hash"):
        _run(_manifest(), JobCausalCheckpointStore(checkpoints))


@pytest.mark.parametrize(
    "stored",
    [
        pytest.param({"x": 1}, id="no-envelope"),
        pytest.param({"envelope": ENVELOPE, "generation": 0, "checkpoint": {}}, id="generation-zero"),
        pytest.param({"envelope": ENVELOPE, "generation": True, "checkpoint": {}}, id="generation-bool"),
        pytest.param({"envelope": ENVELOPE, "generation": 1, "checkpoint": []}, id="checkpoint-not-an-object"),
        pytest.param({"envelope": "other@1", "generation": 1, "checkpoint": {}}, id="other-envelope"),
    ],
)
def test_a_phase_this_adapter_did_not_write_is_an_error(stored):
    checkpoints = MemoryCheckpoints()
    checkpoints.phases[PHASE_CAUSAL] = stored
    with pytest.raises(CausalCheckpointStoreError, match="not a causal checkpoint envelope"):
        JobCausalCheckpointStore(checkpoints).load()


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
    with pytest.raises(CausalCheckpointConflict, match="generation 1 \\(written by first\\), not 0"):
        second.save({"by": "second"})
    assert checkpoints.phases[PHASE_CAUSAL]["checkpoint"] == {"by": "first"}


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


def test_the_store_counts_saves_and_measures_bytes_only_when_asked():
    checkpoints = MemoryCheckpoints()
    plain, measured = JobCausalCheckpointStore(checkpoints), JobCausalCheckpointStore(MemoryCheckpoints(),
                                                                                       measure=True)
    report = _run(_manifest(), plain)
    _run(_manifest(), measured)
    assert report.outcome == "completed" and plain.saves == measured.saves > 0
    assert plain.bytes_written == 0 and measured.bytes_written > 0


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
