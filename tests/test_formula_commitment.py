"""Tarefa 09B (#1068, ADR-0041): formula LaTeX as committed logical effects.

The real executor, SQLite, checkpoints and durable client, against a Toolbox
faked at the HTTP level (``tests/formula_commitment_support.py``). Oracles: the
submissions the Toolbox saw, the rows of the logical tables read through another
connection, and the manifest the run returned.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import replace

import pytest
import respx

from acessilia_core.execution.models import StepContext
from acessilia_core.hashing import json_sha256
from acessilia_core.observations import MATH_RECOGNITION_CONTRACT
from acessilia_core.pipeline.enrichment import formula_commitment
from acessilia_core.pipeline.enrichment.formula_commitment import (
    EFFECT_CONTRACT,
    EFFECT_KIND,
    MAX_REVISION_RETRIES,
    work_seconds,
)
from acessilia_core.planning.commitment import (
    CommitmentOriginError,
    CommitmentProfileError,
    CommitmentRefused,
    CommitmentStoreUnavailable,
)
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired
from backend.config.settings import settings
from backend.services import (
    identified_recognition as adapter,
    logical_commitment,
    operation_journal as journal,
)
from backend.services.commitment_pilot import PilotPorts
from backend.services.identified_recognition import IdentifiedRecognitionUnsupported
from backend.services.run_ports import service_run_ports
from tests.formula_commitment_support import (
    FORMULAS,
    RECOGNIZE,
    SCOPE,
    TASK,
    Job,
    end_first_attempt_at,
    stand_in_crop,
)
from tests.identified_toolbox_support import Toolbox, recognition

LATEX = r"\frac{a}{b}"
SUSPENDED = pytest.raises(ToolboxRecoveryRequired)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(adapter, "DEFAULT_POLL_SECONDS", 0.001)
    stand_in_crop(monkeypatch)
    for module in (journal, logical_commitment):
        module.reset_migration_cache()
    yield
    for module in (journal, logical_commitment):
        module.reset_migration_cache()


@pytest.fixture
def toolbox():
    with respx.mock(assert_all_called=False) as router:
        fake = Toolbox(router)
        fake.document = recognition(LATEX, agreement=0.95)
        yield fake


def rows(table: str) -> list[dict]:
    with sqlite3.connect(settings.db_path) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(f"SELECT * FROM {table}")]


def element(manifest, name=FORMULAS[0]):
    return next(item for item in manifest.elements if item.id == name)


def step(report, obligation_id=RECOGNIZE):
    return next(item for item in report.steps if item.obligation_id == obligation_id)


def applied(manifest) -> list[str]:
    return [item.id for item in manifest.elements if item.text == LATEX]


# -- the ordinary run --------------------------------------------------------


def test_every_formula_is_committed_once_and_the_manifest_shows_the_record(toolbox):
    job = Job()
    job.enroll()
    manifest, report = job.run()

    assert report.status == "completed" and applied(manifest) == list(FORMULAS)
    assert len(toolbox.submissions) == len(set(toolbox.submissions)) == 3
    decisions = [json.loads(row["decision_json"]) for row in rows("logical_decision")]
    assert sorted(item["committed_revision"] for item in decisions) == [1, 2, 3]
    assert {item["operation_id"] for item in decisions} == set(toolbox.submissions)
    recognize = next(item for item in job.plan.steps if item.obligation_id == RECOGNIZE)
    for item in decisions:
        assert (item["plan_id"], item["step_index"], item["plan_basis_revision"]) == (
            job.plan.plan_id, recognize.index, 0)
        assert (item["unit"]["effect_kind"], item["unit"]["effect_contract"]) == (EFFECT_KIND, EFFECT_CONTRACT)
    # What was decided on is the ``math-recognition@2`` result under its own contract.
    delivered = {
        "kind": "result", "code": None, "contract": MATH_RECOGNITION_CONTRACT.model_dump(mode="json"),
        "payload": toolbox.document, "provenance": {"provider_version": "1"},
        "reference": None, "digest": None,
    }
    evidence = [json.loads(row["evidence_json"]) for row in rows("logical_decision")]
    assert {item["outcome_sha256"] for item in evidence} == {json_sha256(delivered)}
    for row in [*rows("logical_effect"), *rows("logical_progress")]:
        content = row.get("effect_json") or row.get("progress_json")
        assert not any(name in content for name in FORMULAS)  # O1.4: never the job's own ID
    record = element(manifest).metadata["formula_recognition"]
    assert record["method"] == "math.recognize" and record["text_agreement"] == 0.95
    assert element(manifest).metadata["formula_text_layer"] == "s(t) = s0"
    assert job.verbalized == [f"verbalize-{name}" for name in FORMULAS]


def test_the_committed_reading_is_the_one_the_uncommitted_step_records(toolbox, monkeypatch):
    """The effect rules are the current ones: same text and metadata, both ways."""
    from acessilia_core.pipeline.enrichment import formulas
    from acessilia_sdk.toolbox.clients.math import recognition_payload

    toolbox.document = {
        **recognition(LATEX, agreement=0.95), "equation_number": {"label": "2.1", "stripped_latex": LATEX},
    }
    job = Job()
    job.enroll()
    committed, _ = job.run()

    monkeypatch.setattr(formulas, "_formula_recognition_crop", formula_commitment._formula_recognition_crop)
    monkeypatch.setattr(
        formulas, "toolbox_recognize_formula", lambda *_a, **_k: recognition_payload(toolbox.document))
    ordinary, _ = job.executor(None).execute(job.plan, job.manifest)
    assert element(committed).metadata["equation_number"] == "2.1"
    for item in committed.elements:
        item.metadata.pop(formula_commitment.PROJECTION_KEY, None)  # the pilot's own mark
    assert [item.model_dump() for item in committed.elements] == [item.model_dump() for item in ordinary.elements]


# -- results without LaTeX ---------------------------------------------------


@pytest.mark.parametrize(("change", "key", "value"), [
    ({"document": {**recognition(LATEX), "outcome": "legitimate_absence", "candidates": []}},
     "formula_recognition_failure", "no_formula_in_region"),
    ({"document": recognition(LATEX, agreement=0.1)}, "formula_recognition",
     {"method": "text-layer", "rejected": {"math.recognize": 0.1}}),
    ({"final": "failed", "error": {"code": "provider_timeout"}},
     "formula_recognition_failure", "recognizer_unavailable"),
])
def test_a_reading_without_latex_keeps_the_reason_and_asks_no_model(toolbox, monkeypatch, change, key, value):
    from acessilia_core.agents.vision_agent import VisionAgent

    async def forbidden(*_args, **_kwargs):
        pytest.fail("the vision model has no identified operation")

    monkeypatch.setattr(VisionAgent, "describe_region", forbidden)
    for name, item in change.items():
        setattr(toolbox, name, item)
    job = Job(formulas=FORMULAS[:1])
    job.enroll()
    manifest, report = job.run()
    # The formula's conversion is now a person's, so the run asks for a new plan.
    assert report.status == "replan-required" and element(manifest).text == "s(t) = s0"
    [conversion] = [item for item in manifest.obligations if item.kind == "verbalize-formula"]
    assert conversion.admissible_methods == ["human-review"]
    assert element(manifest).metadata[key] == value
    assert rows("logical_decision") == []


def test_a_formula_without_a_crop_keeps_the_reason_and_the_others_go_on(toolbox, monkeypatch):
    crop = formula_commitment._formula_recognition_crop
    monkeypatch.setattr(
        formula_commitment, "_formula_recognition_crop",
        lambda source, item, **kw: (None, 1) if item.id == FORMULAS[0] else crop(source, item, **kw))
    job = Job()
    job.enroll()
    manifest, _ = job.run()
    assert element(manifest).metadata["formula_recognition_failure"] == "crop_unavailable"
    assert applied(manifest) == list(FORMULAS[1:]) and len(rows("logical_decision")) == 2


# -- the end of the process at every boundary (acceptance 2) -----------------


@pytest.mark.parametrize("boundary", [
    "before-reservation", "before-submission", "after-submission", "result-received", "before-commit", "after-commit",
    "before-projection", "after-projection", "after-checkpoint",
])
def test_a_process_that_ends_is_resumed_to_one_effect_and_one_execution(boundary):
    toolbox = Toolbox()
    toolbox.document = recognition(LATEX, agreement=0.95)
    with toolbox.serve() as url:
        end_first_attempt_at(url, boundary)
        job = Job(url)
        manifest, report = job.resume()
    assert report.status == "completed" and applied(manifest) == [FORMULAS[0]]
    assert len(toolbox.submissions) == 1
    assert [len(rows(f"logical_{name}")) for name in ("decision", "effect", "progress", "conflict")] == [1, 1, 1, 0]


def test_a_process_that_ends_after_the_intent_and_before_the_first_byte_suspends():
    """The row says that it may have been sent, so it is only read."""
    toolbox = Toolbox()
    with toolbox.serve() as url:
        end_first_attempt_at(url, "intent-recorded")
        with SUSPENDED as suspended:
            Job(url).resume()
    assert suspended.value.reason == "operation_not_found"
    assert toolbox.submissions == [] and rows("logical_decision") == []


# -- uncertainty of the store (acceptance 3) ---------------------------------


def test_a_lost_commit_answer_suspends_and_resolves_to_the_same_decision(toolbox):
    def lose(name):
        if name == "after-commit":
            raise OSError("the answer was lost")

    job = Job(formulas=FORMULAS[:1])
    job.enroll()
    with SUSPENDED as suspended:
        job.run(job.pilot(failpoint=lose))
    assert suspended.value.reason == "commitment_commit_unknown"
    committed = rows("logical_decision")
    manifest, _ = job.resume()
    assert applied(manifest) == [FORMULAS[0]]
    assert rows("logical_decision") == committed and len(toolbox.submissions) == 1


def test_an_unreadable_store_suspends_before_any_submission(toolbox, monkeypatch):
    job = Job()
    job.enroll()

    def unavailable(*_args):
        raise CommitmentStoreUnavailable("unreadable")

    monkeypatch.setattr(logical_commitment.SqliteLogicalCommitments, "lineage", unavailable)
    with SUSPENDED as suspended:
        job.run()
    assert suspended.value.reason == "commitment_store_unavailable" and toolbox.submissions == []


# -- configuration changed before the resumption (acceptance 5) --------------


def test_another_provider_and_threshold_replay_the_recorded_effect(toolbox):
    job = Job()
    job.enroll()
    job.run()
    before = rows("logical_effect")
    job.checkpoints.remove("execution")  # the store is ahead of the checkpoint
    toolbox.document = recognition("z", agreement=0.95)

    providers = {**job.config.toolbox.providers, "toolbox_math_recognize_v2_provider": "another"}
    other = Job(toolbox={"providers": providers}, document={"formula_text_agreement_min": 1.0})
    manifest, _ = other.resume()
    assert applied(manifest) == list(FORMULAS)
    assert rows("logical_effect") == before and len(toolbox.submissions) == 3


# -- concurrency (acceptance 6) ----------------------------------------------


def test_a_competing_revision_is_read_again_with_the_same_request(toolbox, monkeypatch):
    commit = logical_commitment.SqliteLogicalCommitments.commit
    refused = []

    def competing(self, lineage_id, record, *, expected_revision):
        if len(refused) < MAX_REVISION_RETRIES:
            refused.append((record.consumption_id, record.effect))
            return "revision_conflict"
        return commit(self, lineage_id, record, expected_revision=expected_revision)

    monkeypatch.setattr(logical_commitment.SqliteLogicalCommitments, "commit", competing)
    job = Job(formulas=FORMULAS[:1])
    job.enroll()
    manifest, _ = job.run()
    assert applied(manifest) == [FORMULAS[0]] and refused == [refused[0]] * MAX_REVISION_RETRIES
    assert len(toolbox.submissions) == 1


def test_a_revision_that_never_settles_suspends(toolbox, monkeypatch):
    calls = []
    monkeypatch.setattr(
        logical_commitment.SqliteLogicalCommitments, "commit",
        lambda *_args, **_kwargs: calls.append(1) or "revision_conflict")
    job = Job(formulas=FORMULAS[:1])
    job.enroll()
    with SUSPENDED as suspended:
        job.run()
    assert suspended.value.reason == "commitment_revision_conflict"
    assert len(calls) == 1 + MAX_REVISION_RETRIES and rows("logical_decision") == []


def test_one_suspended_formula_does_not_lose_the_others(toolbox, monkeypatch):
    recognize = adapter.JobIdentifiedRecognitions.recognize

    def one_uncertain(self, request, **kwargs):
        if request.call.target_id == FORMULAS[0]:
            raise ToolboxRecoveryRequired("uncertain")
        return recognize(self, request, **kwargs)

    job = Job()
    job.enroll()
    with monkeypatch.context() as patch:
        patch.setattr(adapter.JobIdentifiedRecognitions, "recognize", one_uncertain)
        with SUSPENDED:
            job.run()
    assert len(rows("logical_decision")) == 2
    manifest, _ = job.resume()
    assert applied(manifest) == list(FORMULAS) and len(toolbox.submissions) == 3


def test_the_same_formula_under_another_id_gets_no_second_effect(toolbox):
    """S1, O1 item 4: the slot is the place in the document, not the target's ID."""
    job = Job(formulas=FORMULAS[:1])
    job.enroll()
    job.run()
    job.kept.unlink()
    renamed = Job(formulas=("copied-uuid",))
    renamed.enroll(resumed=True)
    manifest, report = renamed.run()
    assert report.status == "completed" and applied(manifest) == ["copied-uuid"]
    assert len(toolbox.submissions) == 1 and len(rows("logical_effect")) == 1


