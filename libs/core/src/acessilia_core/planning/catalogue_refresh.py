"""When a replan acquires a new Toolbox catalogue observation (#940, PL-04).

A plan records the catalogue decision it was made under
(``AvailabilityDecision``); that decision explains the plan and is never
rewritten. The policy for a later planning decision:

1. **One refresh point.** A *failure* replan (``max_replans``) acquires a new
   observation when a failed step of the execution it follows is a
   catalogue-relevant failure (:func:`refresh_trigger`). Nothing else reads
   the catalogue again: not each action, not a discovery replan, not a
   resume (which reproduces its plan checkpoint's decision). The refreshes
   are bounded by ``max_replans``.
2. **What is catalogue-relevant.** A failed step whose method calls the
   Toolbox under the plan's ``enforce`` decision, with an ordinary method
   failure: the executor left its obligation ``pending`` with alternatives.
   A pre-submission provider unavailability
   (``failure_kind="provider_unavailable"``, #640 PL-04) is one too: it keeps
   its method eligible, and the provider may have left the catalogue. A
   failure after submission suspends the run instead (uncertain outcome). Excluded, each under its own policy:

   - a transient admission refusal (``failure_kind="admission_rejected"``,
     #828): retried under the failure budget, never proof of unavailability;
   - a cancellation, an authority refusal or an invalid provider output
     (#1003, ADR-0040): terminal for the method, the obligation is ``failed``
     and nothing replans from it;
   - an uncertain outcome (``ToolboxRecoveryRequired``): it suspends the run
     before any replan, so it never reaches this point.
3. **Materiality.** The new observation goes through the same gate
   (``toolbox_gate.decide``) and the shared catalogue cache, so it is no older
   than ``TOOLBOX_CATALOG_REFRESH_SECONDS``. It replaces the decision for the
   new plan only when it changes what the problem is given (the catalogue
   facts or the blocked methods). The same facts, or no readable catalogue
   (an unknown state, not an observed absence), keep the previous decision.
4. **Provenance.** A replaced decision is kept, with the plan it explained
   and the failed methods that triggered the refresh, in the new decision's
   ``superseded`` record (``superseded_decisions`` in the metadata).

Generalized or adaptive refresh strategies remain later work.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from typing import Any

from acessilia_core.config import CoreConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.planning import toolbox_gate
from acessilia_core.planning.toolbox_gate import AvailabilityDecision


def refresh_trigger(
    steps: Iterable[Any],
    manifest: ProcessingManifest,
    availability: AvailabilityDecision | None,
) -> list[str]:
    """The failed Toolbox methods that call for a new observation, sorted;
    empty when the replan keeps the plan's decision."""
    if availability is None or not availability.enforced or not availability.requirements:
        return []
    status = {item.id: item.status for item in manifest.obligations}
    return sorted(
        {
            step.method
            for step in steps
            if getattr(step, "status", None) == "failed"
            and getattr(step, "failure_kind", None) in (None, "provider_unavailable")
            and availability.requirements.get(getattr(step, "method", None) or "")
            and status.get(getattr(step, "obligation_id", None) or "") == "pending"
        }
    )


def _material(old: AvailabilityDecision, new: AvailabilityDecision) -> bool:
    return (old.catalogue_facts(), old.blocked) != (new.catalogue_facts(), new.blocked)


def _historical(
    decision: AvailabilityDecision, plan_id: str | None, trigger: list[str]
) -> dict[str, Any]:
    """What explains the plan made under ``decision`` (#940 acceptance)."""
    return {
        "plan_id": plan_id,
        "catalog_revision": decision.catalog_revision,
        "offered_source": decision.offered_source,
        "blocked_methods": {method: list(reasons) for method, reasons in decision.blocked.items()},
        "assumed_runnable_methods": decision.assumed_runnable,
        "refresh_trigger": list(trigger),
    }


async def reacquire(
    availability: AvailabilityDecision,
    manifest: ProcessingManifest,
    config: CoreConfig,
    *,
    plan_id: str | None,
    trigger: list[str],
) -> AvailabilityDecision:
    """The decision the next plan is made under, after one new observation.

    ``availability`` is returned unchanged when the observation is unknown
    (no readable catalogue) or not material; otherwise the new decision,
    carrying the replaced one in ``superseded``.
    """
    fresh = await toolbox_gate.decide(manifest, config)
    if fresh.catalog_revision is None:
        logger.warning(
            "Toolbox gate: no catalogue to refresh after {} failed ({}); "
            "the replan keeps catalogue {}",
            ", ".join(trigger),
            fresh.catalog_error or "unavailable",
            availability.catalog_revision,
        )
        return availability
    if not _material(availability, fresh):
        logger.info(
            "Toolbox gate: catalogue {} unchanged for this document after {} failed",
            fresh.catalog_revision,
            ", ".join(trigger),
        )
        return availability
    logger.warning(
        "Toolbox gate: catalogue {} replaces {} for the replan after {} failed",
        fresh.catalog_revision,
        availability.catalog_revision,
        ", ".join(trigger),
    )
    toolbox_gate.log_decision(fresh)
    return replace(
        fresh,
        superseded=(*availability.superseded, _historical(availability, plan_id, trigger)),
    )


async def refresh_for_replan(
    availability: AvailabilityDecision | None,
    report: Any,
    manifest: ProcessingManifest,
    config: CoreConfig,
    plan: Any,
) -> AvailabilityDecision | None:
    """The decision a failure replan plans under: a new observation when the
    failure that motivated it is catalogue-relevant, else ``availability``."""
    trigger = refresh_trigger(getattr(report, "steps", ()), manifest, availability)
    if availability is None or not trigger:
        return availability
    return await reacquire(
        availability, manifest, config, plan_id=getattr(plan, "plan_id", None), trigger=trigger
    )


__all__ = ["reacquire", "refresh_for_replan", "refresh_trigger"]
