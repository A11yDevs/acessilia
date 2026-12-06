"""Core caller verification against the HTTP identity surface and durable journal."""

from __future__ import annotations

from unittest.mock import AsyncMock

import httpx
import pytest

from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
from acessilia_sdk.toolbox import (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
    ToolboxTimeout,
)
from acessilia_sdk.toolbox.clients import ToolboxStructureClient
from acessilia_sdk.toolbox.operation import (
    AUTHORITY_ID_HEADER,
    EXPECTED_AUTHORITY_ID_HEADER,
    OPERATION_ID_HEADER,
)
from backend.config.settings import settings
from backend.services import operation_journal as journal
from backend.services.operation_registry import JobOperations, OperationRegistry
from tests.core_config_support import toolbox_config
from tests.test_toolbox_manifest_extractor import SAMPLE_TOOLBOX_RESPONSE

BASE = "http://authority.test"
DISCOVERY = BASE + "/v1/operations/authority"
EXECUTE = BASE + "/v1/capabilities/document.structure.extract:execute"


@pytest.fixture(autouse=True)
def isolated_journal(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    journal.reset_migration_cache()
    yield
    journal.reset_migration_cache()


async def extract(source, operations):
    client = ToolboxStructureClient(base_url=BASE, api_key="test-key", retries=0)
    try:
        return await ToolboxManifestExtractor()._extract_primary(
            client, source, artifact_id=None,
            toolbox_config=toolbox_config(use_remote_cache=False),
            operations=operations, dual_enabled=True,
            extraction_failures={}, primary_provider="docling",
        )
    finally:
        await client.close()


def entry():
    return journal.lookup("job-identity", "primary").entry


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["UNKNOWN", "absent", "401", "timeout"])
async def test_extractor_refuses_unconfirmed_identity_before_dispatch(respx_mock, tmp_path, failure):
    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    discovery = respx_mock.get(DISCOVERY)
    if failure == "timeout":
        discovery.mock(side_effect=httpx.ReadTimeout("identity timed out"))
    else:
        discovery.respond(
            401 if failure == "401" else 200,
            json={"authority_id": "UNKNOWN"} if failure == "UNKNOWN" else {},
        )
    with pytest.raises(ToolboxAuthorityUnconfirmed):
        await extract(source, JobOperations("job-identity", OperationRegistry()))
    assert entry().authority is None and entry().state == "reserved"
    assert [call.request.method for call in respx_mock.calls] == ["GET"]


@pytest.mark.asyncio
async def test_resume_preserves_identity_and_operation_id_and_rejects_same_url_replacement(respx_mock, tmp_path):
    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    discovery = respx_mock.get(DISCOVERY).respond(
        200, headers={AUTHORITY_ID_HEADER: "store-original"},
        json={"authority_id": "store-original"},
    )

    def lost_response(request):
        # Reservation, confirmed authority and intent are durable BEFORE bytes
        # leave the SDK (AR-01); only this dispatched attempt is uncertain.
        assert request.headers[EXPECTED_AUTHORITY_ID_HEADER] == "store-original"
        assert request.headers["Authorization"] == "Bearer test-key"
        assert entry().state == "submitted"
        assert entry().authority == "store-original"
        assert request.headers[OPERATION_ID_HEADER] == entry().operation_id
        raise httpx.ReadTimeout("lost answer")

    execution = respx_mock.post(EXECUTE).mock(side_effect=lost_response)
    result, error = await extract(source, JobOperations("job-identity", OperationRegistry()))
    assert result is None and isinstance(error, ToolboxTimeout)
    original_id = entry().operation_id
    assert entry().state == "unresolved"

    discovery.respond(200, headers={AUTHORITY_ID_HEADER: "store-replacement"}, json={})
    # Empty registries model a Core restart; the durable expectation survives.
    with pytest.raises(ToolboxAuthoritySubstituted):
        await extract(source, JobOperations("job-identity", OperationRegistry()))
    assert execution.call_count == 1
    assert entry().operation_id == original_id
    assert entry().authority == "store-original" and entry().state == "unresolved"
    assert discovery.calls.last.request.headers[EXPECTED_AUTHORITY_ID_HEADER] == "store-original"

    discovery.respond(200, headers={AUTHORITY_ID_HEADER: "store-original"}, json={})
    execution.respond(200, headers={AUTHORITY_ID_HEADER: "store-original"}, json=SAMPLE_TOOLBOX_RESPONSE)
    result, error = await extract(source, JobOperations("job-identity", OperationRegistry()))
    assert result == SAMPLE_TOOLBOX_RESPONSE and error is None
    assert execution.calls.last.request.headers[OPERATION_ID_HEADER] == original_id
    assert execution.calls.last.request.headers[EXPECTED_AUTHORITY_ID_HEADER] == "store-original"
    assert entry().state == "finished"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "code", "error", "state"),
    [(409, "operation_cancelled", ToolboxOperationCancelled, "cancelled"),
     (502, "provider_output_invalid", ToolboxProviderOutputInvalid, "failed")],
)
async def test_verified_extractor_keeps_terminal_errors(respx_mock, tmp_path, status, code, error, state):
    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    respx_mock.get(DISCOVERY).respond(200, json={"authority_id": "store-original"})
    respx_mock.post(EXECUTE).respond(status, json={"code": code})
    with pytest.raises(error):
        await extract(source, JobOperations("job-identity", OperationRegistry()))
    assert entry().state == state


@pytest.mark.parametrize("error", [ToolboxAuthorityMismatch, ToolboxAuthoritySubstituted, ToolboxAuthorityUnconfirmed])
def test_secondary_authority_refusal_never_becomes_a_degraded_result(error):
    primary = AsyncMock(base_url=BASE)
    secondary = AsyncMock(base_url=BASE)
    with pytest.raises(error):
        ToolboxManifestExtractor._handle_secondary_failure(
            error("identity refused"), primary_error=None,
            primary_result=SAMPLE_TOOLBOX_RESPONSE, structure=primary,
            primary_provider="docling", secondary_client=secondary,
            secondary_provider="mineru", extraction_failures={},
        )


@pytest.mark.asyncio
async def test_server_authority_mismatch_is_not_an_availability_or_provider_failure(respx_mock, tmp_path):
    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    respx_mock.get(DISCOVERY).respond(200, json={"authority_id": "store-original"})
    respx_mock.post(EXECUTE).respond(409, json={"code": "authority_mismatch"})
    with pytest.raises(ToolboxAuthorityMismatch):
        await extract(source, JobOperations("job-identity", OperationRegistry()))
    assert entry().authority == "store-original" and entry().state == "unresolved"