# -- the obligation again (acceptance 14) ------------------------------------


def _recognize_again(job, manifest, plan_id):
    """The step under another plan, which lists every formula again."""
    ports = service_run_ports(TASK, pilot=job.pilot())
    return asyncio.run(formula_commitment.recognize_with_commitment(
        manifest, job.source, config=job.config, commitments=ports.logical_commitments,
        recognitions=ports.identified_recognitions,
        step=StepContext(plan_id=plan_id, step_index=0, replans=0, max_replans=3),
        targets=frozenset(FORMULAS), obligation_id=RECOGNIZE))


def test_repeating_the_obligation_after_the_projection_is_a_replay(toolbox):
    job = Job(formulas=FORMULAS[:1])
    job.enroll()
    manifest, _ = job.run()
    before = manifest.model_dump()
    assert _recognize_again(job, manifest, "another-plan") is False
    assert manifest.model_dump() == before
    assert len(toolbox.submissions) == 1 and len(rows("logical_decision")) == 1


def test_a_projected_formula_that_the_store_does_not_hold_suspends(toolbox):
    job = Job(formulas=FORMULAS[:1])
    job.enroll()
    manifest, _ = job.run()
    element(manifest).metadata[formula_commitment.PROJECTION_KEY]["generation"] = "unknown"
    with pytest.raises(ToolboxRecoveryRequired) as suspended:
        _recognize_again(job, manifest, "another-plan")
    assert suspended.value.reason == "commitment_record_missing" and len(toolbox.submissions) == 1


