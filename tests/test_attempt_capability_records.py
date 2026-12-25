"""The durable capability records of a job (#1130, option B).

The maintainer authorised ``attempt_capability_records`` in ``history.db`` as the
durable location of the applied-state record: a child of ``job_attempts``, with
no expiry of its own, deleted with the job in the same transaction, and indexed
so a post-job query does not scan.
"""

from __future__ import annotations

import json

import pytest

from backend.config.settings import settings
from backend.services import job_store
from backend.services.run_ports import JobCapabilityRecords

TASK = "capability-job"
CAPABILITY = "document.fusion.compare@1"
DIGEST = "sha256:" + "a" * 64


def _job(tmp_path, monkeypatch, task_id: str = TASK) -> None:
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    job_store.save_request(
        task_id, "token", {"file": "a.pdf"}, {"task_id": task_id, "status": "queued"}
    )


def _attempt(tmp_path, monkeypatch, attempt_id: str = "attempt-a", task_id: str = TASK) -> None:
    _job(tmp_path, monkeypatch, task_id)
    job_store.save_attempt_start(
        task_id,
        {"id": attempt_id, "captured_at": "2026-12-10T10:00:00+00:00", "resumed": False},
        {"schema": "acessilia/effective-configuration@2", "attempt": {"id": attempt_id}},
    )


def _record(**overrides) -> dict:
    record = {
        "capability": CAPABILITY,
        "operation": "skeleton_order",
        "scope": "pages:1|p-1,p-2",
        "input_digest": DIGEST,
        "target_ids": ["p-1", "p-2"],
        "applied": "adopted",
        "reason": "reordered",
        "response_fingerprint": "sha256:" + "b" * 64,
        "versions": {"composition": "fusion-compare/1.0.0", "strategy": "default/1"},
        "operation_id": "operation-1",
    }
    record.update(overrides)
    return record


def test_a_decision_is_stored_under_the_current_attempt(tmp_path, monkeypatch) -> None:
    _attempt(tmp_path, monkeypatch)

    job_store.save_capability_record(TASK, _record(), attempt_id="attempt-a")

    [stored] = job_store.load_capability_records(TASK)
    assert stored["task_id"] == TASK
    assert stored["attempt_id"] == "attempt-a"
    assert stored["capability"] == CAPABILITY
    assert stored["operation"] == "skeleton_order"
    assert stored["scope"] == "pages:1|p-1,p-2"
    assert stored["input_digest"] == DIGEST
    assert stored["target_ids"] == ["p-1", "p-2"]
    assert stored["applied"] == "adopted"
    assert stored["reason"] == "reordered"
    assert stored["versions"] == {
        "composition": "fusion-compare/1.0.0",
        "strategy": "default/1",
    }
    assert stored["operation_id"] == "operation-1"


def test_the_same_decision_again_replaces_its_row(tmp_path, monkeypatch) -> None:
    """The key is capability, operation, scope and digest: a retry does not duplicate."""
    _attempt(tmp_path, monkeypatch)

    job_store.save_capability_record(
        TASK, _record(applied="degraded", reason="timeout"), attempt_id="attempt-a"
    )
    job_store.save_capability_record(
        TASK, _record(applied="adopted", reason="reordered"), attempt_id="attempt-a"
    )

    [stored] = job_store.load_capability_records(TASK)
    assert stored["applied"] == "adopted"
    assert stored["reason"] == "reordered"


def test_two_attempts_keep_their_own_records(tmp_path, monkeypatch) -> None:
    _attempt(tmp_path, monkeypatch, "attempt-a")
    job_store.save_capability_record(
        TASK, _record(applied="degraded"), attempt_id="attempt-a"
    )
    job_store.save_attempt_start(
        TASK,
        {"id": "attempt-b", "captured_at": "2026-12-10T11:00:00+00:00", "resumed": True},
        {"schema": "acessilia/effective-configuration@2", "attempt": {"id": "attempt-b"}},
    )
    job_store.save_capability_record(
        TASK, _record(applied="adopted"), attempt_id="attempt-b"
    )

    assert [
        record["applied"] for record in job_store.load_capability_records(TASK, attempt_id="attempt-a")
    ] == ["degraded"]
    assert [
        record["applied"] for record in job_store.load_capability_records(TASK, attempt_id="attempt-b")
    ] == ["adopted"]


