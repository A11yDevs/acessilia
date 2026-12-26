"""The Toolbox cuts the repetition of a salvaged vision answer (#1305)."""

from __future__ import annotations

import ast
import json
import re
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from core_config_support import core_config, model_config, toolbox_config
from operations_support import FakeOperations
from pddl_support import build_element, build_manifest
from pydantic import ValidationError
from visual_context_support import fake_visual_context_envelope, unavailable

import acessilia_core
from acessilia_core.agents import vision_agent
from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.agents.salvage import (
    RegionOwner,
    SalvageRefused,
    salvage_truncated_description,
)
from acessilia_core.capability_records import capability_failure_counts
from acessilia_core.manifest.toolbox_docstruct_capabilities import AUTHORITY_ERRORS
from acessilia_core.manifest.toolbox_visual_context import collapse_description
from acessilia_core.manifest.visual_context_wire import MAX_DESCRIPTION
from acessilia_core.pipeline.enrichment.common import propagating_task_group
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.clients import ToolboxVisualContextClient
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityUnconfirmed,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
)
from acessilia_sdk.toolbox.operation import (
    AUTHORITY_ID_HEADER,
    EXPECTED_AUTHORITY_ID_HEADER,
)
from docstruct.fusion.repetition import collapse

TOOLBOX = toolbox_config()
INTRO = "The table of the elements, on a blue background."
LOOP = f"{INTRO} " + "Ununennium, " * 1500
HOST = "http://toolbox-render.test"
EXECUTE = f"{HOST}/v1/capabilities/document.visual.context:execute"


class Records(list):
    """The run's ``CapabilityRecords`` port, kept in memory."""

    record = list.append


def _owner(operations=None, target: str = "pic-1", **fields) -> RegionOwner:
    ports = replace(RunPorts.none(), operations=operations, capability_records=Records())
    return RegionOwner(build_manifest([build_element("pic-1", "picture")], []), target, ports, **fields)


def _cut_answer(description: str) -> ValidationError:
    """The error of an answer cut off inside ``description``."""
    raw = '{"kind": "description", "description": ' + json.dumps(description)[:-1]
    with pytest.raises(ValidationError) as info:
        VisionOutput.model_validate_json(raw)
    return info.value


async def _salvage(owner: RegionOwner, text: str = LOOP, toolbox=TOOLBOX) -> VisionOutput | None:
    return await salvage_truncated_description(_cut_answer(text), owner=owner, toolbox=toolbox)


async def _collapsed(text: str) -> str:
    owner = _owner()
    outcome = await collapse_description(
        owner.manifest, element_id="pic-1", text=text, toolbox=TOOLBOX, ports=owner.ports
    )
    assert outcome.answer is not None
    return outcome.answer.text


# ── The text: what the Docstruct function gave before the migration ──────────


@pytest.mark.asyncio
@pytest.mark.parametrize("copies", [4, 5, 6, 8])
@pytest.mark.parametrize("size", [1, 2, 5, 12])
@pytest.mark.parametrize("before", [5_900, 5_970, 5_995, 6_000, 12_000])
async def test_a_long_text_is_cut_as_docstruct_cut_it(visual_context, copies, size, before) -> None:
    """The loops around character 6,000 are the ones a split in parts got wrong."""
    prefix = " ".join(f"word{index}" for index in range(3_000))[:before]
    loop = " ".join(f"loop{index}" for index in range(size))
    text = prefix + f" {loop}" * copies + "\n\nThe  end,\twith its spacing"

    assert await _collapsed(text) == collapse(text, [], 5, 12)[0].strip()
    [request] = visual_context.requests
    assert request["description"] == text


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "a" * 6_001,
    "a" * MAX_DESCRIPTION,
    " ".join(["word"] * 4) * 2_000,
    "line one\n\n\tline two  \n" * 3 + "x" * 7_000 + "\n \n end",
], ids=["one-token", "the-bound", "no-loop", "white-space"])
async def test_a_text_at_the_edges_is_cut_as_docstruct_cut_it(visual_context, text) -> None:
    assert await _collapsed(text) == collapse(text, [], 5, 12)[0].strip()


@pytest.mark.asyncio
async def test_the_request_carries_only_the_text(visual_context) -> None:
    assert await _collapsed("one " * 20 + "two") == "one two"
    [request] = visual_context.requests
    assert request["collapse_repetition"] is True
    assert request["scene_text"] == request["surrounding_text"] == request["mentioned_elements"] == []


@pytest.mark.asyncio
async def test_a_last_sentence_that_ended_is_kept(visual_context) -> None:
    salvaged = await _salvage(_owner(), f"{INTRO} It has colours. ")
    assert salvaged is not None and salvaged.description == f"{INTRO} It has colours."