def test_content_changed_by_another_cause_is_a_new_generation_for_a_new_plan(toolbox):
    job = Job(formulas=FORMULAS[:1])
    job.enroll()
    manifest, _ = job.run()
    formula = element(manifest)
    formula.text = "s(t) = s1"  # a correction, which also drops the reading of the old text
    del formula.metadata["formula_recognition"]
    assert _recognize_again(job, manifest, "another-plan") is True
    units = [json.loads(row["decision_json"])["unit"] for row in rows("logical_decision")]
    assert len(toolbox.submissions) == len(units) == 2
    assert len({unit["target_generation"] for unit in units}) == 2
    assert len({unit["target_slot"] for unit in units}) == 1


def _consume_again(job, document):
    """Another operation of a unit already decided, delivered to the same store."""
    from acessilia_core.planning import commitment

    delivered = []
    consume = commitment.consume_observation

    def twice(store, proposed, context):
        first = consume(store, proposed, context)
        operation = proposed.observation.operation.model_copy(update={"operation_id": "operation-b"})
        reading = formula_commitment._derive(element(job.manifest), document, agreement_min=0.5)
        again = replace(
            proposed, observation=proposed.observation.model_copy(update={"operation": operation}),
            result=reading.result, effect=reading.effect,
            progress={**proposed.progress, "recognition": reading.provenance})
        delivered.append(consume(store, again, context))
        return first
    return twice, delivered


