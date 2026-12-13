"""A resumed run reuses a checkpoint only under the config it was written in (#549).

Each phase records the identity of the stages it holds. A run whose config
changed redoes the first phase holding a changed stage and every phase after
it; the earlier phases, and the model calls they hold, are kept.
"""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from loguru import logger

from acessilia_core.agents.model_calls import current_model_calls
from acessilia_core.pipeline import orchestrator as pddl
from acessilia_core.pipeline.checkpointing import (
    ENRICHING_STAGES,
    IDENTITY_KEY,
    PHASE_STAGES,
    RunCheckpoints,
    load_execution_state,
    manifest_payload,
)
from acessilia_core.pipeline.handlers import (
    formula_recognition as formula_method,
    formula_regions as regions_method,
    pictures as picture_method,
)
from acessilia_core.ports import (
    CHECKPOINT_PHASES,
    PHASE_EXECUTION,
    PHASE_MANIFEST,
    NoRegionCache,
    RunOutcome,
    RunPorts,
)
from acessilia_core.run_identity import PROCESSING_FIELDS, STAGE_FIELDS, stage_identity
from tests.core_config_support import core_config
from tests.pddl_support import build_element, build_manifest, build_orchestrator
from tests.test_run_ports import MemoryCheckpoints


class Stop(Exception):
    pass


def _counting_orchestrator(monkeypatch, counts):
    """Stages are stubs that count their runs; the plan run stops the job."""

    async def inspect(*_args, **_kwargs):
        counts["media"] += 1
        return None, {}

    def extract(*_args, **_kwargs):
        counts["extraction"] += 1
        return build_manifest([build_element("p-1", "paragraph", text="Text.")], [])

    async def noop(*_args, **_kwargs):
        return None

    real_decide = pddl.toolbox_gate.decide

    async def decide(manifest, config):
        counts["planning"] += 1
        return await real_decide(manifest, replace(config, toolbox=replace(config.toolbox, availability_gate="off")))

    async def run_plan(plan, planning_manifest, execution_state, checkpoints, *_args, **_kwargs):
        """Stands in for the executor: records whether the run resumed an
        execution, then writes one step's checkpoint and stops."""
        counts.setdefault("resumed_execution", []).append(execution_state is not None)
        if checkpoints.active:
            checkpoints.execution_saver(plan)({
                "plan_id": plan.plan_id, "manifest": manifest_payload(planning_manifest),
                "results": [], "replan_required": False,
            })
        raise Stop

    monkeypatch.setattr(pddl, "_inspect_media", inspect)
    # The one enrichment step left before planning (#640, M1–M4b): the
    # pictures' preparation, which is synchronous.
    async def prepare(*_args, **_kwargs):
        counts["enrichment"] += 1

    monkeypatch.setattr(pddl, "_prepare_pictures", prepare)
    monkeypatch.setattr(regions_method, "_classify_formula_regions", noop)
    monkeypatch.setattr(formula_method, "_enrich_formula_latex", noop)
    monkeypatch.setattr(picture_method, "_enrich_picture_descriptions", noop)
    monkeypatch.setattr(pddl.toolbox_gate, "decide", decide)
    orchestrator = build_orchestrator()
    orchestrator.information_structural = SimpleNamespace(process=extract)
    monkeypatch.setattr(orchestrator, "_run_plan", run_plan)
    return orchestrator


async def _run(orchestrator, tmp_path, config, checkpoints) -> None:
    with pytest.raises(Stop):
        await orchestrator.execute(
            tmp_path / "doc.pdf", tmp_path, config=config,
            model_calls=current_model_calls(),
            ports=RunPorts(region_cache=NoRegionCache(), checkpoints=checkpoints, operations=None),
        )


def _changed(config, group: str, **fields):
    return replace(config, **{group: replace(getattr(config, group), **fields)})


async def _resume_counts(
    monkeypatch, tmp_path, second, *, between=None, with_execution=False
) -> dict[str, int]:
    """Runs a job, then resumes it under ``second`` (a function of the first
    config), after ``between(orchestrator, checkpoints)`` if given; returns
    how many times each stage ran in the resumed run, and with
    ``with_execution`` whether it resumed the execution."""
    counts = dict.fromkeys(("media", "extraction", "enrichment", "planning"), 0)
    orchestrator = _counting_orchestrator(monkeypatch, counts)
    checkpoints = MemoryCheckpoints("job-549")
    first = core_config()

    await _run(orchestrator, tmp_path, first, checkpoints)
    first_resumed = counts.pop("resumed_execution")
    assert first_resumed == [False]
    assert counts == dict.fromkeys(counts, 1)
    counts.update(dict.fromkeys(counts, 0))
    if between is not None:
        between(orchestrator, checkpoints)
    await _run(orchestrator, tmp_path, second(first), checkpoints)
    resumed = counts.pop("resumed_execution")
    if with_execution:
        counts["execution"] = 0 if resumed == [True] else 1
    return counts


