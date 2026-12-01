"""The plan of a run and the planning inputs a replan reuses."""

from __future__ import annotations

from dataclasses import dataclass

from acessilia_core.config import CoreConfig
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.planning.models import NominalPlan, PlanningComparison
from acessilia_core.planning.optional_report import refresh_optional_report
from acessilia_core.planning.toolbox_gate import AvailabilityDecision


@dataclass(frozen=True)
class PlanningState:
    plan: NominalPlan
    comparison: PlanningComparison | None
    planning_manifest: ProcessingManifest
    availability: AvailabilityDecision
    gated: list[str]
    replans: int
    #: Replans after obligations changed, apart from ``replans`` (#832).
    discoveries: int = 0
    #: The planning signature the last discovery replan started from (#832).
    previous_signature: str | None = None
    #: Admission deferrals whose recovery budget survives plan and resume (#828).
    admission_deferred_ids: tuple[str, ...] = ()


def refresh_availability(
    availability: AvailabilityDecision | None,
    manifest: ProcessingManifest,
    config: CoreConfig,
) -> AvailabilityDecision:
    """Refresh the optional report, defaulting a test's ``None`` to gate off."""
    availability = availability or AvailabilityDecision(mode="off", catalog_revision=None)
    return refresh_optional_report(availability, manifest, config) or availability


__all__ = ["PlanningState", "refresh_availability"]
