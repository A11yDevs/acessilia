"""Verified operational-authority identity for a Toolbox endpoint (#1084/#1085 AR-02).

These are unit tests for :mod:`acessilia_sdk.toolbox.authority` in isolation
(no HTTP client wiring): the probe/confirm/response-check primitives the
reconciled ``_with_failover`` is built on (see ``test_failover.py`` for the
integration-level scenarios through ``ToolboxCapabilityClient``).
"""

from __future__ import annotations

import httpx
import pytest
import respx

from acessilia_sdk.toolbox.authority import (
    AuthorityProbe,
    check_operation_response_authority,
    check_response_authority,
    confirm_authority,
    diagnostic_fingerprint,
    probe_authority,
)
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
)
from acessilia_sdk.toolbox.operation import (
    AUTHORITY_ID_HEADER,
    authority_ids_match,
    current_operation,
    operation_context,
)

BASE_URL = "http://toolbox.test"
BUILD_FIELDS = {"version": "1.2.3", "git_commit": "abc123", "image_tag": "prod"}


async def _probe(router_setup) -> AuthorityProbe:
    with respx.mock() as router:
        router_setup(router)
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            return await probe_authority(http)


# --- probe_authority: confirmed only from a genuinely disclosed field ------


@pytest.mark.asyncio
async def test_probe_confirms_from_the_response_header() -> None:
    probe = await _probe(
        lambda r: r.get(f"{BASE_URL}/v1/operations/authority").mock(
            return_value=httpx.Response(
                200, headers={AUTHORITY_ID_HEADER: "store-abc"}, json={}
            )
        )
    )
    assert probe == AuthorityProbe("confirmed", "store-abc", None, "disclosed")


@pytest.mark.asyncio
async def test_probe_confirms_from_the_body_field_when_no_header() -> None:
    probe = await _probe(
        lambda r: r.get(f"{BASE_URL}/v1/operations/authority").mock(
            return_value=httpx.Response(200, json={"authority_id": "store-xyz"})
        )
    )
    assert probe.outcome == "confirmed"
    assert probe.authority_id == "store-xyz"


@pytest.mark.asyncio
async def test_probe_rejects_conflicting_header_and_body_identity() -> None:
    probe = await _probe(
        lambda r: r.get(f"{BASE_URL}/v1/operations/authority").mock(
            return_value=httpx.Response(
                200,
                headers={AUTHORITY_ID_HEADER: "store-abc"},
                json={"authority_id": "store-other"},
            )
        )
    )
    assert probe.outcome == "failed" and probe.authority_id is None


# --- probe_authority: a build fingerprint is never identity ---------------


@pytest.mark.asyncio
async def test_undisclosed_deployment_is_not_confirmed_even_with_a_build_fingerprint() -> None:
    """A legacy/pre-#255 Toolbox publishes only version/git_commit/image_tag:
    that is captured as a diagnostic, but never resolved to an authority_id."""
    probe = await _probe(
        lambda r: r.get(f"{BASE_URL}/v1/operations/authority").mock(
            return_value=httpx.Response(200, json=BUILD_FIELDS)
        )
    )
    assert probe.outcome == "undisclosed"
    assert probe.authority_id is None
    assert probe.diagnostic_fingerprint is not None


@pytest.mark.asyncio
async def test_identical_build_independent_stores_disclose_distinct_authorities() -> None:
    """Same build fingerprint on both, but two independent durable stores
    disclose two different authority_id values -- the fingerprint never
    decides identity, the disclosed field does (#255)."""

    def _route(router, store_authority: str) -> None:
        router.get(f"{BASE_URL}/v1/operations/authority").mock(
            return_value=httpx.Response(
                200,
                headers={AUTHORITY_ID_HEADER: store_authority},
                json=dict(BUILD_FIELDS),
            )
        )

    probe_a = await _probe(lambda r: _route(r, "store-a"))
    probe_b = await _probe(lambda r: _route(r, "store-b"))
    assert probe_a.diagnostic_fingerprint == probe_b.diagnostic_fingerprint
    assert probe_a.authority_id != probe_b.authority_id


