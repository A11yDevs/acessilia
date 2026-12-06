"""Per-call operational indexing and command sealing; no logical consumption key."""

from __future__ import annotations

import pytest

from acessilia_core.remote_call_correlation import (
    call_request_fingerprint,
    call_target_slot,
)
from backend.config.settings import settings
from backend.services import operation_journal as journal
from backend.services.operation_registry import JobOperations, OperationRegistry


def _binding(**changes):
    return {
        "capability": "math.recognize@1",
        "request_fingerprint": "command-digest",
        "input_fingerprint": "crop-digest",
        "context_fingerprint": "context-digest",
        "manifest_id": "manifest-a",
        "manifest_revision": 1,
        "target_id": "target-a",
        **changes,
    }


def test_slot_separates_call_and_target_without_ambiguous_concatenation():
    slots = {
        call_target_slot("call-a", "target-a"),
        call_target_slot("call-b", "target-a"),
        call_target_slot("call-a", "target-b"),
        call_target_slot("call:a", "target:b"),
        call_target_slot("call", "a:target:b"),
    }
    assert len(slots) == 5
    assert all(slot.startswith("call-target:v1:") for slot in slots)
    assert call_target_slot("call-a", "target-a") == call_target_slot("call-a", "target-a")


@pytest.mark.parametrize("field,value", [
    ("capability", "math.recognize@2"), ("request_fingerprint", "other-command"),
    ("input_fingerprint", "other-crop"), ("context_fingerprint", "other-context"),
    ("manifest_id", "other-manifest"), ("manifest_revision", 2),
    ("target_id", "other-target"),
])
def test_changed_binding_changes_the_immutable_command_seal(field, value):
    original = call_request_fingerprint(**_binding())
    changed = call_request_fingerprint(**_binding(**{field: value}))
    assert original != changed


@pytest.mark.parametrize("value", ["", " ", None, 1])
def test_invalid_call_identity_cannot_enter_an_operational_namespace(value):
    with pytest.raises(ValueError):
        call_target_slot(value, "target")
    with pytest.raises(ValueError):
        call_target_slot("call", value)


def test_identifiers_keep_the_exact_owner_contract_value_without_normalization():
    assert len({call_target_slot(value, "target") for value in ("call", " call", "call ")}) == 3


@pytest.mark.parametrize("revision", [0, -1, True, "1"])
def test_invalid_manifest_revision_cannot_seal_a_command(revision):
    with pytest.raises(ValueError):
        call_request_fingerprint(**_binding(manifest_revision=revision))


@pytest.fixture
def operations(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    journal.reset_migration_cache()
    try:
        yield JobOperations("job-correlation", OperationRegistry())
    finally:
        journal.reset_migration_cache()


def test_absent_lookup_creates_no_correlation_or_database(operations):
    assert not settings.db_path.exists()
    lookup = operations.lookup_call(call_target_slot("new-call", "target"))
    assert lookup.status == "absent"
    assert lookup.record is None and lookup.error is None
    assert not settings.db_path.exists()


@pytest.mark.parametrize("profile", [True, False])
def test_lookup_projects_the_actual_journal_binding_without_writing(operations, monkeypatch, profile):
    slot = call_target_slot("call", "target")
    entry = journal.reserve(
        operations.job_id, str(slot), authority="store-a", capability="math.recognize@1",
        request_fingerprint="seal", candidate_operation_id="op-retained",
        verify_authority=profile,
    ).entry
    journal.mark_submitted(
        operations.job_id, str(slot), entry.operation_id,
        attempt_id="last-http-attempt", authority="store-a",
    )
    before = journal.lookup(operations.job_id, str(slot))

    def cannot_write(*_args, **_kwargs):
        pytest.fail("lookup_call attempted to mutate the existing journal")

    monkeypatch.setattr(journal, "reserve", cannot_write)
    monkeypatch.setattr(journal, "mark_submitted", cannot_write)
    monkeypatch.setattr(journal, "set_state", cannot_write)
    projected = operations.lookup_call(slot)
    assert projected.status == "found" and projected.error is None
    record = projected.record
    assert record.operation_id == "op-retained"
    assert record.authority == "store-a"
    assert record.request_fingerprint == "seal"
    assert record.capability == "math.recognize@1"
    assert record.verify_authority is profile
    assert record.state == "submitted"
    assert record.last_attempt_id == "last-http-attempt"
    assert journal.lookup(operations.job_id, str(slot)) == before


def test_lookup_preserves_unknown_instead_of_reclassifying_absence(operations, monkeypatch):
    source = journal.JournalLookup("unknown", error="journal cannot be read")
    seen = []

    def unknown(task_id, slot):
        seen.append((task_id, slot))
        return source

    monkeypatch.setattr(journal, "lookup", unknown)
    slot = call_target_slot("call", "target")
    result = operations.lookup_call(slot)
    assert result.status == source.status == "unknown"
    assert result.record is None
    assert result.error == source.error
    assert seen == [(operations.job_id, str(slot))]
    assert not settings.db_path.exists()