@pytest.mark.parametrize(("change", "kind"), [
    ("provenance", "replay"), ("latex", "conflict"), ("number", "conflict"),
])
def test_only_the_latex_and_the_number_decide_equivalence(toolbox, monkeypatch, change, kind):
    """S1, O1 items 3 and 4: how a formula was read is not part of its effect."""
    job = Job(formulas=FORMULAS[:1])
    job.enroll()
    other = recognition(r"\frac{b}{a}" if change == "latex" else LATEX, agreement=0.95)
    if change == "provenance":
        other["provenance"].update(provider="another-provider", cache_hit=True)
        other["candidates"][0]["confidence"] = 0.123
    elif change == "number":
        other["equation_number"] = {"label": "7", "stripped_latex": LATEX}
    twice, delivered = _consume_again(job, other)
    monkeypatch.setattr(formula_commitment, "consume_observation", twice)
    manifest, _ = job.run()
    assert [result.kind for result in delivered] == [kind]
    assert applied(manifest) == list(FORMULAS[:1]) and len(rows("logical_effect")) == 1


def test_a_recorded_effect_replaces_what_an_older_checkpoint_holds(toolbox):
    job = Job(formulas=FORMULAS[:1])
    job.enroll()
    straight, _ = job.run()
    older = job.manifest.model_copy(deep=True)
    element(older).metadata.update(
        formula_recognition_failure="recognizer_unavailable", mathml={"of": "the old text"})
    _recognize_again(job, older, job.plan.plan_id)
    assert element(older).model_dump() == element(straight).model_dump()


