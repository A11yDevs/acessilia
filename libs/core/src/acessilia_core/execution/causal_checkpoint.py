"""Checkpoints of the causal closed loop: scope, identity, contents and the resume decision (#934 PR 3c-1).

ADR-0037, "Profiles, checkpoints and migration": the identity of a checkpoint
is the profile and its version, the digest of the composed domain and its
fragments, the digest of the capability catalogue and of the bindings, and
the checkpoint schema version. Here it also holds the job's policy and
bounds, since a resumed job must keep the ones its budgets were spent under.

A checkpoint belongs to one document: its **scope** is the manifest id, the
source document id and the source digest. A checkpoint of another document,
or one older than the manifest the caller hands in, is never adopted.

The resume decision (:func:`decide_resume`):

- **fresh**: no checkpoint;
- **resumed**: the same scope and identity. Everything is kept, the terminal
  outcome included: a finished job resumed under the same identity returns
  its outcome without planning again;
- **migrated**: the same scope, profile and schema under another identity.
  The observed manifest (its accepted results), the history, the failure
  counts, the capabilities withdrawn for exhausted failures, the calls and
  the interrupted calls are kept, and the migration is recorded. When the
  domain changed (catalogue, bindings or fragments), withdrawals for
  unavailability or a missing handler, and the deliveries, belong to the old
  domain and are dropped. When only the policy or the bounds changed they
  are kept, except degraded deliveries, or routings to review, once the
  policy forbids them, and every delivery once the strict evidence mode is
  turned on (#1053). The new
  failure budget applies to the restored counts. A terminal outcome is
  cleared: the new identity may do better;
- otherwise (another document, a newer manifest, another profile, an unknown
  schema, an unreadable or corrupted payload, an invalid manifest) the
  explicit ``incompatible`` policy applies: ``reject`` (the default) raises
  :class:`CausalCheckpointRejected`; ``restart`` starts from the caller's
  manifest and records why (the decision kind is ``restarted``). Restarting
  discards paid work, so it is never implicit. A checkpoint that fails its
  integrity checks (an unreadable or corrupted payload, an identity that
  does not match its digest) may have its own policy, ``corrupted``, which
  is the ``incompatible`` one unless stated: a caller may restart on a sound
  checkpoint that is not for this job, and keep a corrupted one for
  diagnosis (the runtime does, #1063).

The policy applies to a payload the store returns. A store that raises on
``load`` (a checkpoint it cannot trust, an envelope it did not write, an I/O
error) is not a decision: the error propagates under either policy, as an
untrusted 2.4 checkpoint fails its job, because the loop cannot tell a
corrupted checkpoint from a transient failure and must not discard paid work
on the latter. Recovering such a job is the runtime's decision (#1012): it
fails, or an operator rolls the checkpoint back (``CausalCheckpointStore.remove``).

Integrity. ``content_sha256`` covers the whole payload, so a corrupted or
partially written checkpoint is detected. It is not an authentication: the
store is trusted not to be forged (the adapter of #934 PR 3c-3b,
``causal_checkpoint_store``, is responsible for its atomicity and isolation,
#1040).

No effect is applied twice, within what the loop persists: a resumed or
migrated job never continues inside a plan, it plans again from the observed
manifest, with the confirmed deliveries as facts. Before calling a handler,
the loop saves a **pending** call (a stable operation id from the job, the
binding, the elements and their content revisions). A job that stopped
between that call and the journal of its step finds it pending: the call is
counted and recorded as **interrupted**, its unsaved result is lost, and it
is planned again. The remote side of such a call is not reconciled; that
needs idempotent capabilities and is a gate of the runtime wiring (#1012,
#1040).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, ValidationError

from acessilia_core.execution.causal_actions import CausalActionRegistry
from acessilia_core.execution.causal_executor import (
    CausalStepResult,
    Delivery,
    ExecutionOutcome,
    StepStatus,
)
from acessilia_core.hashing import json_sha256
from acessilia_core.manifest.contracts import (
    ManifestContractError,
    ManifestOrigin,
    read_planning_manifest,
    require_same_contract,
)
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.planning.causal_engine import CausalOutcome
from acessilia_core.planning.causal_formulas import compose_pilot_domain, refs_digest
from acessilia_core.planning.causal_plan import FragmentIdentity, domain_identity
from acessilia_core.planning.profiles import CAUSAL_PROFILE

CHECKPOINT_SCHEMA_ID: Literal["urn:a11y-devs:schema:causal-checkpoint:1.2.0"] = (
    "urn:a11y-devs:schema:causal-checkpoint:1.2.0"
)
IncompatiblePolicy = Literal["reject", "restart"]
ResumeKind = Literal["fresh", "resumed", "migrated", "restarted"]
LoopOutcome = Literal[
    "completed", "unsolvable", "search-incomplete", "resource-limit", "invalid-plan", "error", "replan-limit"
]
#: Withdrawals every migration keeps: they come from the job's own failures.
KEPT_ON_MIGRATION = frozenset({"failures-exhausted"})
#: The identity fields that describe the domain; the others are policy and bounds.
DOMAIN_FIELDS = frozenset({"domain_sha256", "fragments", "catalogue_sha256", "bindings_sha256"})
DEGRADED_DELIVERY = "deliver-formula-degraded"
REVIEW_ROUTE = "route-formula-to-review"
_SHA256 = r"^[a-f0-9]{64}$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class JobScope(_Strict):
    """The document a checkpoint belongs to."""

    manifest_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    source_sha256: str = Field(pattern=_SHA256)

    @classmethod
    def of(cls, manifest: ProcessingManifest) -> JobScope:
        return cls(manifest_id=manifest.manifest_id, document_id=manifest.source.document_id,
                   source_sha256=manifest.source.sha256)


class CausalJobIdentity(_Strict):
    """What a causal job's checkpoint is valid for (ADR-0037)."""

    profile: str = Field(min_length=1)
    checkpoint_schema: Literal["urn:a11y-devs:schema:causal-checkpoint:1.2.0"] = CHECKPOINT_SCHEMA_ID
    #: The domain the job plans in: composed for the requested refs it has handlers for.
    domain_sha256: str = Field(pattern=_SHA256)
    fragments: list[FragmentIdentity]
    #: The capability refs the catalogue snapshot offered.
    catalogue_sha256: str = Field(pattern=_SHA256)
    #: The capability refs the job has handlers for.
    bindings_sha256: str = Field(pattern=_SHA256)
    allow_degraded_delivery: bool
    #: The evidence mode the job projects under (#1053, ``causal_formulas.strict_evidence``).
    strict_evidence: bool = False
    #: Whether a plan may route a formula with no route left to human review (#1012).
    review_allowed: bool = False
    max_replans: int = Field(ge=0)
    failure_budget: int = Field(ge=1)

    def digest(self) -> str:
        return json_sha256(self.model_dump(mode="json"))