@pytest.mark.asyncio
async def test_same_store_restart_or_upgrade_discloses_the_same_authority() -> None:
    """The store's identity survives a build upgrade: the fingerprint
    changes, the persisted authority_id does not."""

    def _route(router, build_fields: dict) -> None:
        router.get(f"{BASE_URL}/v1/operations/authority").mock(
            return_value=httpx.Response(
                200,
                headers={AUTHORITY_ID_HEADER: "store-abc"},
                json=dict(build_fields),
            )
        )

    before = await _probe(lambda r: _route(r, {"version": "1.2.3"}))
    after_restart = await _probe(lambda r: _route(r, {"version": "1.2.3"}))
    after_upgrade = await _probe(lambda r: _route(r, {"version": "1.3.0"}))
    assert before.authority_id == after_restart.authority_id == "store-abc"
    assert after_upgrade.authority_id == "store-abc"
    assert before.diagnostic_fingerprint != after_upgrade.diagnostic_fingerprint


def test_diagnostic_fingerprint_is_none_without_any_build_field() -> None:
    assert diagnostic_fingerprint({}) is None
    assert diagnostic_fingerprint(None) is None
    assert diagnostic_fingerprint("not a dict") is None


# --- probe_authority: failed vs undisclosed --------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mock", "reason"),
    [
        ({"side_effect": httpx.ReadTimeout("slow")}, "timeout"),
        ({"side_effect": httpx.ConnectError("refused")}, "unreachable"),
        ({"return_value": httpx.Response(401, json={})}, "unauthorized"),
        ({"return_value": httpx.Response(503, json={})}, "http 503"),
    ],
    ids=["timeout", "unreachable", "unauthorized", "server-error"],
)
async def test_probe_failures_are_never_confirmed(mock, reason) -> None:
    probe = await _probe(lambda r: r.get(f"{BASE_URL}/v1/operations/authority").mock(**mock))
    assert probe.outcome == "failed"
    assert probe.authority_id is None
    assert reason in probe.detail


@pytest.mark.asyncio
async def test_a_non_json_response_is_undisclosed_not_a_crash() -> None:
    probe = await _probe(
        lambda r: r.get(f"{BASE_URL}/v1/operations/authority").mock(
            return_value=httpx.Response(200, content=b"not json")
        )
    )
    assert probe.outcome == "undisclosed"


# --- confirm_authority: never accept an unconfirmed probe -----------------


def test_first_admission_binds_a_confirmed_identity() -> None:
    probe = AuthorityProbe("confirmed", "store-abc", None, "disclosed")
    confirmation = confirm_authority(probe, expected=None, base_url=BASE_URL)
    assert confirmation.authority_id == "store-abc"
    assert confirmation.first_admission is True


def test_resuming_under_the_same_confirmed_identity_matches() -> None:
    probe = AuthorityProbe("confirmed", "store-abc", None, "disclosed")
    confirmation = confirm_authority(probe, expected="store-abc", base_url=BASE_URL)
    assert confirmation.authority_id == "store-abc"
    assert confirmation.first_admission is False


def test_a_confirmed_different_identity_is_a_substitution() -> None:
    probe = AuthorityProbe("confirmed", "store-new", None, "disclosed")
    with pytest.raises(ToolboxAuthoritySubstituted, match="store-old.*store-new"):
        confirm_authority(probe, expected="store-old", base_url=BASE_URL)


@pytest.mark.parametrize(
    "probe",
    [
        AuthorityProbe("failed", None, None, "timeout: slow"),
        AuthorityProbe("failed", None, None, "unauthorized"),
        AuthorityProbe("undisclosed", None, "build-fp", "no authority_id published"),
    ],
    ids=["probe-timeout", "probe-401", "probe-undisclosed"],
)
def test_an_unconfirmed_probe_never_satisfies_a_resumed_expectation(probe) -> None:
    with pytest.raises(ToolboxAuthorityUnconfirmed):
        confirm_authority(probe, expected="store-old", base_url=BASE_URL)


@pytest.mark.parametrize(
    "probe",
    [
        AuthorityProbe("failed", None, None, "unreachable: refused"),
        AuthorityProbe("undisclosed", None, None, "no authority_id published"),
    ],
    ids=["probe-unreachable", "probe-undisclosed"],
)
def test_an_unconfirmed_probe_cannot_bind_a_first_admission_either(probe) -> None:
    """Fail-closed with no carve-out: a first admission with nothing
    confirmed is refused exactly like a resumed one, never silently bound
    to an unconfirmed (or UNKNOWN) placeholder."""
    with pytest.raises(ToolboxAuthorityUnconfirmed):
        confirm_authority(probe, expected=None, base_url=BASE_URL)