def test_every_processing_field_belongs_to_a_stage() -> None:
    assert set().union(*STAGE_FIELDS.values()) == set(PROCESSING_FIELDS)
    assert STAGE_FIELDS["execution"] == PROCESSING_FIELDS


def test_each_phase_holds_the_stages_of_the_phases_before_it() -> None:
    previous: tuple[str, ...] = ()
    for phase in CHECKPOINT_PHASES:
        stages = PHASE_STAGES[phase]
        assert stages[: len(previous)] == previous and set(stages) <= set(STAGE_FIELDS)
        previous = stages
    assert set(ENRICHING_STAGES) == set(PHASE_STAGES["enriched"])


@pytest.mark.asyncio
async def test_the_same_config_resumes_every_phase(monkeypatch, tmp_path) -> None:
    counts = await _resume_counts(monkeypatch, tmp_path, lambda config: config)

    assert counts == {"media": 0, "extraction": 0, "enrichment": 0, "planning": 0}


@pytest.mark.asyncio
async def test_a_field_outside_the_processing_identity_changes_nothing(monkeypatch, tmp_path) -> None:
    """The Toolbox key, its retries and the region cache do not change what
    a phase produced."""
    counts = await _resume_counts(
        monkeypatch, tmp_path,
        lambda c: _changed(_changed(c, "toolbox", api_key="another", retries=9), "vision", region_cache_enabled=False),
    )

    assert counts == {"media": 0, "extraction": 0, "enrichment": 0, "planning": 0}


def test_a_legacy_plan_checkpoint_keeps_its_hash_and_the_real_binding() -> None:
    """A plan checkpoint written before #873 has no policy. The legacy plan is
    built from that manifest, so its hash binds it; reusing it must not add
    the field. The real binding check passes and the job config stays
    authoritative for execution (R19/R20)."""
    import asyncio
    import json

    from acessilia_core.pipeline.enrichment.inline_math import (
        inline_math_detection_status,
    )
    from acessilia_core.planning.planner_agent import PlannerAgent

    config = core_config(document={"inline_math_detection": "off"})
    manifest = build_manifest([build_element("p-1", "paragraph", text="Text.")], [])
    _, plan = PlannerAgent().plan(manifest)
    store = MemoryCheckpoints("legacy-plan-binding")
    checkpoints = RunCheckpoints(store, config)
    availability = pddl.toolbox_gate.AvailabilityDecision.from_metadata({}, config.toolbox)
    asyncio.run(checkpoints.save_plan(plan, None, manifest, availability, [], 0))
    before = json.loads(json.dumps(store.phases["plan"]["manifest"]))

    ctx = SimpleNamespace(checkpoints=checkpoints, config=config, status_callback=None)
    state = asyncio.run(build_orchestrator()._load_or_build_plan(ctx, manifest))

    assert state.plan.plan_id == plan.plan_id
    assert json.loads(json.dumps(store.phases["plan"]["manifest"])) == before
    assert "inline_math_detection_policy" not in (
        state.planning_manifest.extractor.configuration
    )
    # A real executor can still bind the plan to the untouched manifest.
    from acessilia_core.execution.binding import validate_binding

    executor = build_orchestrator().executor
    validate_binding(executor.domain, state.plan, state.planning_manifest)
    # Execution paths use the job config, not the absent recorded field.
    assert inline_math_detection_status(state.planning_manifest, config.document) == "off"


def _binding_sha256(manifest) -> str:
    """The hash the plan binds: the canonical manifest payload, not the id."""
    from acessilia_core.hashing import json_sha256

    return json_sha256(manifest.model_dump(mode="json", by_alias=True))


def _two_obligation_manifest():
    from tests.pddl_support import build_obligation

    obligations = []
    for index, target in enumerate(("p-1", "p-2"), start=1):
        obligation = build_obligation("review-paragraph", [target], ["human-review"])
        obligation.id = f"o-{index}"
        obligations.append(obligation)
    return build_manifest(
        [
            build_element("p-1", "paragraph", text="One."),
            build_element("p-2", "paragraph", text="Two."),
        ],
        obligations,
    )


