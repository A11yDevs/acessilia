"""What an attempt records when the Toolbox's identity is refused (#1280).

With ``TOOLBOX_VERIFY_AUTHORITY`` on, a refusal before the request is sent is a
decided failure. One that arrives with the answer is not: the instance may hold
a result, so the journal keeps the operation unresolved and no state is recorded
beside it.
"""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import httpx
import pytest

from acessilia_core.manifest import toolbox_inline_math
from acessilia_core.manifest.toolbox_docstruct_capabilities import (
    AUTHORITY_ERRORS,
    outcome_unknown,
)
from acessilia_core.manifest.toolbox_table_normalize import verify_linearizable
from acessilia_core.pipeline.fusion_compare_wire import element_payload, page_input
from acessilia_core.pipeline.toolbox_fusion_compare import (
    compare_context,
    compare_operation,
)
from acessilia_core.ports import FailedCall, RunPorts, failed_call
from acessilia_sdk.toolbox import (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxProviderOutputInvalid,
)
from acessilia_sdk.toolbox.clients import ToolboxTableNormalizeClient
from acessilia_sdk.toolbox.clients.json_document import JsonDocumentCapabilityClient
from acessilia_sdk.toolbox.operation import AUTHORITY_ID_HEADER
from backend.config.settings import settings
from backend.services import operation_journal as journal
from backend.services.operation_registry import JobOperations, OperationRegistry
from tests.core_config_support import toolbox_config
from tests.pddl_support import build_element, build_manifest

BASE = "http://authority.test"
JOB = "job-refused"
STORE = {AUTHORITY_ID_HEADER: "store-a"}
TOOLBOX = toolbox_config(
    base_url=BASE, api_key="test-key", retries=0, use_remote_cache=False, verify_authority=True
)
TABLE = {
    "caption": "People",
    "header": [{"cells": [{"text": "Name", "header": True, "scope": "col"}]}],
    "body": [{"cells": [{"text": "Ana"}]}],
}


class Records:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def record(self, decision: dict[str, Any]) -> None:
        self.records.append(dict(decision))


def _table(ports: RunPorts) -> None:
    manifest = build_manifest([build_element("t-1", "table", metadata={"table_ast": TABLE})], [])
    asyncio.run(verify_linearizable(manifest, element_id="t-1", table_ast=TABLE, toolbox=TOOLBOX, ports=ports))


def _inline_math(ports: RunPorts) -> None:
    manifest = build_manifest([build_element("p-1", "paragraph", text="x = 1")], [])
    request = toolbox_inline_math.parameters(pages=[1], policy="fonts", elements=[], overlays=[])
    asyncio.run(toolbox_inline_math.mark_inline_math(
        manifest, request, source_path=None, artifact_id="sha256:" + "a" * 64, toolbox=TOOLBOX, ports=ports,
    ))


def _fusion(ports: RunPorts) -> None:
    element = build_element("p-1", "paragraph", text="Text.")
    element.page_number = 1
    page = page_input(1, primary=[element_payload(element, page_number=1)], secondary=[])
    compare_operation(
        [page], operation="skeleton_order", toolbox=TOOLBOX, ports=ports, target_id="ob-1",
        context=compare_context(
            build_manifest([element], []), primary_provider="docling", secondary_provider="mineru"
        ),
        target_ids={1: ("p-1",)},
    )


CALLS = {
    "document.table.normalize": _table,
    "document.math.mark_inline": _inline_math,
    "document.fusion.compare": _fusion,
}