def test_a_formula_without_a_box_is_never_submitted(toolbox):
    job = Job(formulas=FORMULAS[:2])
    job.enroll()
    element(job.manifest).provenance = []
    manifest = job.manifest
    _recognize_again(job, manifest, job.plan.plan_id)
    assert element(manifest).metadata["formula_recognition_failure"] == "region_unavailable"
    assert applied(manifest) == [FORMULAS[1]] and len(toolbox.submissions) == 1


# -- stale observations (acceptance 7) ---------------------------------------


def test_a_reading_of_an_older_formula_is_refused_without_a_new_plan(toolbox, monkeypatch):
    derive = formula_commitment._derive

    def changed_meanwhile(target, *args, **kwargs):
        effect = derive(target, *args, **kwargs)
        target.text = "another content"
        return effect

    monkeypatch.setattr(formula_commitment, "_derive", changed_meanwhile)
    job = Job(formulas=FORMULAS[:1])
    job.enroll()
    manifest, report = job.run(budget=(0, 3))
    assert step(report).status == "failed" and "stale_target" in step(report).message
    assert element(manifest).text == "another content" and not report.replan_required
    assert rows("logical_decision") == [] and rows("logical_lineage")[0]["revision"] == 0


# -- the consequence of an effect (acceptance 8) -----------------------------


def test_an_accepted_effect_leaves_the_rest_to_a_new_plan(toolbox):
    from acessilia_core.planning.planner_agent import PlannerAgent

    job = Job()
    job.enroll()
    manifest, report = job.run(budget=(0, 3))
    assert report.status == "replan-required" and job.verbalized == []
    assert {step(report, f"verbalize-{name}").status for name in FORMULAS} == {"skipped"}
    left = {item.id for item in manifest.obligations if item.status != "satisfied"}
    assert left == {f"verbalize-{name}" for name in FORMULAS}

    from acessilia_core.pipeline.obligations import _reopen, replan_roots

    roots = replan_roots(manifest, failure_budget_spent=False)
    _reopen(manifest)
    _, plan = PlannerAgent().plan(manifest, selected_roots=roots)
    assert plan.plan_id != job.plan.plan_id
    assert RECOGNIZE not in {item.obligation_id for item in plan.steps}