@pytest.mark.asyncio
async def test_a_legacy_plan_and_execution_checkpoint_resume_with_the_job_policy() -> None:
    """#1054/R03: neither saved manifest has the policy and the execution has
    recorded progress. The job's policy reaches the resumed copy, the plan
    keeps the hash it was built with, and no recorded step runs again."""
    import asyncio

    from acessilia_core.execution.models import MethodResult
    from acessilia_core.pipeline.enrichment.inline_math import INLINE_MATH_POLICY_KEY
    from acessilia_core.planning.planner_agent import PlannerAgent

    manifest = _two_obligation_manifest()
    _, plan = PlannerAgent().plan(manifest, selected_roots=["o-1", "o-2"])
    orchestrator = build_orchestrator()
    calls: list[str] = []

    def handler(_manifest, obligation_id: str) -> MethodResult:
        calls.append(obligation_id)
        return MethodResult(success=True, validated=True)

    orchestrator.executor.registry.register("human-review", handler)

    class Crash(BaseException):
        """A process death between plan steps."""

    snapshots: list[dict] = []

    def save(snapshot: dict) -> None:
        snapshots.append(snapshot)
        # start-job and the first obligation were recorded.
        if len(snapshot["results"]) == 2:
            raise Crash()

    with pytest.raises(Crash):
        orchestrator.executor.execute(plan, manifest, on_step=save)

    legacy = snapshots[-1]
    assert INLINE_MATH_POLICY_KEY not in legacy["manifest"]["extractor"]["configuration"]
    assert calls == ["o-1"]
    before = manifest.model_dump(mode="json", by_alias=True)
    config = core_config(document={"inline_math_detection": "off"})

    working, report = await orchestrator._run_plan(
        plan, manifest, legacy, RunCheckpoints(None, config), None,
        asyncio.get_running_loop(),
        executor=orchestrator.executor,
        inline_math_detection="off",
    )

    assert report.status == "completed"
    assert report.manifest_id == manifest.manifest_id
    assert report.manifest_revision_before == manifest.revision
    assert report.manifest_revision_after == manifest.revision + 1
    assert calls == ["o-1", "o-2"], "the recorded obligation must not run again"
    assert [step.index for step in report.steps] == list(range(len(plan.steps)))
    assert working.extractor.configuration[INLINE_MATH_POLICY_KEY] == "off"
    assert manifest.model_dump(mode="json", by_alias=True) == before
    assert _binding_sha256(manifest) == plan.manifest_sha256


@pytest.mark.asyncio
@pytest.mark.parametrize(("recorded", "job"), [("fonts", "off"), ("off", "fonts")])
async def test_a_divergent_recorded_policy_is_replaced_only_on_the_working_copy(
    recorded: str, job: str
) -> None:
    """#1054/R03: a divergent value already recorded (the plan, or the
    restored checkpoint) is replaced by the job's policy on the work copy;
    the binding keeps its bytes and its hash."""
    import asyncio

    from acessilia_core.manifest.models import BoundingBox, Provenance
    from acessilia_core.pipeline.enrichment.inline_math import (
        INLINE_MATH_POLICY_KEY,
        inline_math_calls_capability,
        inline_math_detection_status,
        inline_math_policy,
    )
    from acessilia_core.planning.planner_agent import PlannerAgent

    paragraph = build_element("p-1", "paragraph", text="Text.")
    paragraph.provenance = [
        Provenance(
            page_number=1,
            bbox=BoundingBox(left=50, top=100, right=500, bottom=120, coord_origin="TOPLEFT"),
        )
    ]
    manifest = build_manifest([paragraph], [])
    manifest.extractor.configuration[INLINE_MATH_POLICY_KEY] = recorded
    _, plan = PlannerAgent().plan(manifest)
    before = manifest.model_dump(mode="json", by_alias=True)
    config = core_config(document={"inline_math_detection": job})
    orchestrator = build_orchestrator()

    working, _ = await orchestrator._run_plan(
        plan, manifest, None, RunCheckpoints(None, config), None,
        asyncio.get_running_loop(),
        executor=orchestrator.executor,
        inline_math_detection=job,
    )

    assert manifest.model_dump(mode="json", by_alias=True) == before
    assert manifest.extractor.configuration[INLINE_MATH_POLICY_KEY] == recorded
    assert _binding_sha256(manifest) == plan.manifest_sha256
    # The selector, the handler-facing status and the capability gate follow the job
    # on the copy; the handlers read the same DocumentConfig.
    assert working.extractor.configuration[INLINE_MATH_POLICY_KEY] == job
    assert inline_math_policy(working) == job
    assert inline_math_detection_status(working, config.document) == job
    assert inline_math_calls_capability(working, config.document) is (job == "fonts")


@pytest.mark.asyncio
@pytest.mark.parametrize("recorded", [None, "fonts"], ids=["legacy", "divergent"])
async def test_a_restored_checkpoint_gets_the_job_policy(recorded: str | None) -> None:
    """#1054/R03: the execution checkpoint's manifest is another copy. A
    legacy one without the policy, or one whose value diverges, gets the
    job's value before resuming; the plan still binds to its own manifest."""
    import asyncio

    from acessilia_core.pipeline.enrichment.inline_math import INLINE_MATH_POLICY_KEY
    from acessilia_core.planning.planner_agent import PlannerAgent

    manifest = build_manifest([build_element("p-1", "paragraph", text="Text.")], [])
    _, plan = PlannerAgent().plan(manifest)
    legacy = manifest.model_copy(deep=True)
    if recorded is not None:
        legacy.extractor.configuration[INLINE_MATH_POLICY_KEY] = recorded
    config = core_config(document={"inline_math_detection": "off"})
    orchestrator = build_orchestrator()

    working, _ = await orchestrator._run_plan(
        plan,
        manifest,
        {
            "plan_id": plan.plan_id,
            "manifest": manifest_payload(legacy),
            "results": [],
            "replan_required": False,
        },
        RunCheckpoints(None, config),
        None,
        asyncio.get_running_loop(),
        executor=orchestrator.executor,
        inline_math_detection="off",
    )

    assert working.extractor.configuration[INLINE_MATH_POLICY_KEY] == "off"
    if recorded is None:
        assert INLINE_MATH_POLICY_KEY not in legacy.extractor.configuration
    else:
        assert legacy.extractor.configuration[INLINE_MATH_POLICY_KEY] == recorded
    assert _binding_sha256(manifest) == plan.manifest_sha256