class StepRecord(_Strict):
    """A journaled step (``CausalStepResult``)."""

    plan_sha256: str
    index: NonNegativeInt
    action: str
    arguments: list[str]
    binding: str | None
    status: StepStatus
    started_at: datetime
    completed_at: datetime
    message: str
    called: bool
    observed: dict[str, list[str]]
    #: Whether the loop charged the capability's failure budget for this step:
    #: a failure, an unobserved effect, or a repeated decline. ``status`` stays
    #: what the executor observed.
    charged: bool = False

    @classmethod
    def of(cls, step: CausalStepResult, *, charged: bool = False) -> StepRecord:
        return cls(
            plan_sha256=step.plan_sha256, index=step.index, action=step.action, arguments=list(step.arguments),
            binding=step.binding, status=step.status, started_at=step.started_at,
            completed_at=step.completed_at, message=step.message, called=step.called,
            observed={element_id: list(facts) for element_id, facts in step.observed},
            charged=charged,
        )


class RoundRecord(_Strict):
    """One round of the loop, as the history keeps it."""

    offered: list[str]
    planning_outcome: CausalOutcome
    plan_sha256: str | None = None
    execution_outcome: ExecutionOutcome | None = None
    refused: str = ""
    steps: list[StepRecord] = Field(default_factory=list)


