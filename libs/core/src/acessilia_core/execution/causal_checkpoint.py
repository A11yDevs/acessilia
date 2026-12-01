"""Checkpoints of the causal closed loop: identity, contents and the resume decision (#934 PR 3c-1).

ADR-0037, "Profiles, checkpoints and migration": the identity of a checkpoint
is the profile and its version, the digest of the composed domain and its
fragments, the digest of the capability catalogue and of the bindings, and
the checkpoint schema version. Here it also holds the job's policy and
bounds, since a resumed job must keep the ones its budgets were spent under.

The resume decision (:func:`decide_resume`):

- **fresh**: no checkpoint;
- **resumed**: the same identity. Everything is kept: the observed manifest,
  the budgets, the withdrawn capabilities, the confirmed deliveries, the
  history and the rounds used;
- **migrated**: the same profile and checkpoint schema under another
  identity (catalogue, bindings, fragments, policy or bounds changed). The
  observed manifest (its accepted results), the history, the failure counts,
  the capabilities withdrawn for exhausted failures, the calls and the rounds
  used are kept. Withdrawals for unavailability or a missing handler belong
  to the old catalogue and registry, and deliveries to the old domain: they
  are dropped;
- otherwise (another profile, an unknown schema, an unreadable payload) the
  explicit ``incompatible`` policy applies: ``reject`` (the default) raises
  :class:`CausalCheckpointRejected`; ``restart`` starts from the caller's
  manifest and records why. Restarting discards paid work, so it is never
  implicit.

No effect is applied twice: a resumed or migrated job never continues inside
a plan, it plans again from the observed manifest. A step that was running
when the job stopped is reconciled by observation: its result is a fact (and
is not redone) or it is not (and is planned again). A handler interrupted
before its step was journaled may be called again; its result is written
once.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from acessilia_core.execution.causal_actions import CausalActionRegistry
from acessilia_core.execution.causal_executor import CausalStepResult, Delivery
from acessilia_core.hashing import json_sha256
from acessilia_core.planning.causal_formulas import compose_pilot_domain, refs_digest
from acessilia_core.planning.causal_plan import FragmentIdentity, domain_identity
from acessilia_core.planning.profiles import CAUSAL_PROFILE

CHECKPOINT_SCHEMA_ID: Literal["urn:a11y-devs:schema:causal-checkpoint:1.0.0"] = (
    "urn:a11y-devs:schema:causal-checkpoint:1.0.0"
)
IncompatiblePolicy = Literal["reject", "restart"]
ResumeKind = Literal["fresh", "resumed", "migrated", "restarted"]
#: Withdrawals a migration keeps: they come from the job's own failures.
KEPT_ON_MIGRATION = frozenset({"failures-exhausted"})
_SHA256 = r"^[a-f0-9]{64}$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CausalJobIdentity(_Strict):
    """What a causal job's checkpoint is valid for (ADR-0037)."""

    profile: str = Field(min_length=1)
    checkpoint_schema: Literal["urn:a11y-devs:schema:causal-checkpoint:1.0.0"] = CHECKPOINT_SCHEMA_ID
    #: The domain composed under the catalogue the job asked for.
    domain_sha256: str = Field(pattern=_SHA256)
    fragments: list[FragmentIdentity]
    #: The capability refs the catalogue snapshot offered.
    catalogue_sha256: str = Field(pattern=_SHA256)
    #: The capability refs the job has handlers for.
    bindings_sha256: str = Field(pattern=_SHA256)
    allow_degraded_delivery: bool
    max_replans: int = Field(ge=0)
    failure_budget: int = Field(ge=1)

    def digest(self) -> str:
        return json_sha256(self.model_dump(mode="json"))


class StepRecord(_Strict):
    """A journaled step (``CausalStepResult``)."""

    plan_sha256: str
    index: int = Field(ge=0)
    action: str
    arguments: list[str]
    binding: str | None
    status: str
    started_at: datetime
    completed_at: datetime
    message: str = ""
    called: bool = False
    observed: dict[str, list[str]] = Field(default_factory=dict)

    @classmethod
    def of(cls, step: CausalStepResult) -> StepRecord:
        return cls(
            plan_sha256=step.plan_sha256, index=step.index, action=step.action, arguments=list(step.arguments),
            binding=step.binding, status=step.status, started_at=step.started_at,
            completed_at=step.completed_at, message=step.message, called=step.called,
            observed={element_id: list(facts) for element_id, facts in step.observed},
        )


class RoundRecord(_Strict):
    """One round of the loop, as the history keeps it."""

    offered: list[str]
    planning_outcome: str
    plan_sha256: str | None = None
    execution_outcome: str | None = None
    refused: str = ""
    steps: list[StepRecord] = Field(default_factory=list)


class DeliveryRecord(_Strict):
    action: str
    revision: str