async def _orchestrate(job, pilot, *, replans=0, discoveries=3):
    """The orchestrator's own loop and verdict, from the job's plan on."""
    from tests.pddl_support import build_orchestrator

    orchestrator = build_orchestrator(max_replans=replans)
    orchestrator.max_discovery_replans = discoveries
    executor, loop = job.executor(pilot), asyncio.get_running_loop()
    manifest, report = await orchestrator._run_plan(
        job.plan, job.manifest, None, job.checkpoints, None, loop,
        executor=executor, inline_math_detection="off")
    manifest, report, plan, _, _ = await orchestrator._replan_until_done(
        manifest, report, job.plan, None, [], None, loop, checkpoints=job.checkpoints,
        planning_manifest=job.manifest, availability=None, config=job.config, replans=0, executor=executor)
    orchestrator._check_unsatisfied(manifest, report)
    return manifest, report, plan


@pytest.mark.parametrize("limit", [0, 1, 3])
def test_the_run_plans_again_within_its_limit_and_finishes(toolbox, limit):
    job = Job()
    job.enroll()
    manifest, report, plan = asyncio.run(_orchestrate(job, job.pilot(), discoveries=limit))
    assert report.status == "completed" and applied(manifest) == list(FORMULAS)
    assert len(job.verbalized) == 3 and len(toolbox.submissions) == 3
    assert (plan.plan_id != job.plan.plan_id) is (limit > 0)


@pytest.mark.parametrize("replans", [0, 2])
def test_one_refused_formula_fails_the_job_and_keeps_its_journal(toolbox, monkeypatch, replans):
    """From the service to the store: nothing is delivered another way."""
    from types import SimpleNamespace

    from backend import service

    job, derive, read = Job(), formula_commitment._derive, []

    def second_is_stale(target, *args, **kwargs):
        reading = derive(target, *args, **kwargs)
        read.append(target.id)
        if len(read) == 2:
            target.text = "another content"
        return reading

    async def execute(*_args, ports, **_kwargs):
        await _orchestrate(
            job, PilotPorts(ports.logical_commitments, ports.identified_recognitions), replans=replans)
        delivered.append("payload")

    delivered: list[str] = []
    monkeypatch.setattr(formula_commitment, "_derive", second_is_stale)
    monkeypatch.setattr(service, "agente", SimpleNamespace(execute=execute, planning_profile="obligations@2.4", execute_dry_run=False))
    monkeypatch.setattr(service, "get_model_calls", lambda: None)
    monkeypatch.setattr(service, "_salvar_json_canonico", lambda *_args: delivered.append("document"))
    monkeypatch.setattr(
        "acessilia_core.pipeline.handlers.formula_recognition._enrich_formula_latex",
        lambda *_args, **_kwargs: delivered.append("ordinary path"))
    with pytest.raises(RuntimeError):
        asyncio.run(service.process(job.source, task_id=TASK, config=job.config, commitment_scope=SCOPE))
    assert delivered == [] and job.verbalized == []
    assert len(toolbox.submissions) == 3 and 1 <= len(rows("logical_decision")) <= 2
    kept = {entry.operation_id for entry in journal.list_task_entries(TASK)}
    assert set(toolbox.submissions) <= kept


@pytest.mark.parametrize("budget", [(3, 3), (0, 0)])
def test_without_a_replan_left_the_plan_goes_on(toolbox, budget):
    job = Job()
    job.enroll()
    _, report = job.run(budget=budget)
    assert report.status == "completed" and not report.replan_required
    assert len(job.verbalized) == 3


def test_a_replay_of_another_plans_decision_asks_for_no_plan(toolbox):
    job = Job()
    job.enroll()
    job.run(budget=(0, 3))
    assert _recognize_again(job, job.manifest.model_copy(deep=True), "another-plan") is False
    assert len(toolbox.submissions) == 3


@pytest.mark.parametrize("boundary", ["after-commit", "after-projection", "after-checkpoint"])
@pytest.mark.parametrize("budget", [(0, 3), (3, 3)])
def test_a_process_that_ends_after_the_commit_still_asks_for_the_plan(boundary, budget):
    """The step had not ended, so its request for a new plan was never recorded."""
    toolbox = Toolbox()
    toolbox.document = recognition(LATEX, agreement=0.95)
    with toolbox.serve() as url:
        end_first_attempt_at(url, boundary)
        job = Job(url, FORMULAS[:1])
        manifest, report = job.resume(budget=budget)
    assert applied(manifest) == list(FORMULAS[:1]) and len(rows("logical_decision")) == 1
    asks = budget == (0, 3)
    assert report.replan_required is asks and len(job.verbalized) == (0 if asks else 1)


