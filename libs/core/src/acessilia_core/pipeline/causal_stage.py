"""The causal formula stage: the pilot run after the 2.4 execution, opt-in (#934 PR 3c-3c-1, #1012).

The causal profile does not replace the 2.4 run (ADR-0037). When a job opts
in, this stage runs on the manifest the 2.4 execution left, before the job's
unsatisfied obligations are checked and the document is exported:

1. **Catalogue.** The pilot's own calls are evaluated on the run's catalogue
   snapshot (``planning.causal_catalogue``); without one the stage raises,
   never falling back to an unchecked catalogue.
2. **Source.** The file the crops are cut from must be the document the
   manifest records (``FormulaSource.bound``, #1053), checked before any call.
3. **Loop.** ``run_causal_loop`` runs under the strict evidence mode (only
   what this core produced for the current content is evidence, #1053) and
   the review policy (a formula with no route left is routed to human
   review, so it never blocks the others), with the job's checkpoint store.
   An error the store raises propagates (#1012, "Store errors").
4. **Routing.** The loop's report is written back on the manifest's
   ``verbalize-formula`` obligations (:func:`route_causal_report`):

   - ``needs-review``: escalated to human review, as the 2.4 profile
     escalates a formula it cannot classify: the obligation stays open with
     a ``human-review`` attempt, so the payload reports it as escalated. A
     formula that keeps its LaTeX is a warning; one with nothing readable
     still fails the job (``obligations._blocks_delivery``), as in 2.4;
   - ``delivered`` / ``delivered-degraded``: satisfied, with an attempt of
     the causal profile; a degraded delivery says so in its message;
   - ``ready`` / ``pending`` (the loop stopped at a bound): left as the 2.4
     run left them, and listed in the stage's result, so an empty or partial
     plan never reads as full accessibility.

The results the loop writes carry their provenance
(``formula_conversions.record_conversion``), so the canonical build reuses
them instead of calling the Toolbox again. Nothing here is called by the
orchestrator yet: the wiring is #934 PR 3c-3c-2.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from acessilia_core.config import CoreConfig
from acessilia_core.execution.causal_actions import (
    FormulaSource,
    FormulaVisionReader,
    formula_action_registry,
)
from acessilia_core.execution.causal_checkpoint import CausalCheckpointStore
from acessilia_core.execution.causal_loop import (
    CausalPlanner,
    CausalRunReport,
    run_causal_loop,
)
from acessilia_core.i18n import t
from acessilia_core.manifest.models import (
    Obligation,
    ObligationAttempt,
    ProcessingManifest,
)
from acessilia_core.pipeline.handlers.messages import MSG_HUMAN_REVIEW
from acessilia_core.planning.causal_catalogue import CausalCatalogue, causal_catalogue
from acessilia_core.planning.profiles import CAUSAL_PROFILE
from acessilia_sdk.toolbox import CatalogSnapshot

#: The obligation every formula carries (``manifest.builder``), which the stage routes.
FORMULA_OBLIGATION = "verbalize-formula"
#: The attempt method a delivery by the causal profile records.
CAUSAL_METHOD = CAUSAL_PROFILE.key
HUMAN_REVIEW = "human-review"
#: The cost the 2.4 profile gives a formula escalated to human review.
_REVIEW_COST = 100


@dataclass(frozen=True)
class CausalRouting:
    """What the stage wrote back on the manifest's obligations, by formula id."""

    escalated: tuple[str, ...] = ()
    satisfied: tuple[str, ...] = ()
    degraded: tuple[str, ...] = ()
    #: Goals the loop left undelivered (it stopped at a bound): left as the 2.4 run left them.
    undelivered: tuple[str, ...] = ()


@dataclass(frozen=True)
class CausalStageResult:
    report: CausalRunReport
    catalogue: CausalCatalogue
    routing: CausalRouting

    def to_metadata(self) -> dict[str, Any]:
        """What the payload records about the stage."""
        report, routing = self.report, self.routing
        return {
            "profile": CAUSAL_PROFILE.key,
            "outcome": report.outcome,
            "message": report.message,
            "resume": report.resume.kind,
            "replans": report.replans,
            "calls": dict(report.calls),
            "withdrawn": dict(report.withdrawn),
            "formulas": dict(report.formulas),
            "catalogue": self.catalogue.to_metadata(),
            "routing": {
                "escalated": list(routing.escalated),
                "satisfied": list(routing.satisfied),
                "degraded": list(routing.degraded),
                "undelivered": list(routing.undelivered),
            },
        }


