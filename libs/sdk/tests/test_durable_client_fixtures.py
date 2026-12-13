"""Independent verification of the durable client against the interoperable fixtures.

#639 SDK-05 item 3. Each recorded exchange is replayed through a fake HTTP
transport (respx; no network, no real Toolbox) and the client's typed outcome
is compared with the fixture's ``expect`` entries and the ADR-0019 invariants:
``attempt_id`` identifies one HTTP attempt, a transport retry keeps
``operation_id``, and nothing here re-executes under the original or a new identity.
"""

from __future__ import annotations

import httpx
import pytest
import respx
from durable_fixtures import CASES, load_fixture

from acessilia_sdk.toolbox import parse_endpoints
from acessilia_sdk.toolbox.clients import ToolboxDurableClient
from acessilia_sdk.toolbox.clients._durable_cancel import CancelEvidence
from acessilia_sdk.toolbox.clients.durable import DurableOutcome, DurableResult

PRIMARY = "http://fixture-a.test"
SECONDARY = "http://fixture-b.test"
_FAILURES = {
    "read_timeout": httpx.ReadTimeout("lost response"),
    "connect_error": httpx.ConnectError("down"),
}


class _Journal:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str]] = []

    def __call__(self, task_id: str, operation_id: str, authority: str) -> None:
        self.rows.append((task_id, operation_id, authority))


class _Replay:
    """Serve a fixture's recorded exchanges and drive the client one exchange at a time."""

    def __init__(self, case: str, router: respx.MockRouter) -> None:
        self.doc = load_fixture(case)
        self.exchanges = self.doc["exchanges"]
        ident = self.doc["identity"]
        self.op, self.task = ident["operation_id"], ident["task_id"]
        self.authority = ident["authority_id"]
        self.client = ToolboxDurableClient(
            endpoints=parse_endpoints(f"{PRIMARY}, {SECONDARY}"), retries=3
        )
        self.journal = _Journal()
        self.secondary = router.route(host="fixture-b.test").mock(
            return_value=httpx.Response(500)
        )
        # Exchanges that share a method and path are served in recorded order.
        grouped: dict[tuple[str, str], list] = {}
        for ex in self.exchanges:
            req = ex["request"]
            if "response" in ex:
                r = ex["response"]
                answer = httpx.Response(r["status"], json=r["json"], headers=r["headers"])
            else:
                answer = _FAILURES[ex["transport_failure"]]
            grouped.setdefault((req["method"], req["path"]), []).append(answer)
        self.routes = {
            key: router.route(method=key[0], url=PRIMARY + key[1]).mock(side_effect=answers)
            for key, answers in grouped.items()
        }

    def route_calls(self, index: int) -> int:
        """Total calls to the route that serves this exchange (shared by same path)."""
        req = self.exchanges[index]["request"]
        return self.routes[(req["method"], req["path"])].call_count

    async def play(self, index: int):
        ex = self.exchanges[index]
        req = ex["request"]
        # The client must be given the identity the fixture request carries.
        expected = req["headers"]["X-Acessilia-Expected-Authority-Id"]
        common = {"task_id": self.task, "expected_authority_id": expected}
        step = ex["step"]
        if step == "submit":
            body = req["json"]
            return await self.client.submit(
                "math.recognize", operation_id=self.op, artifact_id=body["artifact_id"],
                before_submit=self.journal, provider=body["provider"],
                version=body.get("version"), **common,
            )
        if step == "status":
            return await self.client.status(self.op, **common)
        if step == "result":
            return await self.client.result(self.op, **common)
        if step == "cancel":
            return await self.client.cancel_operation(self.op, **common)
        raise AssertionError(step)

    def sent(self) -> list[httpx.Request]:
        return [c.request for r in self.routes.values() for c in r.calls]

    def expectations(self, step: str) -> list[dict]:
        return [e for e in self.doc["expect"] if e["step"] == step]

    def expect_at(self, index: int) -> dict:
        return next(e for e in self.doc["expect"] if e.get("index") == index)

    def assert_one_identity(self) -> None:
        """ADR-0019: one operation_id and task_id on every wire request; one attempt_id each."""
        sent = self.sent()
        assert sent
        assert {r.headers["X-Acessilia-Operation-Id"] for r in sent} == {self.op}
        assert {r.headers["X-Acessilia-Task-Id"] for r in sent} == {self.task}
        attempts = [r.headers["X-Acessilia-Attempt-Id"] for r in sent]
        assert all(attempts) and len(set(attempts)) == len(attempts)
        assert self.secondary.call_count == 0, "no failover to another authority"


