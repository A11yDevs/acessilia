"""Semantic identity of a logical consumption (#640, S1 ratified in #1068).

The unit says what may be applied once. The evidence says which delivery
supplied it. Keeping them apart is what makes two methods, or an original job
and its copy, compete for one effect.
"""

from __future__ import annotations

from pydantic import Field

from acessilia_core.hashing import json_sha256
from acessilia_core.observations import CallBinding, CorrelatedObservation
from acessilia_core.planning.commitment_lineage import (
    AccessScope,
    FrozenModel,
    NonEmpty,
)

#: Version of the equivalence predicate behind :meth:`ConsumptionUnit.semantic_key`.
UNIT_KEY_VERSION = "unit:v2:"

_DISCRIMINATORS = frozenset({
    "lineage_id", "access_scope", "effect_kind", "target_id",
    "effect_contract", "target_generation", "declared_context",
})


class CapabilityRef(FrozenModel):
    """A capability version that can produce a unit's effect."""

    capability_id: NonEmpty
    capability_version: int = Field(ge=1)


class ConsumptionUnit(FrozenModel):
    """What may be applied once: one effect slot on one target generation.

    Discriminators: the slot (``effect_kind``, ``target_id``), the effect
    contract, the lineage, the access scope, the target's semantic generation
    and the context that the contract declares.

    - ``effect_contract`` names the update, not the capability that computes it.
    - ``target_generation`` identifies the target's content before the effect,
      the same for every method; it is not a call's input fingerprint.
    - ``declared_context`` is the contract's projection of the context. A
      call's own ``context_fingerprint`` may include more than that.

    A unit is always one slot. A batch is several units, so regrouping
    effects cannot rename one. ``satisfied_by`` and ``obligation_id`` are not
    in the key: another method or obligation for the same update is the same unit.
    """

    lineage_id: NonEmpty
    access_scope: AccessScope
    effect_kind: NonEmpty
    target_id: NonEmpty
    effect_contract: NonEmpty
    target_generation: NonEmpty
    declared_context: NonEmpty
    satisfied_by: frozenset[CapabilityRef] = Field(min_length=1)
    obligation_id: NonEmpty | None = None

    def semantic_key(self) -> str:
        """The transactional uniqueness guard; never a job, plan, call or digest of a result."""
        return UNIT_KEY_VERSION + json_sha256(self.model_dump(mode="json", include=set(_DISCRIMINATORS)))

    def accepts_call(self, call: CallBinding) -> bool:
        """Whether the sealed call targeted this slot with a declared capability."""
        produced_by = CapabilityRef(
            capability_id=call.capability_id, capability_version=call.capability_version
        )
        return call.target_id == self.target_id and produced_by in self.satisfied_by


class DeliveryEvidence(FrozenModel):
    """What supplied a consumption; compared on replay, never part of the key."""

    operation_id: NonEmpty
    authority_id: NonEmpty
    capability_id: NonEmpty
    capability_version: int
    input_fingerprint: NonEmpty
    context_fingerprint: NonEmpty
    request_fingerprint: NonEmpty
    outcome_sha256: NonEmpty
    effect_sha256: NonEmpty

    def equivalent_to(self, other: DeliveryEvidence) -> bool:
        """Whether two deliveries of one unit agree.

        The same operation must match in full: a changed outcome, effect or
        binding is a conflict. Another operation (a second method, or a copied
        job that ran again) agrees when it derives the same effect; its raw
        result may differ in details that the effect contract leaves out.
        """
        if self.operation_id == other.operation_id:
            return self == other
        return self.effect_sha256 == other.effect_sha256


def outcome_sha256(observation: CorrelatedObservation) -> str:
    """Digest of the delivered result, without volatile operational diagnostics."""
    return json_sha256(observation.outcome.model_dump(mode="json", exclude={"evidence"}))


__all__ = [
    "UNIT_KEY_VERSION",
    "CapabilityRef",
    "ConsumptionUnit",
    "DeliveryEvidence",
    "outcome_sha256",
]
