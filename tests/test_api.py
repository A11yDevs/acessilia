import asyncio
import json
import logging
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from fastapi import HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

from acessilia_core.logger import logger
from backend.api.limiter import limiter
from backend.api.observability_auth import require_observability_token
from backend.config.settings import settings
from backend.services.access_log_filter import AccessLogFilter

pytest.importorskip("fastapi.testclient")

from backend.api.app import app  # noqa: E402
from tests.core_config_support import core_config
from tests.locale_support import use_server_locale


@pytest.fixture(scope="session")
def api_paths(tmp_path_factory):
    return tmp_path_factory.mktemp("api_paths")


@pytest.fixture(scope="module", autouse=True)
def _worker_runtime_paths(api_paths):
    """Point the app at this worker's tree before its lifespan takes the lease.

    ``tmp_path_factory`` is per xdist worker. Without this, every worker starts
    the client against the shared ``var/data`` and only one can hold
    ``runtime_lease()``. Module scope restores the original paths (after the
    client releases the lease) when this module finishes, so they do not leak
    into later modules on the same worker.
    """
    from backend.config.settings import settings

    original = settings.temp_dir, settings.data_dir, settings.logs_dir
    temp_dir = api_paths / "temp"
    data_dir = api_paths / "data"
    temp_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    settings.temp_dir = temp_dir
    settings.data_dir = data_dir
    settings.logs_dir = api_paths / "logs"
    yield api_paths
    settings.temp_dir, settings.data_dir, settings.logs_dir = original


@pytest.fixture(autouse=True)
def _isolate_paths(api_paths, monkeypatch):
    import backend.services.download_token_service as dts
    import backend.services.history_service as hs

    temp_dir = api_paths / "temp"
    data_dir = api_paths / "data"
    temp_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(settings, "temp_dir", temp_dir)
    monkeypatch.setattr(settings, "data_dir", data_dir)
    monkeypatch.setattr(settings, "logs_dir", api_paths / "logs")

    dts._connection = None
    hs._connection = None
    limiter.enabled = False
    # These tests exercise processing/export behavior; authorization is covered
    # without overrides in test_v2_security.py.
    from backend.api.job_auth import require_job_access
    monkeypatch.setitem(app.dependency_overrides, require_job_access, lambda: None)


@pytest.fixture
def fresh_history_db(tmp_path, monkeypatch):
    """Give one test its own history database, independent of test order.

    ``_isolate_paths`` shares one database per worker session (via the
    session-scoped ``api_paths``), so the client can reuse it. Tests that assert
    an empty history must not run after a test that recorded a conversion, which
    is exactly what a selective run can do.
    """
    import backend.services.history_service as hs

    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    hs._connection = None
    yield
    if hs._connection is not None:
        hs._connection.close()
    hs._connection = None


@pytest.fixture(scope="module")
def client(_worker_runtime_paths):
    with TestClient(app) as c:
        yield c


class _FakeExecutor:
    def __init__(self):
        self.calls = []

    async def run(self, job):
        self.calls.append(job)


def _fake_pdf_bytes() -> bytes:
    return b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n"


def test_health(client):
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["model_client"] == settings.ai_client
    assert "queue_size" in body


def test_metrics_requires_the_observability_token(client, monkeypatch):
    monkeypatch.setattr(settings, "observability_api_token", "secret")

    assert client.get("/api/v1/metrics").status_code == 401

    resp = client.get("/api/v1/metrics", headers={"Authorization": "Bearer secret"})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"model_calls", "admission", "queue", "capacity"}
    assert body["model_calls"]["workers"] >= 1
    assert body["model_calls"]["max_pending"] >= 0
    assert "uptime_seconds" in body["model_calls"]
    assert "rejected_capacity" in body["model_calls"]
    assert "rejected_closed" in body["model_calls"]
    assert "abandoned_total" in body["model_calls"]
    assert "cancelled_total" in body["model_calls"]
    assert "closed_total" in body["model_calls"]
    assert "admission_retries" in body["admission"]
    assert "degraded_targets" in body["admission"]
    assert "queued" in body["queue"]
    assert "max_concurrent" in body["queue"]
    assert "cancelled_queued" in body["queue"]
    assert "interrupted" in body["queue"]
    assert body["capacity"]["vision_concurrency"] >= 1
    assert body["capacity"]["queue_max_concurrent"] == body["queue"]["max_concurrent"]


def _write_staging_status(last_check: str) -> None:
    digest = "sha256:" + "d" * 64
    (settings.data_dir / "staging-status.json").write_text(
        json.dumps(
            {
                "latest_sha": "79d9a0c",
                "running_sha": "79d9a0c",
                "last_check": last_check,
                "last_update": "2026-10-22T17:41:54Z",
                "latest_digest": digest,
                "running_digest": digest,
            }
        ),
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    "last_check,stale",
    [
        ("", False),  # no updater reports here
        ("2026-10-23T00:40:00Z", False),
        ("2026-10-23T00:35:00Z", True),  # 15 min and 1 s before "now"
        ("not a date", True),
        ("2026-10-23T00:44:00", True),  # no timezone: cannot be compared
    ],
)
def test_update_check_staleness(last_check, stale):
    from datetime import UTC, datetime

    from backend.api.routes.health import _update_check_is_stale

    now = datetime(2026, 10, 23, 0, 50, 1, tzinfo=UTC)
    assert _update_check_is_stale(last_check, now=now) is stale


