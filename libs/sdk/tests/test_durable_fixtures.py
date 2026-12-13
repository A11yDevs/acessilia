"""Shape check of the interoperable durable-operation fixtures (#639 SDK-05 item 2).

Validates structure only, against the wire shapes the SDK durable client
expects. It does not exercise the client (item 3) and performs no HTTP.
"""

from __future__ import annotations

import re

import pytest
from durable_fixtures import CASES, FIXTURE_DIR, load_all, load_fixture

PROFILE = "operations.v1-candidate"
DISPOSITIONS = {"admitted", "observed", "replayed", "attempt_refused", "conflict", "unresolved"}
STATUS_KEYS = {
    "contract_version", "authority_id", "operation_id", "capability", "capability_version",
    "provider", "state", "terminal", "cancel_requested", "result_availability",
    "admitted_at", "attempt", "retention",
}
RESULT_KEYS = {
    "contract_version", "authority_id", "operation_id", "status", "capability",
    "capability_version", "provider", "artifacts", "document", "provenance", "attempt", "retention",
}
# Values the merged Toolbox emits (core/durable_operations_policy.py at SOURCE_COMMIT).
STATES = {"queued", "running", "reconciling", "finished", "failed", "cancelled"}
TERMINAL = {"finished", "failed", "cancelled"}
RESULT_AVAILABILITY = {"pending", "available", "withheld_cancelled", "none_failed", "expired"}
PHYSICAL_EXECUTION = {"idle", "active", "possibly_active", "drained"}
SOURCE_COMMIT = "898603e72ee5881bf43d94920457028e57125c27"


def test_every_required_case_is_versioned() -> None:
    assert {p.stem for p in FIXTURE_DIR.glob("*.json")} == set(CASES)


@pytest.mark.parametrize("case", CASES)
def test_envelope_and_metadata(case: str) -> None:
    doc = load_fixture(case)
    assert doc["fixture_version"] == 1 and doc["case"] == case and doc["description"]
    assert doc["contract_profile"] == PROFILE
    source = doc["source"]
    assert source["toolbox_pr"] == 324 and source["toolbox_merge_commit"] == SOURCE_COMMIT
    assert doc["retention_parameters"] == {
        "result_ttl_seconds": 86400, "marker_ttl_seconds": 604800,
        "artifact_grace_seconds": 300,
        "scope": "Toolbox pilot parameters decided 2026-12-13; Toolbox-local, not Core S2/S4",
    }
    candidate = doc["adr_0044_candidate_fields"]
    assert "candidate" in candidate["status"] and candidate["response_fields"]
    assert {"operation_id", "task_id", "authority_id"} <= set(doc["identity"])
    assert "ADR-0019" in doc["identity"]["attempt_id_semantics"]


@pytest.mark.parametrize("case", CASES)
def test_exchanges_have_the_wire_shape_the_client_expects(case: str) -> None:
    doc = load_fixture(case)
    identity = doc["identity"]
    seen: set[str] = set()
    assert doc["exchanges"]
    for ex in doc["exchanges"]:
        req = ex["request"]
        assert req["method"] in {"GET", "POST"} and req["path"].startswith("/v1/")
        headers = req["headers"]
        assert headers["X-Acessilia-Operation-Id"] == identity["operation_id"]
        assert headers["X-Acessilia-Task-Id"] == identity["task_id"]
        assert headers["X-Acessilia-Expected-Authority-Id"]
        attempt = headers["X-Acessilia-Attempt-Id"]
        assert attempt not in seen, "attempt_id identifies one HTTP attempt (ADR-0019)"
        seen.add(attempt)
        if ex["step"] == "submit":
            assert req["path"] == "/v1/capabilities/math.recognize:submit"
            assert headers["Content-Type"] == "application/json"
            assert headers["X-Acessilia-Operations-Profile"] == PROFILE
            assert re.fullmatch(r"sha256:[0-9a-f]{64}", req["json"]["artifact_id"])
        # Exactly one of a response or a transport failure.
        assert ("response" in ex) != ("transport_failure" in ex)
        if "transport_failure" in ex:
            assert ex["transport_failure"] in {"read_timeout", "connect_error"}
            continue
        resp = ex["response"]
        body = resp["json"]
        assert resp["headers"]["X-Acessilia-Authority-Id"]
        if resp["status"] >= 400:
            assert isinstance(body["code"], str) and isinstance(body["message"], str)
            assert set(body) <= {"code", "message", "details"}
        elif ex["step"] == "authority":
            assert set(body) == {"contract_version", "authority_id"}
        elif ex["step"] == "cancel":
            assert {"state", "cancel_requested", "terminal", "physical_execution"} <= set(body)
        elif ex["step"] == "result":
            assert RESULT_KEYS <= set(body) and body["status"] == "succeeded"
        else:
            assert STATUS_KEYS <= set(body) and body["contract_version"] == PROFILE
            assert body["operation_id"] == identity["operation_id"]
            if ex["step"] == "submit":
                assert resp["status"] in {200, 202} and isinstance(body["deduplicated"], bool)
                assert (resp["status"] == 200) == body["deduplicated"]
            assert set(body["retention"]) == {
                "earliest_retained_at", "result_expires_at", "marker_expires_at"}