class DeliveryRecord(_Strict):
    action: str
    revision: str


class PendingCall(_Strict):
    """A handler call saved before it was made, until its step is journaled."""

    operation_id: str = Field(pattern=_SHA256)
    binding: str
    arguments: list[str]
    #: Element id -> its content revision when the call was made.
    revisions: dict[str, str]


class MigrationRecord(_Strict):
    from_identity_sha256: str = Field(pattern=_SHA256)
    to_identity_sha256: str = Field(pattern=_SHA256)
    kind: Literal["domain", "policy"]
    reason: str


class CausalCheckpoint(_Strict):
    schema_ref: Literal["urn:a11y-devs:schema:causal-checkpoint:1.2.0"] = Field(alias="$schema")
    scope: JobScope
    identity: CausalJobIdentity
    identity_sha256: str = Field(pattern=_SHA256)
    #: The digest of every other field: detects a corrupted or partial payload.
    content_sha256: str = Field(pattern=_SHA256)
    #: The last observed manifest (``ProcessingManifest`` JSON), validated on read.
    manifest: dict[str, Any]
    withdrawn: dict[str, str]
    failures: dict[str, NonNegativeInt]
    calls: dict[str, NonNegativeInt]
    deliveries: dict[str, DeliveryRecord]
    #: Every round the job ran. ``max_replans`` counts all but those a free
    #: decline ended (``causal_loop._Loop.counted_rounds``).
    history: list[RoundRecord]
    pending: list[PendingCall]
    interrupted: list[PendingCall]
    migrations: list[MigrationRecord]
    #: Set when the job ended; a resumed job returns it without planning again.
    outcome: LoopOutcome | None
    message: str

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        json_schema_extra={
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": CHECKPOINT_SCHEMA_ID,
            "title": "CausalCheckpoint",
            "description": (
                "The checkpoint of a causal planning job (ADR-0037): the document it belongs to, its "
                "identity, the last observed manifest, the budgets, the withdrawn capabilities, the confirmed "
                "deliveries, the pending and interrupted calls, the history and the terminal outcome."
            ),
        },
    )

    def restored_deliveries(self) -> dict[str, Delivery]:
        return {element_id: Delivery(record.action, record.revision) for element_id, record in self.deliveries.items()}

    def sealed(self) -> CausalCheckpoint:
        """This checkpoint with its content digest computed."""
        return self.model_copy(update={"content_sha256": content_digest(self.model_dump(mode="json", by_alias=True))})


def content_digest(payload: Mapping[str, Any]) -> str:
    """The digest of a checkpoint payload without its own ``content_sha256``."""
    return json_sha256({key: value for key, value in payload.items() if key != "content_sha256"})


class CausalCheckpointStore(Protocol):
    """Where one job's causal checkpoint lives."""

    def load(self) -> Mapping[str, Any] | None:
        """The saved payload, or ``None`` when the job has none.

        Raises when a checkpoint exists but cannot be trusted, or cannot be
        read; the error is never read as "no checkpoint" (see the module
        docstring).
        """

    def save(self, payload: dict[str, Any]) -> None:
        """Replace the saved payload."""
        raise NotImplementedError

    def remove(self) -> None:
        """Drop the saved payload (a rollback to the 2.4 profile); raises when it stays."""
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
    strict_evidence: bool = False,
    review_allowed: bool = False,
) -> CausalJobIdentity:
    """The identity of a causal job asked for ``offered`` with ``registry``'s handlers."""
    requested = frozenset(offered)
    domain = domain_identity(compose_pilot_domain(requested & registry.refs()))
    return CausalJobIdentity(
        profile=CAUSAL_PROFILE.key,
        domain_sha256=domain.sha256,
        fragments=domain.fragments,
        catalogue_sha256=refs_digest(requested),
        bindings_sha256=refs_digest(registry.refs()),
        allow_degraded_delivery=allow_degraded_delivery,
        strict_evidence=strict_evidence,
        review_allowed=review_allowed,
        max_replans=max_replans,
        failure_budget=failure_budget,
    )


