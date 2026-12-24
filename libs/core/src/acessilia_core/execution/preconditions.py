"""What must hold before a plan step runs its obligation's method."""

from __future__ import annotations

from acessilia_core.execution.messages import (
    EXE_JOB_NOT_PROCESSING,
    EXE_METHOD_ALREADY_TRIED,
    EXE_METHOD_NOT_ADMISSIBLE,
    EXE_OBLIGATION_ALREADY_SATISFIED,
    EXE_OBLIGATION_KIND_MISMATCH,
    EXE_OBLIGATION_NOT_SELECTED,
    EXE_PREDECESSORS_UNSATISFIED,
)
from acessilia_core.i18n import t
from acessilia_core.manifest.models import Obligation, ProcessingManifest
from acessilia_core.planning.models import PlanStep


def check_obligation_preconditions(
    obligation: Obligation,
    step: PlanStep,
    manifest: ProcessingManifest,
) -> None:
    """Check that an obligation may be executed by the given plan step.

    Args:
        obligation: Obligation instance targeted by the step.
        step (PlanStep): Nominal plan step whose action, method, and obligation id are checked.
        manifest (ProcessingManifest): Manifest providing job status and obligation lookups.

    Raises:
        ValueError: When any precondition fails, carrying the localized message.
    """
    if manifest.status != "processing":
        raise ValueError(t(EXE_JOB_NOT_PROCESSING))
    if not obligation.selected:
        raise ValueError(
            t(EXE_OBLIGATION_NOT_SELECTED).format(
                obligation_id=obligation.id
            )
        )
    if obligation.status == "satisfied":
        raise ValueError(
            t(EXE_OBLIGATION_ALREADY_SATISFIED).format(
                obligation_id=obligation.id
            )
        )
    if obligation.kind != step.obligation_kind:
        raise ValueError(t(EXE_OBLIGATION_KIND_MISMATCH))
    if step.method not in obligation.admissible_methods:
        raise ValueError(
            t(EXE_METHOD_NOT_ADMISSIBLE).format(method=step.method)
        )
    tried = {
        attempt.method
        for attempt in obligation.attempts
        if attempt.status in {"failed", "rejected"}
    }
    if step.method in tried:
        raise ValueError(
            t(EXE_METHOD_ALREADY_TRIED).format(method=step.method)
        )
    by_id = {item.id: item for item in manifest.obligations}
    unsatisfied = [
        dependency
        for dependency in obligation.dependencies
        if by_id[dependency].status != "satisfied"
    ]
    if unsatisfied:
        raise ValueError(
            t(EXE_PREDECESSORS_UNSATISFIED).format(
                obligation_id=obligation.id,
                unsatisfied=unsatisfied,
            )
        )


__all__ = ["check_obligation_preconditions"]