@pytest.mark.asyncio
async def test_a_fragment_is_dropped_without_a_call(visual_context) -> None:
    assert await _salvage(_owner(), "A table.") is None
    assert visual_context.requests == []


# ── The journal, the record and the marker ───────────────────────────────────


@pytest.mark.asyncio
async def test_a_salvage_is_journaled_and_recorded_as_adopted(visual_context) -> None:
    operations = FakeOperations()
    owner = _owner(operations)

    assert (await _salvage(owner)).description == INTRO

    [begun] = operations.begins
    assert begun["capability"] == "document.visual.context@1" and begun["request_fingerprint"]
    assert operations.finished == [("op-1", "finished", True)]
    [record] = owner.ports.capability_records
    assert (record["applied"], record["target_ids"], record["operation_id"]) == ("adopted", ["pic-1"], "op-1")
    assert record["response_fingerprint"] and record["versions"]


@pytest.mark.asyncio
async def test_two_elements_with_the_same_text_are_two_operations(visual_context) -> None:
    operations = FakeOperations()
    for target in ("pic-1", "pic-2"):
        await _salvage(_owner(operations, target))

    first, second = operations.begins
    assert first["kind"] != second["kind"]
    assert first["request_fingerprint"] != second["request_fingerprint"]


@pytest.mark.asyncio
async def test_a_resumed_salvage_asks_under_the_same_operation(visual_context) -> None:
    operations = FakeOperations()
    for _ in range(2):
        await _salvage(_owner(operations))

    first, second = operations.begins
    assert first == second


@pytest.mark.asyncio
async def test_an_answer_too_short_to_keep_is_recorded_as_not_applied(visual_context) -> None:
    owner = _owner()
    assert await _salvage(owner, "Element. " * 200) is None
    [record] = owner.ports.capability_records
    assert (record["applied"], record["reason"]) == ("not_applied", "description_too_short")


@pytest.mark.asyncio
async def test_without_the_toolbox_the_failure_is_recorded_and_marked(visual_context) -> None:
    visual_context.fail_with = unavailable()
    owner = _owner()
    with pytest.raises(SalvageRefused, match="ToolboxProviderUnavailable"):
        await _salvage(owner)

    [record] = owner.ports.capability_records
    assert (record["applied"], record["reason"]) == ("degraded", "ToolboxProviderUnavailable")
    assert capability_failure_counts(owner.manifest) == {"ToolboxProviderUnavailable": 1}


@pytest.mark.asyncio
async def test_a_region_that_is_no_element_leaves_no_marker(visual_context) -> None:
    visual_context.fail_with = unavailable()
    owner = _owner(target="crop:abc", is_element=False)
    with pytest.raises(SalvageRefused):
        await _salvage(owner)
    assert len(owner.ports.capability_records) == 1
    assert owner.manifest.observations == []


