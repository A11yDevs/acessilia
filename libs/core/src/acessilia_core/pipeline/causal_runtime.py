"""The causal formula stage in a run: opt-in, after the 2.4 execution (#934 PR 3c-3c-2, #1012).

The orchestrator calls :func:`run_causal_formulas` when the run's planning
profile is ``causal@1`` (``PDDL_PLANNING_PROFILE``), after the 2.4 execution
and before its unsatisfied obligations are checked and the payload is built.
The stage itself is ``pipeline.causal_stage``; this module gives it the
run's inputs and decides what a failure means:

- **Inputs.** The run's catalogue snapshot (``toolbox_gate.catalog_cache``,
  ``None`` when the gate is ``off`` or the catalogue cannot be read), the
  run's source file and data directory, Fast Downward under the causal
  engine's own optimal search (``astar(blind())``: the 2.4 alias and search
  options do not apply, so the review route stays a last resort), the
  vision model as a formula reader with the run's provider breaker, and the
  job's checkpoint store (none outside a job).
- **Isolation.** The stage runs off the event loop on a deep copy of the
  manifest; only a stage that ends is adopted.
- **Fallback.** A stage that cannot run or that fails leaves the 2.4
  manifest as it was, and the job delivers what the 2.4 profile delivers:
  no catalogue (the gate is ``off``, which the stage respects before any
  query, or the catalogue cannot be read), a source that is not the
  manifest's document, a handler defect, a checkpoint that cannot be
  trusted, an I/O error (:data:`FALLBACKS`), and a loop that ends without
  completing (a bound, no plan): a partial stage is not adopted. The
  payload records the fallback and its reason (``causal_formulas``). An
  opt-in never makes a document worse than the 2.4 profile would; a
  completed stage is authoritative for the formulas (``causal_stage``).
- **Restart.** A sound checkpoint that is not for this run (the 2.4
  manifest moved on) restarts the stage: its work was about another
  manifest. One that fails its integrity checks inside a valid envelope (a
  content or identity digest that does not match) is not restarted over:
  it is rejected, the stage falls back, and the phase is kept for
  diagnosis (#1063 review).
- **Not a fallback.** ``CausalCheckpointConflict`` (another run of the
  same job saved the causal checkpoint) fails the job: the service runs a
  job in one worker at a time, so it means that exclusivity was broken. A
  shutdown of the model runner (``CausalCallInterrupted``) interrupts the
  job, as in the 2.4 profile. A Toolbox error that must reach the caller
  (ADR-0040) does too, with its own type; a wait timeout suspends the job
  for recovery, as the executor does, because the operation may still be
  running. Any other exception is a defect and propagates; it is never
  reported as a fallback.
- **Dry run.** A dry run does not run the stage, nor roll a phase back.
- **Catalogue identity.** The stage takes its own catalogue decision on
  the snapshot it reads (``causal_catalogue``), recorded with its
  revision beside the 2.4 plan's (``catalogue.plan_revision``); the
  offered refs are part of the job's identity, so a catalogue that changed
  between runs migrates the job (#1012).

:func:`discard_causal_checkpoint` is the rollback a 2.4 run applies to a
``causal`` phase a previous causal run left (ADR-0037).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from acessilia_core.agents.salvage import RegionOwner
from acessilia_core.agents.vision_agent import VisionAgent
from acessilia_core.blocking import run_blocking
from acessilia_core.config import CoreConfig
from acessilia_core.execution.causal_actions import FormulaSourceMismatch
from acessilia_core.execution.causal_checkpoint import CausalCheckpointRejected
from acessilia_core.execution.causal_checkpoint_store import (
    CausalCheckpointStoreError,
    JobCausalCheckpointStore,
)
from acessilia_core.logger import logger
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.causal_stage import (
    CausalStageFailed,
    run_causal_formula_stage,
)
from acessilia_core.pipeline.enrichment.common import run_breaker
from acessilia_core.pipeline.enrichment.formula_readers import vision_formula_reader
from acessilia_core.planning import toolbox_gate
from acessilia_core.planning.causal_catalogue import CausalCatalogueUnavailable
from acessilia_core.planning.causal_engine import CausalPlanningEngine
from acessilia_core.planning.profiles import (
    CAUSAL_PROFILE,
    OBLIGATIONS_PROFILE,
    PROFILES,
)
from acessilia_core.ports import JobCheckpoints, RunPorts
from acessilia_sdk.toolbox.errors import ToolboxOperationWaitTimeout
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired

#: The planning profile a run uses unless it opts in to another.
DEFAULT_PROFILE = OBLIGATIONS_PROFILE.key


class RunInputs(Protocol):
    """What the stage reads from the orchestrator's run context."""

    @property
    def config(self) -> CoreConfig:
        """The run's configuration."""

    @property
    def ports(self) -> RunPorts:
        """The service state the run reaches."""

    @property
    def source_path(self) -> Path:
        """The run's source file."""

    @property
    def effective_mode(self) -> str:
        """The run's description mode."""


def profile_options(profile: str) -> dict[str, str]:
    """The checkpoint options ``profile`` adds: none for the default, so the 2.4 checkpoints keep theirs."""
    return {} if profile == DEFAULT_PROFILE else {"planning_profile": profile}


