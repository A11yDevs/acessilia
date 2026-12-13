"""``_finalize_remote_operation`` must not swallow persistence failures (#639 SDK-02)."""

from __future__ import annotations

import pytest

from acessilia_core.ports import OperationFinalizationError, _finalize_remote_operation

OP = "op-1"


class _Ops:
    job_id = "job-1"

    def __init__(self, fail: bool) -> None:
        self.fail = fail
        self.calls: list[tuple[str, str, bool]] = []

    def finish(self, operation_id: str, *, state: str, persist: bool) -> None:
        self.calls.append((operation_id, state, persist))
        if self.fail:
            raise OSError("journal unavailable")


@pytest.mark.parametrize("state", ["unresolved", "cancelled", "failed", "finished"])
def test_persist_failure_propagates_typed_error(state):
    ops = _Ops(fail=True)
    with pytest.raises(OperationFinalizationError) as info:
        _finalize_remote_operation(ops, OP, state)
    assert info.value.state == state
    assert info.value.operation_id == OP
    assert isinstance(info.value.__cause__, OSError)


@pytest.mark.parametrize("state", ["unresolved", "cancelled", "failed", "finished"])
def test_persist_success_records_exact_state(state):
    ops = _Ops(fail=False)
    _finalize_remote_operation(ops, OP, state)
    assert ops.calls == [(OP, state, True)]


def test_unsubmitted_releases_reservation_without_persisting_outcome():
    ops = _Ops(fail=False)
    _finalize_remote_operation(ops, OP, None)
    assert ops.calls == [(OP, "reserved", False)]


# --- remote_operation level: the primary error must survive a failed write ---

import asyncio  # noqa: E402
import logging  # noqa: E402

from acessilia_core.ports import remote_operation  # noqa: E402
from acessilia_sdk.toolbox.errors import (  # noqa: E402
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
)


class _JobOps(_Ops):
    def begin(self, kind: str) -> str:
        return OP


def _run(ops: _JobOps, exc: BaseException | None) -> None:
    with remote_operation(ops, "primary"):
        if exc is not None:
            raise exc


@pytest.mark.parametrize(
    "primary",
    [
        ToolboxOperationCancelled("cancelled"),
        ToolboxProviderUnavailable("down"),
        ToolboxProviderOutputInvalid("bad"),
    ],
)
def test_typed_primary_error_propagates_when_write_fails(primary, caplog):
    ops = _JobOps(fail=True)
    with caplog.at_level(logging.WARNING, logger="acessilia_core.ports"):
        with pytest.raises(type(primary)) as info:
            _run(ops, primary)
    assert info.value is primary
    assert any("could not be persisted" in n for n in primary.__notes__)
    assert any(OP in r.getMessage() and "job-1" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    "primary", [asyncio.CancelledError(), KeyboardInterrupt(), SystemExit(3)]
)
def test_base_exceptions_propagate_unchanged_when_write_fails(primary):
    ops = _JobOps(fail=True)
    with pytest.raises(type(primary)) as info:
        _run(ops, primary)
    assert info.value is primary
    assert not isinstance(info.value, OperationFinalizationError)


def test_primary_error_leaves_journal_without_terminal_state():
    ops = _JobOps(fail=True)
    with pytest.raises(ToolboxOperationCancelled):
        _run(ops, ToolboxOperationCancelled("x"))
    assert not any(state == "finished" for _, state, _ in ops.calls)


def test_success_with_write_failure_raises_finalization_error_with_cause():
    ops = _JobOps(fail=True)
    with pytest.raises(OperationFinalizationError) as info:
        _run(ops, None)
    assert info.value.state == "finished"
    assert isinstance(info.value.__cause__, OSError)


def test_success_records_finished():
    ops = _JobOps(fail=False)
    _run(ops, None)
    assert ops.calls == [(OP, "finished", True)]