def test_health_is_not_up_to_date_when_the_updater_stopped_checking(client, monkeypatch):
    """The staging timer failed for hours while /health kept saying up_to_date."""
    from datetime import UTC, datetime, timedelta

    async def reachable() -> bool:
        return True

    monkeypatch.setattr("backend.api.routes.health._check_model_reachable", reachable)

    fresh = (datetime.now(UTC) - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    _write_staging_status(fresh)
    body = client.get("/api/v1/health").json()
    assert (body["up_to_date"], body["update_check_stale"]) == (True, False)

    _write_staging_status("2026-10-22T17:41:54Z")
    body = client.get("/api/v1/health").json()
    assert (body["up_to_date"], body["update_check_stale"]) == (False, True)
    assert body["update_available"] is False


def test_health_survives_a_malformed_staging_status(client, monkeypatch):
    """A non-string last_check must not turn /health itself into a 500."""

    async def reachable() -> bool:
        return True

    monkeypatch.setattr("backend.api.routes.health._check_model_reachable", reachable)

    status_file = settings.data_dir / "staging-status.json"
    status_file.write_text(json.dumps({"last_check": 12345, "latest_digest": 7}), encoding="utf-8")
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert (body["last_check"], body["update_check_stale"], body["up_to_date"]) == ("12345", True, False)

    status_file.write_text("[]", encoding="utf-8")
    assert client.get("/api/v1/health").status_code == 200


def test_health_access_filter_keeps_failures_and_other_requests():
    def record(path, status):
        return logging.LogRecord(
            "uvicorn.access", logging.INFO, __file__, 0, "%s %s %s %s %d",
            ("127.0.0.1", "GET", path, "1.1", status), None,
        )

    access_filter = AccessLogFilter()
    assert not access_filter.filter(record("/api/v1/health", 200))
    assert access_filter.filter(record("/api/v1/health", 503))
    assert access_filter.filter(record("/api/v1/jobs", 200))


def test_access_log_filter_redacts_download_tokens():
    access_filter = AccessLogFilter()
    for path in (
        "/api/v1/download/private-token/pdf?preview=true",
        "/download/private-token?preview=true",
    ):
        record = logging.LogRecord(
            "uvicorn.access", logging.INFO, __file__, 0, '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1", "GET", path, "1.1", 200), None,
        )
        assert access_filter.filter(record)
        assert "private-token" not in record.getMessage()
        assert "[redacted]" in record.getMessage()


def test_logs_require_configured_token(client, monkeypatch):
    monkeypatch.setattr(settings, "observability_api_token", "")
    use_server_locale(monkeypatch, "en_US")
    resp_en = client.get("/api/v1/logs")
    assert resp_en.status_code == 503
    assert resp_en.json()["detail"] == "Observability access not configured"

    use_server_locale(monkeypatch, "pt_BR")
    resp_pt = client.get("/api/v1/logs")
    assert resp_pt.status_code == 503
    assert resp_pt.json()["detail"] == "Acesso de observabilidade não configurado"


def test_logs_declare_bearer_auth_in_openapi(client):
    schema = client.get("/openapi.json").json()
    assert schema["paths"]["/api/v1/logs"]["get"]["security"] == [
        {"ObservabilityToken": []}
    ]


def test_cache_clear_requires_configured_operations_token(client, monkeypatch):
    monkeypatch.setattr(settings, "operations_api_token", "")
    use_server_locale(monkeypatch, "en_US")
    resp_en = client.post("/api/v1/cache/clear")
    assert resp_en.status_code == 503
    assert resp_en.json()["detail"] == "Operations access not configured"

    use_server_locale(monkeypatch, "pt_BR")
    resp_pt = client.post("/api/v1/cache/clear")
    assert resp_pt.status_code == 503
    from acessilia_core.i18n import t
    from acessilia_core.i18n.log_messages import API_OPERATIONS_NOT_CONFIGURED

    assert resp_pt.json()["detail"] == t(API_OPERATIONS_NOT_CONFIGURED)


def test_cache_clear_requires_the_bearer_token(client, monkeypatch):
    monkeypatch.setattr(settings, "operations_api_token", "secret")

    assert client.post("/api/v1/cache/clear").status_code == 401
    assert (
        client.post(
            "/api/v1/cache/clear", headers={"Authorization": "Bearer wrong"}
        ).status_code
        == 401
    )


def test_cache_clear_calls_the_service_and_reports_the_count(client, monkeypatch):
    monkeypatch.setattr(settings, "operations_api_token", "secret")
    calls: list[bool] = []

    async def clear() -> int:
        calls.append(True)
        return 3

    monkeypatch.setattr("backend.api.routes.operations.clear_cache", clear)

    response = client.post(
        "/api/v1/cache/clear", headers={"Authorization": "Bearer secret"}
    )

    assert response.status_code == 200
    assert response.json() == {"removed": 3}
    assert calls == [True]


def test_cache_clear_declares_bearer_auth_in_openapi(client):
    schema = client.get("/openapi.json").json()
    assert schema["paths"]["/api/v1/cache/clear"]["post"]["security"] == [
        {"OperationsToken": []}
    ]


def test_audit_configuration_requires_the_audit_token(client, monkeypatch):
    monkeypatch.setattr(settings, "audit_api_token", "audit-secret")
    monkeypatch.setattr(settings, "operations_api_token", "operations-secret")

    url = "/api/v1/audit/jobs/task/configuration"

    assert client.get(url).status_code == 401
    # A job token authorizes the job's own status, never the audit record.
    assert client.get(url, headers={"X-Job-Token": "job-token"}).status_code == 401
    # The write-capable operations token must not read the audit record (#946).
    assert (
        client.get(
            url, headers={"Authorization": "Bearer operations-secret"}
        ).status_code
        == 401
    )
    assert (
        client.get(url, headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )


def test_audit_token_cannot_clear_the_cache(client, monkeypatch):
    monkeypatch.setattr(settings, "audit_api_token", "audit-secret")
    monkeypatch.setattr(settings, "operations_api_token", "operations-secret")

    response = client.post(
        "/api/v1/cache/clear", headers={"Authorization": "Bearer audit-secret"}
    )

    assert response.status_code == 401


def test_audit_configuration_is_disabled_without_a_token(client, monkeypatch):
    monkeypatch.setattr(settings, "audit_api_token", "")

    response = client.get("/api/v1/audit/jobs/task/configuration")

    assert response.status_code == 503


def test_audit_configuration_is_disabled_in_pt_br_without_a_token(
    client, monkeypatch
):
    from acessilia_core.i18n import t
    from acessilia_core.i18n.log_messages import API_AUDIT_NOT_CONFIGURED

    monkeypatch.setattr(settings, "audit_api_token", "")
    use_server_locale(monkeypatch, "pt_BR")

    response = client.get("/api/v1/audit/jobs/task/configuration")

    assert response.status_code == 503
    assert response.json()["detail"] == t(API_AUDIT_NOT_CONFIGURED)


def test_audit_legacy_record_fills_the_documented_fields(client, monkeypatch):
    from backend.services import job_store

    monkeypatch.setattr(settings, "audit_api_token", "audit-secret")
    job_store.save_request(
        "legacy-route",
        "job-token",
        {"file": "a.pdf"},
        {"task_id": "legacy-route", "status": "done"},
    )
    # A #942 record: a configuration column and no attempt row. Using the
    # same connection avoids the migration (already done for this database).
    with job_store.connection() as conn:
        conn.execute(
            "UPDATE api_jobs SET configuration=? WHERE task_id=?",
            (
                json.dumps(
                    {
                        "schema": "acessilia/effective-configuration@2",
                        "attempt": {"id": "legacy-a", "captured_at": "", "resumed": False},
                        "provenance": {"result_origin": "unknown", "note": "legacy"},
                        "processing": {},
                    }
                ),
                "legacy-route",
            ),
        )

    response = client.get(
        "/api/v1/audit/jobs/legacy-route/configuration",
        headers={"Authorization": "Bearer audit-secret"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["current"] is None
    assert body["attempt"]["state"] is None
    assert body["attempt"]["finished_at"] is None
    assert body["provenance"]["reused_phases"] == []
    assert body["provenance"]["retired_obligations"] is None


def test_audit_configuration_returns_the_latest_attempt(client, monkeypatch):
    from backend.services import job_store

    monkeypatch.setattr(settings, "audit_api_token", "audit-secret")
    job_store.save_request(
        "config-task",
        "job-token",
        {"file": "a.pdf"},
        {"task_id": "config-task", "status": "processing"},
    )
    job_store.save_attempt_start(
        "config-task",
        {
            "id": "attempt-a",
            "captured_at": "2026-11-27T10:00:00+00:00",
            "resumed": False,
        },
        {"schema": "acessilia/effective-configuration@2", "attempt": {"id": "attempt-a"}},
    )
    job_store.save_attempt_result(
        "config-task",
        "attempt-a",
        state="completed",
        origin="cache",
        reused_phases=[],
    )
    job_store.save_attempt_start(
        "config-task",
        {
            "id": "attempt-b",
            "captured_at": "2026-11-27T10:05:00+00:00",
            "resumed": True,
        },
        {"schema": "acessilia/effective-configuration@2", "attempt": {"id": "attempt-b"}},
    )
    job_store.save_attempt_result(
        "config-task",
        "attempt-b",
        state="completed",
        origin="resumed",
        reused_phases=["manifest", "enriched"],
    )
    headers = {"Authorization": "Bearer audit-secret"}

    response = client.get(
        "/api/v1/audit/jobs/config-task/configuration", headers=headers
    )

    assert response.status_code == 200
    body = response.json()
    assert body["attempt"]["id"] == "attempt-b"
    assert body["attempt"]["resumed"] is True
    assert body["attempt"]["state"] == "completed"
    assert body["provenance"]["result_origin"] == "resumed"
    assert body["provenance"]["reused_phases"] == ["manifest", "enriched"]
    assert body["provenance"]["retired_obligations"] is None
    assert body["current"] is True
    assert response.headers["cache-control"] == "no-store"

    history = client.get(
        "/api/v1/audit/jobs/config-task/configuration/attempts", headers=headers
    )
    assert history.status_code == 200
    attempts = history.json()["attempts"]
    assert [item["attempt"]["id"] for item in attempts] == ["attempt-a", "attempt-b"]
    assert attempts[0]["provenance"]["result_origin"] == "cache"

    assert (
        client.get(
            "/api/v1/audit/jobs/missing/configuration", headers=headers
        ).status_code
        == 404
    )


def test_audit_routes_expose_retired_obligations_without_mutating_snapshot(client, monkeypatch):
    from backend.services import job_store

    monkeypatch.setattr(settings, "audit_api_token", "audit-secret")
    job_store.save_request(
        "retired-audit-task",
        "job-token",
        {"file": "legacy.pdf"},
        {"task_id": "retired-audit-task", "status": "processing"},
    )
    snapshot = {
        "schema": "acessilia/effective-configuration@2",
        "attempt": {"id": "attempt-retire"},
        "provenance": {"result_origin": "unknown", "note": "immutable snapshot"},
    }
    retired = {
        "policy_version": "retired-obligations@1",
        "removed_ids": ["legacy-t1", "legacy-p1"],
        "obligations": [
            {
                "id": "legacy-t1",
                "kind": "normalize-formula",
                "status": "satisfied",
                "attempts": [{"method": "latex-normalizer", "status": "succeeded"}],
                "phase": "plan",
            },
            {
                "id": "legacy-p1",
                "kind": "guard-repetition",
                "status": "failed",
                "attempts": [{"method": "rep-guard", "status": "failed"}],
                "phase": "plan",
            },
        ],
    }
    job_store.save_attempt_start(
        "retired-audit-task",
        {"id": "attempt-retire", "captured_at": "2026-11-27T10:00:00+00:00", "resumed": True},
        snapshot,
    )
    job_store.save_attempt_result(
        "retired-audit-task",
        "attempt-retire",
        state="completed",
        origin="resumed",
        reused_phases=["enriched"],
        retired_obligations=retired,
    )
    headers = {"Authorization": "Bearer audit-secret"}

    latest = client.get("/api/v1/audit/jobs/retired-audit-task/configuration", headers=headers)
    assert latest.status_code == 200
    assert latest.json()["provenance"]["retired_obligations"] == retired

    history = client.get("/api/v1/audit/jobs/retired-audit-task/configuration/attempts", headers=headers)
    assert history.status_code == 200
    assert history.json()["attempts"][0]["provenance"]["retired_obligations"] == retired

    # Persisted effective-configuration@2 snapshot stays immutable.
    stored = job_store.load_latest_attempt("retired-audit-task")
    assert stored["configuration"] == snapshot


def test_audit_configuration_marks_a_stale_attempt(client, monkeypatch):
    from backend.services import job_store

    monkeypatch.setattr(settings, "audit_api_token", "audit-secret")
    job_store.save_request(
        "stale-task",
        "job-token",
        {"file": "a.pdf"},
        {"task_id": "stale-task", "status": "processing"},
    )
    job_store.save_attempt_start(
        "stale-task",
        {"id": "attempt-a", "captured_at": "2026-11-27T10:00:00+00:00", "resumed": False},
        {"schema": "acessilia/effective-configuration@2", "attempt": {"id": "attempt-a"}},
    )
    # A later attempt started but its snapshot write failed: the status
    # carries the current id, while the latest snapshot is still A (#944).
    job_store.save_status(
        "stale-task",
        {
            "task_id": "stale-task",
            "status": "processing",
            "current_attempt_id": "attempt-b",
            "current_attempt_captured_at": "2026-11-27T10:05:00+00:00",
        },
    )

    response = client.get(
        "/api/v1/audit/jobs/stale-task/configuration",
        headers={"Authorization": "Bearer audit-secret"},
    )

    assert response.status_code == 200
    assert response.json()["current"] is False


def test_public_job_status_does_not_expose_the_effective_configuration(client):
    from backend.services import job_store

    job_store.save_request(
        "private-config",
        "job-token",
        {"file": "a.pdf"},
        {"task_id": "private-config", "status": "processing"},
    )
    job_store.save_attempt_start(
        "private-config",
        {"id": "private-attempt", "captured_at": "2026-11-27T10:00:00+00:00", "resumed": False},
        {"schema": "acessilia/effective-configuration@2", "environment": {"service": {"data_dir": "/internal"}}},
    )

    response = client.get("/api/v1/jobs/private-config")

    assert response.status_code == 200
    assert "configuracao_efetiva" not in response.json()
    assert "data_dir" not in response.text
    record = job_store.load_record("private-config")
    assert "configuracao_efetiva" not in record["status"]


def test_audit_configuration_declares_bearer_auth_in_openapi(client):
    schema = client.get("/openapi.json").json()
    assert schema["paths"][
        "/api/v1/audit/jobs/{task_id}/configuration"
    ]["get"]["security"] == [{"AuditToken": []}]
    assert schema["paths"][
        "/api/v1/audit/jobs/{task_id}/configuration/attempts"
    ]["get"]["security"] == [{"AuditToken": []}]
def test_observability_token_cannot_authorize_writes(monkeypatch):
    monkeypatch.setattr(settings, "observability_api_token", "secret")
    request = Request({"type": "http", "method": "POST"})
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="secret")

    use_server_locale(monkeypatch, "en_US")
    with pytest.raises(HTTPException) as exc_en:
        require_observability_token(request, credentials)
    assert exc_en.value.status_code == 403
    assert exc_en.value.detail == "Token allows read-only access"

    use_server_locale(monkeypatch, "pt_BR")
    with pytest.raises(HTTPException) as exc_pt:
        require_observability_token(request, credentials)
    assert exc_pt.value.status_code == 403
    assert exc_pt.value.detail == "Token permite somente leitura"


def test_api_error_log_uses_route_template_instead_of_download_token():
    messages = []
    sink = logger.add(messages.append, format="{message}")
    try:
        request = Request({
            "type": "http",
            "method": "GET",
            "path": "/api/v1/download/private-token",
            "headers": [],
            "route": SimpleNamespace(path="/api/v1/download/{token}"),
        })
        response = asyncio.run(app.exception_handlers[Exception](request, RuntimeError("failed")))
    finally:
        logger.remove(sink)

    assert response.status_code == 500
    logged = "".join(str(message) for message in messages)
    assert "/api/v1/download/{token}" in logged
    assert "private-token" not in logged


def test_logs_list_and_download_files_with_token(client, monkeypatch):
    monkeypatch.setattr(settings, "observability_api_token", "secret")
    monkeypatch.setattr(settings, "logs_dir", settings.logs_dir / "manual")
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    (settings.logs_dir / "bot_2020-01-01.log").write_text("first\nsecond\nthird\n", encoding="utf-8")
    (settings.logs_dir / "bot_2019-12-31.log.zip").write_bytes(b"archive")
    (settings.logs_dir / "other.log").write_text("hidden", encoding="utf-8")

    use_server_locale(monkeypatch, "en_US")
    resp_401_en = client.get("/api/v1/logs")
    assert resp_401_en.status_code == 401
    assert resp_401_en.json()["detail"] == "Invalid token"
    assert resp_401_en.headers["WWW-Authenticate"] == "Bearer"

    use_server_locale(monkeypatch, "pt_BR")
    resp_401_pt = client.get("/api/v1/logs")
    assert resp_401_pt.status_code == 401
    assert resp_401_pt.json()["detail"] == "Token inválido"
    assert resp_401_pt.headers["WWW-Authenticate"] == "Bearer"

    assert client.get("/api/v1/logs", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/v1/logs", headers={"Authorization": "Basic secret"}).status_code == 401
    assert client.get("/api/v1/logs/bot_2020-01-01.log").status_code == 401
    headers = {"Authorization": "Bearer secret"}
    response = client.get("/api/v1/logs", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"files": [
        {"name": "bot_2020-01-01.log", "size_bytes": 19},
        {"name": "bot_2019-12-31.log.zip", "size_bytes": 7},
    ]}
    assert client.get("/api/v1/logs/bot_2020-01-01.log", headers=headers).text == "first\nsecond\nthird\n"
    assert client.get("/api/v1/logs/bot_2019-12-31.log.zip", headers=headers).content == b"archive"

    use_server_locale(monkeypatch, "en_US")
    resp_404_en = client.get("/api/v1/logs/other.log", headers=headers)
    assert resp_404_en.status_code == 404
    assert resp_404_en.json()["detail"] == "Log file not found"

    use_server_locale(monkeypatch, "pt_BR")
    resp_404_pt = client.get("/api/v1/logs/other.log", headers=headers)
    assert resp_404_pt.status_code == 404
    assert resp_404_pt.json()["detail"] == "Log não encontrado"


def test_logs_ignore_symlinks(client, monkeypatch):
    monkeypatch.setattr(settings, "observability_api_token", "secret")
    monkeypatch.setattr(settings, "logs_dir", settings.logs_dir / "symlink_test")
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    secret = settings.logs_dir.parent / "secret.log"
    secret.write_text("private", encoding="utf-8")
    try:
        (settings.logs_dir / "bot_secret.log").symlink_to(secret)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Symlink creation requires administrative privileges on Windows")
        raise

    headers = {"Authorization": "Bearer secret"}
    response = client.get("/api/v1/logs", headers=headers)
    assert response.status_code == 200
    files = [f["name"] for f in response.json()["files"]]
    assert "bot_secret.log" not in files
    assert client.get("/api/v1/logs/bot_secret.log", headers=headers).status_code == 404


def test_logs_return_empty_list_when_no_files_exist(client, monkeypatch):
    monkeypatch.setattr(settings, "observability_api_token", "secret")
    monkeypatch.setattr(settings, "logs_dir", settings.logs_dir / "missing")
    response = client.get("/api/v1/logs", headers={"Authorization": "Bearer secret"})
    assert response.status_code == 200
    assert response.json() == {"files": []}


def test_stats_empty(client, monkeypatch, fresh_history_db):
    monkeypatch.setattr(settings, "observability_api_token", "audit-admin")
    resp = client.get("/api/v1/stats", headers={"Authorization": "Bearer audit-admin"})
    assert resp.status_code == 200
    assert resp.json() == {
        "total": 0,
        "sucesso": 0,
        "erros": 0,
        "tempo_medio_segundos": 0.0,
    }


def test_history_empty(client, monkeypatch, fresh_history_db):
    monkeypatch.setattr(settings, "observability_api_token", "audit-admin")
    resp = client.get("/api/v1/history", headers={"Authorization": "Bearer audit-admin"})
    assert resp.status_code == 200
    assert resp.json() == []


def test_upload_invalid_extension(client, monkeypatch):
    """Under pt_BR the API should reject unknown extensions with the localized unsupported-format detail."""
    use_server_locale(monkeypatch, "pt_BR")
    resp = client.post(
        "/api/v1/jobs",
        files={"document_file": ("script.exe", b"MZ...", "application/octet-stream")},
        data={"email": "test@example.com"},
    )
    assert resp.status_code == 400
    assert "não suportado" in resp.json()["detail"]


def test_upload_oversized_prompt(client):
    resp = client.post(
        "/api/v1/jobs",
        files={"document_file": ("doc.pdf", _fake_pdf_bytes(), "application/pdf")},
        data={"custom_prompt": "x" * 6001},
    )
    assert resp.status_code == 400
    assert "6000" in resp.json()["detail"]


def test_upload_oversized_file(client, monkeypatch):
    """Under pt_BR an over-limit upload should be rejected with the localized oversized-file detail."""
    use_server_locale(monkeypatch, "pt_BR")
    monkeypatch.setattr(settings, "max_file_size_mb", 0.000001)
    resp = client.post(
        "/api/v1/jobs",
        files={"document_file": ("doc.pdf", b"a" * 1024, "application/pdf")},
    )
    assert resp.status_code == 413
    assert "muito grande" in resp.json()["detail"]


def test_upload_ok_and_status_queued(client, monkeypatch):
    fake = _FakeExecutor()
    monkeypatch.setattr("backend.api.routes.jobs.job_executor", fake)

    resp = client.post(
        "/api/v1/jobs",
        files={"document_file": ("doc.pdf", _fake_pdf_bytes(), "application/pdf")},
        data={
            "mode": "normal",
            "custom_prompt": "",
            "thinking_mode": "false",
            "email": "test@example.com",
            "source": "pytest",
        },
    )
    assert resp.status_code == 202
    body = resp.json()
    assert body["position"] == 1
    task_id = body["task_id"]
    assert len(task_id) == 32
    assert body["job_token"]

    status = client.get(f"/api/v1/jobs/{task_id}")
    assert status.status_code == 200
    assert status.json()["status"] == "queued"
    assert status.json()["arquivo"] == "doc.pdf"


def test_queued_position_is_recalculated(client, monkeypatch):
    from backend.api import worker
    from backend.services import queue_service

    queue = queue_service.UnifiedQueue()
    monkeypatch.setattr(queue_service, "unified_queue", queue)
    monkeypatch.setattr(worker, "queued_jobs", {})

    async def process():
        return None

    first = queue_service.QueueItem(
        file_path=Path("first.pdf"),
        filename="first.pdf",
        source="pytest",
        task_id="queuedfirst",
        callback=process,
    )
    second = queue_service.QueueItem(
        file_path=Path("second.pdf"),
        filename="second.pdf",
        source="pytest",
        task_id="queuedsecond",
        callback=process,
    )

    asyncio.run(queue.enqueue(first))
    asyncio.run(queue.enqueue(second))
    worker.register_queued_job("queuedfirst", "first.pdf", 1, "pytest")
    worker.register_queued_job("queuedsecond", "second.pdf", 2, "pytest")

    assert queue.cancel("queuedfirst")

    status = client.get("/api/v1/jobs/queuedsecond")
    assert status.status_code == 200
    from acessilia_core.i18n import t
    from acessilia_core.i18n.stage_messages import STAGE_QUEUE_WAITING_POSITION

    assert status.json()["etapa_atual"] == t(STAGE_QUEUE_WAITING_POSITION).format(position=1)


def test_status_unknown(client):
    resp = client.get("/api/v1/jobs/unknown1")
    assert resp.status_code == 404


def test_cancel_unknown(client):
    resp = client.post("/api/v1/jobs/unknown1/cancel")
    assert resp.status_code == 404


@pytest.mark.parametrize("status", ["processing", "done", "error", "cancelled"])
def test_cancel_respects_task_state(client, monkeypatch, status):
    from backend.agents.state_manager import StateManager
    from backend.api import worker

    manager = StateManager()
    monkeypatch.setattr(worker, "state_manager", manager)
    task_id = manager.criar_tarefa(Path("doc.pdf"))
    if status == "cancelled":
        assert manager.cancelar(task_id) is True
    else:
        manager.atualizar(task_id, status=status)
    before = dict(manager.obter(task_id))

    response = client.post(f"/api/v1/jobs/{task_id}/cancel")
    actual = client.get(f"/api/v1/jobs/{task_id}").json()

    if status == "processing":
        assert response.status_code == 200
        assert response.json()["status"] == actual["status"] == "cancelled"
        assert response.json()["remote_cancellation"] == "none"
        assert actual["remote_cancellation"] == "none"
        assert manager.foi_cancelada(task_id)
    else:
        assert response.status_code == 409
        assert status in response.json()["detail"]
        assert actual["status"] == status
        assert manager.obter(task_id) == before
        assert manager.foi_cancelada(task_id) == (status == "cancelled")


@pytest.mark.parametrize(("verify_authority", "state"), [
    (False, "cancel_requested"),
    (True, "queued"),
    (True, "running"),
    (True, "reconciling"),
])
def test_cancel_reports_a_requested_remote_cancellation(client, monkeypatch, verify_authority, state):
    from backend.agents.state_manager import StateManager
    from backend.api import worker
    from backend.services import operation_journal, remote_cancellation
    from backend.services.operation_registry import operation_registry

    manager = StateManager()
    monkeypatch.setattr(worker, "state_manager", manager)
    task_id = manager.criar_tarefa(Path("doc.pdf"))
    authority = "api-cancel-store" if verify_authority else None
    operation = operation_registry.begin(
        task_id, "primary", authority=authority, verify_authority=verify_authority,
    )

    class Client:
        async def cancel(self, operation_id, *, task_id, timeout_seconds, **kwargs):
            assert operation_id == operation.operation_id
            assert kwargs == (
                {"expected_authority_id": authority, "verify_authority": True}
                if verify_authority else {}
            )
            return remote_cancellation.OperationCancelResult(
                operation_id=operation_id,
                state=state,
                cancel_requested=True,
                authority_id=authority,
                # The SDK supplies local request scope; this is not a wire echo.
                task_id=task_id,
                terminal=False if verify_authority else None,
                physical_execution="active" if verify_authority else None,
            )

        async def close(self):
            return None

    monkeypatch.setattr(remote_cancellation, "make_toolbox_client", lambda _cls, _toolbox: Client())
    try:
        response = client.post(f"/api/v1/jobs/{task_id}/cancel")
        assert response.status_code == 200
        assert response.json()["status"] == "cancelled"
        assert response.json()["remote_cancellation"] == "requested"
        assert client.get(f"/api/v1/jobs/{task_id}").json()["remote_cancellation"] == "requested"
        # The journal says how each operation ended; the cancellation does not erase it.
        (entry,) = operation_journal.list_task_entries(task_id)
        assert entry.operation_id == operation.operation_id
    finally:
        operation_registry.clear(task_id)


@pytest.mark.parametrize("in_queue", [True, False])
def test_cancel_queued_job_requires_queue_removal(client, monkeypatch, in_queue):
    from backend.agents.state_manager import StateManager
    from backend.api import worker
    from backend.services import queue_service

    queue = queue_service.UnifiedQueue()
    monkeypatch.setattr(queue_service, "unified_queue", queue)
    monkeypatch.setattr(worker, "state_manager", StateManager())
    monkeypatch.setattr(worker, "queued_jobs", {})
    task_id = "cancelqueued26"
    worker.register_queued_job(task_id, "doc.pdf", 1, "pytest")
    if in_queue:
        queue._queue.append(queue_service.QueueItem(
            file_path=Path("doc.pdf"), filename="doc.pdf", source="pytest",
            callback=None, task_id=task_id,
        ))
    before = worker.get_job_status(task_id)

    response = client.post(f"/api/v1/jobs/{task_id}/cancel")
    actual = client.get(f"/api/v1/jobs/{task_id}").json()

    if in_queue:
        assert response.status_code == 200
        assert response.json()["status"] == actual["status"] == "cancelled"
        assert queue.qsize() == 0
        cancelled = worker.get_job_status(task_id)
        assert client.post(f"/api/v1/jobs/{task_id}/cancel").status_code == 409
        assert worker.get_job_status(task_id) == cancelled
    else:
        assert response.status_code == 409
        assert actual["status"] == "queued"
        assert worker.get_job_status(task_id) == before


def test_download_info_invalid_token(client):
    resp = client.get("/api/v1/download/not-a-token")
    assert resp.status_code == 404


def test_download_file_invalid_format(client):
    resp = client.get("/api/v1/download/not-a-token/txt")
    assert resp.status_code == 404


def test_download_url_uses_public_api_prefix(monkeypatch):
    from backend.api.worker import build_download_url

    monkeypatch.setattr(settings, "web_base_url", "https://acessilia.example/")

    assert (
        build_download_url("tok123")
        == "https://acessilia.example/download/tok123"
    )


def test_download_full_flow(client, api_paths):
    import backend.services.download_token_service as dts

    out_dir = api_paths / "output" / "task1"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "doc.txt").write_text("conteudo de teste", encoding="utf-8")
    (out_dir / "doc_acessivel.zip").write_bytes(b"zip")

    token = asyncio.run(dts.criar_token(out_dir, "doc"))

    # Simula reinicio da aplicacao: o token deve sobreviver em history.db.
    dts._connection.close()
    dts._connection = None

    info = client.get(f"/api/v1/download/{token}")
    assert info.status_code == 200
    assert info.json()["stem"] == "doc"
    formats = {item["ext"] for item in info.json()["formats"]}
    assert formats == {"txt", "zip"}

    resp = client.get(f"/api/v1/download/{token}/txt")
    assert resp.status_code == 200
    assert resp.text == "conteudo de teste"

    resp = client.get(f"/api/v1/download/{token}/pdf")
    assert resp.status_code == 404


def test_download_info_keeps_dotted_base_name(client, api_paths):
    import backend.services.download_token_service as dts

    out_dir = api_paths / "output" / "task-dotted"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "relatorio.v2.txt").write_text("conteudo", encoding="utf-8")
    (out_dir / "relatorio.v2_acessivel.zip").write_bytes(b"zip")

    token = asyncio.run(dts.criar_token(out_dir, "relatorio.v2"))

    info = client.get(f"/api/v1/download/{token}")
    assert info.status_code == 200
    assert info.json()["stem"] == "relatorio.v2"
    formats = {item["ext"] for item in info.json()["formats"]}
    assert formats == {"txt", "zip"}


def test_job_executor_records_job(client, monkeypatch):
    fake = _FakeExecutor()
    monkeypatch.setattr("backend.api.routes.jobs.job_executor", fake)

    client.post(
        "/api/v1/jobs",
        files={"document_file": ("doc.pdf", _fake_pdf_bytes(), "application/pdf")},
        data={},
    )

    for _ in range(20):
        if fake.calls:
            break
        import time

        time.sleep(0.1)

    assert len(fake.calls) >= 1
    assert fake.calls[0].filename == "doc.pdf"


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_format", ["txt", "html", "zip"])
async def test_job_executor_marks_history_error_when_export_fails(
    api_paths, monkeypatch, failed_format
):
    import backend.services.history_service as hs
    from backend.agents.state_manager import state_manager
    from backend.api.worker import ApiJob, JobExecutor
    from backend.services.history_service import registrar_conversao

    task_id = "bug0001"
    input_path = api_paths / "input.pdf"
    input_path.write_bytes(_fake_pdf_bytes())
    state_manager._tasks.clear()
    state_manager._cancel_events.clear()

    async def fake_process(*args, **kwargs):
        state_manager.criar_tarefa(input_path, task_id=task_id)
        return {"title": "Documento", "sections": []}

    def fail_export(*args, **kwargs):
        output_path = args[0] if failed_format == "zip" else args[1]
        output_path.write_text("parcial", encoding="utf-8")
        raise OSError("disk full")

    monkeypatch.setattr("backend.service.process", fake_process)

    def write_export(_canonical, destination, *args, **kwargs):
        destination.write_text("Output", encoding="utf-8")

    async def write_audio(_text, destination, *args, **kwargs):
        destination.write_bytes(b"audio")

    from backend.config.settings import settings
    monkeypatch.setattr(settings, "toolbox_docx_enabled", False)
    monkeypatch.setattr(settings, "toolbox_pdf_ua_enabled", False)
    for name in ("export_txt", "export_drbench_md", "export_accessible_document"):
        monkeypatch.setattr(f"backend.api.worker.{name}", write_export)
    monkeypatch.setattr("backend.api.worker.export_mp3", write_audio)
    failing_function = {"txt": "export_txt", "html": "export_accessible_document", "zip": "_build_zip_package"}[failed_format]
    monkeypatch.setattr(f"backend.api.worker.{failing_function}", fail_export)

    await registrar_conversao(
        task_id=task_id,
        arquivo=input_path.name,
        extensao=input_path.suffix,
        tamanho_bytes=input_path.stat().st_size,
        modo="normal",
    )

    await JobExecutor().run(
        ApiJob(
            task_id=task_id,
            file_path=input_path,
            filename=input_path.name,
            output_dir=api_paths / "output" / task_id,
        )
    )

    task = state_manager.obter(task_id)
    assert task is not None
    assert task["status"] == "error"
    assert not (api_paths / "output" / task_id).exists()

    rows = await hs.listar_historico(10)
    [row] = [row for row in rows if row["task_id"] == task_id]
    assert row["status"] == "error"
    assert "disk full" in row["erro"]


@pytest.mark.asyncio
async def test_job_executor_stops_exports_after_cancellation(api_paths, monkeypatch):
    from backend.agents.state_manager import state_manager
    from backend.api.worker import ApiJob, JobExecutor
    from backend.services import history_service as hs

    task_id = "bug0003"
    input_path = api_paths / "cancel.pdf"
    output_dir = api_paths / "output" / task_id
    input_path.write_bytes(_fake_pdf_bytes())
    state_manager._tasks.clear()
    state_manager._cancel_events.clear()

    async def fake_process(*args, **kwargs):
        state_manager.criar_tarefa(input_path, task_id=task_id)
        await hs.registrar_conversao(
            task_id=task_id,
            arquivo=input_path.name,
            extensao=input_path.suffix,
            tamanho_bytes=input_path.stat().st_size,
            modo="normal",
        )
        return {"title": "Documento", "sections": []}

    def export_txt_and_cancel(canonical, destination, filename, **_kwargs):
        destination.write_text("conteudo", encoding="utf-8")
        state_manager.cancelar(task_id)

    async def fail_if_token_created(*args, **kwargs):
        raise AssertionError("token should not be created after cancellation")

    monkeypatch.setattr("backend.service.process", fake_process)
    monkeypatch.setattr("backend.api.worker.export_txt", export_txt_and_cancel)
    monkeypatch.setattr("backend.api.worker.criar_token", fail_if_token_created)

    executor = JobExecutor()

    async def run_inline(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(executor, "_run_in_executor", run_inline)
    await executor.run(
        ApiJob(
            task_id=task_id,
            file_path=input_path,
            filename=input_path.name,
            output_dir=output_dir,
        )
    )

    task = state_manager.obter(task_id)
    assert task is not None
    assert task["status"] == "cancelled"
    assert not (output_dir / "cancel_acessivel.zip").exists()
    rows = await hs.listar_historico(10)
    [row] = [row for row in rows if row["task_id"] == task_id]
    assert row["status"] == "cancelled"
    assert row["concluido_em"] is not None


@pytest.mark.asyncio
async def test_job_executor_preserves_cancellation_before_process(
    api_paths, monkeypatch
):
    from backend.agents.state_manager import state_manager
    from backend.api.worker import ApiJob, JobExecutor

    task_id = "cancel-before-process"
    input_path = api_paths / "cancel-before-process.pdf"
    input_path.write_bytes(_fake_pdf_bytes())
    state_manager._tasks.clear()
    state_manager._cancel_events.clear()

    async def cancel_during_confirmation(*args, **kwargs):
        assert state_manager.cancelar(task_id)
        return True

    async def fail_if_processed(*args, **kwargs):
        raise AssertionError("process should not run after cancellation")

    async def ignore_history(*args, **kwargs):
        return None

    monkeypatch.setattr(
        "backend.api.worker.send_confirmation_email", cancel_during_confirmation
    )
    monkeypatch.setattr("backend.service.process", fail_if_processed)
    monkeypatch.setattr("backend.api.worker.registrar_conversao", ignore_history)
    monkeypatch.setattr("backend.api.worker.finalizar_conversao", ignore_history)

    outcome = await JobExecutor().run(
        ApiJob(
            task_id=task_id,
            file_path=input_path,
            filename=input_path.name,
            email="user@example.com",
        )
    )

    assert outcome == "cancelled"
    task = state_manager.obter(task_id)
    assert task is not None
    assert task["status"] == "cancelled"
    assert state_manager.foi_cancelada(task_id)


@pytest.mark.asyncio
async def test_process_preserves_existing_cancelled_state(api_paths):
    from backend import service
    from backend.agents.state_manager import TaskCancelledError, state_manager

    task_id = "cancelled-process"
    input_path = api_paths / "cancelled-process.pdf"
    input_path.write_bytes(_fake_pdf_bytes())
    state_manager._tasks.clear()
    state_manager._cancel_events.clear()
    state_manager.criar_tarefa(input_path, task_id=task_id)
    assert state_manager.cancelar(task_id)

    with pytest.raises(TaskCancelledError):
        await service.process(input_path, task_id=task_id, config=core_config())

    task = state_manager.obter(task_id)
    assert task is not None
    assert task["status"] == "cancelled"
    assert state_manager.foi_cancelada(task_id)


@pytest.mark.asyncio
async def test_job_executor_keeps_original_filename_in_status(
    api_paths, monkeypatch, fake_pdf_ua_audit
):
    from backend.agents.state_manager import state_manager
    from backend.api.worker import ApiJob, JobExecutor

    task_id = "bug0034"
    input_path = api_paths / "8ab9f21d.pdf"
    output_dir = api_paths / "output" / task_id
    input_path.write_bytes(_fake_pdf_bytes())
    state_manager._tasks.clear()
    state_manager._cancel_events.clear()

    async def fake_process(*args, **kwargs):
        state_manager.criar_tarefa(input_path, task_id=task_id)
        return {"title": "Documento", "sections": []}

    def write_file(_canonical, destination, _filename=None, **_kwargs):
        destination.write_text("conteudo", encoding="utf-8")

    async def write_mp3(_text, destination, _voice, **_kwargs):
        destination.write_bytes(b"audio")

    async def fake_token(*args, **kwargs):
        return "tok"

    async def ignore_history(*args, **kwargs):
        return None

    monkeypatch.setattr("backend.service.process", fake_process)
    monkeypatch.setattr("backend.api.worker.export_txt", write_file)
    monkeypatch.setattr("backend.api.worker.export_docx", write_file)
    monkeypatch.setattr("backend.api.worker.export_pdf_ua", write_file)
    monkeypatch.setattr("backend.api.worker.export_accessible_document", write_file)
    monkeypatch.setattr("backend.api.worker.export_mp3", write_mp3)
    monkeypatch.setattr("backend.api.worker.criar_token", fake_token)
    monkeypatch.setattr("backend.api.worker.finalizar_conversao", ignore_history)

    executor = JobExecutor()

    async def run_inline(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(executor, "_run_in_executor", run_inline)
    await executor.run(
        ApiJob(
            task_id=task_id,
            file_path=input_path,
            filename="relatorio-final.pdf",
            output_dir=output_dir,
        )
    )

    task = state_manager.obter(task_id)
    assert task is not None
    assert task["arquivo"] == "relatorio-final.pdf"




@pytest.mark.asyncio
async def test_a_terminal_status_failure_keeps_a_published_result(
    tmp_path, monkeypatch, fake_pdf_ua_audit
):
    """A valid result is not deleted when the terminal status write fails."""
    import sqlite3

    from backend.agents.state_manager import state_manager
    from backend.api import worker
    from backend.api.worker import ApiJob, JobExecutor
    from backend.services import job_store

    task_id = "published-result"
    input_path = tmp_path / "document.pdf"
    input_path.write_bytes(_fake_pdf_bytes())
    output_dir = tmp_path / "output" / task_id
    state_manager._tasks.clear()
    state_manager._cancel_events.clear()
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    job_store.save_request(
        task_id,
        "token",
        {"file": str(input_path)},
        {"task_id": task_id, "status": "queued"},
    )

    async def fake_process(*_args, **_kwargs):
        state_manager.criar_tarefa(input_path, task_id=task_id)
        return {"title": "Documento", "sections": []}

    def write_file(_canonical, destination, _filename=None, **_kwargs):
        destination.write_text("conteudo", encoding="utf-8")

    async def write_mp3(_text, destination, _voice, **_kwargs):
        destination.write_bytes(b"audio")

    async def fake_token(*_args, **_kwargs):
        return "tok"

    async def ignore_history(*_args, **_kwargs):
        return None

    real_save_status = worker.save_status

    def fail_on_done(task: str, status: dict) -> None:
        if status.get("status") == "done":
            raise sqlite3.OperationalError("disk full")
        real_save_status(task, status)

    monkeypatch.setattr("backend.service.process", fake_process)
    for name in ("export_txt", "export_docx", "export_pdf_ua", "export_accessible_document"):
        monkeypatch.setattr(f"backend.api.worker.{name}", write_file)
    monkeypatch.setattr("backend.api.worker.export_mp3", write_mp3)
    monkeypatch.setattr("backend.api.worker.criar_token", fake_token)
    monkeypatch.setattr("backend.api.worker.finalizar_conversao", ignore_history)
    monkeypatch.setattr(worker, "save_status", fail_on_done)

    executor = JobExecutor()

    async def run_inline(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(executor, "_run_in_executor", run_inline)
    await executor.run(
        ApiJob(
            task_id=task_id,
            file_path=input_path,
            filename=input_path.name,
            output_dir=output_dir,
        )
    )

    assert state_manager.obter(task_id)["status"] == "done"
    assert output_dir.exists()
    attempts = job_store.load_attempts(task_id)
    assert len(attempts) == 1
    assert attempts[0]["state"] == "completed"


# ``None`` leaves ``audio.docx`` in the output directory; the disabled case must
# not see it. Keep them adjacent so the shared-directory regression fails in the
# default order, not only under a different test selection.
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failed_format", [None, "DOCX disabled", "MP3", "PDF/UA", "PDF/UA disabled", "DOCX", "benchmark"]
)
async def test_job_executor_reports_optional_export_failure(
    tmp_path, monkeypatch, failed_format, fake_pdf_ua_audit
):
    from backend.agents.state_manager import state_manager
    from backend.api.worker import ApiJob, JobExecutor
    from backend.config.settings import settings

    # PDF/UA and DOCX run only on the Toolbox; switched off, each is skipped
    # without an error.
    pdf_ua_disabled = failed_format == "PDF/UA disabled"
    docx_disabled = failed_format == "DOCX disabled"
    monkeypatch.setattr(settings, "toolbox_pdf_ua_enabled", not pdf_ua_disabled)
    monkeypatch.setattr(settings, "toolbox_docx_enabled", not docx_disabled)
    monkeypatch.setattr(settings, "tts_voice", "pt-BR-AntonioNeural")
    if pdf_ua_disabled or docx_disabled:
        failed_format = None

    task_id = "bug0011"
    input_path = tmp_path / "audio.pdf"
    output_dir = tmp_path / "output" / task_id
    input_path.write_bytes(_fake_pdf_bytes())
    state_manager._tasks.clear()
    state_manager._cancel_events.clear()

    async def fake_process(*args, **kwargs):
        state_manager.criar_tarefa(input_path, task_id=task_id)
        return {"title": "Documento", "sections": []}

    def write_file(_canonical, destination, _filename=None, **_kwargs):
        destination.write_text("conteudo", encoding="utf-8")

    def fail_benchmark(_canonical, destination, *args, **kwargs):
        destination.write_text("Partial benchmark", encoding="utf-8")
        raise RuntimeError("benchmark unavailable")

    async def fail_mp3(*args, **kwargs):
        raise RuntimeError("tts offline")

    def fail_pdf_ua(_canonical, destination, _filename, **_kwargs):
        from acessilia_sdk.toolbox import ToolboxProviderUnavailable

        destination.write_bytes(b"partial pdf")
        raise ToolboxProviderUnavailable("pdf-ua-render unavailable")

    def fail_docx(_canonical, destination, _filename, **_kwargs):
        from acessilia_sdk.toolbox import ToolboxProviderUnavailable

        destination.write_bytes(b"partial docx")
        raise ToolboxProviderUnavailable("docx renderer unavailable")

    voices: list[str] = []

    async def write_mp3(_text, destination, voice, **_kwargs):
        voices.append(voice)
        destination.write_bytes(b"audio")

    registered_formats = []

    async def fake_token(*args, formats=None, **kwargs):
        registered_formats.extend(formats or [])
        return "tok"

    sent_emails = []

    async def fake_result_email(*args, **kwargs):
        sent_emails.append(kwargs)
        return True

    async def ignore_history(*args, **kwargs):
        return None

    monkeypatch.setattr("backend.service.process", fake_process)
    monkeypatch.setattr("backend.api.worker.export_txt", write_file)
    monkeypatch.setattr("backend.api.worker.export_drbench_md", write_file)
    if failed_format == "benchmark":
        monkeypatch.setattr("backend.api.worker.export_drbench_md", fail_benchmark)
    toolbox_exports: dict[str, object] = {}

    def toolbox_export(name):
        def export(canonical, destination, filename=None, **kwargs):
            toolbox_exports[name] = kwargs.get("export")
            return write_file(canonical, destination, filename)

        return export

    monkeypatch.setattr("backend.api.worker.export_docx", toolbox_export("docx"))
    monkeypatch.setattr("backend.api.worker.export_pdf_ua", toolbox_export("pdf_ua"))
    monkeypatch.setattr("backend.api.worker.export_accessible_document", write_file)
    if failed_format == "PDF/UA":
        monkeypatch.setattr("backend.api.worker.export_pdf_ua", fail_pdf_ua)
    if failed_format == "DOCX":
        monkeypatch.setattr("backend.api.worker.export_docx", fail_docx)
    monkeypatch.setattr(
        "backend.api.worker.export_mp3",
        fail_mp3 if failed_format == "MP3" else write_mp3,
    )
    monkeypatch.setattr("backend.api.worker.criar_token", fake_token)
    monkeypatch.setattr("backend.api.worker.send_confirmation_email", ignore_history)
    monkeypatch.setattr("backend.api.worker.send_result_email", fake_result_email)
    monkeypatch.setattr("backend.api.worker.finalizar_conversao", ignore_history)

    executor = JobExecutor()

    async def run_inline(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(executor, "_run_in_executor", run_inline)
    await executor.run(
        ApiJob(
            task_id=task_id,
            file_path=input_path,
            filename=input_path.name,
            email="test@example.invalid",
            output_dir=output_dir,
        )
    )

    from backend.api.worker import get_job_status

    task = get_job_status(task_id)
    assert task is not None
    assert task["status"] == "done"
    assert task["download_url"]
    if failed_format in (None, "benchmark"):
        expected_errors: list[str] = []
    else:
        assert len(task["erros"]) == 1
        assert failed_format in task["erros"][0]
        assert (
            "tts offline" in task["erros"][0]
            or "pdf-ua-render unavailable" in task["erros"][0]
            or "docx renderer unavailable" in task["erros"][0]
        )
        expected_errors = task["erros"]

    if failed_format == "MP3":
        assert not (output_dir / "audio.mp3").exists()
    else:
        # The job's export config carries the configured voice to the exporter.
        assert voices == ["pt-BR-AntonioNeural"]
    # The Toolbox formats that ran got the job's export config, with the
    # setting that let them run.
    if "docx" in toolbox_exports:
        assert toolbox_exports["docx"].toolbox_docx_enabled is True
    if "pdf_ua" in toolbox_exports:
        assert toolbox_exports["pdf_ua"].toolbox_pdf_ua_enabled is True
    assert ("docx" in toolbox_exports) is (not docx_disabled and failed_format != "DOCX")
    assert ("pdf_ua" in toolbox_exports) is (not pdf_ua_disabled and failed_format != "PDF/UA")
    pdf_ua_produced = failed_format != "PDF/UA" and not pdf_ua_disabled
    if not pdf_ua_produced:
        assert not (output_dir / "audio.pdf_ua.pdf").exists()
    docx_produced = failed_format != "DOCX" and not docx_disabled
    if not docx_produced:
        assert not (output_dir / "audio.docx").exists()

    expected_formats = {"txt", "html", "zip"}
    if docx_produced:
        expected_formats.add("docx")
    if failed_format != "MP3":
        expected_formats.add("mp3")
    if pdf_ua_produced:
        expected_formats.add("pdf_ua")
    assert set(registered_formats) == expected_formats
    assert registered_formats == [
        name for name in ("txt", "html", "docx", "pdf_ua", "mp3", "zip") if name in expected_formats
    ]

    assert (output_dir / "audio.drbench.md").is_file() is (failed_format != "benchmark")
    with zipfile.ZipFile(output_dir / "audio_acessivel.zip") as archive:
        expected_files = {"audio.txt", "audio.html"}
        if docx_produced:
            expected_files.add("audio.docx")
        if failed_format != "MP3":
            expected_files.add("audio.mp3")
        if pdf_ua_produced:
            expected_files.update({"audio.pdf_ua.pdf", "audio.pdf_ua.verapdf.json"})
        assert set(archive.namelist()) == expected_files
        assert archive.namelist() == [
            name for name in (
                "audio.txt", "audio.html", "audio.docx", "audio.mp3",
                "audio.pdf_ua.pdf", "audio.pdf_ua.verapdf.json",
            ) if name in expected_files
        ]

    assert len(sent_emails) == 1
    assert sent_emails[0]["download_url"].endswith("/download/tok")
    assert sent_emails[0]["completed_formats"] == registered_formats
    assert sent_emails[0]["warnings"] == expected_errors
    # Only a PDF/UA that exists is audited, and its verdict reaches the e-mail.
    assert fake_pdf_ua_audit == ([output_dir / "audio.pdf_ua.pdf"] if pdf_ua_produced else [])
    from acessilia_core.i18n import t
    from acessilia_core.i18n.log_messages import EMAIL_AUDIT_COMPLIANT

    compliant = t(EMAIL_AUDIT_COMPLIANT).format(profile="PDF/UA-1")
    assert sent_emails[0]["audit"] == ([compliant] if pdf_ua_produced else [])


@pytest.mark.asyncio
async def test_job_executor_records_early_process_failure(api_paths, monkeypatch):
    from backend.agents.state_manager import state_manager
    from backend.api import worker as worker_module
    from backend.api.worker import ApiJob, JobExecutor
    from backend.services import history_service as hs

    task_id = "bug0012"
    input_path = api_paths / "early.pdf"
    input_path.write_bytes(_fake_pdf_bytes())
    state_manager._tasks.clear()
    state_manager._cancel_events.clear()
    worker_module.queued_jobs.clear()
    worker_module.register_queued_job(task_id, input_path.name, 1, "pytest")

    async def fail_before_state(*args, **kwargs):
        raise PermissionError("cache inacessivel")

    monkeypatch.setattr("backend.service.process", fail_before_state)

    await JobExecutor().run(
        ApiJob(
            task_id=task_id,
            file_path=input_path,
            filename=input_path.name,
        )
    )

    task = state_manager.obter(task_id)
    assert task is not None
    assert task["status"] == "error"
    assert task_id not in worker_module.queued_jobs
    assert not input_path.exists()
    rows = await hs.listar_historico(10)
    [row] = [row for row in rows if row["task_id"] == task_id]
    assert row["status"] == "error"
    # The error names the stage the job was in, once, in both places.
    assert row["erro"].startswith("cache inacessivel")
    assert task["erros"] == [row["erro"]]
    assert row["concluido_em"] is not None


@pytest.mark.parametrize(
    "status, payload, reachable",
    [
        (200, {"healthy": True}, True),
        (200, {"healthy": False}, False),
        # A body that is not the Toolbox's ProviderHealth reads as unreachable.
        (200, ["healthy"], False),
        (200, {"status": "ok"}, False),
        (401, {}, False),
    ],
)
@respx.mock
def test_toolbox_model_is_reachable_when_the_toolbox_reports_its_vlm_healthy(
    monkeypatch, status, payload, reachable
):
    from backend.api.routes import health

    route = respx.get("http://toolbox:8002/v1/providers/qwen3-vl-8b/health").mock(
        return_value=httpx.Response(status, json=payload)
    )
    monkeypatch.setattr(settings, "ai_client", "toolbox")
    monkeypatch.setattr(settings, "toolbox_base_url", "http://toolbox:8002")
    monkeypatch.setattr(settings, "toolbox_base_urls", "")
    monkeypatch.setattr(settings, "toolbox_api_key", "toolbox-key")
    monkeypatch.setattr(settings, "toolbox_vlm_provider", "qwen3-vl-8b")

    assert asyncio.run(health._check_model_reachable()) is reachable
    assert route.calls.last.request.headers["authorization"] == "Bearer toolbox-key"


@respx.mock
def test_toolbox_model_health_probes_the_endpoint_the_agents_use(monkeypatch):
    """No key means an anonymous Toolbox; with a failover list, its first entry."""
    from backend.api.routes import health

    route = respx.get("http://primary:8002/v1/providers/qwen3-vl-8b/health").mock(
        return_value=httpx.Response(200, json={"healthy": True})
    )
    monkeypatch.setattr(settings, "ai_client", "toolbox")
    monkeypatch.setattr(settings, "toolbox_base_url", "http://unused:8002")
    monkeypatch.setattr(settings, "toolbox_base_urls", "http://primary:8002,http://secondary:8002")
    monkeypatch.setattr(settings, "toolbox_api_key", "")
    monkeypatch.setattr(settings, "toolbox_vlm_provider", "qwen3-vl-8b")

    assert asyncio.run(health._check_model_reachable()) is True
    assert "authorization" not in route.calls.last.request.headers


@pytest.mark.asyncio
async def test_a_timeout_after_cancellation_is_reported_as_cancellation(
    api_paths, monkeypatch
):
    """The extraction deadline wins over the cancellation it interrupts."""
    from backend import service
    from backend.agents.state_manager import TaskCancelledError, state_manager

    task_id = "timeout-after-cancel"
    source = api_paths / "timeout-after-cancel.pdf"
    source.write_bytes(_fake_pdf_bytes())
    state_manager._tasks.clear()
    state_manager._cancel_events.clear()
    state_manager.criar_tarefa(source, task_id=task_id)

    class _Agent:
        async def execute(self, *_args, **_kwargs):
            state_manager.cancelar(task_id, pending=True)
            raise RuntimeError("extraction deadline")

    monkeypatch.setattr(service, "agente", _Agent())
    monkeypatch.setattr(service, "get_cached", AsyncMock(return_value=None))
    monkeypatch.setattr(service, "registrar_conversao", AsyncMock())
    monkeypatch.setattr(service, "finalizar_conversao", AsyncMock())

    with pytest.raises(TaskCancelledError):
        await service.process(source, task_id=task_id, config=core_config())

    task = state_manager.obter(task_id)
    assert task is not None
    # The worker turns this into "cancelled"; service must not report an error.
    assert task["status"] == "cancelling"


@pytest.mark.asyncio
async def test_schema_invalid_job_creates_then_cleans_directory_without_registering_download(api_paths, monkeypatch):
    from backend.agents.state_manager import state_manager
    from backend.api import worker
    from backend.api.worker import ApiJob, JobExecutor
    from backend.services.history_service import listar_historico, registrar_conversao
    from docstruct.canonical import build_canonical_document

    task_id = 'schema-invalid-job'
    source = api_paths / 'invalid.pdf'
    source.write_bytes(_fake_pdf_bytes())
    output = api_paths / 'output' / task_id
    state_manager._tasks.clear()
    state_manager._cancel_events.clear()

    async def process(*args, **kwargs):
        state_manager.criar_tarefa(source, task_id=task_id)
        document = build_canonical_document('# Main\n\nBody.')
        document['sections'][0]['blocks'][0]['type'] = 'custom'
        return document

    # The service owns the job directory; the Core gate owns renderer effects.
    output.parent.mkdir(parents=True, exist_ok=True)
    assert not output.exists()
    events = []
    original_mkdir = Path.mkdir
    original_export = worker.export_txt
    original_remove = worker._remove_output_dir

    def track_mkdir(path, *args, **kwargs):
        result = original_mkdir(path, *args, **kwargs)
        if path == output:
            events.append('created')
        return result

    def track_export(*args, **kwargs):
        assert output.is_dir()
        events.append('export-started')
        try:
            return original_export(*args, **kwargs)
        except ValueError as exc:
            assert '/sections/0/blocks/0/type' in str(exc)
            events.append('schema-rejected')
            raise

    def track_remove(path):
        assert path == output
        assert path.is_dir()
        assert not list(path.iterdir())
        original_remove(path)
        assert not path.exists()
        events.append('removed')

    monkeypatch.setattr(Path, 'mkdir', track_mkdir)
    monkeypatch.setattr(worker, 'export_txt', track_export)
    monkeypatch.setattr(worker, '_remove_output_dir', track_remove)

    async def register_token(*args, **kwargs):
        pytest.fail('Schema-invalid job registered a download token')

    monkeypatch.setattr('backend.service.process', process)
    monkeypatch.setattr('backend.api.worker.criar_token', register_token)
    await registrar_conversao(task_id=task_id, arquivo=source.name, extensao=source.suffix,
        tamanho_bytes=source.stat().st_size, modo='normal')
    await JobExecutor().run(ApiJob(task_id=task_id, file_path=source,
        filename=source.name, output_dir=output))
    assert events == ['created', 'export-started', 'schema-rejected', 'removed']
    assert state_manager.obter(task_id)['status'] == 'error'
    assert not output.exists()
    [row] = [row for row in await listar_historico(10) if row['task_id'] == task_id]
    assert row['status'] == 'error'
    assert '/sections/0/blocks/0/type' in row['erro']