@pytest.mark.parametrize("case", CASES)
def test_expectations_reference_exchanges_and_use_known_dispositions(case: str) -> None:
    doc = load_fixture(case)
    steps = {ex["step"] for ex in doc["exchanges"]}
    assert doc["expect"]
    for exp in doc["expect"]:
        assert exp["step"] in steps
        if "disposition" in exp:
            assert exp["disposition"] in DISPOSITIONS
        if "index" in exp:
            assert 0 <= exp["index"] < len(doc["exchanges"])
            assert doc["exchanges"][exp["index"]]["step"] == exp["step"]


def test_api_contract_constants_recorded_from_toolbox_pr_324() -> None:
    docs = load_all()
    for ex in (e for d in docs.values() for e in d["exchanges"] if e["step"] == "submit"):
        status = ex.get("response", {}).get("status")
        code = ex.get("response", {}).get("json", {}).get("code")
        if code == "authority_mismatch":
            assert status == 409
    codes = {
        ex["response"]["json"]["code"]: ex["response"]["status"]
        for d in docs.values() for ex in d["exchanges"]
        if "response" in ex and ex["response"]["status"] >= 400
    }
    assert codes["operation_cancelled"] == 409
    assert codes["operation_result_expired"] == 410
    assert codes["operation_conflict"] == codes["authority_mismatch"] == 409


def test_cancellation_is_terminal_never_recoverable() -> None:
    doc = load_fixture("cancellation")
    result = next(e for e in doc["expect"] if e["step"] == "result")
    assert (result["code"], result["recoverable"]) == ("operation_cancelled", False)
    ack = next(e for e in doc["exchanges"] if e["step"] == "cancel")["response"]["json"]
    assert ack["cancel_requested"] is True and ack["terminal"] is False
    assert ack["physical_execution"] == "possibly_active"


def test_uncertain_admission_covers_loss_and_pre_admission_proof() -> None:
    doc = load_fixture("uncertain_admission")
    assert doc["exchanges"][0]["transport_failure"] == "read_timeout"
    proof = doc["exchanges"][2]["response"]["json"]["details"]
    assert proof == {"admission_committed": False, "refusal_stage": "pre_admission"}
    ids = {e["request"]["headers"]["X-Acessilia-Operation-Id"] for e in doc["exchanges"]}
    assert len(ids) == 1, "a transport retry preserves operation_id"


def _status_bodies(doc: dict) -> list[dict]:
    return [
        ex["response"]["json"] for ex in doc["exchanges"]
        if "response" in ex and ex["response"]["status"] < 400 and "state" in ex["response"]["json"]
        and ex["step"] in {"submit", "status"}
    ]


@pytest.mark.parametrize("case", CASES)
def test_status_values_and_invariants_match_the_toolbox_policy(case: str) -> None:
    for body in _status_bodies(load_fixture(case)):
        assert body["state"] in STATES
        assert body["result_availability"] in RESULT_AVAILABILITY
        assert body["physical_execution"] in PHYSICAL_EXECUTION
        assert body["terminal"] == (body["state"] in TERMINAL)
        assert (body["completed_at"] is not None) == body["terminal"]
        if body["attempt"]["execution_attempt_number"] == 0:
            assert body["physical_execution"] == "idle", "no attempt rows means idle"
        if body["state"] == "cancelled":
            assert body["result_availability"] == "withheld_cancelled"
        if body["result_availability"] == "available":
            assert body["state"] == "finished"
        if body["result_availability"] == "expired":
            assert body["state"] == "finished"


def test_cancel_acknowledgement_uses_toolbox_physical_values() -> None:
    ack = next(e for e in load_fixture("cancellation")["exchanges"] if e["step"] == "cancel")
    assert ack["response"]["json"]["physical_execution"] in PHYSICAL_EXECUTION


def test_result_attempt_matches_the_status_attempt() -> None:
    doc = load_fixture("success")
    by_step = {e["step"]: e["response"]["json"] for e in doc["exchanges"] if "response" in e}
    assert by_step["result"]["attempt"] == by_step["status"]["attempt"]
    assert by_step["result"]["retention"] == by_step["status"]["retention"]


def test_authority_mismatch_is_recorded_unresolved_with_the_named_authority() -> None:
    """Architect decision: another authority's 409 authority_mismatch is not a conflict.

    The client test replays this fixture and asserts the same disposition, so the
    recorded expectation and the client behaviour cannot diverge.
    """
    doc = load_fixture("conflicting_identity")
    exp = next(e for e in doc["expect"] if e.get("code") == "authority_mismatch")
    assert exp["disposition"] == "unresolved"
    ex = doc["exchanges"][exp["index"]]
    named = ex["response"]["headers"]["X-Acessilia-Authority-Id"]
    assert named != ex["request"]["headers"]["X-Acessilia-Expected-Authority-Id"]
    other = next(e for e in doc["expect"] if e.get("code") == "operation_conflict")
    assert other["disposition"] == "conflict"