@pytest.mark.parametrize(
    "change", ["payload", "manifest-id", "revision"], ids=["payload", "manifest", "revision"]
)
def test_a_divergent_initial_manifest_is_rejected_despite_the_policy(
    change: str,
) -> None:
    """#1054/R01: only the executor's internal copy may carry the job policy.
    A caller cannot trade a modified initial manifest for a valid binding, so
    the previous guarantee of ``EXE_MANIFEST_CHANGED_AFTER_PLANNING`` stays."""
    from acessilia_core.execution.messages import (
        EXE_MANIFEST_CHANGED_AFTER_PLANNING,
        EXE_PLAN_OTHER_MANIFEST,
        EXE_PLAN_REVISION_MISMATCH,
    )
    from acessilia_core.i18n import t
    from acessilia_core.planning.planner_agent import PlannerAgent

    manifest = build_manifest([build_element("p-1", "paragraph", text="Text.")], [])
    _, plan = PlannerAgent().plan(manifest)
    changed = manifest.model_copy(deep=True)
    if change == "payload":
        changed.elements[0].text = "Changed after planning."
        expected = t(EXE_MANIFEST_CHANGED_AFTER_PLANNING)
    elif change == "manifest-id":
        changed.manifest_id = "another-manifest"
        expected = t(EXE_PLAN_OTHER_MANIFEST)
    else:
        changed.revision += 1
        expected = t(EXE_PLAN_REVISION_MISMATCH).format(
            plan_revision=plan.manifest_revision,
            manifest_revision=changed.revision,
        )
    orchestrator = build_orchestrator()

    with pytest.raises(ValueError) as error:
        orchestrator.executor.execute(plan, changed, inline_math_policy="fonts")

    assert str(error.value) == expected


def test_a_dry_run_accepts_the_job_policy_and_delivers_the_binding_unchanged() -> None:
    """#1054/R01: a dry run validates the same binding; the policy only lives
    on the executor's copy, so the delivered manifest keeps its bytes."""
    from acessilia_core.planning.planner_agent import PlannerAgent

    manifest = build_manifest([build_element("p-1", "paragraph", text="Text.")], [])
    _, plan = PlannerAgent().plan(manifest)
    before = manifest.model_dump(mode="json", by_alias=True)

    returned, report = build_orchestrator().executor.execute(
        plan, manifest, inline_math_policy="off", dry_run=True
    )

    assert report.status == "dry-run-completed"
    assert returned.model_dump(mode="json", by_alias=True) == before


def test_a_direct_caller_without_the_job_policy_keeps_the_previous_behavior() -> None:
    """#1054/R01: ``inline_math_policy`` is optional for direct callers; with
    no policy the executor still validates the binding, runs a copy and adds
    no field to the delivered manifest."""
    from acessilia_core.planning.planner_agent import PlannerAgent

    manifest = build_manifest([build_element("p-1", "paragraph", text="Text.")], [])
    _, plan = PlannerAgent().plan(manifest)
    before = _binding_sha256(manifest)

    returned, report = build_orchestrator().executor.execute(plan, manifest)

    assert report.status == "completed"
    assert "inline_math_detection_policy" not in returned.extractor.configuration
    assert _binding_sha256(manifest) == before == plan.manifest_sha256


def test_a_replan_binds_to_the_manifest_that_records_the_job_policy() -> None:
    """#1054/R03: the discovery check records the job policy before the
    replan, so the new plan validates against its own manifest and hash. The
    discovery policy itself is covered by
    ``libs/core/tests/test_inline_math_policy.py::
    test_the_discovery_check_records_the_policy_before_reconciling``; the
    previous plan's execution checkpoint is not reused for it (covered by
    ``test_an_execution_checkpoint_from_another_plan_is_not_reused``), and
    the checkpoint format is unchanged (``tests/test_retired_checkpoint_upgrade.py``)."""
    from acessilia_core.pipeline.enrichment.inline_math import INLINE_MATH_POLICY_KEY
    from acessilia_core.pipeline.replanning import replan_needed

    manifest = build_manifest([build_element("p-1", "paragraph", text="Text.")], [])
    config = core_config(document={"inline_math_detection": "off"})
    orchestrator = build_orchestrator()

    # The discovery check records the policy while reconciling, before the replan.
    replan_needed(False, SimpleNamespace(replan_required=False), manifest, config)
    assert manifest.extractor.configuration[INLINE_MATH_POLICY_KEY] == "off"
    plan, _ = orchestrator._build_plan(manifest)
    from acessilia_core.execution.binding import validate_binding

    validate_binding(orchestrator.executor.domain, plan, manifest)
    assert _binding_sha256(manifest) == plan.manifest_sha256


