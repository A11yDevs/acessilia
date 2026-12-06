"""Regression tests for the centralized ``remote_operation`` composition (#639).

``acessilia_core.ports.remote_operation`` is the single seam every pipeline
caller now goes through instead of hand-rolled ``begin``/``operation_context``/
``finish`` sequences (see ``toolbox_extractor.py`` and ``text_normalization.py``).
These are automated regression tests of that seam's outcome classification and
pre-submission binding, independent of any real Toolbox transport.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from acessilia_core.ports import remote_operation
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthenticationError,
    ToolboxContractViolation,
    ToolboxError,
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
    ToolboxResourceNotFound,
    ToolboxTimeout,
)
from acessilia_sdk.toolbox.operation import current_operation


@dataclass
class MemoryOperations:
    """An in-memory double of the service's ``OperationRegistry`` port."""

    job_id: str = "job-1"
    _next_id: int = 0
    _authority: dict[str, str | None] = field(default_factory=dict)
    events: list[tuple] = field(default_factory=list)

    def begin(self, kind, *, authority=None, capability=None, request_fingerprint=None):
        self._next_id += 1
        operation_id = f"{kind}-{self._next_id}"
        self._authority[operation_id] = authority
        self.events.append(("begin", operation_id, authority))
        return operation_id

    def authority_for(self, operation_id):
        return self._authority.get(operation_id)

    def mark_submitted(self, kind, operation_id, *, attempt_id=None, authority=None):
        self.events.append(("mark_submitted", operation_id, attempt_id, authority))

    def finish(self, operation_id, *, state="finished", persist=True):
        self.events.append(("finish", operation_id, state, persist))


# --- outside a job: no registry, optional ephemeral correlation ------------


def test_without_a_registry_and_no_fallback_task_id_yields_no_identity():
    with remote_operation(None, "primary") as operation_id:
        assert operation_id is None
        assert current_operation() is None


def test_without_a_registry_a_fallback_task_id_still_binds_an_ephemeral_operation():
    with remote_operation(None, "primary", authority="http://a.test", fallback_task_id="scope-1") as operation_id:
        assert operation_id is not None
        context = current_operation()
        assert context.task_id == "scope-1"
        assert context.authority_id == "http://a.test"


# --- inside a job: reserve before the wire, mark_submitted on dispatch -----


def test_begin_reserves_the_identity_before_the_caller_runs_anything():
    operations = MemoryOperations()

    with remote_operation(
        operations, "primary", authority="http://a.test", capability="cap", request_fingerprint="fp"
    ) as operation_id:
        assert operations.events == [("begin", operation_id, "http://a.test")]
        context = current_operation()
        assert context.operation_id == operation_id
        assert context.authority_id == "http://a.test"


def test_the_sdk_before_attempt_hook_marks_submitted_before_any_bytes_leave():
    operations = MemoryOperations()

    with remote_operation(operations, "primary", authority="http://a.test") as operation_id:
        from acessilia_sdk.toolbox.operation import OperationAttemptInfo

        hook = current_operation().on_before_attempt
        hook(
            OperationAttemptInfo(
                task_id="job-1", operation_id=operation_id, attempt_id="attempt-1",
                authority_id="http://a.test",
            )
        )

    assert ("mark_submitted", operation_id, "attempt-1", "http://a.test") in operations.events
    assert ("finish", operation_id, "finished", True) in operations.events


# --- outcome classification: never mark a timed-out call as finished -------


def test_a_clean_return_finishes_as_finished():
    operations = MemoryOperations()
    with remote_operation(operations, "primary", authority="a") as operation_id:
        pass
    assert operations.events[-1] == ("finish", operation_id, "finished", True)


def test_a_failure_before_any_dispatch_is_never_marked_finished_or_submitted():
    """The body raised before the SDK ever called ``on_before_attempt``: the
    reservation must not be mistaken for a submitted-and-lost attempt."""
    operations = MemoryOperations()
    operation_id = None
    with pytest.raises(RuntimeError, match="boom"):
        with remote_operation(operations, "primary", authority="a") as operation_id:
            raise RuntimeError("boom")

    assert ("finish", operation_id, "reserved", False) in operations.events
    assert all(event[0] != "mark_submitted" for event in operations.events)


@pytest.mark.parametrize(
    ("exception", "expected_state"),
    [
        # Confirmed terminal outcomes (ADR-0035/ADR-0040): the only cases
        # authoritative enough to finalize.
        (ToolboxOperationCancelled("cancelled"), "cancelled"),
        (ToolboxProviderOutputInvalid("bad output"), "failed"),
        # Inconclusive query/attempt: an admission may still commit behind
        # these, so identity and uncertainty are preserved (#1084 AR-03).
        # ToolboxInvalidInput (400 invalid_input) belongs here, not above:
        # the contract (c5f75142) preserves this legacy code for BOTH a
        # genuine pre-admission rejection and a retry's command-conflict
        # refusal against an already-retained record, and nothing in
        # today's wire exchange tells the two apart.
        (ToolboxInvalidInput("rejected input"), "unresolved"),
        (ToolboxTimeout("timed out"), "unresolved"),
        (ToolboxProviderUnavailable("down"), "unresolved"),
        (ToolboxAuthenticationError("auth"), "unresolved"),
        (ToolboxResourceNotFound("404"), "unresolved"),
        (ToolboxContractViolation("mismatched contract"), "unresolved"),
        # A generic, unmapped ToolboxError must default to unresolved, never
        # to a confirmed "failed" + cleanup.
        (ToolboxError("other"), "unresolved"),
        # A non-Toolbox exception after dispatch is equally unproven.
        (RuntimeError("unrelated crash"), "unresolved"),
    ],
)
def test_a_failure_after_dispatch_is_recorded_conservatively_by_outcome(exception, expected_state):
    operations = MemoryOperations()
    operation_id = None
    with pytest.raises(type(exception)):
        with remote_operation(operations, "primary", authority="a") as operation_id:
            from acessilia_sdk.toolbox.operation import OperationAttemptInfo

            current_operation().on_before_attempt(
                OperationAttemptInfo(
                    task_id="job-1", operation_id=operation_id, attempt_id="attempt-1",
                    authority_id="a",
                )
            )
            raise exception

    assert ("finish", operation_id, expected_state, True) in operations.events


def test_the_authority_actually_bound_by_reserve_is_used_not_the_requested_one():
    """A recovered reservation's authority (from ``authority_for``) wins over
    a caller-supplied authority that no longer applies after a restart."""

    class PinnedOperations(MemoryOperations):
        def begin(self, kind, *, authority=None, capability=None, request_fingerprint=None):
            operation_id = super().begin(
                kind, authority=authority, capability=capability,
                request_fingerprint=request_fingerprint,
            )
            self._authority[operation_id] = "http://recovered.test"
            return operation_id

    operations = PinnedOperations()
    with remote_operation(operations, "primary", authority="http://requested.test"):
        assert current_operation().authority_id == "http://recovered.test"