def run_causal_formula_stage(
    manifest: ProcessingManifest,
    *,
    config: CoreConfig,
    snapshot: CatalogSnapshot | None,
    source_file: Path,
    data_dir: Path,
    planner: CausalPlanner,
    store: CausalCheckpointStore,
    vision: FormulaVisionReader | None = None,
    allow_degraded_delivery: bool = True,
) -> CausalStageResult:
    """Run the pilot on ``manifest`` (changed in place) and route its report (see the module docstring).

    Blocking: the orchestrator runs it off the event loop.
    ``allow_degraded_delivery`` defaults to what the 2.4 profile does: a
    formula without MathML or speech is exported as its LaTeX.
    """
    catalogue = causal_catalogue(snapshot, config, vision_reader=vision is not None)
    source = FormulaSource.bound(manifest, source_file, data_dir)
    registry = formula_action_registry(config, source=source, vision=vision)
    report = run_causal_loop(
        manifest, planner, registry, offered=catalogue.offered, allow_degraded_delivery=allow_degraded_delivery,
        checkpoint=store, incompatible="reject", strict_evidence=True, review_allowed=True,
    )
    return CausalStageResult(report, catalogue, route_causal_report(manifest, report))


def route_causal_report(manifest: ProcessingManifest, report: CausalRunReport) -> CausalRouting:
    """Write the loop's per-formula outcome back on the formulas' obligations."""
    escalated: list[str] = []
    satisfied: list[str] = []
    degraded: list[str] = []
    undelivered: list[str] = []
    now = datetime.now(UTC)
    for element_id, status in report.formulas.items():
        if status == "needs-review":
            _escalate(_obligation(manifest, element_id), now)
            escalated.append(element_id)
        elif status in {"delivered", "delivered-degraded"}:
            obligation = _obligation(manifest, element_id)
            obligation.status = "satisfied"
            obligation.deferred_reason = None
            obligation.attempts.append(ObligationAttempt(
                method=CAUSAL_METHOD, status="succeeded", started_at=now, completed_at=now,
                message="degraded: delivered as its LaTeX" if status == "delivered-degraded" else None,
            ))
            (degraded if status == "delivered-degraded" else satisfied).append(element_id)
        else:
            undelivered.append(element_id)
    manifest.summary.obligation_count = len(manifest.obligations)
    return CausalRouting(tuple(escalated), tuple(satisfied), tuple(degraded), tuple(undelivered))


def _obligation(manifest: ProcessingManifest, element_id: str) -> Obligation:
    """The formula's ``verbalize-formula`` obligation; one is added when the manifest has none."""
    for obligation in manifest.obligations:
        if obligation.kind == FORMULA_OBLIGATION and obligation.target_ids == [element_id]:
            return obligation
    obligation = Obligation(
        id=f"obligation-causal-{FORMULA_OBLIGATION}-{element_id}", kind=FORMULA_OBLIGATION,
        target_ids=[element_id], admissible_methods=[HUMAN_REVIEW], method_costs={HUMAN_REVIEW: _REVIEW_COST},
        rationale=f"{CAUSAL_PROFILE.key}: the formula pilot routed this formula",
    )
    manifest.obligations.append(obligation)
    return obligation


def _escalate(obligation: Obligation, now: datetime) -> None:
    """Hand the formula to a person: open, selected, its last attempt ``human-review``."""
    if HUMAN_REVIEW not in obligation.admissible_methods:
        obligation.admissible_methods.append(HUMAN_REVIEW)
        obligation.method_costs.setdefault(HUMAN_REVIEW, _REVIEW_COST)
    obligation.status = "failed"
    obligation.selected = True
    obligation.attempts.append(ObligationAttempt(
        method=HUMAN_REVIEW, status="failed", started_at=now, completed_at=now,
        message=t(MSG_HUMAN_REVIEW).format(kind=obligation.kind, obligation_id=obligation.id),
    ))