def _match(outcome, exp: dict) -> None:
    assert isinstance(outcome, DurableOutcome), outcome
    assert outcome.disposition == exp["disposition"]
    for key in ("code", "state", "deduplicated", "http_status"):
        if key in exp:
            assert getattr(outcome, key) == exp[key]
    assert outcome.operation_id == "op-math-001"


@pytest.mark.parametrize("case", CASES)
def test_loader_cases_are_all_covered_here(case: str) -> None:
    assert case in {
        "success", "conflicting_identity", "uncertain_admission",
        "lookup_unavailable", "expiry", "cancellation",
    }


@pytest.mark.asyncio
async def test_success_recovers_the_result_under_the_same_operation_id() -> None:
    with respx.mock(assert_all_called=False) as router:
        rp = _Replay("success", router)
        admitted = await rp.play(0)
        _match(admitted, rp.expect_at(0))
        assert rp.journal.rows == [(rp.task, rp.op, rp.authority)]
        status = await rp.play(1)
        _match(status, rp.expectations("status")[0])
        assert status.terminal is True and status.result_availability == "available"
        result = await rp.play(2)
        assert isinstance(result, DurableResult)
        assert result.operation_id == rp.op and result.authority_id == rp.authority
        assert result.payload["document"] == rp.expectations("result")[0]["document"]
        replay = await rp.play(3)  # identical resubmission: replayed, not re-executed
        _match(replay, rp.expect_at(3))
        assert replay.operation_id == admitted.operation_id
        rp.assert_one_identity()


@pytest.mark.asyncio
async def test_conflicting_identity_never_submits_a_new_identity() -> None:
    with respx.mock(assert_all_called=False) as router:
        rp = _Replay("conflicting_identity", router)
        for index in range(len(rp.exchanges)):
            outcome = await rp.play(index)
            exp = rp.expect_at(index)
            if exp["code"] == "authority_mismatch":
                # Architect decision: a mismatch answered by another authority is
                # unresolved (not proof about the original operation), keeping the
                # contract code and the authority the refusing store named. This
                # deliberately narrows the fixture's recorded "conflict" expectation.
                _match(outcome, {**exp, "disposition": "unresolved"})
                assert outcome.unresolved
                # Reports the store that refused, not the authority we expected.
                named = rp.exchanges[index]["response"]["headers"]["X-Acessilia-Authority-Id"]
                assert outcome.authority_id == named
                assert named != rp.exchanges[index]["request"]["headers"][
                    "X-Acessilia-Expected-Authority-Id"
                ]
            else:
                _match(outcome, exp)
                assert not outcome.unresolved
        # Exactly one request per recorded exchange: no re-submission, no new operation_id.
        assert len(rp.sent()) == len(rp.exchanges) == 2
        rp.assert_one_identity()


@pytest.mark.asyncio
async def test_uncertain_admission_keeps_identity_and_never_implies_a_new_attempt() -> None:
    with respx.mock(assert_all_called=False) as router:
        rp = _Replay("uncertain_admission", router)
        lost = await rp.play(0)  # response lost after possible admission
        _match(lost, rp.expect_at(0))
        assert lost.unresolved and lost.operation_id == rp.op
        assert len(rp.sent()) == 1, "the client never retries a submit on its own"
        # Without proof of pre-admission refusal a 503 stays unresolved.
        ambiguous = await rp.play(1)
        _match(ambiguous, rp.expect_at(1))
        assert ambiguous.unresolved
        # Only the explicit pre-admission proof is a refusal, and of that attempt alone.
        refused = await rp.play(2)
        _match(refused, rp.expect_at(2))
        assert not refused.unresolved and refused.operation_id == rp.op
        assert len(rp.sent()) == len(rp.exchanges) == 3
        rp.assert_one_identity()