@pytest.mark.asyncio
async def test_a_gate_change_plans_again_from_the_enriched_manifest(monkeypatch, tmp_path) -> None:
    counts = await _resume_counts(
        monkeypatch, tmp_path, lambda c: _changed(c, "toolbox", availability_gate="off"),
    )

    assert counts == {"media": 0, "extraction": 0, "enrichment": 0, "planning": 1}


@pytest.mark.asyncio
async def test_a_model_change_enriches_again_from_a_new_extraction(monkeypatch, tmp_path) -> None:
    """The enrichment writes its progress into the manifest checkpoint
    (#407), which then holds no clean extraction: a model change redoes the
    extraction too, and keeps the media inspection."""
    counts = await _resume_counts(
        monkeypatch, tmp_path, lambda c: _changed(c, "models", openrouter_model="another-model"),
    )

    assert counts == {"media": 0, "extraction": 1, "enrichment": 1, "planning": 1}


@pytest.mark.asyncio
async def test_an_extraction_change_keeps_only_the_media_inspection(monkeypatch, tmp_path) -> None:
    counts = await _resume_counts(
        monkeypatch, tmp_path, lambda c: _changed(c, "fusion", judge_max_pages=c.fusion.judge_max_pages + 1),
    )

    assert counts == {"media": 0, "extraction": 1, "enrichment": 1, "planning": 1}


@pytest.mark.asyncio
async def test_a_toolbox_deployment_change_redoes_every_phase(monkeypatch, tmp_path) -> None:
    counts = await _resume_counts(
        monkeypatch, tmp_path, lambda c: _changed(c, "toolbox", base_url="http://elsewhere:8002"),
    )

    assert counts == {"media": 1, "extraction": 1, "enrichment": 1, "planning": 1}


def test_a_manifest_holding_enrichment_progress_depends_on_the_enrichment() -> None:
    """Written after the extraction, the manifest checkpoint survives a model
    change; written during the enrichment, it does not."""
    import asyncio

    config = core_config()
    other = _changed(config, "models", openrouter_model="another-model")
    manifest = build_manifest([build_element("p-1", "paragraph", text="Text.")], [])

    for enriching, reused in ((False, True), (True, False)):
        store = MemoryCheckpoints()
        asyncio.run(RunCheckpoints(store, config).save_manifest(manifest, enriching=enriching))

        assert (RunCheckpoints(store, other).load("manifest") is not None) is reused


def test_a_stale_phase_makes_the_later_ones_stale(monkeypatch) -> None:
    store = MemoryCheckpoints()
    config = core_config()
    stamps = {stage: stage_identity(config, stage) for stage in STAGE_FIELDS}
    store.phases["manifest"] = {"manifest": {}, IDENTITY_KEY: {"media": "old", "extraction": stamps["extraction"]}}
    store.phases["plan"] = {"plan": {}, IDENTITY_KEY: {s: stamps[s] for s in PHASE_STAGES["plan"]}}
    checkpoints = RunCheckpoints(store, config)

    assert checkpoints.load("manifest") is None
    assert checkpoints.load("plan") is None


def test_a_checkpoint_without_identities_is_reused_with_a_warning() -> None:
    """Written before #549: reused as it was, and said so."""
    store = MemoryCheckpoints("legacy-job")
    store.phases["plan"] = {"plan": {"steps": []}}
    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    try:
        payload = RunCheckpoints(store, core_config()).load("plan")
    finally:
        logger.remove(sink)

    assert payload == {"plan": {"steps": []}}
    assert any("legacy-job" in m and "predates" in m for m in messages)


def test_a_mismatch_is_logged_with_the_changed_stages() -> None:
    store = MemoryCheckpoints("job-log")
    config = core_config()
    import asyncio

    asyncio.run(RunCheckpoints(store, config).save("media", lambda: {"inspection": None}))
    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    try:
        loaded = RunCheckpoints(store, _changed(config, "toolbox", media_inspect_enabled=not config.toolbox.media_inspect_enabled)).load("media")
    finally:
        logger.remove(sink)

    assert loaded is None
    assert any("job-log" in m and "media" in m and "another configuration" in m for m in messages)


def test_the_identities_hold_no_credential() -> None:
    import asyncio

    store = MemoryCheckpoints()
    config = _changed(core_config(), "toolbox", api_key="sk-secret-value")
    asyncio.run(RunCheckpoints(store, config).save("media", lambda: {"inspection": None}))

    assert "sk-secret-value" not in json.dumps(store.phases)
    assert stage_identity(config, "media") == stage_identity(core_config(), "media")