@pytest.mark.asyncio
async def test_a_text_over_the_bound_is_refused_without_a_call(visual_context) -> None:
    with pytest.raises(SalvageRefused, match="TooLarge"):
        await _salvage(_owner(), "word " * (MAX_DESCRIPTION // 5 + 1))
    assert visual_context.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("error", "states"), [
    (ToolboxOperationCancelled("cancelled"), ["cancelled"]),
    # The Toolbox may still answer: no decided state is written.
    (ToolboxOperationWaitTimeout("late"), []),
])
async def test_a_cancellation_and_a_timeout_propagate(visual_context, error, states) -> None:
    visual_context.fail_with = error
    owner = _owner()
    with pytest.raises(type(error)):
        await _salvage(owner)
    assert [record["applied"] for record in owner.ports.capability_records] == states


@pytest.mark.asyncio
async def test_an_invalid_answer_propagates(visual_context) -> None:
    visual_context.mutate = lambda document: document.pop("repetition_collapsed")
    with pytest.raises(ToolboxProviderOutputInvalid):
        await _salvage(_owner())


@pytest.mark.asyncio
async def test_a_task_group_lets_the_error_out_with_its_own_type() -> None:
    async def fail(error: Exception) -> None:
        raise error

    with pytest.raises(ToolboxOperationCancelled):
        async with propagating_task_group() as group:
            group.create_task(fail(ToolboxOperationCancelled("cancelled")))
    with pytest.raises(ExceptionGroup):
        async with propagating_task_group() as group:
            group.create_task(fail(RuntimeError("a defect")))


# ── The agent ────────────────────────────────────────────────────────────────


def _model(monkeypatch, *answers) -> vision_agent.VisionAgent:
    queue = list(answers)

    async def run(*_args, **_kwargs):
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(vision_agent, "_run_with_retry", run)
    return vision_agent.VisionAgent(region_cache=None, toolbox=TOOLBOX, models=model_config())


@pytest.mark.asyncio
async def test_a_refused_salvage_names_both_causes_and_a_later_answer_clears_it(
    visual_context, monkeypatch
) -> None:
    visual_context.fail_with = unavailable()
    whole = VisionOutput(kind="description", description="A table.", language="en", confidence=0.9)
    agent, owner, errors = _model(monkeypatch, _cut_answer(LOOP), whole), _owner(), []

    assert await agent.describe_region(b"png", "embedded_image", errors=errors, owner=owner) is None
    assert re.search(r"ValidationError.*the Toolbox failed: ToolboxProviderUnavailable", errors[0])
    assert capability_failure_counts(owner.manifest)

    assert await agent.describe_region(b"png", "embedded_image", errors=errors, owner=owner) == whole
    assert capability_failure_counts(owner.manifest) == {}


@pytest.mark.asyncio
async def test_a_region_without_an_owner_is_not_salvaged(visual_context, monkeypatch) -> None:
    agent = _model(monkeypatch, _cut_answer(LOOP))
    assert await agent.describe_region(b"png", "embedded_image") is None
    assert visual_context.requests == []


# ── The authority, over HTTP ─────────────────────────────────────────────────


#: The published client call, before the suite's stand-in replaces it.
SEND = ToolboxVisualContextClient.execute_document
VERIFIED = core_config(toolbox={"verify_authority": True}).toolbox


@pytest.fixture
def execute(respx_mock, monkeypatch):
    """The capability's HTTP route, behind the real client."""
    monkeypatch.setattr(ToolboxVisualContextClient, "execute_document", SEND)
    return respx_mock.post(EXECUTE).mock(side_effect=_answer)


def _answer(request: httpx.Request) -> httpx.Response:
    body = request.content.decode()
    start = body.index('{"')
    sent, _ = json.JSONDecoder().raw_decode(body[start:])
    return httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-1"}, json={"status": "succeeded", **fake_visual_context_envelope(sent)})


@pytest.mark.asyncio
@pytest.mark.parametrize("journaled", [True, False], ids=["in-a-job", "outside-a-job"])
async def test_the_authority_is_confirmed_before_the_call(respx_mock, execute, journaled) -> None:
    respx_mock.get(f"{HOST}/v1/operations/authority").respond(200, json={"authority_id": "store-1"})
    operations = FakeOperations() if journaled else None

    assert (await _salvage(_owner(operations), toolbox=VERIFIED)).description == INTRO

    assert execute.calls.last.request.headers[EXPECTED_AUTHORITY_ID_HEADER] == "store-1"
    if operations is not None:
        assert [item["authority"] for item in operations.submitted] == ["store-1"]


@pytest.mark.asyncio
async def test_an_unconfirmed_authority_refuses_before_anything_is_sent(respx_mock, execute) -> None:
    respx_mock.get(f"{HOST}/v1/operations/authority").respond(503)
    operations = FakeOperations()
    owner = _owner(operations)

    with pytest.raises(ToolboxAuthorityUnconfirmed):
        await _salvage(owner, toolbox=VERIFIED)

    assert not execute.called and operations.submitted == []
    assert [record["applied"] for record in owner.ports.capability_records] == ["failed"]


@pytest.mark.asyncio
async def test_an_answer_of_another_authority_is_refused_after_the_call(respx_mock, execute) -> None:
    """The call was sent, so nothing is decided: the journal keeps it to reconcile."""
    respx_mock.get(f"{HOST}/v1/operations/authority").respond(200, json={"authority_id": "store-2"})
    operations = FakeOperations()
    owner = _owner(operations)

    with pytest.raises(AUTHORITY_ERRORS):
        await _salvage(owner, toolbox=VERIFIED)

    assert execute.call_count == 1 and len(operations.submitted) == 1
    assert [state for _, state, _ in operations.finished] == ["unresolved"]
    assert owner.ports.capability_records == []


@pytest.mark.asyncio
async def test_without_the_option_no_authority_is_asked(execute) -> None:
    assert (await _salvage(_owner(FakeOperations()))).description == INTRO
    # A probe would have failed: its route is not mocked.
    assert execute.call_count == 1


# ── The consumers ────────────────────────────────────────────────────────────


def test_every_caller_names_the_owner_of_the_region() -> None:
    """Without an owner a cut description is lost, so no stage may leave it out."""
    package = Path(acessilia_core.__file__).parent
    calls = {
        f"{path.name}:{node.lineno}": {keyword.arg for keyword in node.keywords}
        for path in package.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        and getattr(node.func, "attr", getattr(node.func, "id", None)) in ("describe_region", "_formula_by_vision")
    }
    assert len(calls) == 6
    assert [place for place, passed in calls.items() if "owner" not in passed] == []