class CausalCheckpoint(_Strict):
    schema_ref: Literal["urn:a11y-devs:schema:causal-checkpoint:1.0.0"] = Field(
        default=CHECKPOINT_SCHEMA_ID, alias="$schema"
    )
    identity: CausalJobIdentity
    identity_sha256: str = Field(pattern=_SHA256)
    #: The last observed manifest (``ProcessingManifest`` JSON).
    manifest: dict[str, Any]
    withdrawn: dict[str, str] = Field(default_factory=dict)
    failures: dict[str, int] = Field(default_factory=dict)
    calls: dict[str, int] = Field(default_factory=dict)
    deliveries: dict[str, DeliveryRecord] = Field(default_factory=dict)
    rounds_used: int = Field(default=0, ge=0)
    history: list[RoundRecord] = Field(default_factory=list)

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        json_schema_extra={
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": CHECKPOINT_SCHEMA_ID,
            "title": "CausalCheckpoint",
            "description": (
                "The checkpoint of a causal planning job (ADR-0037): its identity, the last observed "
                "manifest, the budgets, the withdrawn capabilities, the confirmed deliveries and the history."
            ),
        },
    )

    def restored_deliveries(self) -> dict[str, Delivery]:
        return {element_id: Delivery(record.action, record.revision) for element_id, record in self.deliveries.items()}


class CausalCheckpointStore(Protocol):
    """Where one job's causal checkpoint lives."""

    def load(self) -> Mapping[str, Any] | None:
        """The saved payload, or ``None``."""
        raise NotImplementedError

    def save(self, payload: dict[str, Any]) -> None:
        """Replace the saved payload."""
        raise NotImplementedError


class CausalCheckpointRejected(RuntimeError):
    """A checkpoint the job cannot reuse safely, under the ``reject`` policy."""


@dataclass(frozen=True)
class ResumeDecision:
    kind: ResumeKind
    reason: str = ""


def causal_job_identity(
    *,
    offered: Iterable[str],
    registry: CausalActionRegistry,
    allow_degraded_delivery: bool,
    max_replans: int,
    failure_budget: int,
) -> CausalJobIdentity:
    """The identity of a causal job asked for ``offered`` with ``registry``'s handlers."""
    requested = frozenset(offered)
    domain = domain_identity(compose_pilot_domain(requested))
    return CausalJobIdentity(
        profile=CAUSAL_PROFILE.key,
        domain_sha256=domain.sha256,
        fragments=domain.fragments,
        catalogue_sha256=refs_digest(requested),
        bindings_sha256=refs_digest(registry.refs()),
        allow_degraded_delivery=allow_degraded_delivery,
        max_replans=max_replans,
        failure_budget=failure_budget,
    )


def decide_resume(
    payload: Mapping[str, Any] | None,
    identity: CausalJobIdentity,
    *,
    incompatible: IncompatiblePolicy = "reject",
) -> tuple[ResumeDecision, CausalCheckpoint | None]:
    """How a job with ``identity`` reuses ``payload``, and the checkpoint it keeps (see the module docstring)."""
    if payload is None:
        return ResumeDecision("fresh"), None
    checkpoint, reason = _read(payload, identity)
    if checkpoint is None:
        if incompatible == "reject":
            raise CausalCheckpointRejected(f"the causal checkpoint cannot be reused: {reason}")
        return ResumeDecision("restarted", reason), None
    if checkpoint.identity_sha256 == identity.digest():
        return ResumeDecision("resumed"), checkpoint
    changed = sorted(
        field for field in CausalJobIdentity.model_fields
        if getattr(checkpoint.identity, field) != getattr(identity, field)
    )
    migrated = checkpoint.model_copy(update={
        "withdrawn": {ref: why for ref, why in checkpoint.withdrawn.items() if why in KEPT_ON_MIGRATION},
        "deliveries": {},
    })
    return ResumeDecision("migrated", f"the job's {', '.join(changed)} changed"), migrated


def _read(payload: Mapping[str, Any], identity: CausalJobIdentity) -> tuple[CausalCheckpoint | None, str]:
    """The checkpoint in ``payload`` when the job's profile and schema can reuse it, or why not."""
    schema = payload.get("$schema")
    if schema != CHECKPOINT_SCHEMA_ID:
        return None, f"unknown checkpoint schema {schema!r}"
    stored = payload.get("identity")
    profile = stored.get("profile") if isinstance(stored, Mapping) else None
    if profile != identity.profile:
        return None, f"it was written for profile {profile!r}, not {identity.profile}"
    try:
        checkpoint = CausalCheckpoint.model_validate(payload)
    except ValidationError as exc:
        return None, f"unreadable checkpoint ({exc.error_count()} errors)"
    if checkpoint.identity_sha256 != checkpoint.identity.digest():
        return None, "its identity does not match its digest"
    return checkpoint, ""
