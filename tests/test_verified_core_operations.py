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


async def extract(source, operations, *, verify=True):
    client = ToolboxStructureClient(base_url=BASE, api_key="test-key", retries=0)
    try:
        return await ToolboxManifestExtractor()._extract_primary(
            client, source, artifact_id="staged-input" if verify else None,
            toolbox_config=toolbox_config(use_remote_cache=False, verify_authority=verify),
            operations=operations, dual_enabled=True,
            extraction_failures={}, primary_provider="docling",
        )
    finally:
        await client.close()


def entry():
    return journal.lookup("job-identity", "primary").entry


@pytest.mark.asyncio
async def test_default_extractor_works_before_identity_endpoint_is_deployed(respx_mock, tmp_path):
    assert toolbox_config().verify_authority is False
    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    discovery = respx_mock.get(DISCOVERY).respond(404)
    execution = respx_mock.post(EXECUTE).respond(200, json=SAMPLE_TOOLBOX_RESPONSE)
    result, error = await extract(source, JobOperations("job-identity", OperationRegistry()), verify=False)
    assert result == SAMPLE_TOOLBOX_RESPONSE and error is None
    assert execution.call_count == 1 and not discovery.called
    assert entry().authority == BASE
    assert entry().verify_authority is False
    assert EXPECTED_AUTHORITY_ID_HEADER not in execution.calls.last.request.headers


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["UNKNOWN", "absent", "401", "404", "timeout"])
async def test_extractor_refuses_unconfirmed_identity_before_dispatch(respx_mock, tmp_path, failure):
    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    discovery = respx_mock.get(DISCOVERY)
    if failure == "timeout":
        discovery.mock(side_effect=httpx.ReadTimeout("identity timed out"))
    else:
        discovery.respond(
            int(failure) if failure in {"401", "404"} else 200,
            json={"authority_id": "UNKNOWN"} if failure == "UNKNOWN" else {},
        )
    with pytest.raises(ToolboxAuthorityUnconfirmed):
        await extract(source, JobOperations("job-identity", OperationRegistry()))
    assert entry().authority is None and entry().state == "reserved"
    assert [call.request.method for call in respx_mock.calls] == ["GET"]


@pytest.mark.asyncio
@pytest.mark.parametrize("original_authority", ["store-original", "store-original/"])
async def test_resume_preserves_identity_and_operation_id_and_rejects_same_url_replacement(respx_mock, tmp_path, original_authority):
    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    discovery = respx_mock.get(DISCOVERY).respond(
        200, headers={AUTHORITY_ID_HEADER: original_authority},
        json={"authority_id": original_authority},
    )

    def lost_response(request):
        # Reservation, confirmed authority and intent are durable BEFORE bytes
        # leave the SDK (AR-01); only this dispatched attempt is uncertain.
        assert request.headers[EXPECTED_AUTHORITY_ID_HEADER] == original_authority
        assert request.headers["Authorization"] == "Bearer test-key"
        assert entry().state == "submitted"
        assert entry().authority == original_authority
        assert request.headers[OPERATION_ID_HEADER] == entry().operation_id
        raise httpx.ReadTimeout("lost answer")

    execution = respx_mock.post(EXECUTE).mock(side_effect=lost_response)
    result, error = await extract(source, JobOperations("job-identity", OperationRegistry()))
    assert result is None and isinstance(error, ToolboxTimeout)
    original_id = entry().operation_id
    assert entry().state == "unresolved"

    replacement = "store-replacement"
    discovery.respond(200, headers={AUTHORITY_ID_HEADER: replacement}, json={})
    journal.reset_migration_cache()
    # Empty registries model a Core restart; the durable expectation survives.
    with pytest.raises(ToolboxAuthoritySubstituted):
        await extract(source, JobOperations("job-identity", OperationRegistry()))
    assert execution.call_count == 1
    assert entry().operation_id == original_id
    assert entry().authority == original_authority and entry().state == "unresolved"
    assert discovery.calls.last.request.headers[EXPECTED_AUTHORITY_ID_HEADER] == original_authority

    discovery.respond(200, headers={AUTHORITY_ID_HEADER: original_authority}, json={})
    execution.respond(200, headers={AUTHORITY_ID_HEADER: original_authority}, json=SAMPLE_TOOLBOX_RESPONSE)
    result, error = await extract(source, JobOperations("job-identity", OperationRegistry()))
    assert result == SAMPLE_TOOLBOX_RESPONSE and error is None
    assert execution.calls.last.request.headers[OPERATION_ID_HEADER] == original_id
    assert execution.calls.last.request.headers[EXPECTED_AUTHORITY_ID_HEADER] == original_authority
    assert entry().state == "finished"