@pytest.mark.asyncio
async def test_uncertain_admission_is_reconciled_by_authoritative_status_and_result() -> None:
    """After response loss the original identity is reconciled; no resubmission is needed."""
    success = load_fixture("success")["exchanges"]
    lost = load_fixture("uncertain_admission")["exchanges"][0]
    status_ex, result_ex = success[1], success[2]
    ident = lost["request"]["headers"]
    op, task, auth = (ident["X-Acessilia-Operation-Id"], ident["X-Acessilia-Task-Id"],
                      ident["X-Acessilia-Expected-Authority-Id"])
    with respx.mock(assert_all_called=False) as router:
        submit = router.post(PRIMARY + lost["request"]["path"]).mock(
            side_effect=_FAILURES[lost["transport_failure"]]
        )
        resp = status_ex["response"]
        status = router.get(PRIMARY + status_ex["request"]["path"]).mock(
            return_value=httpx.Response(resp["status"], json=resp["json"], headers=resp["headers"])
        )
        resp = result_ex["response"]
        result = router.get(PRIMARY + result_ex["request"]["path"]).mock(
            return_value=httpx.Response(resp["status"], json=resp["json"], headers=resp["headers"])
        )
        client = ToolboxDurableClient(endpoints=parse_endpoints(PRIMARY), retries=3)
        journal = _Journal()
        outcome = await client.submit(
            "math.recognize", task_id=task, operation_id=op,
            artifact_id=lost["request"]["json"]["artifact_id"], expected_authority_id=auth,
            before_submit=journal, provider="formula-recognizer", version=2,
        )
        assert outcome.unresolved and outcome.operation_id == op
        observed = await client.status(op, task_id=task, expected_authority_id=auth)
        assert (observed.disposition, observed.operation_id) == ("observed", op)
        assert observed.terminal is True
        recovered = await client.result(op, task_id=task, expected_authority_id=auth)
        assert isinstance(recovered, DurableResult) and recovered.operation_id == op
        assert (submit.call_count, status.call_count, result.call_count) == (1, 1, 1)
        assert journal.rows == [(task, op, auth)], "no second journal row means no new identity"


@pytest.mark.asyncio
async def test_lookup_unavailable_is_unresolved_and_never_a_fresh_identity() -> None:
    with respx.mock(assert_all_called=False) as router:
        rp = _Replay("lookup_unavailable", router)
        for index in range(len(rp.exchanges)):
            outcome = await rp.play(index)
            _match(outcome, rp.expect_at(index))
            assert outcome.unresolved and outcome.operation_id == rp.op
        assert rp.journal.rows == [], "a failed lookup never submits or re-identifies"
        assert not [r for r in rp.sent() if r.method == "POST"]
        rp.assert_one_identity()


@pytest.mark.asyncio
async def test_expiry_is_an_explicit_expired_outcome_and_not_a_retry() -> None:
    with respx.mock(assert_all_called=False) as router:
        rp = _Replay("expiry", router)
        status = await rp.play(0)
        _match(status, rp.expect_at(0))
        assert status.result_availability == "expired" and status.terminal is True
        expired = await rp.play(1)
        _match(expired, rp.expectations("result")[0])
        assert expired.http_status == 410 and expired.code == "operation_result_expired"
        # Expired marker: a 404 afterwards is still inconclusive, never absence.
        marker = await rp.play(2)
        _match(marker, rp.expect_at(2))
        assert len(rp.sent()) == len(rp.exchanges) == 3
        assert not [r for r in rp.sent() if r.method == "POST"]
        assert rp.journal.rows == []
        rp.assert_one_identity()


@pytest.mark.asyncio
async def test_cancellation_is_terminal_and_never_a_recoverable_failure() -> None:
    with respx.mock(assert_all_called=False) as router:
        rp = _Replay("cancellation", router)
        evidence = await rp.play(1)
        exp = rp.expectations("cancel")[0]
        assert isinstance(evidence, CancelEvidence)
        assert evidence.cancel_requested is exp["cancel_requested"]
        assert evidence.terminal is exp["terminal"]
        assert evidence.physical_execution == "possibly_active"
        status = await rp.play(2)
        _match(status, rp.expectations("status")[0])
        assert status.terminal is True and status.result_availability == "withheld_cancelled"
        cancelled = await rp.play(3)
        exp = rp.expectations("result")[0]
        _match(cancelled, exp)
        assert exp["recoverable"] is False
        assert cancelled.code == "operation_cancelled" and cancelled.http_status == 409
        # No resubmission, no failover, no second cancel after the terminal answer.
        assert not [r for r in rp.sent() if r.url.path.endswith(":submit")]
        assert rp.secondary.call_count == 0
