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
