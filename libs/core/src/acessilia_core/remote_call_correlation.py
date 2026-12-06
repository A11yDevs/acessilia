"""Client correlation for authorized calls, independent of logical consumption.

The hosting service persists these opaque slots and immutable command seals in
its existing operation journal. Plan replacement and HTTP attempts do not name
a call; the Core supplies its stable call and target identities.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from acessilia_core.hashing import json_sha256
from acessilia_core.ports import CallOperationSlot, RemoteOperations


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Call correlation requires nonblank string identifiers")
    return value


def call_target_slot(call_id: str, target_id: str) -> CallOperationSlot:
    """Index a call/target within a job; command/context changes must conflict.

    Only the caller may authorize a new logical call. This value is an
    operational journal slot, never a logical effect or commitment key.
    """
    return CallOperationSlot("call-target:v1:" + json_sha256({
        "call_id": _identifier(call_id), "target_id": _identifier(target_id),
    }))


def call_request_fingerprint(
    *,
    capability: str,
    request_fingerprint: str,
    input_fingerprint: str,
    context_fingerprint: str,
    manifest_id: str,
    manifest_revision: int,
    target_id: str,
) -> str:
    """Seal the original authorized binding using the existing journal field.

    Recovery/redelivery uses this original binding, not a later manifest's
    revision. Current-context checks for a new logical consumption belong to
    the Core observer, after delivery, not this client correlation helper.
    """
    if type(manifest_revision) is not int or manifest_revision < 1:
        raise ValueError("Call correlation requires a positive manifest revision")
    return json_sha256({
        "capability": _identifier(capability),
        "request_fingerprint": _identifier(request_fingerprint),
        "input_fingerprint": _identifier(input_fingerprint),
        "context_fingerprint": _identifier(context_fingerprint),
        "manifest_id": _identifier(manifest_id),
        "manifest_revision": manifest_revision,
        "target_id": _identifier(target_id),
    })


@dataclass(frozen=True)
class CallOperationRecord:
    """Read-only projection of a row owned by the existing Core journal."""

    operation_id: str
    authority: str | None
    capability: str | None
    request_fingerprint: str | None
    verify_authority: bool
    state: str
    last_attempt_id: str | None


@dataclass(frozen=True)
class CallOperationLookup:
    """Journal absence and uncertainty remain distinct at the client boundary."""

    status: Literal["found", "absent", "unknown"]
    record: CallOperationRecord | None = None
    error: str | None = None


class CorrelatedOperations(RemoteOperations, Protocol):
    """Additional read port; no second journal or logical decision store."""

    def lookup_call(self, slot: CallOperationSlot) -> CallOperationLookup:
        """Read the authoritative journal before choosing submission or recovery."""
