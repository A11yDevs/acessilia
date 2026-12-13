"""Shared doubles for the core's operation-port tests (ADR-0016, ADR-0019).

The core suite cannot import the backend's registry implementation, so the
journal port is doubled here. :class:`FakeOperations` keeps only what
``remote_operation`` and ``resume_config`` use; a test that asserts on
specific identifiers rebinds ``job_id``/``operation_id`` (by subclassing or
by passing them to the constructor).
"""

from __future__ import annotations

from typing import Any

from acessilia_sdk.toolbox.recovery import (
    ToolboxRecoveryRequired,
    is_automatic_recovery,
)


class FakeOperations:
    """The journal port, reduced to what ``remote_operation`` uses (ADR-0019).

    ``journaled=False`` models a resumed job whose original run never
    reserved the operation slot: the real registry refuses to create a new
    identity under automatic recovery, so ``begin`` suspends.
    """

    job_id = "job-1"
    operation_id = "op-1"

    def __init__(
        self,
        *,
        authority: str | None = None,
        journaled: bool = True,
        verify_authority: bool = False,
    ) -> None:
        self.authority = authority
        self.journaled = journaled
        self.verify_authority = verify_authority
        self.begins: list[dict[str, Any]] = []
        self.submitted: list[dict[str, Any]] = []
        self.finished: list[tuple[str, str, bool]] = []

    def begin(
        self,
        kind: Any,
        *,
        authority: str | None = None,
        capability: str | None = None,
        request_fingerprint: str | None = None,
        verify_authority: bool = False,
    ) -> str:
        if is_automatic_recovery() and not self.journaled:
            raise ToolboxRecoveryRequired("journal_correlation_unavailable")
        self.begins.append({
            "kind": str(kind),
            "authority": authority,
            "capability": capability,
            "request_fingerprint": request_fingerprint,
            "verify_authority": verify_authority,
        })
        return self.operation_id

    def mark_submitted(
        self,
        kind: Any,
        operation_id: str,
        *,
        attempt_id: str | None = None,
        authority: str | None = None,
    ) -> None:
        self.submitted.append({
            "kind": str(kind),
            "operation_id": operation_id,
            "attempt_id": attempt_id,
            "authority": authority,
        })

    def finish(
        self, operation_id: str, *, state: str = "finished", persist: bool = True
    ) -> None:
        self.finished.append((operation_id, state, persist))

    def authority_for(self, operation_id: str) -> str | None:
        return self.authority

    def requires_verification(self, operation_id: str | None = None) -> bool:
        return self.verify_authority
