"""Atomic Core acceptance of input-bound, bounded normalization observations."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from email.parser import BytesParser
from email.policy import HTTP
from pathlib import Path

import httpx
import pytest
from core_config_support import core_config
from pddl_support import build_element, build_manifest, build_obligation

from acessilia_core.i18n import reset_request_locale, set_request_locale
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.handlers.text_normalization import (
    _context,
    _handle_norm_fix_method,
    _scope,
)
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
)
from acessilia_sdk.toolbox.operation import (
    AUTHORITY_ID_HEADER,
    EXPECTED_AUTHORITY_ID_HEADER,
)

ENDPOINT = "http://toolbox-render.test/v1/capabilities/document.text.normalize:execute"


def digest(value):
    return "sha256:" + hashlib.sha256(value).hexdigest()


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()


def manifest_for(texts):
    elements = [
        build_element(
            f"e{i}", "paragraph", text=text, metadata={"keep": i}, reading_order=i + 1
        )
        for i, text in enumerate(texts)
    ]
    return build_manifest(
        elements,
        [build_obligation("normalize-text", [e.id for e in elements], ["norm-fix"])],
    )


class Probe:
    def __init__(self):
        self.requests = []
        self.outputs = {}
        self.change = lambda payload: None
        self.before = lambda number: None

    def answer(self, request):
        message = BytesParser(policy=HTTP).parsebytes(
            b"Content-Type: "
            + request.headers["content-type"].encode()
            + b"\r\n\r\n"
            + request.content
        )
        fields = {
            p.get_param("name", header="content-disposition"): p.get_payload(
                decode=True
            )
            for p in message.iter_parts()
        }
        raw = fields["file"]
        self.requests.append((request, raw))
        self.before(len(self.requests))
        targets = json.loads(raw)["targets"]
        results = []
        for target in targets:
            text = self.outputs.get(target["id"], target["text"])
            results.append(
                {
                    **target,
                    "text": text,
                    "input_fingerprint": digest(canonical(target)),
                    "processed": bool(target["text"]),
                    "changed": text != target["text"],
                }
            )
        payload = {
            "status": "succeeded",
            "capability": "document.text.normalize@1",
            "provider": "docstruct-text",
            "document": {
                "results": results,
                "processed_count": sum(t["processed"] for t in results),
                "changed_count": sum(t["changed"] for t in results),
            },
            "provenance": {
                "capability": "document.text.normalize",
                "capability_version": 1,
                "provider": "docstruct-text",
                "provider_version": "1.0.0",
                "input_fingerprints": [digest(raw)],
                "parameters_hash": digest(b"{}"),
                "model_versions": {
                    "runtime": "0.2.0",
                    "docstruct": "0.5.8",
                    "norm_fix": "0.5.8",
                },
            },
        }
        self.change(payload)
        return httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-normalize"}, json=payload)


@pytest.fixture(autouse=True)
def authority(respx_mock):
    return respx_mock.get("http://toolbox-render.test/v1/operations/authority").respond(
        200, headers={AUTHORITY_ID_HEADER: "store-normalize"}, json={"authority_id": "store-normalize"}
    )


@pytest.fixture
def provider(respx_mock):
    probe = Probe()
    respx_mock.post(ENDPOINT).mock(side_effect=probe.answer)
    return probe


def normalize(manifest, ports=None, config=None):
    token = set_request_locale("en_US")
    try:
        return _handle_norm_fix_method(
            manifest,
            "o-1",
            config=config or core_config(toolbox={"verify_authority": True}),
            ports=ports or RunPorts.none(),
        )
    finally:
        reset_request_locale(token)


LEGACY = json.loads(
    (Path(__file__).parent / "fixtures" / "text-normalization-legacy.json").read_text()
)


@pytest.mark.parametrize("case", LEGACY["cases"], ids=lambda case: case["name"])
def test_frozen_original_handler_text_metadata_counts_and_noop_parity(provider, case):
    elements = [
        build_element(
            item["id"],
            "paragraph",
            text=item["text"],
            metadata=deepcopy(item["metadata"]),
            reading_order=i + 1,
        )
        for i, item in enumerate(case["input"])
    ]
    manifest = build_manifest(
        elements,
        [build_obligation("normalize-text", [e.id for e in elements], ["norm-fix"])],
    )
    provider.outputs = {item["id"]: item["text"] for item in case["output"]}
    result = normalize(manifest)
    assert result.success == case["success"] and result.validated == case["validated"]
    assert [
        {"id": e.id, "text": e.text, "metadata": e.metadata} for e in manifest.elements
    ] == case["output"]
    count = sum(bool(item["text"]) for item in case["input"])
    assert len(provider.requests) == bool(count)
    if count:
        assert str(count) in result.message
        assert len(json.loads(provider.requests[0][1])["targets"]) == count


def test_scope_includes_only_requested_targets_in_reading_order(provider):
    manifest = manifest_for(["first", "second", "third"])
    manifest.obligations[0].target_ids = ["e2", "missing", "e0"]
    assert normalize(manifest).success
    assert [t["id"] for t in json.loads(provider.requests[0][1])["targets"]] == [
        "e0",
        "e2",
    ]


@pytest.mark.parametrize(
    "change", ["text", "metadata", "target_ids", "revision", "remove", "order"]
)
def test_current_context_is_rechecked_before_any_update(provider, change):
    manifest = manifest_for(["ﬁ", "ﬁ"])
    provider.outputs = {"e0": "fi", "e1": "fi"}

    def mutate(_):
        if change == "text":
            manifest.elements[0].text = "new revision"
        elif change == "metadata":
            manifest.elements[0].metadata["concurrent"] = True
        elif change == "target_ids":
            manifest.obligations[0].target_ids.pop()
        elif change == "revision":
            manifest.revision += 1
        elif change == "remove":
            manifest.obligations.clear()
        else:
            manifest.elements[0].reading_order = 10

    provider.before = mutate
    result = normalize(manifest)
    assert not result.success and "stale" in result.message
    assert manifest.elements[1].text == "ﬁ"
    assert all("norm_fixed" not in e.metadata for e in manifest.elements)


def test_a_provider_output_invalid_answer_escapes_instead_of_a_failed_result(respx_mock):
    # ADR-0040: a contract violation on the provider's own answer is not a
    # refusal of this batch; a failed MethodResult would let the executor
    # replan into an alternative method (human-review) as though norm-fix
    # merely declined.
    respx_mock.post(ENDPOINT).mock(
        return_value=httpx.Response(502, json={"code": "provider_output_invalid"})
    )
    manifest = manifest_for(["ﬁ"])

    with pytest.raises(ToolboxProviderOutputInvalid):
        normalize(manifest)
    assert all("norm_fixed" not in e.metadata for e in manifest.elements)


@pytest.mark.parametrize("error", ["timeout", "malformed", "old_toolbox"])
def test_later_batch_failure_never_applies_the_successful_prefix(provider, error):
    manifest = manifest_for(["ﬁ"] * 257)
    before = manifest.model_dump()
    provider.outputs = {e.id: "fi" for e in manifest.elements}

    def before_call(number):
        if number == 2 and error == "timeout":
            raise httpx.ReadTimeout("second batch timed out")

    def change(payload):
        if len(provider.requests) == 2:
            if error == "malformed":
                payload["document"]["results"][0]["input_fingerprint"] = (
                    "sha256:" + "0" * 64
                )
            elif error == "old_toolbox":
                payload["provenance"]["capability_version"] = 2

    provider.before, provider.change = before_call, change
    result = normalize(manifest)
    assert not result.success and not result.validated
    assert manifest.model_dump() == before
    assert [len(json.loads(raw)["targets"]) for _, raw in provider.requests] == [256, 1]
    ids = [
        request.headers["X-Acessilia-Operation-Id"] for request, _ in provider.requests
    ]
    assert len(set(ids)) == 2


@pytest.mark.parametrize(
    "bad", ["x" * 1_048_576, "\ud800"], ids=["oversized", "invalid-unicode"]
)
def test_indivisible_invalid_input_never_makes_a_remote_call(provider, bad):
    manifest = manifest_for([bad])
    assert not normalize(manifest).success
    assert not provider.requests
    assert manifest.elements[0].text == bad


def test_long_id_refused_and_missing_obligation_preserves_legacy_failure(provider):
    manifest = manifest_for(["ﬁ"])
    manifest.elements[0].id = "x" * 257
    manifest.obligations[0].target_ids = [manifest.elements[0].id]
    assert not normalize(manifest).success
    manifest.obligations.clear()
    assert not normalize(manifest).success
    assert not provider.requests


class Interrupted(BaseException):
    pass


class Operations:
    job_id = "job-normalize"

    def __init__(self, journal):
        self.journal = journal
        self.active = set()

    def begin(self, slot):
        operation_id = self.journal.setdefault(slot, f"operation-{len(self.journal)}")
        self.active.add(operation_id)
        return operation_id

    def finish(self, operation_id):
        self.active.remove(operation_id)


def test_interrupt_and_rehydrate_retry_original_batches_with_durable_slot_identity(
    provider,
):
    manifest = manifest_for(["ﬁ"] * 257)
    checkpoint = manifest.model_dump_json()
    journal = {}
    operations = Operations(journal)
    provider.outputs = {e.id: "fi" for e in manifest.elements}

    def interrupt(number):
        if number == 2:
            raise Interrupted()

    provider.before = interrupt
    with pytest.raises(Interrupted):
        normalize(manifest, replace(RunPorts.none(), operations=operations))
    assert manifest.model_dump_json() == checkpoint and not operations.active
    original = [
        (req.headers["X-Acessilia-Operation-Id"], raw) for req, raw in provider.requests
    ]
    resumed = ProcessingManifest.model_validate_json(checkpoint)
    provider.before = lambda _: None
    restarted = Operations(journal)
    assert normalize(resumed, replace(RunPorts.none(), operations=restarted)).success
    assert [
        (req.headers["X-Acessilia-Operation-Id"], raw)
        for req, raw in provider.requests[2:]
    ] == original
    assert all(e.text == "fi" and e.metadata["norm_fixed"] for e in resumed.elements)
    assert not restarted.active


def test_operation_identity_is_unchanged_since_the_first_supported_runtime():
    """Captured before the reader accepted newer runtimes; pending jobs rely on it."""
    manifest = manifest_for(["ﬁrst", "second"])
    manifest.manifest_id = "m-1"
    manifest.source.sha256 = "0" * 64
    scope = _scope(_context(manifest, "o-1"), core_config(), RunPorts.none())
    assert scope == "sha256:ceb370834a87a5bf02a159b7dc2319bd925183e2a2c16ffc55ca14e965a85afa"


@pytest.mark.parametrize(
    "provider_version,docstruct,accepted",
    [
        ("1.1.1", "0.6.3", True), ("1.1.1", "0.6.4", True), ("1.1.1", "0.6.5", True),
        ("1.1.1", "0.6.6", True), ("1.1.1", "0.6.7", True), ("1.1.1", "0.6.8", True), ("1.0.0", "0.6.4", False),
    ],
)
def test_the_method_applies_only_answers_of_supported_runtimes(
    provider, provider_version, docstruct, accepted
):
    def answer_as(payload):
        payload["provenance"]["provider_version"] = provider_version
        payload["provenance"]["model_versions"].update(docstruct=docstruct, norm_fix=docstruct)

    provider.change = answer_as
    provider.outputs = {"e0": "fi"}
    manifest = manifest_for(["ﬁ"])
    assert normalize(manifest).success is accepted
    assert manifest.elements[0].text == ("fi" if accepted else "ﬁ")


def _answer_as(provider_version, docstruct):
    def change(payload):
        payload["provenance"]["provider_version"] = provider_version
        payload["provenance"]["model_versions"].update(docstruct=docstruct, norm_fix=docstruct)

    return change


def test_a_toolbox_upgrade_between_batches_resumes_the_original_requests(provider):
    """The restarted Toolbox lost the operations: each id executes its batch again."""
    manifest = manifest_for(["ﬁ"] * 257)
    checkpoint = manifest.model_dump_json()
    journal = {}
    provider.outputs = {e.id: "fi" for e in manifest.elements}
    provider.change = _answer_as("1.1.1", "0.6.3")

    def interrupt(number):
        if number == 2:
            raise Interrupted()

    provider.before = interrupt
    with pytest.raises(Interrupted):
        normalize(manifest, replace(RunPorts.none(), operations=Operations(journal)))
    assert manifest.model_dump_json() == checkpoint

    provider.before = lambda _: None
    provider.change = _answer_as("1.1.1", "0.6.4")
    resumed = ProcessingManifest.model_validate_json(checkpoint)
    assert normalize(resumed, replace(RunPorts.none(), operations=Operations(journal))).success
    sent = [(req.headers["X-Acessilia-Operation-Id"], raw) for req, raw in provider.requests]
    assert sent[2:] == sent[:2] and len(journal) == 2
    # The first batch, already answered once, is sent as the original text, never as
    # its normalized result.
    assert {t["text"] for _, raw in sent for t in json.loads(raw)["targets"]} == {"ﬁ"}
    assert all(e.text == "fi" for e in resumed.elements)


def test_an_identity_the_upgraded_toolbox_refuses_is_not_replaced(respx_mock):
    """The Toolbox still holds the id for the old descriptor: fail, no new id."""
    route = respx_mock.post(ENDPOINT).respond(
        400,
        headers={AUTHORITY_ID_HEADER: "store-normalize"},
        json={
            "error": {
                "code": "invalid_input",
                "message": "operation_id is already used for another request",
                "retryable": False,
            }
        },
    )
    journal = {}
    for _ in range(2):
        manifest = manifest_for(["ﬁ"])
        before = manifest.model_dump()
        ports = replace(RunPorts.none(), operations=Operations(journal))
        assert not normalize(manifest, ports).success
        assert manifest.model_dump() == before
    ids = [call.request.headers["X-Acessilia-Operation-Id"] for call in route.calls]
    assert ids == ["operation-0", "operation-0"] and len(journal) == 1


def test_changed_input_and_cache_policy_use_distinct_journal_slots(provider):
    journal = {}
    operations = Operations(journal)
    ports = replace(RunPorts.none(), operations=operations)
    for text in ("ﬁ", "other input"):
        assert normalize(manifest_for([text]), ports).success
    config = core_config()
    config = replace(config, toolbox=replace(config.toolbox, use_remote_cache=True))
    assert normalize(manifest_for(["other input"]), ports, config).success
    assert len(journal) == 3


@pytest.mark.parametrize(
    "catalogue", ["published", "absent", "new-version", "wrong-provider"]
)
def test_normalization_gate_requires_exact_contract_and_provider(catalogue):
    from acessilia_core.planning import toolbox_gate
    from acessilia_sdk.toolbox import snapshot_from_payloads

    payload = json.loads(
        (Path(__file__).parent / "fixtures" / "toolbox-contract.json").read_text()
    )
    capability = next(
        item
        for item in payload["capabilities"]
        if item["id"] == "document.text.normalize"
    )
    if catalogue == "absent":
        payload["capabilities"].remove(capability)
    elif catalogue == "new-version":
        capability["version"] = 2
    config = core_config()
    if catalogue == "wrong-provider":
        config = replace(
            config,
            toolbox=replace(
                config.toolbox,
                providers={
                    "toolbox_text_normalize_provider": "pure-text",
                },
            ),
        )
    decision = toolbox_gate.evaluate(
        ["norm-fix"],
        snapshot_from_payloads(
            payload["capabilities"], payload["providers"], fetched_at=0
        ),
        mode="enforce",
        config=config,
    )
    assert ("norm-fix" in decision.blocked) == (catalogue != "published")
    selected = "pure-text" if catalogue == "wrong-provider" else "docstruct-text"
    assert decision.catalogue_facts().offers(
        ("document.text.normalize@1", selected)
    ) == (catalogue == "published")
    assert "norm-fix" not in toolbox_gate.LOCAL_METHODS


def test_older_toolbox_without_capability_fails_without_local_repair(respx_mock):
    manifest = manifest_for(["ﬁrst  text"])
    original = manifest.model_dump_json()
    route = respx_mock.post(ENDPOINT).respond(
        404, json={"code": "capability_not_found", "message": "unknown capability"}
    )
    result = normalize(manifest)
    assert not result.success and not result.validated
    assert manifest.model_dump_json() == original
    assert route.call_count == 1


def test_provider_configuration_revision_rotates_journal_identity(provider, respx_mock):
    from types import SimpleNamespace

    journal = {}
    descriptor = {"configuration": "a"}
    retained = {}
    requests = []
    provider.outputs = {"e0": "fi"}

    def execute(request):
        operation_id = request.headers["X-Acessilia-Operation-Id"]
        requests.append((operation_id, request.content))
        if (
            operation_id in retained
            and retained[operation_id] != descriptor["configuration"]
        ):
            return httpx.Response(
                400,
                json={
                    "code": "invalid_input",
                    "message": "operation request identity differs",
                },
            )
        retained[operation_id] = descriptor["configuration"]
        return provider.answer(request)

    respx_mock.post(ENDPOINT).mock(side_effect=execute)

    def run(revision):
        ports = replace(
            RunPorts.none(),
            operations=Operations(journal),
            checkpoints=SimpleNamespace(
                options={"execution": {"processing_model_revision": revision}}
            ),
        )
        return normalize(manifest_for(["ﬁ"]), ports)

    assert run("configuration-a").success
    descriptor["configuration"] = "b"
    assert not run("configuration-a").success
    assert run("configuration-b").success
    assert requests[0][0] == requests[1][0] != requests[2][0]
    assert len(journal) == 2


@pytest.mark.parametrize("failure", ["UNKNOWN", "absent", "401", "404", "timeout"])
def test_unconfirmed_authority_refuses_normalization_before_dispatch(provider, authority, failure):
    if failure == "timeout":
        authority.mock(side_effect=httpx.ReadTimeout("identity timed out"))
    else:
        authority.respond(
            int(failure) if failure in {"401", "404"} else 200,
            json={"authority_id": "UNKNOWN"} if failure == "UNKNOWN" else {},
        )
    manifest = manifest_for(["ﬁ"])
    with pytest.raises(ToolboxAuthorityUnconfirmed):
        normalize(manifest)
    assert not provider.requests
    assert manifest.elements[0].text == "ﬁ"


def test_confirmed_authority_is_sent_on_normalization(provider):
    assert normalize(manifest_for(["ﬁ"])).success
    assert provider.requests[0][0].headers[EXPECTED_AUTHORITY_ID_HEADER] == "store-normalize"


@pytest.mark.parametrize(
    ("status", "code", "error"),
    [(409, "operation_cancelled", ToolboxOperationCancelled),
     (502, "provider_output_invalid", ToolboxProviderOutputInvalid)],
)
def test_terminal_errors_keep_their_type_under_verified_normalization(respx_mock, status, code, error):
    respx_mock.post(ENDPOINT).respond(status, json={"code": code})
    with pytest.raises(error):
        normalize(manifest_for(["ﬁ"]))


def test_normalization_resume_checks_the_bound_identity_at_the_same_url(provider, authority):
    journal, authorities = {}, {}

    class BoundOperations(Operations):
        def authority_for(self, operation_id):
            return authorities.get(operation_id)

        def mark_submitted(self, kind, operation_id, *, attempt_id=None, authority=None):
            authorities[operation_id] = authority

    def timeout(_):
        raise httpx.ReadTimeout("lost normalization response")

    provider.before = timeout
    assert not normalize(
        manifest_for(["ﬁ"]), replace(RunPorts.none(), operations=BoundOperations(journal))
    ).success
    original_id = provider.requests[0][0].headers["X-Acessilia-Operation-Id"]
    assert authorities[original_id] == "store-normalize"
    authority.respond(200, json={"authority_id": "store-replacement"})
    with pytest.raises(ToolboxAuthoritySubstituted):
        normalize(manifest_for(["ﬁ"]), replace(RunPorts.none(), operations=BoundOperations(journal)))
    assert len(provider.requests) == 1
    assert authority.calls.last.request.headers[EXPECTED_AUTHORITY_ID_HEADER] == "store-normalize"

    authority.respond(200, json={"authority_id": "store-normalize"})
    provider.before = lambda _: None
    assert normalize(
        manifest_for(["ﬁ"]), replace(RunPorts.none(), operations=BoundOperations(journal))
    ).success
    request = provider.requests[-1][0]
    assert request.headers["X-Acessilia-Operation-Id"] == original_id
    assert request.headers[EXPECTED_AUTHORITY_ID_HEADER] == "store-normalize"