@pytest.mark.asyncio
@pytest.mark.parametrize("stored,disclosed", [
    ("store-original", "store-original/"),  # pre-upgrade journal collapsed the disclosed slash
    ("store-original/", "store-original"),
])
async def test_upgrade_resumes_verified_inflight_binding_without_rewriting_authority(respx_mock, tmp_path, stored, disclosed):
    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    reservation = journal.reserve("job-identity", "primary", authority=stored, verify_authority=True)
    original_id = reservation.entry.operation_id
    journal.mark_submitted("job-identity", "primary", original_id, authority=stored)
    journal.set_state("job-identity", original_id, "unresolved")
    stored_bytes = entry().authority.encode("utf-8")
    journal.reset_migration_cache()

    discovery = respx_mock.get(DISCOVERY).respond(
        409, headers={AUTHORITY_ID_HEADER: disclosed}, json={"code": "authority_mismatch"},
    )

    def retained_result(request):
        assert request.headers[OPERATION_ID_HEADER] == original_id
        assert request.headers[EXPECTED_AUTHORITY_ID_HEADER] == disclosed
        assert entry().authority.encode("utf-8") == stored_bytes
        return httpx.Response(
            200, headers={AUTHORITY_ID_HEADER: disclosed},
            json={**SAMPLE_TOOLBOX_RESPONSE, "authority_id": disclosed},
        )

    execution = respx_mock.post(EXECUTE).mock(side_effect=retained_result)
    result, error = await extract(source, JobOperations("job-identity", OperationRegistry()))
    assert result == {**SAMPLE_TOOLBOX_RESPONSE, "authority_id": disclosed} and error is None
    assert discovery.calls.last.request.headers[EXPECTED_AUTHORITY_ID_HEADER] == stored
    assert execution.call_count == 1
    assert entry().operation_id == original_id and entry().state == "finished"
    assert entry().authority.encode("utf-8") == stored_bytes
    assert entry().verify_authority is True and entry().attempt_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("body_identity", [None, "UNKNOWN", "store-replacement"])
async def test_admission_body_refusal_preserves_the_original_binding(respx_mock, tmp_path, body_identity):
    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    respx_mock.get(DISCOVERY).respond(200, json={"authority_id": "store-original"})
    execution = respx_mock.post(EXECUTE).respond(
        200, headers={AUTHORITY_ID_HEADER: "store-original"},
        json={**SAMPLE_TOOLBOX_RESPONSE, "authority_id": body_identity},
    )
    error = ToolboxAuthoritySubstituted if body_identity == "store-replacement" else ToolboxAuthorityUnconfirmed
    with pytest.raises(error):
        await extract(source, JobOperations("job-identity", OperationRegistry()))
    assert entry().authority == "store-original"
    assert entry().state == "unresolved" and entry().attempt_count == 1
    assert execution.call_count == 1


@pytest.mark.asyncio
async def test_unknown_journal_never_becomes_permission_for_new_admission(respx_mock, tmp_path, monkeypatch):
    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    assert journal.lookup("job-identity", "primary").status == "absent"
    reservation = journal.reserve("job-identity", "primary", verify_authority=True)
    journal.mark_submitted("job-identity", "primary", reservation.entry.operation_id, authority="store-original")

    def unavailable(*args, **kwargs):
        raise journal.OperationJournalUnavailableError("journal cannot be read")

    with monkeypatch.context() as patch:
        patch.setattr(journal, "_connection", unavailable)
        assert journal.lookup("job-identity", "primary").status == "unknown"
        with pytest.raises(journal.OperationJournalUnavailableError):
            await extract(source, JobOperations("job-identity", OperationRegistry()))
    recovered = journal.lookup("job-identity", "primary")
    assert recovered.status == "found"
    assert recovered.entry.operation_id == reservation.entry.operation_id
    assert recovered.entry.authority == "store-original"
    assert not respx_mock.calls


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