def test_the_execution_checkpoint_carries_every_stage() -> None:
    """Written by the executor after each step, from its thread."""
    store = MemoryCheckpoints()
    config = core_config()
    plan = SimpleNamespace(plan_id="plan-1")

    RunCheckpoints(store, config).execution_saver(plan)({"plan_id": "plan-1", "results": []})

    stored = store.phases["execution"][IDENTITY_KEY]
    assert set(stored) == set(PHASE_STAGES["execution"])
    assert RunCheckpoints(store, config).load("execution") is not None
    assert RunCheckpoints(store, _changed(config, "vision", pdf_split_dpi=99)).load("execution") is None


@pytest.mark.asyncio
async def test_the_same_config_resumes_the_execution(monkeypatch, tmp_path) -> None:
    counts = await _resume_counts(monkeypatch, tmp_path, lambda c: c, with_execution=True)

    assert counts == {"media": 0, "extraction": 0, "enrichment": 0, "planning": 0, "execution": 0}


@pytest.mark.asyncio
async def test_an_execution_only_field_redoes_only_the_execution(monkeypatch, tmp_path) -> None:
    """``vision.pdf_split_dpi`` is read by the inspection handlers alone
    (review of #578)."""
    counts = await _resume_counts(
        monkeypatch, tmp_path, lambda c: _changed(c, "vision", pdf_split_dpi=c.vision.pdf_split_dpi + 1),
        with_execution=True,
    )

    assert counts == {"media": 0, "extraction": 0, "enrichment": 0, "planning": 0, "execution": 1}


@pytest.mark.asyncio
async def test_a_toolbox_deployment_change_redoes_the_execution_too(monkeypatch, tmp_path) -> None:
    counts = await _resume_counts(
        monkeypatch, tmp_path, lambda c: _changed(c, "toolbox", base_url="http://elsewhere:8002"),
        with_execution=True,
    )

    assert counts == {"media": 1, "extraction": 1, "enrichment": 1, "planning": 1, "execution": 1}


@pytest.mark.asyncio
async def test_switching_to_a_dry_run_does_not_resume_a_real_execution(monkeypatch, tmp_path) -> None:
    """Review of #578: a dry run cannot resume an execution checkpoint (the
    executor refuses), so turning PDDL_EXECUTE_DRY_RUN on between two runs
    must redo the execution, not fail the job."""
    def dry(orchestrator, _checkpoints):
        orchestrator.execute_dry_run = True

    counts = await _resume_counts(monkeypatch, tmp_path, lambda c: c, between=dry, with_execution=True)

    assert counts == {"media": 0, "extraction": 0, "enrichment": 0, "planning": 0, "execution": 1}


@pytest.mark.asyncio
async def test_a_planner_change_plans_again(monkeypatch, tmp_path) -> None:
    def internal_only(orchestrator, _checkpoints):
        orchestrator.preferred_plan = "fast-downward"

    counts = await _resume_counts(monkeypatch, tmp_path, lambda c: c, between=internal_only, with_execution=True)

    assert counts == {"media": 0, "extraction": 0, "enrichment": 0, "planning": 1, "execution": 1}


@pytest.mark.asyncio
async def test_an_injected_planning_engine_plans_again(monkeypatch, tmp_path) -> None:
    """A job resumed with another planning engine (#632) does not reuse the
    plan of the first one."""
    from acessilia_core.planning.engine import PddlPlanningEngine

    class OtherEngine(PddlPlanningEngine):
        @property
        def identity(self) -> str:
            return "other"

    def inject(orchestrator, _checkpoints):
        orchestrator.planning_engine = OtherEngine()

    counts = await _resume_counts(monkeypatch, tmp_path, lambda c: c, between=inject, with_execution=True)

    assert counts == {"media": 0, "extraction": 0, "enrichment": 0, "planning": 1, "execution": 1}


@pytest.mark.asyncio
async def test_a_new_domain_version_plans_again(monkeypatch, tmp_path) -> None:
    """A saved plan is bound to its domain, which the executor checks; after a
    domain change the job plans again instead of failing on resume (#640)."""
    from acessilia_core.planning.domain_bundle import DEFAULT_DOMAIN_DIR, DomainBundle

    def older_domain(orchestrator, _checkpoints):
        orchestrator.executor.domain = DomainBundle.load(
            DEFAULT_DOMAIN_DIR / "domain_v2.3.pddl", DEFAULT_DOMAIN_DIR / "domain_description_v2.3.md"
        )

    counts = await _resume_counts(monkeypatch, tmp_path, lambda c: c, between=older_domain, with_execution=True)

    assert counts == {"media": 0, "extraction": 0, "enrichment": 0, "planning": 1, "execution": 1}