def test_a_resumed_step_keeps_the_revision_its_plan_was_made_from(toolbox, monkeypatch):
    job = Job()
    job.enroll()
    lose_after = {"left": 1}

    def failpoint(name):
        if name == "after-commit":
            lose_after["left"] -= 1
            if lose_after["left"] == 0:
                raise OSError("acknowledgement lost")

    with SUSPENDED:
        job.run(job.pilot(failpoint=failpoint))
    assert rows("logical_lineage")[0]["revision"] >= 1
    job.resume()
    decisions = [json.loads(row["decision_json"]) for row in rows("logical_decision")]
    assert len(decisions) == 3 and {item["plan_basis_revision"] for item in decisions} == {0}
    assert {item["expected_revision"] for item in decisions} == {0, 1, 2}


def test_the_superseded_plan_stays_superseded_after_a_restart(toolbox):
    """The process ends after the recognition's checkpoint, before the next step."""
    job = Job()
    job.enroll()
    snapshots = []
    saver = job.checkpoints.execution_saver

    def keep(plan, **kwargs):
        save = saver(plan, **kwargs)

        def on_step(snapshot):
            save(snapshot)
            snapshots.append(json.loads(json.dumps(job.checkpoints.load("execution"))))
        return on_step

    job.checkpoints.execution_saver = keep
    job.run(budget=(0, 3))
    after_recognition = next(item for item in snapshots if item.get("superseded"))
    assert "superseded" not in snapshots[0]
    job.checkpoints.execution_saver = saver
    report = _resume_from(job, after_recognition)
    assert report.status == "replan-required" and job.verbalized == []


def _resume_from(job, snapshot):
    from acessilia_core.manifest.contracts import ManifestOrigin, read_planning_manifest
    from acessilia_core.pipeline.checkpointing import execution_resume

    saved = read_planning_manifest(snapshot["manifest"], origin=ManifestOrigin.CORE_CHECKPOINT)
    resume = execution_resume(snapshot, saved)
    _, report = job.executor(job.pilot()).execute(job.plan, job.manifest, resume=resume, replan_budget=(0, 3))
    return report


@pytest.mark.parametrize("limit", [0, 3])
def test_a_plan_that_ends_with_the_recognition_leaves_the_other_goals_to_a_new_one(toolbox, limit):
    """Only ``complete-job`` follows the recognition, so no skipped step asks for the plan."""
    job = Job(roots=[RECOGNIZE])
    assert [item.action for item in job.plan.steps][-2:] == ["execute-obligation", "complete-job"]
    assert job.plan.steps[-2].obligation_id == RECOGNIZE
    job.enroll()
    manifest, report = job.run(budget=(0, limit))
    assert applied(manifest) == list(FORMULAS) and job.verbalized == []
    assert report.status == ("replan-required" if limit else "completed")
    assert report.steps[-1].status == ("skipped" if limit else "succeeded")


def test_the_new_plan_after_a_final_recognition_finishes_the_job(toolbox):
    job = Job(roots=[RECOGNIZE])
    job.enroll()
    manifest, report, plan = asyncio.run(_orchestrate(job, job.pilot()))
    assert report.status == "completed" and manifest.status == "completed"
    assert plan.plan_id != job.plan.plan_id
    assert len(job.verbalized) == 3 and len(toolbox.submissions) == 3


def test_a_final_recognition_still_asks_for_the_plan_after_a_restart(toolbox):
    """The process ends between the recognition's checkpoint and ``complete-job``."""
    job = Job(roots=[RECOGNIZE])
    job.enroll()
    snapshots = []
    job.executor(job.pilot()).execute(
        job.plan, job.manifest, replan_budget=(0, 3),
        on_step=lambda snapshot: snapshots.append(json.loads(json.dumps(snapshot))))
    after_recognition = snapshots[-2]
    assert after_recognition["superseded"] and not after_recognition["replan_required"]
    report = _resume_from(job, after_recognition)
    assert report.status == "replan-required" and len(toolbox.submissions) == 3