@pytest.mark.asyncio
@pytest.mark.parametrize("body_identity", [None, 42, "UNKNOWN", "store-other"])
@pytest.mark.parametrize("header_identity", [None, "store-original"])
@pytest.mark.parametrize("status,code,error,state", [
    (409, "operation_cancelled", ToolboxOperationCancelled, "cancelled"),
    (502, "provider_output_invalid", ToolboxProviderOutputInvalid, "failed"),
])
async def test_invalid_error_body_echo_preserves_the_original_typed_outcome(
    respx_mock, tmp_path, body_identity, header_identity, status, code, error, state,
):
    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    respx_mock.get(DISCOVERY).respond(200, json={"authority_id": "store-original"})
    respx_mock.post(EXECUTE).respond(
        status, headers={} if header_identity is None else {AUTHORITY_ID_HEADER: header_identity},
        json={"code": code, "authority_id": body_identity},
    )
    with pytest.raises(error):
        await extract(source, JobOperations("job-identity", OperationRegistry()))
    assert entry().state == state and entry().authority == "store-original"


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


@pytest.mark.asyncio
async def test_verified_pilot_stages_input_without_operation_identity(respx_mock, tmp_path):
    from acessilia_sdk.toolbox.clients import ToolboxArtifactClient
    from acessilia_sdk.toolbox.operation import ATTEMPT_ID_HEADER, TASK_ID_HEADER

    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    upload = respx_mock.post(BASE + "/v1/artifacts").respond(201, json={"artifact_id": "immutable-input"})
    client = ToolboxArtifactClient(base_url=BASE, api_key="test-key", retries=0)
    try:
        result = await ToolboxManifestExtractor()._upload_source_artifact(
            client, source, use_artifact_store=True,
            toolbox_config=toolbox_config(verify_authority=True),
            operations=JobOperations("job-identity", OperationRegistry()),
        )
        assert result == ("immutable-input", True, None)
        request = upload.calls.last.request
        assert all(header not in request.headers for header in (
            OPERATION_ID_HEADER, TASK_ID_HEADER, ATTEMPT_ID_HEADER, EXPECTED_AUTHORITY_ID_HEADER,
        ))
        assert journal.lookup("job-identity", "upload").status == "absent"
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_verified_pilot_upload_failure_never_falls_back_to_direct_send(respx_mock, tmp_path):
    from acessilia_sdk.toolbox.clients import ToolboxArtifactClient
    from tests.core_config_support import fusion_config

    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    upload = respx_mock.post(BASE + "/v1/artifacts").mock(side_effect=httpx.ReadTimeout("staging unavailable"))
    execution = respx_mock.post(EXECUTE).respond(200, json=SAMPLE_TOOLBOX_RESPONSE)
    artifacts = ToolboxArtifactClient(base_url=BASE, api_key="test-key", retries=0)
    structure = ToolboxStructureClient(base_url=BASE, api_key="test-key", retries=0)
    try:
        with pytest.raises(ToolboxTimeout):
            await ToolboxManifestExtractor()._extract_with(
                structure, artifacts, source, use_artifact_store=True,
                toolbox_config=toolbox_config(verify_authority=True),
                fusion_config=fusion_config(mode="single"), data_dir=tmp_path,
                operations=JobOperations("job-identity", OperationRegistry()),
            )
        assert upload.call_count == 1 and not execution.called
        assert journal.lookup("job-identity", "primary").status == "absent"
    finally:
        await artifacts.close()
        await structure.close()


@pytest.mark.asyncio
async def test_verified_pilot_refuses_missing_artifact_store(tmp_path):
    from acessilia_sdk.toolbox import ToolboxContractViolation

    source = tmp_path / "input.pdf"
    source.write_bytes(b"%PDF-test")
    with pytest.raises(ToolboxContractViolation, match="requires an artifact store"):
        await ToolboxManifestExtractor()._upload_source_artifact(
            None, source, use_artifact_store=False,
            toolbox_config=toolbox_config(verify_authority=True), operations=None,
        )