@pytest.mark.asyncio
async def test_a_new_model_revision_enriches_again(monkeypatch, tmp_path) -> None:
    """The service's model revision, declared on its checkpoint port, is part
    of the enrichment's and the execution's identity."""
    def bump(_orchestrator, checkpoints):
        checkpoints.options = {"enrichment": {"processing_model_revision": "weights-2"},
                               "execution": {"processing_model_revision": "weights-2"}}

    counts = await _resume_counts(monkeypatch, tmp_path, lambda c: c, between=bump, with_execution=True)

    assert counts == {"media": 0, "extraction": 1, "enrichment": 1, "planning": 1, "execution": 1}


def test_the_service_declares_its_model_revision(monkeypatch) -> None:
    from backend.config.settings import settings
    from backend.services.run_ports import service_run_ports

    monkeypatch.setattr(settings, "processing_model_revision", "weights-7")
    options = service_run_ports("job-7").checkpoints.options

    assert options["enrichment"] == {"processing_model_revision": "weights-7"}
    assert options["execution"] == {"processing_model_revision": "weights-7"}


def test_a_stamped_execution_snapshot_still_resumes() -> None:
    """The identity rides along in the payload; the executor's resume reads
    the same fields as before."""
    from acessilia_core.execution.executor import ExecutionResume
    from acessilia_core.execution.models import ExecutionStepResult
    from acessilia_core.manifest.models import ProcessingManifest

    store = MemoryCheckpoints()
    config = core_config()
    manifest = build_manifest([build_element("p-1", "paragraph", text="Text.")], [])
    RunCheckpoints(store, config).execution_saver(SimpleNamespace(plan_id="plan-1"))(
        {"plan_id": "plan-1", "manifest": manifest_payload(manifest), "results": [], "replan_required": False}
    )
    state = RunCheckpoints(store, config).load("execution")

    resume = ExecutionResume(
        manifest=ProcessingManifest.model_validate(state["manifest"]),
        results=[ExecutionStepResult.model_validate(item) for item in state.get("results") or []],
        replan_required=bool(state.get("replan_required")),
    )
    assert resume.manifest.manifest_id == manifest.manifest_id


@pytest.mark.parametrize(
    "identity",
    [{"media": "x"}, "not-a-mapping", ["media"], None],
    ids=["partial", "string", "list", "null"],
)
def test_a_partial_or_unreadable_identity_is_not_a_match(identity) -> None:
    """Review of #578: only a complete identity for the phase's stages is
    reused; a partial or malformed one is redone."""
    config = core_config()
    store = MemoryCheckpoints("job-bad")
    store.phases["manifest"] = {"manifest": {}, IDENTITY_KEY: identity}
    if isinstance(identity, dict):
        identity["media"] = stage_identity(config, "media")

    assert RunCheckpoints(store, config).load("manifest") is None


def test_the_planning_stage_holds_what_the_gate_reads() -> None:
    """The gate resolves the dual fusion's secondary provider (review of #578)."""
    assert "fusion.secondary_provider" in STAGE_FIELDS["planning"]
    assert "toolbox.availability_gate" in STAGE_FIELDS["planning"]


def test_normalizer_upgrade_changes_cache_key_and_invalidates_all_stamped_phases():
    from backend.service import _cache_version

    config = core_config()
    old_providers = dict(config.toolbox.providers)
    old_providers.pop("toolbox_text_normalize_provider")
    previous = replace(config, toolbox=replace(config.toolbox, providers=old_providers))
    assert _cache_version(previous) != _cache_version(config)
    store = MemoryCheckpoints("normalization-upgrade")
    for phase, stages in PHASE_STAGES.items():
        store.phases[phase] = {IDENTITY_KEY: {stage: stage_identity(previous, stage) for stage in stages}}
    resumed = RunCheckpoints(store, config)
    assert all(resumed.load(phase) is None for phase in CHECKPOINT_PHASES)


def test_a_reused_checkpoint_is_recorded_in_the_run_outcome() -> None:
    """A resumed run reports the phases it reused, once each (#944)."""
    config = core_config()
    store = MemoryCheckpoints("job-outcome")
    writer = RunCheckpoints(store, config)
    store.phases[PHASE_MANIFEST] = writer._stamp(
        {"manifest": {}}, PHASE_STAGES[PHASE_MANIFEST]
    )
    outcome = RunOutcome()

    reader = RunCheckpoints(store, config, outcome=outcome)

    assert reader.load(PHASE_MANIFEST) is not None
    assert outcome.reused_phases == []
    reader.accept(PHASE_MANIFEST)
    assert outcome.reused_phases == [PHASE_MANIFEST]
    assert reader.load(PHASE_MANIFEST) is not None
    reader.accept(PHASE_MANIFEST)
    assert outcome.reused_phases == [PHASE_MANIFEST]
    assert outcome.result_origin == "unknown"