@pytest.fixture(autouse=True)
def isolated_journal(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    journal.reset_migration_cache()
    # The session answers this call without HTTP (``tests/conftest.py``).
    monkeypatch.setattr(
        ToolboxTableNormalizeClient, "execute_document", JsonDocumentCapabilityClient.execute_document
    )
    yield
    journal.reset_migration_cache()


@pytest.fixture(params=CALLS)
def call(request, respx_mock):
    """One call of the capability, with its mocked routes and what it recorded."""
    return Call(request.param, respx_mock)


class Call:
    def __init__(self, capability: str, router) -> None:
        self.run = CALLS[capability]
        self.discovery = router.get(f"{BASE}/v1/operations/authority")
        self.discovery.respond(200, headers=STORE, json={"authority_id": "store-a"})
        self.execution = router.post(url__startswith=f"{BASE}/v1/capabilities/{capability}")

    def attempt(self, error: type[Exception]) -> list[dict[str, Any]]:
        """The records of an attempt that ends in ``error``."""
        ports, records = RunPorts.none(), Records()
        object.__setattr__(ports, "operations", JobOperations(JOB, OperationRegistry()))
        object.__setattr__(ports, "capability_records", records)
        with pytest.raises(error) as raised:
            self.run(ports)
        assert failed_call(raised.value).operation_id == self.row().operation_id
        return records.records

    @staticmethod
    def row():
        [row] = journal.list_task_entries(JOB)
        return row


def test_an_invalid_answer_is_a_decided_failure_that_names_its_operation(call):
    call.execution.respond(200, headers=STORE, json={"status": "succeeded", "document": {}})

    [record] = call.attempt(ToolboxProviderOutputInvalid)

    assert call.row().authority == "store-a"
    assert (record["applied"], record["operation_id"]) == ("failed", call.row().operation_id)


def test_a_refusal_before_the_request_is_a_decided_failure(call):
    call.discovery.respond(404)

    [record] = call.attempt(ToolboxAuthorityUnconfirmed)

    assert not call.execution.called
    assert call.row().state == "reserved"
    assert (record["applied"], record["reason"]) == ("failed", "ToolboxAuthorityUnconfirmed")
    assert record["operation_id"] == call.row().operation_id


@pytest.mark.parametrize(
    "answer, error",
    [
        (httpx.Response(200, json={}), ToolboxAuthorityUnconfirmed),
        (httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-b"}, json={}), ToolboxAuthoritySubstituted),
        (httpx.Response(409, headers=STORE, json={"code": "authority_mismatch"}),
         ToolboxAuthorityMismatch),
    ],
    ids=["unconfirmed", "substituted", "refused-by-the-server"],
)
def test_a_refusal_after_the_request_records_no_state(call, answer, error):
    call.execution.mock(return_value=answer)

    assert call.attempt(error) == []
    assert (call.row().state, call.row().authority) == ("unresolved", "store-a")


def test_a_refusal_on_resume_does_not_decide_the_earlier_request(call):
    call.execution.mock(return_value=httpx.Response(200, json={}))
    call.attempt(ToolboxAuthorityUnconfirmed)
    call.discovery.respond(404)

    assert call.attempt(ToolboxAuthorityUnconfirmed) == []
    assert call.execution.call_count == 1
    assert call.row().state == "unresolved"


@pytest.mark.parametrize("error", AUTHORITY_ERRORS)
def test_a_refusal_of_unknown_origin_may_have_been_admitted(error):
    assert failed_call(error("refused")) == FailedCall(operation_id=None, maybe_admitted=True)
    assert outcome_unknown(error("refused"))


@pytest.mark.asyncio
async def test_concurrent_refusals_keep_their_own_operation(respx_mock):
    """One is refused before its request while the other waits for its answer."""
    operations, records = JobOperations(JOB, OperationRegistry()), Records()
    ports = RunPorts.none()
    object.__setattr__(ports, "operations", operations)
    object.__setattr__(ports, "capability_records", records)
    sent, probed = asyncio.Event(), asyncio.Event()

    async def answer(_request):
        sent.set()
        await probed.wait()
        return httpx.Response(200, json={})

    async def refuse(_request):
        await sent.wait()
        probed.set()
        return httpx.Response(404)

    respx_mock.get(f"{BASE}/v1/operations/authority").respond(
        200, headers=STORE, json={"authority_id": "store-a"}
    )
    respx_mock.post(url__startswith=f"{BASE}/v1/capabilities/").mock(side_effect=answer)
    respx_mock.get("http://other.test/v1/operations/authority").mock(side_effect=refuse)

    async def ask(element_id, base_url):
        manifest = build_manifest(
            [build_element(element_id, "table", metadata={"table_ast": TABLE})], []
        )
        toolbox = dataclasses.replace(TOOLBOX, base_url=base_url)
        await verify_linearizable(
            manifest, element_id=element_id, table_ast=TABLE, toolbox=toolbox, ports=ports
        )

    errors = await asyncio.wait_for(
        asyncio.gather(ask("t-1", BASE), ask("t-2", "http://other.test"), return_exceptions=True), 10
    )

    assert [type(error) for error in errors] == [ToolboxAuthorityUnconfirmed] * 2
    answered, refused = map(failed_call, errors)
    assert (answered.maybe_admitted, refused.maybe_admitted) == (True, False)
    states = {row.operation_id: row.state for row in journal.list_task_entries(JOB)}
    assert states == {answered.operation_id: "unresolved", refused.operation_id: "reserved"}
    assert [record["operation_id"] for record in records.records] == [refused.operation_id]
