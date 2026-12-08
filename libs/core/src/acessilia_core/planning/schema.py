from __future__ import annotations

from pathlib import Path
from typing import Any

from acessilia_core.planning.causal_plan import CausalPlan
from acessilia_core.planning.models import NominalPlan, PlanningComparison
from acessilia_core.schema_files import write_schema


def nominal_plan_schema() -> dict[str, Any]:
    return NominalPlan.model_json_schema(by_alias=True, mode="validation")


def write_nominal_plan_schema(destination: Path) -> Path:
    return write_schema(nominal_plan_schema(), destination)


def planning_comparison_schema() -> dict[str, Any]:
    return PlanningComparison.model_json_schema(
        by_alias=True, mode="validation"
    )


def write_planning_comparison_schema(destination: Path) -> Path:
    return write_schema(planning_comparison_schema(), destination)


def causal_plan_schema() -> dict[str, Any]:
    """The causal profile's plan contract (#934), in its validation form."""
    schema: dict[str, Any] = CausalPlan.model_json_schema(by_alias=True, mode="validation")
    return schema


def write_causal_plan_schema(destination: Path) -> Path:
    return write_schema(causal_plan_schema(), destination)


def causal_checkpoint_schema() -> dict[str, Any]:
    """The causal loop's checkpoint contract (#934 PR 3c-1), in its validation form."""
    from acessilia_core.execution.causal_checkpoint import CausalCheckpoint

    document: dict[str, Any] = CausalCheckpoint.model_json_schema(by_alias=True, mode="validation")
    return document


def write_causal_checkpoint_schema(destination: Path) -> Path:
    return write_schema(causal_checkpoint_schema(), destination)
