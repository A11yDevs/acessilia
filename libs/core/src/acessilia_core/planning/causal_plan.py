"""The causal profile's plan: its contract, reading and independent validation (#934 PR 3a).

A :class:`CausalPlan` is the contract of a plan for a composed domain
(ADR-0037, ADR-0038). ``NominalPlan`` stays the contract of the 2.4 profile,
so neither parser nor validator carries the other profile's strategy.

Each step names an action, the manifest elements it transforms and the
capability it calls (``capability@version``, or ``null`` for a symbolic
action), taken from ``ComposedDomain.bindings``, never from the action's name.
:func:`validate_causal_plan` replays the plan from the problem's text, apart
from the search that found it.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from acessilia_core.hashing import json_sha256
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.planning.causal_formulas import CausalProblem
from acessilia_core.planning.causal_pddl import (
    CausalAction,
    CausalDomain,
    CausalPddlError,
    CausalTask,
    apply,
    holds,
    read_domain,
    read_problem,
)

CAUSAL_PLAN_SCHEMA_VERSION: Literal["1.0.0"] = "1.0.0"
CAUSAL_PLAN_SCHEMA_ID = "urn:a11y-devs:schema:causal-plan:1.0.0"
PROFILE: Literal["causal"] = "causal"
PROFILE_VERSION: Literal[1] = 1

_SHA256 = r"^[a-f0-9]{64}$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FragmentIdentity(_Strict):
    """One fragment of the composed domain (``FragmentRef``)."""

    kind: Literal["capability", "core"]
    owner: str = Field(min_length=1)
    version: int = Field(ge=1)
    revision: int = Field(ge=1)
    sha256: str = Field(pattern=_SHA256)


class CausalDomainIdentity(_Strict):
    name: str = Field(min_length=1)
    sha256: str = Field(pattern=_SHA256)
    fragments: list[FragmentIdentity] = Field(min_length=1)


class CausalStep(_Strict):
    index: int = Field(ge=0)
    action: str = Field(min_length=1)
    #: The manifest element ids the action's parameters are bound to.
    arguments: list[str]
    #: ``capability@version``, or ``None`` for a symbolic action.
    binding: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9._-]*@[1-9][0-9]*$")
    expected_cost: int = Field(ge=0)


class CausalPlan(_Strict):
    schema_ref: str = Field(default=CAUSAL_PLAN_SCHEMA_ID, alias="$schema")
    schema_version: Literal["1.0.0"] = CAUSAL_PLAN_SCHEMA_VERSION
    plan_id: str = Field(min_length=1)
    generated_at: datetime
    profile: Literal["causal"] = PROFILE
    profile_version: Literal[1] = PROFILE_VERSION
    manifest_id: str = Field(min_length=1)
    manifest_revision: int = Field(ge=1)
    manifest_sha256: str = Field(pattern=_SHA256)
    domain: CausalDomainIdentity
    #: The digest of the capability refs the domain was composed for.
    snapshot_sha256: str = Field(pattern=_SHA256)
    problem_name: str = Field(min_length=1)
    problem_sha256: str = Field(pattern=_SHA256)
    planner: str = Field(min_length=1)
    metric: Literal["minimize-total-cost"] = "minimize-total-cost"
    expected_total_cost: int = Field(ge=0)
    steps: list[CausalStep]

    @model_validator(mode="after")
    def _consistent(self) -> CausalPlan:
        if [step.index for step in self.steps] != list(range(len(self.steps))):
            raise ValueError("plan step indices must be consecutive from 0")
        calculated = sum(step.expected_cost for step in self.steps)
        if calculated != self.expected_total_cost:
            raise ValueError(f"expected_total_cost is {self.expected_total_cost}, the steps add up to {calculated}")
        return self

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        json_schema_extra={
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": CAUSAL_PLAN_SCHEMA_ID,
            "title": "CausalPlan",
            "description": (
                "A plan of the causal planning profile (ADR-0037): actions of a composed domain "
                "(ADR-0038), the manifest elements they transform and the capability each calls."
            ),
        },
    )


class CausalPlanError(ValueError):
    """A plan that does not solve its problem, or planner output that is not a plan."""


_PLAN_LINE = re.compile(r"^\(([^()]+)\)$")


def parse_causal_plan(text: str, problem: CausalProblem) -> list[CausalStep]:
    """The steps of Fast Downward's plan ``text`` for ``problem``.

    Symbols become manifest element ids and each action gets its binding from
    the composition. An unknown action or object, or a wrong arity, is an
    error, never a skipped line.
    """
    domain = read_domain(problem.domain.text)
    steps: list[CausalStep] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        match = _PLAN_LINE.match(line)
        if not match:
            raise CausalPlanError(f"not a plan step: {line!r}")
        name, *symbols = match.group(1).lower().split()
        action = domain.actions.get(name)
        if action is None or name not in problem.domain.bindings:
            raise CausalPlanError(f"the plan uses an action the domain does not compose: {name}")
        if len(symbols) != len(action.parameters):
            raise CausalPlanError(f"{name} takes {len(action.parameters)} arguments, got {len(symbols)}")
        unknown = [symbol for symbol in symbols if symbol not in problem.objects]
        if unknown:
            raise CausalPlanError(f"the plan names objects the problem does not declare: {unknown}")
        binding = problem.domain.bindings[name]
        steps.append(
            CausalStep(
                index=len(steps),
                action=name,
                arguments=[problem.objects[symbol] for symbol in symbols],
                binding=binding.ref if binding else None,
                expected_cost=action.cost,
            )
        )
    return steps


def build_causal_plan(
    manifest: ProcessingManifest, problem: CausalProblem, *, planner: str, steps: list[CausalStep]
) -> CausalPlan:
    """The plan of ``steps`` for ``problem``, with the identity ADR-0037 requires."""
    seed = f"{manifest.manifest_id}:{manifest.revision}:{problem.sha256}:{problem.snapshot_sha256}:{planner}"
    return CausalPlan(
        plan_id=f"causal-plan-{hashlib.sha256(seed.encode()).hexdigest()[:16]}",
        generated_at=datetime.now(timezone.utc),
        manifest_id=manifest.manifest_id,
        manifest_revision=manifest.revision,
        manifest_sha256=json_sha256(manifest.model_dump(mode="json", by_alias=True)),
        domain=_domain_identity(problem),
        snapshot_sha256=problem.snapshot_sha256,
        problem_name=read_problem(problem.text, read_domain(problem.domain.text)).name,
        problem_sha256=problem.sha256,
        planner=planner,
        expected_total_cost=sum(step.expected_cost for step in steps),
        steps=steps,
    )


def _domain_identity(problem: CausalProblem) -> CausalDomainIdentity:
    return CausalDomainIdentity(
        name=problem.domain.name,
        sha256=problem.domain.sha256,
        fragments=[
            FragmentIdentity.model_validate(
                {"kind": ref.kind, "owner": ref.owner, "version": ref.version, "revision": ref.revision,
                 "sha256": ref.sha256}
            )
            for ref in problem.domain.fragments
        ],
    )


def validate_causal_plan(plan: CausalPlan, problem: CausalProblem) -> None:
    """Check ``plan`` against ``problem`` apart from the search that found it.

    The identity must be the problem's (problem, composed domain, fragments,
    snapshot). Then the plan is replayed from the problem's initial state, as
    read from its text: each step's binding and argument types, its
    preconditions, its effects and its cost, and at the end the goal and the
    total cost. Raises :class:`CausalPlanError` on the first violation.
    """
    _check_identity(plan, problem)
    try:
        domain = read_domain(problem.domain.text)
        task = read_problem(problem.text, domain)
    except CausalPddlError as exc:
        raise CausalPlanError(f"the problem is outside the supported subset: {exc}") from exc
    symbols = {element_id: symbol for symbol, element_id in problem.objects.items()}
    state = task.init
    for step in plan.steps:
        action = _step_action(step, domain, problem)
        binding = _step_arguments(step, action, domain, task, symbols)
        if not holds(action.precondition, binding, state):
            raise CausalPlanError(f"step {step.index}: the precondition of {step.action} does not hold")
        if step.expected_cost != action.cost:
            raise CausalPlanError(f"step {step.index}: {step.action} costs {action.cost}, not {step.expected_cost}")
        state = apply(action.effect, binding, state)
    if not holds(task.goal, {}, state):
        raise CausalPlanError("the plan does not reach the goal")


def _check_identity(plan: CausalPlan, problem: CausalProblem) -> None:
    if plan.problem_sha256 != problem.sha256:
        raise CausalPlanError("the plan is for another problem")
    if plan.snapshot_sha256 != problem.snapshot_sha256:
        raise CausalPlanError("the plan is for another catalogue snapshot")
    if plan.domain != _domain_identity(problem):
        raise CausalPlanError("the plan is for another composed domain or other fragments")


def _step_action(step: CausalStep, domain: CausalDomain, problem: CausalProblem) -> CausalAction:
    """The step's action, once its binding is the composition's."""
    action = domain.actions.get(step.action)
    if action is None or step.action not in problem.domain.bindings:
        raise CausalPlanError(f"step {step.index}: {step.action} is not an action of the composed domain")
    bound = problem.domain.bindings[step.action]
    expected = bound.ref if bound else None
    if step.binding != expected:
        raise CausalPlanError(f"step {step.index}: {step.action} is bound to {expected}, not {step.binding}")
    return action


def _step_arguments(
    step: CausalStep, action: CausalAction, domain: CausalDomain, task: CausalTask, symbols: dict[str, str]
) -> dict[str, str]:
    """The step's parameters bound to the problem's objects, once their types match."""
    if len(step.arguments) != len(action.parameters):
        raise CausalPlanError(f"step {step.index}: {step.action} takes {len(action.parameters)} arguments")
    binding: dict[str, str] = {}
    for (variable, kind), element_id in zip(action.parameters, step.arguments, strict=True):
        symbol = symbols.get(element_id)
        if symbol is None or not domain.is_a(task.objects.get(symbol, ""), kind):
            raise CausalPlanError(f"step {step.index}: {element_id!r} is not a {kind} of the problem")
        binding[variable] = symbol
    return binding