def test_a_job_without_an_attempt_has_nowhere_to_attach_the_record(
    tmp_path, monkeypatch
) -> None:
    from backend.services.run_ports import service_run_ports

    _job(tmp_path, monkeypatch)

    # No attempt was persisted for this execution: the port is absent, so the
    # write is omitted instead of landing on the job's pointer (AR-01).
    assert service_run_ports(TASK, attempt_id=None).capability_records is None
    assert job_store.load_capability_records(TASK) == []


def test_an_attempt_is_required_and_never_resolved_from_the_pointer(
    tmp_path, monkeypatch
) -> None:
    """AR-01: an earlier attempt on the pointer never receives the record."""
    _attempt(tmp_path, monkeypatch, "attempt-old")
    job_store.save_attempt_start(
        TASK,
        {"id": "attempt-new", "captured_at": "2026-12-10T12:00:00+00:00", "resumed": True},
        {"schema": "acessilia/effective-configuration@2", "attempt": {"id": "attempt-new"}},
    )
    # A failed attempt-start for a third run leaves the pointer on attempt-new...
    with job_store.connection() as conn:
        conn.execute(
            "UPDATE api_jobs SET current_attempt_id='attempt-new' WHERE task_id=?", (TASK,)
        )

    # ...and the run without a persisted attempt writes nothing at all.
    from backend.services.run_ports import service_run_ports

    ports = service_run_ports(TASK, attempt_id=None)
    assert ports.capability_records is None

    with pytest.raises(ValueError, match="attempt"):
        job_store.save_capability_record(TASK, _record(), attempt_id="")

    assert job_store.load_capability_records(TASK, attempt_id="attempt-old") == []
    assert job_store.load_capability_records(TASK, attempt_id="attempt-new") == []


def test_a_state_outside_the_canonical_vocabulary_is_refused(tmp_path, monkeypatch) -> None:
    _attempt(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="capability state"):
        job_store.save_capability_record(
        TASK, _record(applied="confirmed"), attempt_id="attempt-a"
    )


def test_deleting_the_job_removes_its_records_in_the_same_transaction(
    tmp_path, monkeypatch
) -> None:
    """No orphan record survives the job record it belongs to."""
    _attempt(tmp_path, monkeypatch)
    job_store.save_capability_record(TASK, _record(), attempt_id="attempt-a")

    job_store.delete_request(TASK)

    with job_store.connection() as conn:
        rows = conn.execute(
            "SELECT COUNT(*) FROM attempt_capability_records WHERE task_id=?", (TASK,)
        ).fetchone()[0]
        attempts = conn.execute(
            "SELECT COUNT(*) FROM job_attempts WHERE task_id=?", (TASK,)
        ).fetchone()[0]
        jobs = conn.execute(
            "SELECT COUNT(*) FROM api_jobs WHERE task_id=?", (TASK,)
        ).fetchone()[0]
    assert (rows, attempts, jobs) == (0, 0, 0)


def test_the_table_is_indexed_for_a_post_job_query(tmp_path, monkeypatch) -> None:
    _attempt(tmp_path, monkeypatch)

    with job_store.connection() as conn:
        indexes = {
            row[1]
            for row in conn.execute("PRAGMA index_list(attempt_capability_records)")
        }
    assert "idx_attempt_capability_records_attempt" in indexes
    assert "idx_attempt_capability_records_capability" in indexes