def test_a_rejected_checkpoint_is_not_recorded_as_reused() -> None:
    config = core_config()
    store = MemoryCheckpoints("job-outcome-stale")
    store.phases[PHASE_MANIFEST] = {
        "manifest": {},
        IDENTITY_KEY: {"media": "another-config"},
    }
    outcome = RunOutcome()

    assert RunCheckpoints(store, config, outcome=outcome).load(PHASE_MANIFEST) is None
    assert outcome.reused_phases == []


def test_a_legacy_checkpoint_is_accepted_only_when_the_caller_uses_it() -> None:
    config = core_config()
    store = MemoryCheckpoints("job-outcome-legacy")
    store.phases[PHASE_MANIFEST] = {"manifest": {}}
    outcome = RunOutcome()

    reader = RunCheckpoints(store, config, outcome=outcome)

    assert reader.load(PHASE_MANIFEST) == {"manifest": {}}
    assert outcome.reused_phases == []
    reader.accept(PHASE_MANIFEST)
    assert outcome.reused_phases == [PHASE_MANIFEST]


def test_an_execution_checkpoint_from_another_plan_is_not_reused() -> None:
    config = core_config()
    store = MemoryCheckpoints("job-execution")
    writer = RunCheckpoints(store, config)
    store.phases[PHASE_EXECUTION] = writer._stamp(
        {"plan_id": "another-plan", "manifest": {}, "results": []},
        PHASE_STAGES[PHASE_EXECUTION],
    )
    outcome = RunOutcome()
    reader = RunCheckpoints(store, config, outcome=outcome)
    plan = SimpleNamespace(plan_id="current-plan")

    assert load_execution_state(reader, plan) is None
    assert outcome.reused_phases == []


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [False, True])
async def test_a_matching_execution_checkpoint_is_reused_only_when_resume_is_valid(legacy):
    import asyncio

    manifest = build_manifest([build_element("p", "paragraph", text="Original text.")], [])
    orchestrator = build_orchestrator()
    plan, _ = orchestrator._build_plan(manifest)
    store = MemoryCheckpoints("job-execution-match")
    payload = {"plan_id": plan.plan_id, "manifest": manifest_payload(manifest), "results": []}
    if not legacy:
        payload = RunCheckpoints(store, core_config())._stamp(payload, PHASE_STAGES[PHASE_EXECUTION])
    store.phases[PHASE_EXECUTION] = payload
    outcome = RunOutcome()
    reader = RunCheckpoints(store, core_config(), outcome=outcome)
    state = load_execution_state(reader, plan)
    assert state == payload and outcome.reused_phases == []
    _, report = await orchestrator._run_plan(
        plan, manifest, state, reader, None, asyncio.get_running_loop(),
        executor=orchestrator.executor,
        inline_math_detection=core_config().document.inline_math_detection,
    )
    assert report.status == "completed"
    assert outcome.reused_phases == [PHASE_EXECUTION]
    reader.accept(PHASE_EXECUTION)
    assert outcome.reused_phases == [PHASE_EXECUTION]


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["manifest", "results", "result-order", "result-count"])
async def test_matching_plan_with_invalid_resume_content_is_not_provenance(invalid):
    import asyncio

    from pydantic import ValidationError

    manifest = build_manifest([build_element("p", "paragraph", text="Original text.")], [])
    orchestrator = build_orchestrator()
    plan, _ = orchestrator._build_plan(manifest)
    payload = {"plan_id": plan.plan_id, "manifest": manifest_payload(manifest), "results": []}
    if invalid in {"manifest", "results"}:
        payload[invalid] = {} if invalid == "manifest" else [{"status": "invalid"}]
    else:
        _, report = orchestrator.executor.execute(plan, manifest)
        first = report.steps[0].model_dump(mode="json")
        indexes = [1] if invalid == "result-order" else range(len(plan.steps) + 1)
        payload["results"] = [{**first, "index": index} for index in indexes]
    store = MemoryCheckpoints("job-invalid-resume")
    store.phases[PHASE_EXECUTION] = RunCheckpoints(store, core_config())._stamp(payload, PHASE_STAGES[PHASE_EXECUTION])
    outcome = RunOutcome()
    reader = RunCheckpoints(store, core_config(), outcome=outcome)
    state = load_execution_state(reader, plan)
    with pytest.raises((ValidationError, ValueError)):
        await orchestrator._run_plan(
            plan, manifest, state, reader, None, asyncio.get_running_loop(),
            executor=orchestrator.executor,
            inline_math_detection=core_config().document.inline_math_detection,
        )
    assert outcome.reused_phases == []


@pytest.mark.asyncio
async def test_invalid_media_configuration_is_not_accepted_as_reuse():
    store = MemoryCheckpoints("job-invalid-media")
    store.phases["media"] = {"inspection": None, "configuration": [1]}
    outcome = RunOutcome()
    reader = RunCheckpoints(store, core_config(), outcome=outcome)
    ctx = SimpleNamespace(checkpoints=reader, ports=RunPorts.none())
    with pytest.raises((ValueError, TypeError)):
        await build_orchestrator()._load_or_inspect_media(ctx)
    assert outcome.reused_phases == []