def decide_resume(
    payload: Mapping[str, Any] | None,
    identity: CausalJobIdentity,
    manifest: ProcessingManifest,
    *,
    incompatible: IncompatiblePolicy = "reject",
    corrupted: IncompatiblePolicy | None = None,
) -> tuple[ResumeDecision, CausalCheckpoint | None]:
    """How a job with ``identity`` on ``manifest`` reuses ``payload``, and what it keeps (see the module docstring).

    ``corrupted`` is the policy for a checkpoint that fails its integrity
    checks; it is ``incompatible`` unless stated (#1063 review).
    """
    if incompatible not in ("reject", "restart") or corrupted not in ("reject", "restart", None):
        raise ValueError(
            f"the incompatible and corrupted policies are 'reject' or 'restart', got {incompatible!r}, {corrupted!r}"
        )
    if payload is None:
        return ResumeDecision("fresh"), None
    checkpoint, reason, integrity = _read(payload, identity, manifest)
    if checkpoint is None:
        policy = (corrupted or incompatible) if integrity else incompatible
        if policy == "reject":
            raise CausalCheckpointRejected(f"the causal checkpoint cannot be reused: {reason}")
        return ResumeDecision("restarted", reason), None
    if checkpoint.identity_sha256 == identity.digest():
        return ResumeDecision("resumed"), checkpoint
    return _migrate(checkpoint, identity)


def _migrate(checkpoint: CausalCheckpoint, identity: CausalJobIdentity) -> tuple[ResumeDecision, CausalCheckpoint]:
    changed = sorted(
        name for name in CausalJobIdentity.model_fields if getattr(checkpoint.identity, name) != getattr(identity, name)
    )
    kind: Literal["domain", "policy"] = "domain" if DOMAIN_FIELDS & set(changed) else "policy"
    reason = f"the job's {', '.join(changed)} changed"
    withdrawn = dict(checkpoint.withdrawn)
    deliveries = dict(checkpoint.deliveries)
    if kind == "domain":
        withdrawn = {ref: why for ref, why in withdrawn.items() if why in KEPT_ON_MIGRATION}
        deliveries = {}
    elif identity.strict_evidence and not checkpoint.identity.strict_evidence:
        deliveries = {}  # confirmed on evidence the strict mode no longer accepts
    else:
        forbidden = ({DEGRADED_DELIVERY} if not identity.allow_degraded_delivery else set()) | (
            {REVIEW_ROUTE} if not identity.review_allowed else set())
        deliveries = {key: record for key, record in deliveries.items() if record.action not in forbidden}
    for ref, count in checkpoint.failures.items():
        if count >= identity.failure_budget:
            withdrawn[ref] = "failures-exhausted"
    migration = MigrationRecord(from_identity_sha256=checkpoint.identity_sha256,
                                to_identity_sha256=identity.digest(), kind=kind, reason=reason)
    migrated = checkpoint.model_copy(update={
        "withdrawn": withdrawn, "deliveries": deliveries, "outcome": None, "message": "",
        "migrations": [*checkpoint.migrations, migration],
    })
    return ResumeDecision("migrated", reason), migrated


#: The previous schema, read by upgrading it (:func:`_upgraded`).
UPGRADABLE_SCHEMA_ID = "urn:a11y-devs:schema:causal-checkpoint:1.1.0"


#: The identity fields 1.2.0 added; a 1.1.0 identity has none of them.
_ADDED_IN_1_2_0 = ("strict_evidence", "review_allowed")