def test_the_schema_states_the_lifetime_is_the_job_records(
    tmp_path, monkeypatch
) -> None:
    """No expiry of its own: the module documents and the schema enforces the parent."""
    _attempt(tmp_path, monkeypatch)

    with job_store.connection() as conn:
        schema = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='attempt_capability_records'"
        ).fetchone()[0]
    assert (
        "PRIMARY KEY (task_id, attempt_id, capability, operation, scope, input_digest)"
        in schema
    )
    # Its lifetime is the job record's, not indefinite retention.
    assert "lifecycle is the job record's" in job_store.delete_request.__doc__


def test_the_run_ports_carry_the_store_for_a_job(tmp_path, monkeypatch) -> None:
    _attempt(tmp_path, monkeypatch)
    from backend.services.run_ports import service_run_ports

    ports = service_run_ports(TASK, attempt_id="attempt-a")

    assert isinstance(ports.capability_records, JobCapabilityRecords)
    ports.capability_records.record(_record())
    assert [record["operation"] for record in job_store.load_capability_records(TASK)] == [
        "skeleton_order"
    ]


def test_the_ports_of_a_run_without_a_job_have_no_store() -> None:
    from backend.services.run_ports import service_run_ports

    assert service_run_ports().capability_records is None


def test_the_record_holds_no_document_content(tmp_path, monkeypatch) -> None:
    _attempt(tmp_path, monkeypatch)
    job_store.save_capability_record(TASK, _record(), attempt_id="attempt-a")

    with job_store.connection() as conn:
        row = conn.execute(
            "SELECT * FROM attempt_capability_records WHERE task_id=?", (TASK,)
        ).fetchone()
    serialized = json.dumps(dict(row))
    for forbidden in ("text", "description", "markdown", "ocr"):
        assert f'"{forbidden}"' not in serialized


def test_a_cached_payload_with_a_capability_failure_is_not_reused(
    tmp_path, monkeypatch
) -> None:
    """RC-1: the next execution is not served from the cache (spec §8.2.2).

    The same check that refuses a cached payload with a degraded picture or table
    reads the ``capability`` category, so a run whose comparison failed
    transiently is asked again instead of replayed.
    """
    from backend.config.settings import settings as service_settings
    from backend.service import _usable_cache

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    payload = {
        "cacheable": True,
        "canonical_metadata": {
            "pddl_execution_status": "completed",
            "pddl_visual_failures": {"capability": {"ToolboxProviderUnavailable": 1}},
        },
    }
    clean = {
        "cacheable": True,
        "canonical_metadata": {"pddl_execution_status": "completed"},
        "text": "",
        "pages": [],
    }

    assert _usable_cache(payload, service_settings) is None
    assert _usable_cache(clean, service_settings) is clean


def test_a_failed_attempt_start_never_writes_onto_the_earlier_attempt(
    tmp_path, monkeypatch
) -> None:
    """AR-01 acceptance: the attempt comes from the execution, not the pointer.

    The job already has an attempt. The service fails while creating the next
    one, so the worker has no attempt id for this execution: the pointer still
    names the earlier attempt, and no record may be added to it.
    """
    import asyncio

    from backend.api import worker
    from backend.services.run_ports import service_run_ports

    _attempt(tmp_path, monkeypatch, "attempt-old")
    monkeypatch.setattr(
        worker, "effective_configuration", lambda *args, **kwargs: {"attempt": {}}
    )

    def failed_start(*_args, **_kwargs):
        raise OSError("configuration snapshot not persisted")

    monkeypatch.setattr(worker, "save_attempt_start", failed_start)

    attempt_id = asyncio.run(
        worker.JobExecutor()._start_attempt(
            TASK,
            worker.ApiJob(task_id=TASK, file_path=tmp_path / "a.pdf", filename="a.pdf"),
            object(),
            settings,
            resumed=True,
        )
    )

    assert attempt_id is None
    ports = service_run_ports(TASK, attempt_id=attempt_id)
    assert ports.capability_records is None
    assert job_store.load_capability_records(TASK, attempt_id="attempt-old") == []
