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
   An error the store raises propagates (#1012, "Store errors"); a loop that
   ends in ``error`` (a handler defect) raises :class:`CausalStageFailed`,
   before anything is written back.
4. **Unvalidated results.** A conversion the strict mode does not accept and
   the loop did not derive again (no provenance, stale, corrected outside
   the core) is set aside under ``formula_unvalidated``, kept as history but
   no longer delivered as the formula's representation
   (:func:`set_aside_unvalidated`).
5. **Routing.** The causal profile is authoritative for the formulas once a
   job opts in, so the loop's report is written back on each formula's
   ``verbalize-formula`` obligation (:func:`route_causal_report`), whatever
   the 2.4 run had left there; its attempts stay as history. The
   obligations stay valid for the 2.4 profile: their methods and attempts are
   the 2.4 formula template's, and how the causal profile delivered a formula is
   recorded on its element (``formula_causal_delivery``, internal):

   - ``delivered``: satisfied, once the obligations it depends on are;
     otherwise left as it is and listed as ``blocked``;
   - ``delivered-degraded``: open, as the 2.4 profile leaves a formula
     exported as its LaTeX: a warning, not a failure, while the LaTeX is
     readable (``obligations._blocks_delivery``);
   - ``needs-review``: escalated to human review, as the 2.4 profile
     escalates a formula it cannot classify: open, its last attempt
     ``human-review``. A formula that keeps its LaTeX is a warning; one with
     nothing readable still fails the job, as in 2.4;
   - ``ready`` / ``pending`` (the loop ended without delivering it): open,
     so an empty or partial plan never reads as full accessibility, even
     where the 2.4 run had satisfied the obligation.

   Routing is idempotent: the escalation's attempt is not added again when
   it repeats the last one, and the provenance is replaced, so a stage
   resumed from its checkpoint (which holds the manifest before routing)
   does not repeat the history.

The results the loop writes carry their provenance
(``formula_conversions.record_conversion``), so the canonical build reuses
them instead of calling the Toolbox again. The orchestrator runs the stage
through ``pipeline.causal_runtime`` (#934 PR 3c-3c-2), which decides what
a failure means.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from acessilia_core.config import CoreConfig
from acessilia_core.execution.causal_actions import (
    FormulaSource,
    FormulaVisionReader,
    formula_action_registry,
)
from acessilia_core.execution.causal_checkpoint import (
    CausalCheckpointStore,
    IncompatiblePolicy,
)
from acessilia_core.execution.causal_loop import (
    CausalPlanner,
    CausalRunReport,
    run_causal_loop,
)
from acessilia_core.i18n import t
from acessilia_core.manifest.builder import DEFAULT_METHOD_COSTS, OBLIGATION_BY_TYPE
from acessilia_core.manifest.derived import FORMULA_CAUSAL_DELIVERY, FORMULA_UNVALIDATED
from acessilia_core.manifest.models import (
    Obligation,
    ObligationAttempt,
    ProcessingManifest,
)
from acessilia_core.pipeline.enrichment.formulas import _recognize_provider
from acessilia_core.pipeline.formula_conversions import (
    conversion_is_current,
    document_variables,
)
from acessilia_core.pipeline.handlers.messages import (
    MSG_CAUSAL_DEGRADED,
    MSG_CAUSAL_UNDELIVERED,
    MSG_HUMAN_REVIEW,
)
from acessilia_core.planning.causal_catalogue import CausalCatalogue, causal_catalogue
from acessilia_core.planning.profiles import CAUSAL_PROFILE
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox import CatalogSnapshot

#: The obligation every formula carries (``manifest.builder``), which the stage routes.
FORMULA_OBLIGATION = "verbalize-formula"
HUMAN_REVIEW = "human-review"
#: Where a conversion the strict mode did not accept is kept (internal: never exported).
UNVALIDATED = FORMULA_UNVALIDATED
_CONVERSIONS = ("mathml", "verbalization")


class CausalStageFailed(RuntimeError):
    """The loop ended in ``error`` (a handler defect): nothing was written back on the obligations."""

    def __init__(self, report: CausalRunReport) -> None:
        super().__init__(f"the causal formula stage ended in error: {report.message}")
        self.report = report


@dataclass(frozen=True)
class CausalRouting:
    """What the stage wrote back on the manifest's obligations, by formula id."""

    escalated: tuple[str, ...] = ()
    satisfied: tuple[str, ...] = ()
    degraded: tuple[str, ...] = ()
    #: Goals the loop ended without delivering: their obligations are open.
    undelivered: tuple[str, ...] = ()
    #: Formulas whose unvalidated conversions were set aside.
    set_aside: tuple[str, ...] = ()
    #: Delivered formulas whose obligation waits for an unsatisfied predecessor.
    blocked: tuple[str, ...] = ()
    #: Other obligations reopened because one they depend on was (obligation ids).
    reopened: tuple[str, ...] = ()


@dataclass(frozen=True)
class CausalStageResult:
    report: CausalRunReport
    catalogue: CausalCatalogue
    routing: CausalRouting

    def to_metadata(self) -> dict[str, Any]:
        """What the payload records about the stage.

        Without ``report.message``, which may quote an exception: the document is delivered.
        """
        report, routing = self.report, self.routing
        return {
            "profile": CAUSAL_PROFILE.key,
            "outcome": report.outcome,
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
                "set_aside": list(routing.set_aside),
                "blocked": list(routing.blocked),
                "reopened": list(routing.reopened),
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
    store: CausalCheckpointStore | None,
    vision: FormulaVisionReader | None = None,
    ports: RunPorts | None = None,
    allow_degraded_delivery: bool = True,
    incompatible: IncompatiblePolicy = "reject",
    corrupted: IncompatiblePolicy | None = None,
) -> CausalStageResult:
    """Run the pilot on ``manifest`` (changed in place) and route its report (see the module docstring).

    Blocking: the orchestrator runs it off the event loop.
    ``allow_degraded_delivery`` defaults to what the 2.4 profile does: a
    formula without MathML or speech is exported as its LaTeX. ``store`` is
    the job's checkpoint store; ``None`` outside a job (nothing resumes).
    """
    catalogue = causal_catalogue(snapshot, config, vision_reader=vision is not None)
    source = FormulaSource.bound(manifest, source_file, data_dir)
    registry = formula_action_registry(config, source=source, vision=vision, ports=ports)
    report = run_causal_loop(
        manifest, planner, registry, offered=catalogue.offered, allow_degraded_delivery=allow_degraded_delivery,
        checkpoint=store, incompatible=incompatible, corrupted=corrupted, strict_evidence=True, review_allowed=True,
        recognize_provider=_recognize_provider(config.toolbox),
    )
    if report.outcome == "error":
        raise CausalStageFailed(report)
    set_aside = set_aside_unvalidated(manifest)
    routing = route_causal_report(manifest, report)
    return CausalStageResult(report, catalogue, replace(routing, set_aside=set_aside))


def set_aside_unvalidated(manifest: ProcessingManifest) -> tuple[str, ...]:
    """Move every formula conversion the strict mode does not accept under ``formula_unvalidated``.

    Kept, never deleted: it may be a human correction. It is no longer the
    formula's representation, so neither the readability gate nor the
    export takes it for a validated result; the canonical build converts
    the formula again, or exports its LaTeX. ``formula_unvalidated`` is a
    reserved field, ``{key: value}``: it holds the rejected result that
    remained under each key when the stage ran, the latest one, not a
    history of every conversion replaced. A value already there that is not
    that shape is kept under ``"previous"``, never overwritten.
    """
    variables = document_variables(manifest)
    moved: list[str] = []
    for element in manifest.elements:
        if element.type != "formula":
            continue
        for key in _CONVERSIONS:
            value = element.metadata.get(key)
            if value is None or conversion_is_current(element, key, variables, strict=True):
                continue
            _unvalidated(element.metadata)[key] = value
            del element.metadata[key]
            if element.id not in moved:
                moved.append(element.id)
    return tuple(moved)


def _unvalidated(metadata: dict[str, Any]) -> dict[str, Any]:
    """The formula's ``formula_unvalidated`` record; an existing value of another shape is kept under ``previous``."""
    record = metadata.get(UNVALIDATED)
    if not isinstance(record, dict):
        record = {} if record is None else {"previous": record}
        metadata[UNVALIDATED] = record
    return record


def route_causal_report(manifest: ProcessingManifest, report: CausalRunReport) -> CausalRouting:
    """Write the loop's per-formula outcome back on the formulas' obligations (idempotent).

    The obligations stay valid for the 2.4 profile (#1065 review): their
    admissible methods and attempts are the 2.4 formula template's
    (``human-review`` when a formula is escalated). The 2.4 profile turns
    every admissible method into a method it may plan, so a ``causal@1``
    method would be planned with no handler, and the delivered manifest's
    validation refuses an attempt whose method is not admissible. How the
    causal profile delivered each formula is recorded on the element instead
    (``formula_causal_delivery``: profile, status, the loop's outcome and a
    message), internal and never exported.

    The outcomes are applied first, then the obligation graph is reconciled
    whatever the order of the report: an obligation satisfied while one it
    depends on is not is reopened (``pending``), until nothing changes. A
    delivered formula that waits is listed as ``blocked``; any other
    obligation reopened that way is listed in ``reopened``. The builder
    never makes a formula's ``verbalize-formula`` a predecessor (it waits on
    the document steps), so ``reopened`` is empty for the manifests it
    builds; the reconciliation keeps any valid graph valid.
    """
    now = datetime.now(UTC)
    routed: dict[str, tuple[str, str, str | None]] = {}
    for element_id, status in report.formulas.items():
        obligation = _obligation(manifest, element_id)
        message: str | None = None
        if status == "needs-review":
            message = t(MSG_HUMAN_REVIEW).format(kind=obligation.kind, obligation_id=obligation.id)
            _reopen(obligation)
            _record(obligation, ObligationAttempt(method=HUMAN_REVIEW, status="failed", started_at=now,
                                                  completed_at=now, message=message))
        elif status == "delivered":
            obligation.status = "satisfied"
            obligation.deferred_reason = None
        elif status == "delivered-degraded":
            message = t(MSG_CAUSAL_DEGRADED).format(outcome=report.outcome)
            _reopen(obligation)
        else:
            message = t(MSG_CAUSAL_UNDELIVERED).format(status=status, outcome=report.outcome)
            _reopen(obligation)
        routed[obligation.id] = (element_id, status, message)
    waiting = _reconcile_dependencies(manifest)
    elements = {element.id: element for element in manifest.elements}
    groups: dict[str, list[str]] = {"needs-review": [], "delivered": [], "delivered-degraded": [], "other": []}
    blocked: list[str] = []
    for obligation_id, (element_id, outcome, note) in routed.items():
        if outcome == "delivered" and obligation_id in waiting:
            note = f"waiting for {', '.join(waiting[obligation_id])}"
            blocked.append(element_id)
        else:
            groups[outcome if outcome in groups else "other"].append(element_id)
        if element_id in elements:
            elements[element_id].metadata[FORMULA_CAUSAL_DELIVERY] = {
                "profile": CAUSAL_PROFILE.key, "status": outcome, "outcome": report.outcome, "message": note,
            }
    manifest.summary.obligation_count = len(manifest.obligations)
    return CausalRouting(
        tuple(groups["needs-review"]), tuple(groups["delivered"]), tuple(groups["delivered-degraded"]),
        tuple(groups["other"]), blocked=tuple(blocked),
        reopened=tuple(sorted(set(waiting) - set(routed))),
    )


def _reconcile_dependencies(manifest: ProcessingManifest) -> dict[str, list[str]]:
    """Reopen every satisfied obligation with an unsatisfied predecessor, until none is left; what each waits for.

    A fixpoint, so the result does not depend on the order of the
    obligations or of the report: the manifest's rule (a satisfied
    obligation's predecessors are satisfied) holds afterwards.
    """
    by_id = {obligation.id: obligation for obligation in manifest.obligations}
    waiting: dict[str, list[str]] = {}
    changed = True
    while changed:
        changed = False
        for obligation in manifest.obligations:
            if obligation.status != "satisfied":
                continue
            unsatisfied = sorted(dependency for dependency in obligation.dependencies
                                 if dependency in by_id and by_id[dependency].status != "satisfied")
            if unsatisfied:
                obligation.status = "pending"
                obligation.selected = True
                waiting[obligation.id] = unsatisfied
                changed = True
    return waiting


def _obligation(manifest: ProcessingManifest, element_id: str) -> Obligation:
    """The formula's ``verbalize-formula`` obligation; one is added when the manifest has none.

    An added one has the 2.4 template's methods for a formula, so it stays a
    valid obligation for either profile.
    """
    for obligation in manifest.obligations:
        if obligation.kind == FORMULA_OBLIGATION and obligation.target_ids == [element_id]:
            return obligation
    _, _, methods = OBLIGATION_BY_TYPE["formula"]
    obligation = Obligation(
        id=f"obligation-causal-{FORMULA_OBLIGATION}-{element_id}", kind=FORMULA_OBLIGATION, selected=True,
        target_ids=[element_id], admissible_methods=list(methods),
        method_costs={method: DEFAULT_METHOD_COSTS[method] for method in methods if method in DEFAULT_METHOD_COSTS},
        rationale=f"{CAUSAL_PROFILE.key}: the formula pilot routed this formula",
    )
    manifest.obligations.append(obligation)
    return obligation


def _reopen(obligation: Obligation) -> None:
    """Leave the obligation open, a job goal; ``human-review`` admissible, as the 2.4 escalation makes it."""
    if HUMAN_REVIEW not in obligation.admissible_methods:
        obligation.admissible_methods.append(HUMAN_REVIEW)
        obligation.method_costs.setdefault(HUMAN_REVIEW, DEFAULT_METHOD_COSTS[HUMAN_REVIEW])
    obligation.status = "failed"
    obligation.selected = True
    obligation.deferred_reason = None  # reopened by the causal profile, not deferred


def _record(obligation: Obligation, attempt: ObligationAttempt) -> None:
    """Add ``attempt``, unless it repeats the obligation's last one (a routing applied again)."""
    last = obligation.attempts[-1] if obligation.attempts else None
    if last is not None and (last.method, last.status, last.message) == (attempt.method, attempt.status,
                                                                        attempt.message):
        return
    obligation.attempts.append(attempt)