async def profile_stage(
    profile: str,
    manifest: ProcessingManifest,
    run: RunInputs,
    *,
    fast_downward: Path | None,
    dry_run: bool,
    plan_catalog_revision: str | None = None,
) -> dict[str, Any] | None:
    """The profile's stage after the 2.4 execution: the causal formulas, or a 2.4 run's rollback (``None``).

    A dry run neither runs the stage nor rolls a phase back: it writes
    nothing, as the 2.4 dry run calls no handler (#1063 review).
    """
    if profile != CAUSAL_PROFILE.key:
        if not dry_run:
            discard_causal_checkpoint(run.ports.checkpoints)
        return None
    if dry_run:
        return {"profile": CAUSAL_PROFILE.key, "outcome": "skipped",
                "reason": "dry run: the 2.4 execution only validated its plan"}
    if fast_downward is None:  # require_profile refuses it when the orchestrator is built
        raise ValueError(f"the {CAUSAL_PROFILE.key} planning profile needs Fast Downward")
    return await run_causal_formulas(manifest, config=run.config, ports=run.ports, source_path=run.source_path,
                                     mode=run.effective_mode, fast_downward=fast_downward,
                                     plan_catalog_revision=plan_catalog_revision)


def require_profile(profile: str, *, fast_downward: Path | None) -> str:
    """``profile``, once it is known and, for the causal one, Fast Downward is configured (fail-fast)."""
    if profile not in PROFILES:
        raise ValueError(f"unknown planning profile {profile!r}; known: {sorted(PROFILES)}")
    if profile == CAUSAL_PROFILE.key and (fast_downward is None or not fast_downward.is_file()):
        raise ValueError(
            f"the {CAUSAL_PROFILE.key} planning profile needs Fast Downward (PDDL_FAST_DOWNWARD), "
            f"and {fast_downward or 'none'} is not a file"
        )
    return profile


#: The failures a stage falls back from: what it cannot run with, or what it
#: cannot trust. Anything else (a defect) propagates, and so does
#: ``CausalCheckpointConflict``: exclusivity was broken.
FALLBACKS: tuple[type[Exception], ...] = (
    CausalCatalogueUnavailable, FormulaSourceMismatch, CausalStageFailed, CausalCheckpointStoreError,
    CausalCheckpointRejected, OSError,
)


async def run_causal_formulas(
    manifest: ProcessingManifest,
    *,
    config: CoreConfig,
    ports: RunPorts,
    source_path: Path,
    mode: str,
    fast_downward: Path,
    plan_catalog_revision: str | None = None,
) -> dict[str, Any]:
    """Run the causal stage on ``manifest`` (adopted only when it completes); what the payload records about it.

    ``plan_catalog_revision`` is the catalogue revision the 2.4 plan was
    decided under, recorded beside the one the stage read.
    """
    off = toolbox_gate.gate_mode(config.toolbox) == "off"
    snapshot = None if off else await toolbox_gate.catalog_cache(config.toolbox).get()
    vision = vision_formula_reader(
        VisionAgent(mode=mode, region_cache=ports.region_cache, toolbox=config.toolbox, models=config.models),
        run_breaker(ports, config.vision), total_pages=len(manifest.pages), mode=mode,
        owner=lambda region: RegionOwner(manifest, region, ports, is_element=False),
    )
    store = JobCausalCheckpointStore(ports.checkpoints) if ports.checkpoints is not None else None
    work = manifest.model_copy(deep=True)
    try:
        result = await run_blocking(
            run_causal_formula_stage, work, config=config, snapshot=snapshot, source_file=source_path,
            data_dir=config.paths.data_dir, planner=CausalPlanningEngine(fast_downward=fast_downward),
            store=store, vision=vision, ports=ports, incompatible="restart", corrupted="reject",
        )
    except ToolboxOperationWaitTimeout as exc:
        raise ToolboxRecoveryRequired("operation_wait_timeout", http_status=504) from exc
    except FALLBACKS as exc:
        outcome = "unavailable" if isinstance(exc, CausalCatalogueUnavailable) else "error"
        return _fallback(outcome, type(exc).__name__, str(exc))
    record = result.to_metadata()
    record["catalogue"]["plan_revision"] = plan_catalog_revision
    if result.report.outcome != "completed":
        # Not adopted: the 2.4 delivery stands rather than a partial one.
        return _fallback("incomplete", f"the loop ended {result.report.outcome}", result.report.message, record)
    for name in type(manifest).model_fields:
        setattr(manifest, name, getattr(work, name))
    return record


def _fallback(outcome: str, reason: str, detail: str, stage: dict[str, Any] | None = None) -> dict[str, Any]:
    """The record of a fallback. ``detail`` may name a path or a host: it is logged and never delivered."""
    logger.warning("Causal formula stage fell back to the 2.4 delivery ({}): {}: {}", outcome, reason, detail)
    record: dict[str, Any] = {"profile": CAUSAL_PROFILE.key, "outcome": outcome,
                              "fallback": OBLIGATIONS_PROFILE.key, "reason": reason}
    if stage is not None:
        record["stage"] = stage
    return record


def discard_causal_checkpoint(checkpoints: JobCheckpoints | None) -> None:
    """Remove the ``causal`` phase a causal run left, in a 2.4 run (the rollback, ADR-0037).

    Checked against what it holds; one that cannot be trusted is kept and
    logged, since only an operator drops it (``remove(force=True)``).
    """
    if checkpoints is None:
        return
    store = JobCausalCheckpointStore(checkpoints)
    try:
        if store.load() is None:
            return
        store.remove()
    except (RuntimeError, OSError) as exc:
        logger.warning("Job {}: the causal checkpoint was kept: {}", checkpoints.job_id, exc)
