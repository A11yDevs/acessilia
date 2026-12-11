"""Plan and execution checkpoints saved before an obligation kind was retired (#804, #986).

A job interrupted under an older Core and resumed by a newer one can
hold a plan checkpoint whose manifest still has a retired kind
(:mod:`acessilia_core.manifest.retired`), and whose steps may call the
removed method. That checkpoint is migrated, not reused:

- The new plan starts from the plan checkpoint's own manifest, the state the
  saved plan started from. After a replan, that state already holds the
  replan's discoveries and the results accepted before it; the enrichment
  checkpoint, older, is not used. Steps re-run from the same input they had,
  so a transformation that is not idempotent is never applied twice to an
  accepted result.
- The retired obligations and the edges on them are removed, and the graph is
  validated before planning.
- The roots are the saved plan's selected obligations, minus the retired
  ones, so the migration admits no work the budgets had not already admitted.
- ``replans``, ``discoveries`` and the admission deferrals (minus retired ids)
  are kept and saved with the new plan; ``previous_signature`` is not, since
  it described the graph before the removal. The migration is not a replan
  and spends no budget.
- The saved plan's Toolbox decision is kept, as on a resume and in a replan.
- The plan checkpoint is not accepted as reused provenance (#944): the new
  plan replaces it.

The execution checkpoint stays bound to its plan id. When the new plan is the
same plan (the retired obligations were outside the saved plan's selection),
the execution resumes, and the resumed manifest loses its retired
obligations too (:func:`resumed_without_retired`). Otherwise the progress
made under the saved plan is not resumed: its step results and partial step
progress follow the old step sequence. The job then re-runs that plan's work
from the plan checkpoint's manifest, and the warning logged here says so.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.inline_math_policy import record_inline_math_policy
from acessilia_core.manifest.models import ProcessingManifest, validate_obligation_graph
from acessilia_core.manifest.retired import (
    RetiredAuditCallback,
    retire_obligations,
    retired_kinds,
)
from acessilia_core.pipeline.checkpointing import restored_admission_deferred_ids
from acessilia_core.planning import toolbox_gate
from acessilia_core.planning.models import NominalPlan
from acessilia_core.ports import PHASE_EXECUTION, PHASE_PLAN


@dataclass(frozen=True)
class PlanSeed:
    """What a new plan is built from, and the recovery state it carries."""

    manifest: ProcessingManifest
    availability: toolbox_gate.AvailabilityDecision
    gated: list[str]
    #: ``None`` plans every open obligation (a first plan).
    roots: list[str] | None = None
    replans: int = 0
    discoveries: int = 0
    admission_deferred_ids: tuple[str, ...] = ()


def migrate_plan_checkpoint(
    plan_state: Mapping[str, Any],
    manifest: ProcessingManifest,
    toolbox: ToolboxConfig,
    policy: str | None = None,
    *,
    on_retired: RetiredAuditCallback | None = None,
) -> PlanSeed | None:
    """The seed of the plan replacing a checkpoint with retired kinds, or ``None``.

    ``manifest`` is the checkpoint's manifest, already validated by the
    caller as on any resume; it is changed in place when migrated. The job's
    ``inline_math_detection`` ``policy`` is recorded before the new plan is
    built, because the seed manifest is hashed by that plan (#1006 review).
    """
    kinds = retired_kinds(manifest)
    if not kinds:
        return None
    if policy is not None:
        record_inline_math_policy(manifest, policy)
    plan = NominalPlan.model_validate(plan_state["plan"])
    removed = set(retire_obligations(manifest, on_retired=on_retired, phase=PHASE_PLAN))
    validate_obligation_graph(manifest)
    admissible = {method for item in manifest.obligations for method in item.admissible_methods}
    seed = PlanSeed(
        manifest=manifest,
        availability=toolbox_gate.AvailabilityDecision.from_metadata(
            plan_state.get("availability") or {}, toolbox
        ),
        # A gated method only retired obligations admitted would be unknown
        # to the compiler.
        gated=[method for method in plan_state.get("gated") or [] if method in admissible],
        roots=[item for item in plan.selected_obligations if item not in removed],
        replans=int(plan_state.get("replans") or 0),
        discoveries=int(plan_state.get("discoveries") or 0),
        admission_deferred_ids=tuple(
            item for item in restored_admission_deferred_ids(dict(plan_state)) if item not in removed
        ),
    )
    logger.warning(
        "Plan {} holds retired kinds {}; planning again from its manifest without "
        "{} (replans {}, discoveries {} kept). Its execution progress resumes only "
        "if the new plan is the same plan.",
        plan.plan_id, kinds, sorted(removed), seed.replans, seed.discoveries,
    )
    return seed


def resumed_without_retired(
    manifest: ProcessingManifest,
    *,
    on_retired: RetiredAuditCallback | None = None,
) -> ProcessingManifest:
    """The manifest an execution resumes from, without retired obligations.

    Only an execution of the same plan id gets here; that plan selected no
    retired obligation, so no step result refers to one."""
    if retire_obligations(manifest, on_retired=on_retired, phase=PHASE_EXECUTION):
        validate_obligation_graph(manifest)
    return manifest
