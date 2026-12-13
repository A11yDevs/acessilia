"""The PDDL pipeline's orchestrator: the sequence of ``execute``.

``PddlAccessibilityOrchestrator.execute`` inspects the source and checks the
page limit, extracts the manifest through the Toolbox, runs the enrichment
stages, plans with the PDDL planner and executes the plan with the method
registry, planning again while the execution report asks for it (up to
``max_replans`` after a failed step, ``max_discovery_replans`` after a run
that changed the obligations); ``pipeline/progress.py`` reports each step to
the job, and ``toolbox_gate.log_decision`` the Toolbox's availability
decision. The stages, the handlers and the page judge live in the modules of
``libs/core/src/acessilia_core/pipeline``; the module was moved verbatim from
``backend/agents/pddl_orchestrator.py`` (#402, phase 3, step 6).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

from acessilia_core.agents.informational_structural import InformationalStructuralAgent
from acessilia_core.agents.model_calls import ModelCallRunner, model_call_scope
from acessilia_core.blocking import run_blocking
from acessilia_core.config import (
    CoreConfig,
    DocumentConfig,
    FusionConfig,
    PathsConfig,
    ToolboxConfig,
)
from acessilia_core.execution.executor import ExecutionResume, ExecutorAgent
from acessilia_core.execution.models import ExecutionReport, ExecutionStepResult
from acessilia_core.i18n import t
from acessilia_core.i18n.stage_messages import (
    STAGE_ANALYZING_STRUCTURAL,
    STAGE_EXECUTING_PLAN,
    STAGE_GENERATING_PDDL_PLAN,
    STAGE_STRUCTURAL_EXTRACTION_FAILED,
    STAGE_VALIDATING_PLAN_DRY_RUN,
)
from acessilia_core.logger import logger
from acessilia_core.manifest.inline_math_policy import record_inline_math_policy
from acessilia_core.manifest.models import (
    ProcessingManifest,
    validate_delivered_manifest,
    validate_obligation_graph,
)
from acessilia_core.manifest.retired import retire_obligations
from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
from acessilia_core.pipeline import causal_runtime
from acessilia_core.pipeline.checkpointing import (
    RunCheckpoints,
    load_execution_state,
    manifest_payload,
    restored_admission_deferred_ids,
    resumed_manifest,
)
from acessilia_core.pipeline.document_obligations import reconcile_document_steps
from acessilia_core.pipeline.enrichment.pictures import (
    _prepare_pictures,
    media_facts_from_inspection,
)
from acessilia_core.pipeline.handlers.registry import bind_run, build_method_registry
from acessilia_core.pipeline.obligations import (
    _blocks_delivery,
    _reopen,
    _unsatisfied_selected_obligations,
    _unsatisfied_summary,
    admission_deferred_obligation_ids,
    failure_budget_spent,
    planning_signature,
    replan_roots,
)
from acessilia_core.pipeline.payload import build_pddl_structured_payload
from acessilia_core.pipeline.planning_state import PlanningState, refresh_availability
from acessilia_core.pipeline.preflight import (
    _check_page_limit,
    _check_page_limit_before_extraction,
    _inspect_media,
    _is_presentation,
    _with_media_facts,
)
from acessilia_core.pipeline.progress import _plan_progress, _thread_status
from acessilia_core.pipeline.replanning import replan_needed
from acessilia_core.pipeline.retired_checkpoints import (
    PlanSeed,
    migrate_plan_checkpoint,
    resumed_without_retired,
)
from acessilia_core.planning import toolbox_gate
from acessilia_core.planning.catalogue_refresh import refresh_for_replan
from acessilia_core.planning.domain_bundle import DomainBundle
from acessilia_core.planning.engine import (
    CatalogueFacts,
    PddlPlanningEngine,
    PlanningEngine,
    PlanningProblem,
    _lazy_planner,
    require_engine,
)
from acessilia_core.planning.models import (
    DEFAULT_FAST_DOWNWARD_SEARCH,
    DEFAULT_PLANNER_BACKEND,
    NominalPlan,
    PlannerBackend,
    PlannerSelection,
    PlanningComparison,
)
from acessilia_core.planning.optional_report import refresh_optional_report
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import (
    PHASE_ENRICHED,
    PHASE_EXECUTION,
    PHASE_MANIFEST,
    PHASE_MEDIA,
    PHASE_PLAN,
    RemoteOperations,
    RunPorts,
)
from acessilia_sdk.toolbox import ToolboxError


class StructuralExtractionError(RuntimeError):
    """The Toolbox could not extract the document structure (job-level failure)."""


@dataclass(frozen=True)
class _RunContext:
    """What every phase of one ``execute`` call shares."""

    file_path: Path
    source_path: Path
    effective_mode: str
    status_callback: Callable[[str], Coroutine[Any, Any, None]] | None
    config: CoreConfig
    ports: RunPorts
    checkpoints: RunCheckpoints

    def __post_init__(self) -> None:
        # A composite method saves its progress mid-step through the run's
        # services, into this run's execution checkpoint (#836).
        if self.checkpoints.active:
            self.ports.services.step_checkpoint = self.checkpoints.step_progress


#: Replans after a run that changed the obligations without failing (#832); a
#: run of one document should need one or two.
DEFAULT_MAX_DISCOVERY_REPLANS = 3




class PddlAccessibilityOrchestrator:
    """Drives the PDDL pipeline: informational-extraction -> planner -> executor.

    Args:
        planner_backend (str): Which planner backend to prefer for nominal-plan generation; defaults to "internal".
        preferred_plan (str): Which plan source to prefer when multiple are available; defaults to "internal".
        execute_dry_run (bool): When True the produced plan is only validated in dry-run instead of executed for real; defaults to True.
        fast_downward (Path | None): Optional filesystem path to a fast-downward binary used when planner_backend is fast-downward; defaults to None.
        fast_downward_alias (str | None): Optional shell alias to invoke fast_downward through instead of the raw path; defaults to None.
        fast_downward_search (str): Fast-downward search heuristic string passed when the backend is active; defaults to "astar(blind())".
        enable_ocr (bool): Whether the docling extraction backend should run its OCR pass; defaults to True.
        extractor_backend (str): Which manifest-extraction backend to use.
            Supported values:
            - "toolbox" — ToolboxManifestExtractor (remote via Acessilia Toolbox)
            - "toolbox-layout" / "toolbox_layout" — mapped to "toolbox" (same REST API)
            Defaults to "toolbox".
        max_replans (int): How many times a run plans again after a failed step, when the executor reports `replan-required`; negative values count as 0; defaults to 2.
        max_discovery_replans (int): How many times a run plans again after a run that changed the obligations without failing (found, removed or replaced, #832); a chain of discoveries longer than this ends the job with `replan-required`. Negative values count as 0; defaults to 3.
        planning_engine (PlanningEngine | None): The engine that produces the plans (#632, PR 3). Defaults to None: a `PddlPlanningEngine` built from `planner_backend`, `preferred_plan` and the Fast Downward options at each planning call. Can also be set later through the `planning_engine` property.
        planning_profile (str): The planning profile (ADR-0037): `obligations@2.4` (the default) or `causal@1`, which runs the causal formula stage after the 2.4 execution (`pipeline.causal_runtime`, #934 PR 3c-3c-2) and needs `fast_downward`.
    """

    # Class defaults, so an instance built without ``__init__`` (the test
    # helpers do) has no planner yet and no injected engine.
    _planner: PlannerAgent | None = None
    _planning_engine: PlanningEngine | None = None
    max_discovery_replans: int = DEFAULT_MAX_DISCOVERY_REPLANS
    planning_profile: str = causal_runtime.DEFAULT_PROFILE

    def __init__(
        self,
        *,
        planner_backend: str = DEFAULT_PLANNER_BACKEND,
        preferred_plan: str = DEFAULT_PLANNER_BACKEND,
        execute_dry_run: bool = True,
        fast_downward: Path | None = None,
        fast_downward_alias: str | None = None,
        fast_downward_search: str = DEFAULT_FAST_DOWNWARD_SEARCH,
        enable_ocr: bool = True,
        extractor_backend: str = "toolbox",
        max_replans: int = 2,
        planning_engine: PlanningEngine | None = None,
        max_discovery_replans: int = DEFAULT_MAX_DISCOVERY_REPLANS,
        planning_profile: str = causal_runtime.DEFAULT_PROFILE,
    ) -> None:
        self.planning_profile = causal_runtime.require_profile(planning_profile, fast_downward=fast_downward)
        self.planning_engine = planning_engine
        self.planner_backend = planner_backend
        self.preferred_plan = preferred_plan
        self.execute_dry_run = execute_dry_run
        self.max_replans = max(0, max_replans)
        self.max_discovery_replans = max(0, max_discovery_replans)
        self.fast_downward = fast_downward
        self.fast_downward_alias = fast_downward_alias
        self.fast_downward_search = fast_downward_search
        self.extractor_backend = extractor_backend.strip().lower()

        if self.extractor_backend in ("toolbox", "toolbox-layout", "toolbox_layout"):
            logger.info(
                "PDDL extractor_backend={}: using ToolboxManifestExtractor",
                self.extractor_backend,
            )
            extractor = ToolboxManifestExtractor(enable_ocr=enable_ocr)
        else:
            raise ValueError(
                f"Local extractor '{self.extractor_backend}' is disabled. "
                f"Use extractor_backend='toolbox' for the PDDL+Toolbox pipeline."
            )

        self.information_structural = InformationalStructuralAgent(
            extractor
        )
        self.executor = self._build_executor()

    @property
    def planner(self) -> PlannerAgent:
        """The default planner, built (loading the domain) on first use."""
        return _lazy_planner(self, PlannerAgent)

    @planner.setter
    def planner(self, planner: PlannerAgent | None) -> None:
        self._planner = planner

    @property
    def planning_engine(self) -> PlanningEngine:
        """The engine that plans this orchestrator's runs.

        The injected one, reused for every plan and replan; otherwise a new
        `PddlPlanningEngine` over ``self.planner`` per planning call, built
        from the current backend options so a change to them after
        construction still applies. An instance built without ``__init__``
        (the test helpers do) must set the backend options itself.
        """
        if self._planning_engine is not None:
            return self._planning_engine
        return PddlPlanningEngine(
            self.planner,
            backend=cast(PlannerSelection, self.planner_backend),
            preferred_plan=cast(PlannerBackend, self.preferred_plan),
            fast_downward=self.fast_downward,
            fast_downward_alias=self.fast_downward_alias,
            fast_downward_search=self.fast_downward_search,
        )

    @planning_engine.setter
    def planning_engine(self, engine: PlanningEngine | None) -> None:
        """Inject ``engine`` (checked now), or ``None`` for the default engine."""
        self._planning_engine = None if engine is None else require_engine(engine)

    def _run_executor(self, config: CoreConfig, ports: RunPorts) -> ExecutorAgent:
        """The executor of one run: its handlers get the run's ``config`` and ``ports``.

        Built from ``self.executor``'s registry, so a handler registered on it
        (a test's, for example) runs as well; that registry is left unchanged.
        """
        return ExecutorAgent(
            bind_run(self.executor.registry, config, ports), domain=self.executor.domain
        )

    def _checkpoint_options(self) -> dict[str, dict[str, Any]]:
        """The orchestrator's own options a checkpoint depends on (#549)."""
        planner = {
            "planner_backend": self.planner_backend, "preferred_plan": self.preferred_plan,
            "fast_downward": str(self.fast_downward or ""), "max_replans": self.max_replans,
            "fast_downward_alias": self.fast_downward_alias or "",
            "fast_downward_search": self.fast_downward_search,
            # A saved plan is bound to its domain (the executor refuses another),
            # so a new domain version plans again instead of failing (#640).
            "pddl_domain": f"{self.executor.domain.domain_sha256}:{self.executor.domain.description_sha256}",
        }
        # Only an injected engine adds its identity, so the default engine's
        # checkpoints keep the identity they had before the seam existed.
        if self._planning_engine is not None:
            planner["planning_engine"] = self._planning_engine.identity
        # Likewise the default bound keeps the checkpoints of 0.3.12.
        if self.max_discovery_replans != DEFAULT_MAX_DISCOVERY_REPLANS:
            planner["max_discovery_replans"] = self.max_discovery_replans
        planner.update(causal_runtime.profile_options(self.planning_profile))
        return {"planning": planner, "execution": {**planner, "dry_run": self.execute_dry_run}}

    @staticmethod
    def _build_executor() -> ExecutorAgent:
        return ExecutorAgent(build_method_registry(), domain=DomainBundle.load())

    async def execute(
        self,
        file_path: Path,
        tmpdir: Path,
        status_callback: Callable[[str], Coroutine[Any, Any, None]] | None = None,
        mode: str | None = None,
        structured_output: bool = False,
        custom_prompt: str | None = None,
        thinking_mode: bool = False,
        *,
        config: CoreConfig,
        model_calls: ModelCallRunner,
        ports: RunPorts,
    ) -> str | dict[str, Any]:
        """Run the pipeline on one document with the run's ``config``,
        ``model_calls`` and ``ports``.

        All are required (ADR-0016 steps 3 and 4, ADR-0021): nothing in a run
        falls back to the settings, the service's executor or its state, and
        one orchestrator serves runs with different configurations.
        """
        with model_call_scope(model_calls):
            return await self._execute(
                file_path,
                tmpdir,
                status_callback,
                mode,
                structured_output,
                custom_prompt,
                thinking_mode,
                config=config,
                ports=ports,
            )

    async def _execute(
        self,
        file_path: Path,
        tmpdir: Path,
        status_callback: Callable[[str], Coroutine[Any, Any, None]] | None,
        mode: str | None,
        structured_output: bool,
        custom_prompt: str | None,
        thinking_mode: bool,
        *,
        config: CoreConfig,
        ports: RunPorts,
    ) -> str | dict[str, Any]:
        if custom_prompt or thinking_mode:
            raise ValueError("Custom instructions and thinking mode are unavailable for this pipeline")

        executor = self._run_executor(config, ports)
        # Inside a job the service gives the run its checkpoints; a benchmark
        # or the CLI runs without one and keeps the old behaviour.
        ctx = _RunContext(
            file_path=file_path,
            source_path=file_path.resolve(),
            effective_mode=mode or "medio",
            status_callback=status_callback,
            config=config,
            ports=ports,
            checkpoints=RunCheckpoints(
                ports.checkpoints, config, options=self._checkpoint_options(),
                outcome=ports.outcome,
            ),
        )

        media_inspection, media_configuration = await self._load_or_inspect_media(ctx)
        _check_page_limit_before_extraction(media_inspection, config.document)
        manifest = await self._load_or_extract_manifest(
            ctx,
            presentation=_is_presentation(media_inspection),
            media_configuration=media_configuration,
        )
        manifest = await self._load_or_enrich_manifest(
            ctx, manifest, media_inspection, media_configuration
        )
        planning = await self._load_or_build_plan(ctx, manifest, media_configuration)
        execution_state = load_execution_state(ctx.checkpoints, planning.plan)
        if status_callback and execution_state is None:
            await status_callback(t(STAGE_VALIDATING_PLAN_DRY_RUN if self.execute_dry_run else STAGE_EXECUTING_PLAN))
        # `execute_dry_run` selects the *mode* of execution; it used to also gate
        # whether the executor ran at all, so setting it to false produced a plan
        # that was never executed and a report of None. Real execution is now the
        # other branch instead of silence.
        loop = asyncio.get_running_loop()
        # A method that reports its own progress, such as table-enrichment,
        # runs on the executor's worker thread (#640, M2).
        ports.services.progress = _thread_status(status_callback, loop)
        manifest, execution_report = await self._run_plan(
            planning.plan, planning.planning_manifest, execution_state, ctx.checkpoints, status_callback, loop,
            executor=executor, inline_math_detection=ctx.config.document.inline_math_detection,
        )
        manifest, execution_report, plan, comparison, availability = await self._replan_until_done(
            manifest,
            execution_report,
            planning.plan,
            planning.comparison,
            planning.gated,
            status_callback,
            loop,
            checkpoints=ctx.checkpoints,
            planning_manifest=planning.planning_manifest,
            availability=planning.availability,
            config=ctx.config, replans=planning.replans,
            discoveries=planning.discoveries,
            previous_signature=planning.previous_signature,
            admission_deferred_ids=planning.admission_deferred_ids,
            executor=executor,
        )
        causal_formulas = await causal_runtime.profile_stage(self.planning_profile, manifest, ctx, fast_downward=self.fast_downward, dry_run=self.execute_dry_run, plan_catalog_revision=availability.catalog_revision)
        self._check_unsatisfied(manifest, execution_report)

        payload = build_pddl_structured_payload(
            file_path=file_path,
            manifest=manifest,
            plan=plan,
            planner_backend=self.planning_engine.identity,
            execution_report=execution_report,
            comparison=comparison,
            toolbox_availability=availability.to_metadata(),
            causal_formulas=causal_formulas,
        )

        if structured_output:
            return payload
        return payload["text"]

    async def _load_or_inspect_media(self, ctx: _RunContext) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """The inspection and configuration; the manifest keeps only the derived facts (#847)."""
        media_state = ctx.checkpoints.load(PHASE_MEDIA)
        if media_state is not None:
            inspection = media_state.get("inspection")
            configuration = _with_media_facts(media_state.get("configuration") or {}, media_facts_from_inspection(inspection))
            ctx.checkpoints.accept(PHASE_MEDIA)
            return inspection, configuration
        # media.inspect runs first: a slide deck is extracted and structured
        # slide by slide, which has to be decided before extraction.
        media_inspection, media_configuration = await _inspect_media(
            ctx.source_path, ctx.config.toolbox
        )
        media_configuration = _with_media_facts(media_configuration, media_facts_from_inspection(media_inspection))
        await ctx.checkpoints.save(
            PHASE_MEDIA,
            lambda: {"inspection": media_inspection, "configuration": media_configuration},
        )
        return media_inspection, media_configuration

    async def _load_or_extract_manifest(
        self,
        ctx: _RunContext,
        *,
        presentation: bool,
        media_configuration: dict[str, Any],
    ) -> ProcessingManifest:
        """The extracted manifest, from the checkpoint or the Toolbox."""
        manifest_state = ctx.checkpoints.load(PHASE_MANIFEST)
        resumed_manifest = manifest_state is not None
        if manifest_state is not None:
            manifest = ProcessingManifest.model_validate(manifest_state["manifest"])
        else:
            if ctx.status_callback:
                await ctx.status_callback(t(STAGE_ANALYZING_STRUCTURAL))
            manifest = await self._extract_structure(
                ctx.source_path, presentation, ctx.config.document, ctx.config.fusion,
                ctx.config.toolbox, ctx.config.paths, ctx.ports.operations,
            )
        _check_page_limit(manifest, ctx.config.document)
        manifest.extractor.configuration["region_inspection_mode"] = ctx.effective_mode
        manifest.extractor.configuration.update(media_configuration)
        if resumed_manifest:
            ctx.checkpoints.accept(PHASE_MANIFEST)
        if not resumed_manifest:
            # Saved after the page limit and the media configuration: an
            # oversized document must not leave a checkpoint to resume from.
            await ctx.checkpoints.save_manifest(manifest, enriching=False)
        return manifest

    async def _load_or_enrich_manifest(
        self,
        ctx: _RunContext,
        manifest: ProcessingManifest,
        media_inspection: dict[str, Any] | None,
        media_configuration: dict[str, Any],
    ) -> ProcessingManifest:
        """The enriched manifest, from the checkpoint or the enrichment stages."""
        enriched_state = ctx.checkpoints.load(PHASE_ENRICHED)
        if enriched_state is not None:
            manifest = ProcessingManifest.model_validate(enriched_state["manifest"])
            # An enrichment checkpoint is complete for the mode it ran in; the
            # configuration is re-applied so a changed default is still visible.
            manifest.extractor.configuration["region_inspection_mode"] = ctx.effective_mode
            manifest.extractor.configuration.update(media_configuration)
            record_inline_math_policy(manifest, ctx.config.document.inline_math_detection)
            # Saved before a kind was retired, it may still plan one (#804).
            retire_obligations(manifest, on_retired=getattr(ctx.checkpoints, "record_retired", None), phase=PHASE_ENRICHED)
            ctx.checkpoints.accept(PHASE_ENRICHED)
            return manifest
        await self._enrich_before_planning(ctx, manifest, media_inspection)
        record_inline_math_policy(manifest, ctx.config.document.inline_math_detection)
        # The formula regions (#640, M4a), the pictures (M1), the formula
        # LaTeX (M3) and the tables (M2) are enriched inside the plan. A
        # checkpoint from before that already has them enriched, so it gets
        # no obligation for them.
        reconcile_document_steps(manifest, on_retired=getattr(ctx.checkpoints, "record_retired", None), phase=PHASE_ENRICHED)
        await ctx.checkpoints.save(PHASE_ENRICHED, lambda: {"manifest": manifest_payload(manifest)})
        return manifest

    async def _load_or_build_plan(
        self,
        ctx: _RunContext,
        manifest: ProcessingManifest,
        media_configuration: dict[str, Any] | None = None,
    ) -> PlanningState:
        """The nominal plan and what it was built under, from the checkpoint or a new plan."""
        plan_state = ctx.checkpoints.load(PHASE_PLAN)
        seed: PlanSeed | None = None
        if plan_state is not None:
            saved = ProcessingManifest.model_validate(plan_state["manifest"])
            if media_configuration is not None:
                saved.extractor.configuration.update(media_configuration)
            # A plan with a retired kind is migrated, not reused (#804).
            seed = migrate_plan_checkpoint(
                plan_state, saved, ctx.config.toolbox, ctx.config.document.inline_math_detection, on_retired=getattr(ctx.checkpoints, "record_retired", None)
            )
        if plan_state is not None and seed is None:
            availability = toolbox_gate.AvailabilityDecision.from_metadata(
                plan_state.get("availability") or {}, ctx.config.toolbox
            )
            current = toolbox_gate.gate_mode(ctx.config.toolbox)
            if availability.mode != current:
                logger.warning(
                    "Job {}: plan checkpoint keeps Toolbox gate mode {!r} "
                    "(current {!r}); its replans keep that decision",
                    getattr(ctx.checkpoints, "job_id", "?"),
                    availability.mode,
                    current,
                )
            # The resumed plan may name optional work the first report did not
            # see; amend it before _run_plan consumes that work (#996).
            availability = (
                refresh_optional_report(availability, saved, ctx.config)
                or availability
            )
            planning = PlanningState(
                plan=NominalPlan.model_validate(plan_state["plan"]),
                comparison=(
                    PlanningComparison.model_validate(plan_state["comparison"])
                    if plan_state.get("comparison")
                    else None
                ),
                planning_manifest=saved,
                availability=availability,
                gated=list(plan_state.get("gated") or []),
                replans=int(plan_state.get("replans") or 0),
                discoveries=int(plan_state.get("discoveries") or 0),
                previous_signature=plan_state.get("previous_signature"),
                admission_deferred_ids=restored_admission_deferred_ids(plan_state),
            )
            ctx.checkpoints.accept(PHASE_PLAN)
            return planning
        if ctx.status_callback:
            await ctx.status_callback(t(STAGE_GENERATING_PDDL_PLAN))
        if seed is None:
            # One catalogue snapshot per document, so the first plan and every
            # replan see the same Toolbox.
            availability = await toolbox_gate.decide(manifest, ctx.config)
            toolbox_gate.log_decision(availability)
            seed = PlanSeed(manifest, availability, availability.unavailable_methods)
        availability = (
            refresh_optional_report(
                seed.availability, seed.manifest, ctx.config
            )
            or seed.availability
        )
        plan, comparison = await run_blocking(
            self._build_plan, seed.manifest, extra_unavailable=seed.gated,
            selected_roots=seed.roots, catalogue=seed.availability.catalogue_facts(),
        )
        await ctx.checkpoints.save_plan(
            plan, comparison, seed.manifest, availability, seed.gated, seed.replans,
            discoveries=seed.discoveries, admission_deferred_ids=seed.admission_deferred_ids,
        )
        return PlanningState(
            plan=plan, comparison=comparison, planning_manifest=seed.manifest,
            availability=availability, gated=seed.gated, replans=seed.replans,
            discoveries=seed.discoveries, admission_deferred_ids=seed.admission_deferred_ids,
        )

    async def _run_plan(
        self,
        plan: NominalPlan,
        planning_manifest: ProcessingManifest,
        execution_state: dict[str, Any] | None,
        checkpoints: RunCheckpoints,
        status_callback: Callable[[str], Coroutine[Any, Any, None]] | None,
        loop: asyncio.AbstractEventLoop,
        *,
        executor: ExecutorAgent,
        inline_math_detection: str,
    ) -> tuple[ProcessingManifest, ExecutionReport]:
        """Execute ``plan``; the executor's copy carries the job policy (#1054)."""
        # ``planning_manifest`` is the binding and the goals/applicability
        # baseline; every mutation happens on the executor's own copy.
        resume = None
        if execution_state is not None:
            resumed = resumed_without_retired(ProcessingManifest.model_validate(resumed_manifest(execution_state, plan)), on_retired=getattr(checkpoints, "record_retired", None))
            # A checkpoint from before #847 gets the facts the plan's manifest records.
            if (facts := planning_manifest.extractor.configuration.get("media_facts")) is not None:
                resumed.extractor.configuration["media_facts"] = dict(facts)
            resume = ExecutionResume(
                manifest=resumed,
                results=[
                    ExecutionStepResult.model_validate(item)
                    for item in execution_state.get("results") or []
                ],
                replan_required=bool(execution_state.get("replan_required")),
                remaps=list(execution_state.get("remaps") or []),
                context_changes=execution_state.get("context_changes"),
            )
            # Reuse the executor's existing sequence/count guards before
            # recording provenance; direct executor callers are checked too.
            ExecutorAgent._initial_working_state(plan, planning_manifest, resume)
            checkpoints.accept(PHASE_EXECUTION)
        on_step = (
            checkpoints.execution_saver(plan, resumed=execution_state)
            if checkpoints.active and not self.execute_dry_run
            else None
        )
        return await run_blocking(
            executor.execute,
            plan,
            planning_manifest,
            inline_math_policy=inline_math_detection,
            dry_run=self.execute_dry_run,
            progress=_plan_progress(planning_manifest, status_callback, loop),
            resume=resume,
            on_step=on_step,
        )

    async def _extract_structure(
        self,
        source_path: Path,
        presentation: bool,
        document: DocumentConfig,
        fusion: FusionConfig,
        toolbox: ToolboxConfig,
        paths: PathsConfig,
        operations: RemoteOperations | None,
    ) -> ProcessingManifest:
        """The document's manifest from ``document.structure.extract``.

        A Toolbox failure becomes a ``StructuralExtractionError`` whose message
        names only the capability and the kind of failure.
        """
        try:
            return await run_blocking(
                self.information_structural.process, source_path, language="pt-BR",
                presentation=presentation, document=document, fusion=fusion,
                toolbox=toolbox, paths=paths, operations=operations,
            )
        except ToolboxError as exc:
            # The SDK already retried and failed over; there is no local
            # extractor to fall back on (docs/adr/0003), so the job fails here.
            # The message reaches the end user, so it names the capability and
            # the kind of failure only; the full cause, which carries internal
            # Toolbox endpoints, goes to the log and stays chained.
            logger.error("Structural extraction failed on the Toolbox: {}", exc)
            raise StructuralExtractionError(
                t(STAGE_STRUCTURAL_EXTRACTION_FAILED).format(
                    capability="document.structure.extract", error=type(exc).__name__
                )
            ) from exc

    async def _enrich_before_planning(
        self,
        ctx: _RunContext,
        manifest: ProcessingManifest,
        media_inspection: dict[str, Any] | None,
    ) -> None:
        """Prepare the pictures: what derives from the media inspection.

        Everything else runs inside the plan (#640), with the run's breaker,
        region cache and text-span reader: ``formula-region-classifier``
        (M4a), ``picture-description`` (M1), ``inline-math-marker`` (M4b),
        ``formula-recognizer`` (M3) and ``table-enrichment`` (M2).
        """
        await _prepare_pictures(
            manifest, media_inspection,
            toolbox=ctx.config.toolbox, ports=ctx.ports,
        )
        await ctx.checkpoints.save_manifest(manifest, enriching=True)

    def _replan_kind(
        self,
        failure: bool,
        replans: int,
        discoveries: int,
        signature: str,
        previous: str | None,
    ) -> Literal["failure", "discovery"] | None:
        """The replan one more round would be, within its bound: ``failure``,
        ``discovery``, or ``None`` to stop (#832, #842).

        A run with a failed step is a failure replan while ``max_replans``
        lasts, even if it also found obligations. With that budget spent, it
        can still be a discovery replan, within ``max_discovery_replans`` and
        the signature guard, but only for the work no failure touches
        (``_discovered_roots``): the failed obligations and their dependents
        are left out, so their alternatives never run and the discovery
        budget is no way around the failure one. What is left open then is
        judged by ``_check_unsatisfied``: a critical obligation fails the job.
        """
        if failure and replans < self.max_replans:
            return "failure"
        if discoveries < self.max_discovery_replans and signature != previous:
            return "discovery"
        return None

    async def _replan_until_done(
        self,
        manifest: ProcessingManifest,
        execution_report: ExecutionReport,
        plan: Any,
        comparison: Any,
        gated: Any,
        status_callback: Callable[[str], Coroutine[Any, Any, None]] | None,
        loop: asyncio.AbstractEventLoop,
        *,
        checkpoints: RunCheckpoints,
        planning_manifest: ProcessingManifest,
        availability: toolbox_gate.AvailabilityDecision | None,
        config: CoreConfig,
        replans: int,
        discoveries: int = 0,
        previous_signature: str | None = None,
        admission_deferred_ids: tuple[str, ...] = (),
        executor: ExecutorAgent,
    ) -> tuple[ProcessingManifest, ExecutionReport, Any, Any, toolbox_gate.AvailabilityDecision]:
        """Plan and execute again while the report asks for it, within the
        failure and discovery budgets; a restart keeps both counts and the
        admission deferrals from the checkpoint. The optional-call report is
        refreshed for the manifest each pass (#996), without changing the
        plan's catalogue facts.
        """
        # A `replan-required` report means the executor left work for a replan;
        # admission deferrals spend the failure budget, never discovery (#828).
        deferred_ids: set[str] = set(admission_deferred_ids)
        availability = refresh_availability(availability, manifest, config)
        while replan_needed(self.execute_dry_run, execution_report, manifest, config, on_retired=getattr(checkpoints, "record_retired", None), phase="replan"):
            # A failure replan counts toward ``max_replans``; a discovery replan
            # follows changed obligations with its own bound and signature guard.
            failure = any(step.status == "failed" for step in execution_report.steps)
            deferred_ids.update(admission_deferred_obligation_ids(execution_report.steps))
            # Reconciled first, so the guard and the roots see the same state.
            reconcile_document_steps(manifest, replan=True, on_retired=getattr(checkpoints, "record_retired", None), phase="replan")
            validate_obligation_graph(manifest)
            signature = planning_signature(manifest)
            kind = self._replan_kind(failure, replans, discoveries, signature, previous_signature)
            if kind is None:
                break
            previous_signature = None if kind == "failure" else signature
            # Steps after a failure still run, so one execution can leave an
            # obligation exhausted (no method left) next to another that has an
            # alternative. The planner rejects exhausted obligations, so they are
            # left out of the replan; an exhausted critical one fails the job.
            exhausted = [
                obligation for obligation in manifest.obligations
                if obligation.status == "failed"
            ]
            if any(_blocks_delivery(obligation, manifest) for obligation in exhausted):
                break
            spent = failure_budget_spent(kind, replans, self.max_replans)
            roots = replan_roots(
                manifest, failure_budget_spent=spent, excluded=deferred_ids
            )
            if not roots:
                break
            _reopen(manifest)  # only now, with the replan allowed (M4b)
            replans += kind == "failure"
            discoveries += kind == "discovery"
            logger.info(
                "PDDL: replanning after {} ({}: {}/{})",
                execution_report.status,
                "failure" if kind == "failure" else "changed obligations",
                replans if kind == "failure" else discoveries,
                self.max_replans if kind == "failure" else self.max_discovery_replans,
            )
            # The new plan applies to the manifest the execution just produced.
            planning_manifest = manifest
            if kind == "failure":  # the only replan that may observe the catalogue again (#940)
                availability = await refresh_for_replan(availability, execution_report, planning_manifest, config, plan)
            availability = refresh_availability(availability, planning_manifest, config)
            plan, comparison = await run_blocking(
                self._build_plan,
                planning_manifest,
                extra_unavailable=gated,
                selected_roots=roots,
                catalogue=availability.catalogue_facts() if availability else None,
            )
            await checkpoints.save_plan(
                plan, comparison, planning_manifest, availability, gated, replans,
                discoveries=discoveries, previous_signature=previous_signature,
                admission_deferred_ids=deferred_ids,
            )
            # The previous execution checkpoint belongs to the previous plan.
            checkpoints.remove(PHASE_EXECUTION)
            manifest, execution_report = await self._run_plan(
                plan,
                planning_manifest,
                None,
                checkpoints,
                status_callback,
                loop,
                executor=executor,
                inline_math_detection=config.document.inline_math_detection,
            )
        availability = refresh_availability(availability, manifest, config)
        return manifest, execution_report, plan, comparison, availability

    @staticmethod
    def _check_unsatisfied(manifest: ProcessingManifest, execution_report: ExecutionReport) -> None:
        """Fail the job when an obligation that blocks delivery is open.

        A run that did not complete fails when nothing is open (the failure is
        elsewhere) or a critical obligation is; with only refinements open, the
        document is delivered with a technical warning. A completed run is
        held to the same policy for what it left open (the work found after
        it with the discovery budget spent). A dry run's open obligations are
        not checked.

        First, whatever the run's status, dry runs included (their manifest
        is delivered too), the manifest gets every check a resume would make
        (``validate_delivered_manifest``, #844): the replan loop revalidates
        the graph only before a replan, so a run that completed, or ended
        without one, could otherwise deliver a handler's dangling reference
        or cycle, a satisfied obligation waiting for an open one, or stale
        counts. It fails with the manifest's message.
        """
        validate_delivered_manifest(manifest)
        if execution_report.status == "dry-run-completed":
            return
        completed = execution_report.status == "completed"
        unsatisfied = _unsatisfied_selected_obligations(manifest)
        # A completed run can still leave obligations open: the ones the
        # reconciliation found after its complete-job (M4b) when the
        # discovery budget was spent. They follow the same policy.
        if completed and not unsatisfied:
            return
        critical = [
            obligation for obligation in unsatisfied
            if _blocks_delivery(obligation, manifest)
        ]
        if not unsatisfied or critical:
            # The ids name every target element and run to kilobytes on a
            # long document, so they go to the log; the job error, which
            # reaches the user by e-mail, says what is open and where.
            logger.warning(
                "PDDL: unsatisfied obligations: {}",
                ", ".join(obligation.id for obligation in unsatisfied),
            )
            raise RuntimeError(_unsatisfied_summary(manifest))
        # Only refinements are left open; the extracted content is still
        # complete, so the document is delivered with a technical warning.
        logger.warning(
            "PDDL: finishing with non-critical obligations open: {}",
            ", ".join(obligation.id for obligation in unsatisfied),
        )

    def _build_plan(
        self,
        manifest: ProcessingManifest,
        *,
        extra_unavailable: Iterable[str] = (),
        selected_roots: Iterable[str] | None = None,
        catalogue: CatalogueFacts | None = None,
    ) -> tuple[NominalPlan, PlanningComparison | None]:
        # Tell the compiler which methods the executor can actually run. Without
        # this the planner happily emits steps for methods that have no handler,
        # and the failure only surfaces at execution time -- after the model-backed
        # work has already been paid for. ``extra_unavailable`` adds the methods a
        # plan checkpoint from before domain 2.4 gated by name; ``catalogue`` is
        # the Toolbox availability as problem facts (#640).
        unavailable = sorted(
            set(self._unavailable_methods(manifest)) | set(extra_unavailable)
        )
        problem = PlanningProblem.of(
            manifest, selected_roots=selected_roots, unavailable_methods=unavailable,
            catalogue=catalogue,
        )
        result = self.planning_engine.plan(problem).verified()
        return result.plan, result.comparison

    def _unavailable_methods(self, manifest: ProcessingManifest) -> list[str]:
        """Methods this manifest can ask for that no registered handler implements.

        The set is restricted to the methods the manifest actually declares: the
        compiler rejects unknown names on purpose, so passing every method that
        exists anywhere would be reported as a typo instead of a capability gap.
        """
        registered = set(self.executor.registry.names())
        requested = {
            method
            for obligation in manifest.obligations
            for method in obligation.admissible_methods
        }
        return sorted(requested - registered)