def test_probe_failure_is_distinguishable_from_confirmed_substitution() -> None:
    """The two refusal kinds are different exception types: a caller can
    tell an inconclusive probe apart from a proven authority change."""
    unconfirmed_probe = AuthorityProbe("failed", None, None, "timeout: slow")
    substituted_probe = AuthorityProbe("confirmed", "store-new", None, "disclosed")
    with pytest.raises(ToolboxAuthorityUnconfirmed) as unconfirmed:
        confirm_authority(unconfirmed_probe, expected="store-old", base_url=BASE_URL)
    with pytest.raises(ToolboxAuthoritySubstituted) as substituted:
        confirm_authority(substituted_probe, expected="store-old", base_url=BASE_URL)
    assert not isinstance(unconfirmed.value, ToolboxAuthoritySubstituted)
    assert not isinstance(substituted.value, ToolboxAuthorityUnconfirmed)


# --- check_response_authority: catches a race after a confirmed probe -----


def test_response_authority_matching_expected_is_a_no_op() -> None:
    response = httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-abc"})
    check_response_authority(response, expected="store-abc", base_url=BASE_URL)


@pytest.mark.parametrize("identity", [None, "", "UNKNOWN", " unknown "])
def test_success_without_a_positive_response_identity_is_refused(identity) -> None:
    headers = {} if identity is None else {AUTHORITY_ID_HEADER: identity}
    with pytest.raises(ToolboxAuthorityUnconfirmed):
        check_response_authority(
            httpx.Response(200, headers=headers), expected="store-abc", base_url=BASE_URL
        )


@pytest.mark.parametrize("status", [401, 409, 502])
def test_error_without_identity_keeps_its_http_outcome(status) -> None:
    check_response_authority(httpx.Response(status), expected="store-abc", base_url=BASE_URL)


def test_response_authority_disclosing_a_different_identity_is_a_substitution() -> None:
    """The A -> B race: a pre-flight probe confirmed ``store-a``, but the
    real dispatched attempt's own response discloses ``store-b``."""
    response = httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-b"})
    with pytest.raises(ToolboxAuthoritySubstituted, match="store-a.*store-b"):
        check_response_authority(response, expected="store-a", base_url=BASE_URL)


# --- check_operation_response_authority: the shared call-site gate --------


def test_gate_is_a_no_op_without_an_operation() -> None:
    response = httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-b"})
    check_operation_response_authority(response, None, base_url=BASE_URL)


def test_gate_is_a_no_op_when_the_call_did_not_opt_into_verification() -> None:
    """A pre-existing, non-verifying caller is unaffected even if a future
    Toolbox starts disclosing a different authority_id than its own
    (unrelated) static placeholder."""
    response = httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-b"})
    with operation_context("task", "op-1", authority_id="store-a"):
        check_operation_response_authority(response, None, base_url=BASE_URL)


def test_verified_gate_refuses_without_a_bound_expectation() -> None:
    response = httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-b"})
    with operation_context("task", "op-1", verify_authority=True):
        with pytest.raises(ToolboxAuthorityUnconfirmed):
            check_operation_response_authority(
                response, current_operation(), base_url=BASE_URL
            )