def _upgraded(payload: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """A 1.1.0 checkpoint, whose content digest was checked, as 1.2.0, or why it cannot be (#1059 reviews).

    The old checkpoint is validated as 1.1.0 first, as a 1.2.0 one would be:
    its identity states that schema, has none of the fields 1.2.0 added, and
    matches the ``identity_sha256`` its writer recorded. Only then are the
    two policy fields added with their ``False`` defaults (a 1.1.0 job ran
    with neither), the identity re-labelled and the digests recomputed, so
    the job resumes under an identity without them, or migrates to the one
    it asks for (a policy migration, recorded), instead of being rejected as
    an unknown schema. An inconsistent old checkpoint follows the
    ``incompatible`` policy: it is never turned into a legitimate resume.
    """
    stored = payload["identity"]
    if stored.get("checkpoint_schema") != UPGRADABLE_SCHEMA_ID:
        return None, f"a {UPGRADABLE_SCHEMA_ID} checkpoint whose identity states {stored.get('checkpoint_schema')!r}"
    added = [name for name in _ADDED_IN_1_2_0 if name in stored]
    if added:
        return None, f"a {UPGRADABLE_SCHEMA_ID} checkpoint whose identity has fields of a later schema: {added}"
    if payload.get("identity_sha256") != json_sha256(dict(stored)):
        return None, "its identity does not match its digest"
    identity = {**stored, "checkpoint_schema": CHECKPOINT_SCHEMA_ID, **dict.fromkeys(_ADDED_IN_1_2_0, False)}
    upgraded = {**payload, "$schema": CHECKPOINT_SCHEMA_ID, "identity": identity,
                "identity_sha256": json_sha256(identity)}
    upgraded["content_sha256"] = content_digest(upgraded)
    return upgraded, ""


def _read(
    payload: Mapping[str, Any], identity: CausalJobIdentity, manifest: ProcessingManifest
) -> tuple[CausalCheckpoint | None, str, bool]:
    """The checkpoint in ``payload`` when this job can reuse it, or why not, and whether that is its integrity.

    An integrity failure (an unreadable identity or checkpoint, content or an
    identity that does not match its digest, a saved manifest that is not
    the document its scope records or not under the job's manifest contract,
    a 1.1.0 checkpoint that is not consistent) is told apart from a checkpoint that is sound but not for
    this job (an unknown schema, another profile, another document, an older
    manifest), so a caller may restart on the latter and keep the former for
    diagnosis (``decide_resume``'s ``corrupted``). For a schema it reads,
    integrity is checked first: a profile or a document the checkpoint
    states is compared only once the checkpoint is known to be what its
    writer wrote.
    """
    schema = payload.get("$schema")
    if schema not in (CHECKPOINT_SCHEMA_ID, UPGRADABLE_SCHEMA_ID):
        return None, f"unknown checkpoint schema {schema!r}", False
    # Integrity first, for a schema it reads: what the checkpoint says about
    # itself (its profile, its document) is only compared once it is known
    # to be what its writer wrote (#1063 review).
    stored = payload.get("identity")
    if not isinstance(stored, Mapping):
        return None, "unreadable identity", True
    if payload.get("content_sha256") != content_digest(payload):
        return None, "its content does not match its digest (corrupted or partially written)", True
    if schema == UPGRADABLE_SCHEMA_ID:
        upgraded, reason = _upgraded(payload)
        if upgraded is None:
            return None, reason, True
        payload = upgraded
    try:
        checkpoint = CausalCheckpoint.model_validate(payload)
        saved = read_planning_manifest(checkpoint.manifest, origin=ManifestOrigin.CORE_CHECKPOINT)
        require_same_contract(manifest, saved)
    except ManifestContractError as exc:
        return None, str(exc), True
    except ValidationError as exc:
        return None, f"unreadable checkpoint ({exc.error_count()} errors)", True
    if checkpoint.identity_sha256 != checkpoint.identity.digest():
        return None, "its identity does not match its digest", True
    if JobScope.of(saved) != checkpoint.scope:
        return None, "its manifest is not the document its scope records", True
    if checkpoint.identity.profile != identity.profile:
        return None, f"it was written for profile {checkpoint.identity.profile!r}, not {identity.profile}", False
    if checkpoint.scope != JobScope.of(manifest):
        return None, "it belongs to another document", False
    if manifest.revision > saved.revision:
        return None, (f"the manifest handed in (revision {manifest.revision}) is newer than the saved one "
                      f"({saved.revision})"), False
    return checkpoint, "", False
