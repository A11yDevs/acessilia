"""Shared deliveries, witnesses and child processes of the logical commitment tests."""

from __future__ import annotations

import copy
import json
import os
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

from acessilia_core.observations import read_correlated_observation
from acessilia_core.planning.commitment import (
    CapabilityRef,
    ConsumptionRequest,
    ConsumptionUnit,
    CurrentContext,
    NewSubmission,
    PlanAuthorization,
    TargetState,
)
from backend.config.settings import settings
from backend.services.logical_commitment import SqliteLogicalCommitments

ROOT = Path(__file__).resolve().parents[1]
ENVELOPES_PATH = ROOT / "libs/core/tests/fixtures/core640-pl02/v1/observations.json"
ENVELOPES = json.loads(ENVELOPES_PATH.read_text())["observations"]
TASK = "fixture-task"
SUBMISSION = NewSubmission(document_sha256="a" * 64, access_scope="fixture-scope")


def observation(label="original", task_id=TASK, **call_changes):
    payload = copy.deepcopy(ENVELOPES[label])
    payload["task_id"] = task_id
    payload["call"].update(call_changes)
    return read_correlated_observation(payload)


def request_for(obs, consumption_id="consumption-a", effect_kind="formula.latex", lineage_id=None):
    call = obs.call
    unit = ConsumptionUnit(
        lineage_id=lineage_id or SqliteLogicalCommitments().lineage(obs.task_id).lineage_id,
        access_scope="fixture-scope", effect_kind=effect_kind,
        target_slot=f"region-of-{call.target_id}", target_id=call.target_id,
        effect_contract=f"set-{effect_kind}", target_generation="fixture-content-1",
        declared_context="fixture-declared-context",
        satisfied_by=frozenset({
            CapabilityRef(capability_id=call.capability_id, capability_version=call.capability_version),
        }),
    )
    return ConsumptionRequest(
        consumption_id, unit, obs,
        result={"latex": obs.outcome.payload["latex"]},
        effect={"latex": obs.outcome.payload["latex"]},
        progress={"satisfied": [call.target_id]},
    )


def context_for(store, *requests, calls=None):
    task_id = requests[0].observation.task_id
    revision = store.lineage(task_id).revision
    return CurrentContext(
        task_id=task_id, revision=revision,
        plan=PlanAuthorization(
            plan_id="plan-1", step_index=1, basis_revision=revision,
            units=frozenset(r.unit.semantic_key() for r in requests),
        ),
        calls=calls if calls is not None else {r.unit.target_id: r.observation.call for r in requests},
        targets={
            r.unit.target_id: TargetState(slot=f"region-of-{r.unit.target_id}", generation="fixture-content-1")
            for r in requests
        },
        work_seconds=60.0,
    )


def witness() -> dict:
    """Independent inspection of every facet, through a separate connection."""
    with sqlite3.connect(settings.db_path) as connection:
        count = lambda table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: E731
        ((revision,),) = connection.execute("SELECT revision FROM logical_lineage").fetchall()
        return {
            "decisions": count("logical_decision"),
            "effects": count("logical_effect"),
            "progress": count("logical_progress"),
            "conflicts": count("logical_conflict"),
            "revision": revision,
        }


NONE = {"decisions": 0, "effects": 0, "progress": 0, "conflicts": 0, "revision": 0}
ONE = {"decisions": 1, "effects": 1, "progress": 1, "conflicts": 0, "revision": 1}


CHILD = textwrap.dedent(
    """
    import json, os, sqlite3, sys
    from dataclasses import replace
    args = json.loads(sys.argv[1])
    from backend.config.settings import settings
    from backend.services import operation_journal as journal
    from backend.services.sqlite_runtime import inspect_sqlite_runtime
    # Same unit-logic assumption as tests/conftest.py: a qualified engine.
    if sqlite3.sqlite_version_info < journal.MIN_SQLITE_VERSION:
        sqlite3.sqlite_version_info = journal.MIN_SQLITE_VERSION
        journal.inspect_sqlite_runtime = lambda: replace(
            inspect_sqlite_runtime(), engine_version=journal.MIN_SQLITE_VERSION)
    settings.data_dir = __import__("pathlib").Path(args["data_dir"])
    from acessilia_core.observations import read_correlated_observation
    from acessilia_core.planning.commitment import *
    from backend.services.logical_commitment import SqliteLogicalCommitments
    def crash(name):
        if name == args["boundary"]:
            os._exit(17)
    class Overlapping(SqliteLogicalCommitments):
        # Report the lookup that found nothing, then wait for the other process.
        def find(self, lineage_id, by, value):
            found = super().find(lineage_id, by, value)
            if args["overlap"] and by == "semantic_key" and not getattr(self, "waited", False):
                self.waited = True
                print(found.status, flush=True)
                sys.stdin.readline()
            return found
    store = Overlapping(failpoint=crash)
    payload = json.loads(open(args["envelopes"]).read())["observations"]["original"]
    payload["task_id"] = args["task_id"]
    payload["operation"]["operation_id"] = args["operation_id"]
    obs = read_correlated_observation(payload)
    call = obs.call
    state = store.lineage(obs.task_id)
    unit = ConsumptionUnit(lineage_id=state.lineage_id, access_scope=state.access_scope,
        effect_kind="formula.latex", target_slot=f"region-of-{call.target_id}", target_id=call.target_id,
        effect_contract="set-formula.latex",
        target_generation="fixture-content-1", declared_context="fixture-declared-context",
        satisfied_by=frozenset({CapabilityRef(capability_id=call.capability_id,
            capability_version=call.capability_version)}))
    request = ConsumptionRequest(args["consumption_id"], unit, obs,
        {"latex": obs.outcome.payload["latex"]}, {"latex": obs.outcome.payload["latex"]}, {"satisfied": [call.target_id]})
    revision = state.revision
    context = CurrentContext(obs.task_id, revision, PlanAuthorization(plan_id="plan-1", step_index=1,
        basis_revision=revision, units=frozenset({unit.semantic_key()})), {call.target_id: call},
        {call.target_id: TargetState(slot=f"region-of-{call.target_id}", generation="fixture-content-1")}, 60.0)
    print(consume_observation(store, request, context).kind, flush=True)
    """
)


def start_child(
    *, boundary=None, overlap=False, task_id=TASK, consumption_id="consumption-a",
    operation_id="fixture-operation-a",
) -> subprocess.Popen[str]:
    """Deliver one observation from another process, on the same database."""
    arguments = {
        "data_dir": str(settings.data_dir), "envelopes": str(ENVELOPES_PATH), "boundary": boundary,
        "overlap": overlap, "task_id": task_id, "consumption_id": consumption_id,
        "operation_id": operation_id,
    }
    return subprocess.Popen(
        [sys.executable, "-c", CHILD, json.dumps(arguments)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, cwd=ROOT, env={**os.environ},
    )


def finish(child: subprocess.Popen[str], line: str | None = None) -> tuple[int, str, str]:
    stdout, stderr = child.communicate(line, timeout=60)
    return child.returncode, stdout.strip(), stderr