def test_gate_raises_when_verification_is_requested_and_the_response_disagrees() -> None:
    response = httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-b"})
    with operation_context(
        "task", "op-1", authority_id="store-a", verify_authority=True
    ):
        with pytest.raises(ToolboxAuthoritySubstituted):
            check_operation_response_authority(
                response, current_operation(), base_url=BASE_URL
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("identity", ["UNKNOWN", "unknown", " UNKNOWN ", "UNKNOWN/", ""])
@pytest.mark.parametrize("field", ["header", "body"])
async def test_unknown_and_blank_are_never_positive_identities(identity, field):
    probe = await _probe(
        lambda r: r.get(f"{BASE_URL}/v1/operations/authority").respond(
            200,
            headers={AUTHORITY_ID_HEADER: identity} if field == "header" else {},
            json={"authority_id": identity if field == "body" else "store-fallback"},
        )
    )
    assert probe.outcome == "undisclosed" and probe.authority_id is None
    for expected in (None, "store-abc", "UNKNOWN"):
        with pytest.raises(ToolboxAuthorityUnconfirmed):
            confirm_authority(probe, expected=expected, base_url=BASE_URL)


def test_unknown_expected_identity_does_not_authorize_a_new_binding():
    with pytest.raises(ToolboxAuthorityUnconfirmed):
        confirm_authority(
            AuthorityProbe("confirmed", "store-a", None, "disclosed"),
            expected="UNKNOWN", base_url=BASE_URL,
        )


@pytest.mark.asyncio
async def test_real_discovery_409_identity_is_classified_as_substitution():
    with respx.mock() as router:
        router.get(f"{BASE_URL}/v1/operations/authority").respond(
            409, headers={AUTHORITY_ID_HEADER: "store-replacement"},
            json={"code": "authority_mismatch"},
        )
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            probe = await probe_authority(http, expected="store-original")
    with pytest.raises(ToolboxAuthoritySubstituted):
        confirm_authority(probe, expected="store-original", base_url=BASE_URL)


@pytest.mark.asyncio
async def test_discovery_preserves_disclosed_identity_and_accepts_historical_binding():
    probe = await _probe(
        lambda r: r.get(f"{BASE_URL}/v1/operations/authority").respond(
            200, headers={AUTHORITY_ID_HEADER: "store-a/"}, json={"authority_id": "store-a/"},
        )
    )
    assert confirm_authority(probe, expected="store-a/", base_url=BASE_URL).authority_id == "store-a/"
    assert confirm_authority(probe, expected="store-a", base_url=BASE_URL).authority_id == "store-a/"


@pytest.mark.asyncio
async def test_historical_equivalence_cannot_override_a_conflicting_discovery_body():
    with respx.mock() as router:
        router.get(f"{BASE_URL}/v1/operations/authority").respond(
            409, headers={AUTHORITY_ID_HEADER: "store-a/"},
            json={"code": "authority_mismatch", "authority_id": "store-other"},
        )
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            probe = await probe_authority(http, expected="store-a")
    with pytest.raises(ToolboxAuthorityUnconfirmed):
        confirm_authority(probe, expected="store-a", base_url=BASE_URL)


@pytest.mark.parametrize("expected,observed,matches", [
    ("store-a", "store-a/", True), ("store-a/", "store-a", True),
    ("store-a", "store-a//", True), ("store-a", "store-b/", False),
    ("store-a", "STORE-A", False), ("store-a/", "store-a%2F", False),
    (None, None, False), ("", "", False), ("UNKNOWN", "UNKNOWN/", False),
    ("store-a", None, False), ("store-a", 42, False),
])
def test_authority_comparison_preserves_historical_equivalence_and_unknown(expected, observed, matches):
    assert authority_ids_match(expected, observed) is matches


@pytest.mark.asyncio
@pytest.mark.parametrize("body_identity", [None, 123, "store-other/"])
async def test_discovery_rejects_invalid_or_divergent_body_with_matching_header(body_identity):
    probe = await _probe(
        lambda r: r.get(f"{BASE_URL}/v1/operations/authority").respond(
            200, headers={AUTHORITY_ID_HEADER: "store-a"}, json={"authority_id": body_identity},
        )
    )
    with pytest.raises(ToolboxAuthorityUnconfirmed):
        confirm_authority(probe, expected="store-a", base_url=BASE_URL)


@pytest.mark.parametrize("content_type", ["application/json", "text/plain"])
@pytest.mark.parametrize("body_identity", [None, "", "UNKNOWN", 42, "store-b", "store-b/"])
def test_response_header_cannot_override_an_invalid_or_divergent_body(body_identity, content_type):
    response = httpx.Response(
        200, headers={AUTHORITY_ID_HEADER: "store-a", "Content-Type": content_type},
        json={"authority_id": body_identity},
    )
    error = ToolboxAuthoritySubstituted if body_identity in ("store-b", "store-b/") else ToolboxAuthorityUnconfirmed
    with pytest.raises(error):
        check_response_authority(response, expected="store-a", base_url=BASE_URL)


@pytest.mark.parametrize("identity", [None, "UNKNOWN", ""])
@pytest.mark.asyncio
async def test_direct_verified_transport_without_expected_identity_never_dispatches(identity):
    from acessilia_sdk.toolbox.transport import execute_capability

    with respx.mock(assert_all_called=False) as router:
        execution = router.post(f"{BASE_URL}/v1/capabilities/document.ocr:execute").respond(
            200, headers={AUTHORITY_ID_HEADER: "store-a"}, json={"status": "succeeded"},
        )
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            with operation_context("task", "operation", authority_id=identity, verify_authority=True):
                with pytest.raises(ToolboxAuthorityUnconfirmed):
                    await execute_capability(http, "document.ocr", provider="docling-ocr", artifact_id="input")
        assert not execution.called
