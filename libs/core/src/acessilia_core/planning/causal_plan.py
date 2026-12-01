"""The causal profile's plan: its contract, reading and independent validation (#934 PR 3a).

A :class:`CausalPlan` is the contract of a plan for a composed domain
(ADR-0037, ADR-0038). ``NominalPlan`` stays the contract of the 2.4 profile,
so neither parser nor validator carries the other profile's strategy.

Each step names an action, the manifest elements it transforms and the
capability it calls (``capability@version``, or ``null`` for a symbolic
action), taken from ``ComposedDomain.bindings``, never from the action's name.

Identity. ``plan_sha256`` is the digest of the concrete plan: the profile, the
manifest, the composed domain and its fragments, the snapshot, the problem,
the planner configuration and the steps, without the volatile
``generated_at``. Two plans differ in it whenever any of these differ,
including two valid orders of the same actions; ``plan_id`` is its short form.
The planner configuration is provenance: it is covered by the digest, and
not compared with an expected configuration.

:func:`validate_causal_plan` is the trust boundary the executor will rely on
(#934 PR 3b): it checks every invariant again, whatever built the plan
object, and replays the plan from the problem's text, apart from the search
that found it.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from acessilia_core.hashing import json_sha256
from acessilia_core.planning.causal_formulas import CausalProblem
from acessilia_core.planning.causal_pddl import (
    CausalAction,
    CausalDomain,
    CausalPddlError,
    CausalTask,
    apply,
    holds as _holds,
    read_domain,
    read_problem,
)
from acessilia_core.planning.fragments import ComposedDomain
from acessilia_core.planning.profiles import CAUSAL_PROFILE

CAUSAL_PLAN_SCHEMA_VERSION: Literal["1.0.0"] = "1.0.0"
CAUSAL_PLAN_SCHEMA_ID: Literal["urn:a11y-devs:schema:causal-plan:1.0.0"] = "urn:a11y-devs:schema:causal-plan:1.0.0"
PROFILE: Literal["causal"] = "causal"
PROFILE_VERSION: Literal[1] = 1

_SHA256 = r"^[a-f0-9]{64}$"
#: Fields outside the plan digest: the digest itself, its short form, and the
#: time the plan was written.
_UNDIGESTED = frozenset({"plan_id", "plan_sha256", "generated_at"})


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
    #: ``capability@version``, or ``null`` for a symbolic action; always stated.
    binding: str | None = Field(pattern=r"^[a-z][a-z0-9._-]*@[1-9][0-9]*$")
    expected_cost: int = Field(ge=0)


class CausalPlan(_Strict):
    schema_ref: Literal["urn:a11y-devs:schema:causal-plan:1.0.0"] = Field(
        default=CAUSAL_PLAN_SCHEMA_ID, alias="$schema"
    )
    schema_version: Literal["1.0.0"] = CAUSAL_PLAN_SCHEMA_VERSION
    #: The short form of ``plan_sha256``.
    plan_id: str = Field(pattern=r"^causal-plan-[a-f0-9]{16}$")
    #: The digest of the concrete plan (see the module docstring).
    plan_sha256: str = Field(pattern=_SHA256)
    generated_at: datetime
    profile: Literal["causal"] = PROFILE
    profile_version: Literal[1] = PROFILE_VERSION
    manifest_id: str = Field(min_length=1)
    manifest_revision: int = Field(ge=1)
    manifest_sha256: str = Field(pattern=_SHA256)
    domain: CausalDomainIdentity
    #: The digest of every capability ref the catalogue snapshot offered.
    snapshot_sha256: str = Field(pattern=_SHA256)
    problem_name: str = Field(min_length=1)
    problem_sha256: str = Field(pattern=_SHA256)
    planner: str = Field(min_length=1)
    metric: Literal["minimize-total-cost"] = "minimize-total-cost"
    expected_total_cost: int = Field(ge=0)
    steps: list[CausalStep]

    @model_validator(mode="after")
    def _consistent(self) -> CausalPlan:
        _check_steps(self)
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


def _check_steps(plan: CausalPlan) -> None:
    if [step.index for step in plan.steps] != list(range(len(plan.steps))):
        raise CausalPlanError("plan step indices must be consecutive from 0")
    calculated = sum(step.expected_cost for step in plan.steps)
    if calculated != plan.expected_total_cost:
        raise CausalPlanError(f"expected_total_cost is {plan.expected_total_cost}, the steps add up to {calculated}")


def plan_digest(payload: dict[str, Any]) -> str:
    """The digest of a plan payload (JSON mode, by alias), without the undigested fields."""
    return json_sha256({key: value for key, value in payload.items() if key not in _UNDIGESTED})


_PLAN_LINE = re.compile(r"^\(([^()]+)\)$")


def parse_causal_plan(text: str, problem: CausalProblem) -> list[CausalStep]:
    """The steps of Fast Downward's plan ``text`` for ``problem``.

    Symbols become manifest element ids and each action gets its binding from
    the composition. An unknown action or object, or a wrong arity, is an
    error, never a skipped line.
    """
    try:
        domain = read_domain(problem.domain.text)
    except CausalPddlError as exc:
        raise CausalPlanError(f"the composed domain is outside the supported subset: {exc}") from exc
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


def build_causal_plan(problem: CausalProblem, *, planner: str, steps: list[CausalStep]) -> CausalPlan:
    """The plan of ``steps`` for ``problem``, with the identity ADR-0037 requires.

    The manifest identity is the problem's, so a plan cannot name a manifest
    other than the one its problem was projected from.
    """
    payload: dict[str, Any] = {
        "$schema": CAUSAL_PLAN_SCHEMA_ID,
        "schema_version": CAUSAL_PLAN_SCHEMA_VERSION,
        "profile": PROFILE,
        "profile_version": PROFILE_VERSION,
        "manifest_id": problem.manifest_id,
        "manifest_revision": problem.manifest_revision,
        "manifest_sha256": problem.manifest_sha256,
        "domain": _domain_identity(problem).model_dump(mode="json"),
        "snapshot_sha256": problem.snapshot_sha256,
        "problem_name": _read(problem)[1].name,
        "problem_sha256": problem.sha256,
        "planner": planner,
        "metric": "minimize-total-cost",
        "expected_total_cost": sum(step.expected_cost for step in steps),
        "steps": [step.model_dump(mode="json") for step in steps],
    }
    digest = plan_digest(payload)
    return CausalPlan.model_validate(
        {**payload, "plan_id": f"causal-plan-{digest[:16]}", "plan_sha256": digest,
         "generated_at": datetime.now(timezone.utc)}
    )


def _domain_identity(problem: CausalProblem) -> CausalDomainIdentity:
    return domain_identity(problem.domain)


def domain_identity(domain: ComposedDomain) -> CausalDomainIdentity:
    """The identity of a composed domain: its name and digest, and every fragment reference."""
    return CausalDomainIdentity(
        name=domain.name,
        sha256=domain.sha256,
        fragments=[
            FragmentIdentity.model_validate(
                {"kind": ref.kind, "owner": ref.owner, "version": ref.version, "revision": ref.revision,
                 "sha256": ref.sha256}
            )
            for ref in domain.fragments
        ],
    )


def _read(problem: CausalProblem) -> tuple[CausalDomain, CausalTask]:
    """The domain and task of ``problem``, once its texts match their digests."""
    if hashlib.sha256(problem.domain.text.encode("utf-8")).hexdigest() != problem.domain.sha256:
        raise CausalPlanError("the composed domain text does not match its digest")
    if hashlib.sha256(problem.text.encode("utf-8")).hexdigest() != problem.sha256:
        raise CausalPlanError("the problem text does not match its digest")
    try:
        domain = read_domain(problem.domain.text)
        return domain, read_problem(problem.text, domain)
    except CausalPddlError as exc:
        raise CausalPlanError(f"the problem is outside the supported subset: {exc}") from exc


def validate_causal_plan(plan: CausalPlan, problem: CausalProblem) -> None:
    """Check ``plan`` against ``problem`` apart from the search that found it.

    It checks again, whatever built ``plan`` (``model_copy`` skips the
    model's validators): the contract fields, the indices and total, the plan
    digest, and the identity, which must be the problem's (manifest, problem
    name and text, composed domain and fragments, snapshot). Then it replays
    the plan from the problem's initial state, as read from its text: each
    step's binding and argument types, its preconditions, its effects and its
    cost, and at the end the goal and the total cost. Raises
    :class:`CausalPlanError` on the first violation.
    """
    domain, task = _read(problem)
    _check_contract(plan)
    _check_identity(plan, problem, task)
    symbols = {element_id: symbol for symbol, element_id in problem.objects.items()}
    state, total = task.init, 0
    for step in plan.steps:
        action = _step_action(step, domain, problem)
        binding = _step_arguments(step, action, domain, task, symbols)
        if not _holds(action.precondition, binding, state):
            raise CausalPlanError(f"step {step.index}: the precondition of {step.action} does not hold")
        if step.expected_cost != action.cost:
            raise CausalPlanError(f"step {step.index}: {step.action} costs {action.cost}, not {step.expected_cost}")
        state, total = apply(action.effect, binding, state), total + action.cost
    if not task.goal <= state:
        raise CausalPlanError("the plan does not reach the goal")
    if total != plan.expected_total_cost:
        raise CausalPlanError(f"the plan costs {total}, not {plan.expected_total_cost}")


def _check_contract(plan: CausalPlan) -> None:
    if (plan.schema_ref, plan.schema_version) != (CAUSAL_PLAN_SCHEMA_ID, CAUSAL_PLAN_SCHEMA_VERSION):
        raise CausalPlanError(f"not a {CAUSAL_PLAN_SCHEMA_ID} plan")
    if (plan.profile, str(plan.profile_version)) != (CAUSAL_PROFILE.name, CAUSAL_PROFILE.version):
        raise CausalPlanError(f"the plan is for profile {plan.profile}@{plan.profile_version}, "
                              f"not {CAUSAL_PROFILE.key}")
    _check_steps(plan)
    digest = plan_digest(plan.model_dump(mode="json", by_alias=True))
    if plan.plan_sha256 != digest or plan.plan_id != f"causal-plan-{digest[:16]}":
        raise CausalPlanError("the plan does not match its digest")


def _check_identity(plan: CausalPlan, problem: CausalProblem, task: CausalTask) -> None:
    expected = {
        "manifest": (problem.manifest_id, problem.manifest_revision, problem.manifest_sha256),
        "problem": (task.name, problem.sha256),
        "catalogue snapshot": problem.snapshot_sha256,
        "composed domain or fragments": _domain_identity(problem),
    }
    found = {
        "manifest": (plan.manifest_id, plan.manifest_revision, plan.manifest_sha256),
        "problem": (plan.problem_name, plan.problem_sha256),
        "catalogue snapshot": plan.snapshot_sha256,
        "composed domain or fragments": plan.domain,
    }
    for what, value in expected.items():
        if found[what] != value:
            raise CausalPlanError(f"the plan is for another {what}")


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
        if symbol is None or symbol not in task.objects:
            raise CausalPlanError(f"step {step.index}: {element_id!r} is not an object of the problem")
        if not domain.is_a(task.objects[symbol], kind):
            raise CausalPlanError(f"step {step.index}: {element_id!r} is a {task.objects[symbol]}, not a {kind}")
        binding[variable] = symbol
    return binding
