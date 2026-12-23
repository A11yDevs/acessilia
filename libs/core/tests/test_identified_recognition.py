"""The identified recognition port as the Core uses it, without any service (#1068)."""

from __future__ import annotations

import json

import pytest
from pddl_support import build_element, build_manifest

from acessilia_core.identified_recognition import (
    RECOGNITION_NOT_PREPARED,
    IdentifiedRecognition,
    RecognitionInputMismatch,
    RecognitionUnavailable,
    identified_recognition,
    prepare_recognitions,
    recognition_call_id,
    recognize_prepared,
    retained_preparation,
)
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired, automatic_recovery

IMAGE = b"\x89PNG\r\n\x1a\ncrop"
ELEMENTS = [build_element(name, "formula", text="x+y") for name in ("a", "b", "c")]


def command(element, *, provider="fixture", hint="x+y"):
    return identified_recognition(
        build_manifest(ELEMENTS, []), element, IMAGE, provider=provider, text_layer_hint=hint
    )


class Port:
    def __init__(self, retained=()):
        self.kept = {item.call.target_id: item for item in retained}
        self.prepared: list[list[str]] = []
        self.recognized: list[str] = []
        self.failures: dict[str, BaseException] = {}

    def retained(self, call_id, target_id):
        return self.kept.get(target_id)

    def prepare(self, requests, unavailable=()):
        assert self.recognized == []
        self.unavailable = [item.target_id for item in unavailable]
        self.prepared.append([item.call.target_id for item in requests])

    def recognize(self, request, *, plan_binding=None):
        target = request.call.target_id
        self.recognized.append(target)
        if target in self.failures:
            raise self.failures[target]
        return target


def test_a_run_has_no_identified_recognition_by_default():
    assert RunPorts.none().identified_recognitions is None


def test_the_call_names_the_formula_as_it_is_now():
    element = build_element("a", "formula", text="x+y")
    same = build_element("a", "formula", text="x+y")
    assert recognition_call_id(element) == recognition_call_id(same)
    same.text = "x^2"
    assert recognition_call_id(element) != recognition_call_id(same)


def test_provider_and_parameters_change_the_request_and_not_the_call():
    first, second = command(ELEMENTS[0]), command(ELEMENTS[0], provider="other")
    assert first.call.call_id == second.call.call_id
    assert first.call.request_fingerprint != second.call.request_fingerprint
    assert command(ELEMENTS[0], hint=None).call.request_fingerprint != first.call.request_fingerprint


def test_a_retained_command_reads_back_equal():
    request = command(ELEMENTS[0])
    stored = json.loads(json.dumps(request.as_payload()))
    assert IdentifiedRecognition.from_payload(stored) == request


@pytest.mark.parametrize(("field", "value"), [
    ("provider", "other"), ("language", "en"), ("parameters", {}), ("input", {}),
])
def test_a_changed_retained_command_is_refused(field, value):
    with pytest.raises(RecognitionInputMismatch):
        IdentifiedRecognition.from_payload({**command(ELEMENTS[0]).as_payload(), field: value})


def without_crop(element):
    return RecognitionUnavailable(recognition_call_id(element), element.id, "no_crop")


def test_a_retained_reason_reads_back_equal_and_a_changed_one_is_refused():
    reason = without_crop(ELEMENTS[0])
    stored = json.loads(json.dumps(reason.as_payload()))
    assert retained_preparation(stored) == reason
    assert retained_preparation(command(ELEMENTS[0]).as_payload()) == command(ELEMENTS[0])
    for damaged in (None, {}, {**stored["unavailable"], "reason": ""}, {**stored["unavailable"], "x": "y"}):
        with pytest.raises(RecognitionInputMismatch):
            retained_preparation({"unavailable": damaged})


@pytest.mark.asyncio
async def test_all_calls_are_prepared_at_once_and_only_missing_ones_are_built():
    built = []

    def build(element):
        built.append(element.id)
        return without_crop(element) if element.id == "c" else command(element)

    port = Port(retained=[command(ELEMENTS[0])])
    requests, unavailable = await prepare_recognitions(port, ELEMENTS, build, concurrency=2)
    assert unavailable == [without_crop(ELEMENTS[2])] and port.unavailable == ["c"]
    assert sorted(built) == ["b", "c"] and port.prepared == [["a", "b"]]
    assert await recognize_prepared(port, requests, concurrency=2) == ["a", "b"]


@pytest.mark.asyncio
async def test_a_retained_reason_is_not_built_or_retained_again():
    port = Port(retained=[command(ELEMENTS[0])])
    port.kept["b"] = without_crop(ELEMENTS[1])
    with automatic_recovery():
        requests, unavailable = await prepare_recognitions(port, ELEMENTS[:2], command, concurrency=2)
    assert [item.call.target_id for item in requests] == ["a"]
    assert unavailable == [without_crop(ELEMENTS[1])] and port.unavailable == []


@pytest.mark.asyncio
async def test_recovery_builds_nothing():
    with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired) as suspended:
        await prepare_recognitions(Port(), ELEMENTS, command, concurrency=1)
    assert suspended.value.reason == RECOGNITION_NOT_PREPARED


@pytest.mark.asyncio
async def test_a_suspension_is_raised_as_itself_after_every_call_ended():
    port = Port()
    port.failures = {"a": ValueError("defect"), "b": ToolboxRecoveryRequired("uncertain")}
    with pytest.raises(ToolboxRecoveryRequired, match="reconciliation"):
        await recognize_prepared(port, [command(item) for item in ELEMENTS], concurrency=1)
    assert port.recognized == ["a", "b", "c"]
    del port.failures["b"]
    with pytest.raises(ValueError, match="defect"):
        await recognize_prepared(port, [command(item) for item in ELEMENTS], concurrency=1)