def test_a_final_recognition_with_no_goal_left_completes_the_job(toolbox):
    """There is nothing to plan, and a request for it would fail a finished job."""
    job = Job(verbalize=False)
    job.enroll()
    manifest, report, plan = asyncio.run(_orchestrate(job, job.pilot()))
    assert report.status == "completed" and manifest.status == "completed"
    assert applied(manifest) == list(FORMULAS) and plan.plan_id == job.plan.plan_id


# -- explicit refusals (acceptance 9) ----------------------------------------


def test_a_toolbox_without_durable_submission_refuses_the_job_before_any_write(toolbox):
    toolbox.asynchronous = False
    job = Job()
    with pytest.raises(IdentifiedRecognitionUnsupported):
        job.enroll()
    with sqlite3.connect(settings.db_path) as connection:
        assert not connection.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'logical_%'").fetchall()


@pytest.mark.parametrize("seconds", [5, 30])
def test_a_wait_too_short_to_submit_refuses_the_job_before_any_write(toolbox, seconds):
    job = Job(toolbox={"timeout_seconds": seconds})
    with pytest.raises(IdentifiedRecognitionUnsupported, match="TOOLBOX_TIMEOUT_SECONDS"):
        job.enroll()
    with sqlite3.connect(settings.db_path) as connection:
        assert not connection.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'logical_%'").fetchall()


def test_a_changed_file_or_scope_does_not_inherit_the_lineage(toolbox):
    job = Job()
    job.enroll()
    with pytest.raises(CommitmentOriginError):
        job.enroll(resumed=True, scope="another-scope")
    job.source.write_bytes(b"%PDF-another")
    with pytest.raises(CommitmentOriginError):
        job.enroll(resumed=True)


def test_a_pilot_job_without_an_enrollment_is_not_resumed(toolbox):
    with pytest.raises(CommitmentProfileError):
        Job().enroll(resumed=True)


def test_an_unreadable_enrollment_suspends(toolbox, monkeypatch):
    job = Job()
    job.enroll()

    def unavailable(*_args):
        raise CommitmentStoreUnavailable("unreadable")

    with monkeypatch.context() as patch:
        patch.setattr(logical_commitment.SqliteLogicalCommitments, "enroll", unavailable)
        with SUSPENDED as suspended:
            job.enroll(resumed=True)
    assert suspended.value.reason == "commitment_store_unavailable"


def test_work_that_does_not_fit_in_the_window_submits_nothing(toolbox):
    job = Job(toolbox={"timeout_seconds": journal.EXPIRY_SECONDS})
    job.enroll()
    manifest, report = job.run()
    assert "window_exceeded" in step(report).message and not report.replan_required
    assert toolbox.submissions == [] and applied(manifest) == []


def test_the_declared_work_covers_every_configured_wait():
    config = Job(toolbox={"timeout_seconds": 10, "retries": 1}, vision={"concurrency": 2}).config
    assert [work_seconds(count, config) for count in (0, 1, 2, 3)] == [0, 50, 50, 100]


def test_without_a_plan_step_nothing_is_decided(toolbox):
    from acessilia_core.pipeline.handlers.formula_recognition import (
        _handle_formula_recognizer_method,
    )
    from backend.services.run_ports import service_run_ports

    job = Job()
    job.enroll()
    with pytest.raises(CommitmentRefused):
        _handle_formula_recognizer_method(
            job.manifest, RECOGNIZE, config=job.config, ports=service_run_ports(TASK, pilot=job.pilot()))
    assert toolbox.submissions == []


# -- the window (acceptance 10) ----------------------------------------------


def test_a_resumption_after_the_window_reads_expired(toolbox):
    job = Job()
    pilot = job.enroll()
    job.run()
    job.checkpoints.remove("execution")
    late = logical_commitment.SqliteLogicalCommitments(clock=lambda: 10**12)
    late.collect_expired()
    assert rows("logical_decision") == [] and rows("logical_job")[0]["task_id"] == TASK
    expired = replace(pilot, commitments=replace(pilot.commitments, store=late))
    manifest, report = job.run(expired)
    assert "recovery_window_expired" in step(report).message
    assert applied(manifest) == [] and len(toolbox.submissions) == 3
