"""Batching, atomicity and typed failures of ``fusion-compare@1`` (#1130, C-05).

One logical operation is carried by one request per whole-page batch. A batch
the transport refuses as too large is retried in halves; a batch that fails at
all leaves the whole operation without an answer, so nothing is ever applied
half-way. A degradation of the *domain* (an ``insufficient_match`` order, a
``primary`` recommendation, no insertions, ``should_judge=false``) is a valid
result and is handled by the operation's own tests
(``test_fusion_compare_consumer.py``); this module is about what the Core does
when the capability did not answer.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from core_config_support import core_config
from pddl_support import build_element, build_manifest

from acessilia_core.pipeline.fusion_compare_wire import (
    MAX_REQUEST_BYTES,
    element_payload,
    page_input,
)
from acessilia_core.pipeline.toolbox_fusion_compare import (
    compare_context,
    compare_operation,
)
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.clients import ToolboxFusionCompareClient
from acessilia_sdk.toolbox.errors import (
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
    ToolboxTimeout,
    ToolboxUploadTooLarge,
)

CONFIG = core_config()


def _pages(count: int):
    pages = []
    for page in range(1, count + 1):
        element = build_element(f"p-{page}", "paragraph", text=f"Text of page {page}.")
        element.page_number = page
        pages.append(
            page_input(
                page,
                primary=[element_payload(element, page_number=page)],
                secondary=[],
            )
        )
    return pages


def _context():
    element = build_element("p-1", "paragraph", text="Text.")
    element.page_number = 1
    return compare_context(
        build_manifest([element], []),
        primary_provider="docling",
        secondary_provider="mineru",
    )


def _run(pages):
    return compare_operation(
        pages,
        operation="skeleton_order",
        context=_context(),
        toolbox=CONFIG.toolbox,
        target_id="ob-1",
        target_ids={
            page.page_number: tuple(page.primary_ids) for page in pages
        },
    )


def test_a_refused_request_is_retried_in_halves_and_loses_no_page(fusion_compare):
    """413 on a two-page request: two one-page requests, in reading order."""
    fusion_compare.fail_over_pages = 1

    outcome = _run(_pages(2))

    assert outcome.ok is True
    assert [
        [page["page_number"] for page in request["pages"]]
        for request in fusion_compare.requests
    ] == [[1, 2], [1], [2]]
    [record] = outcome.batches
    assert record.retried is True
    assert record.page_numbers == (1, 2)
    assert [page.page_number for page in outcome.pages] == [1, 2]


def test_a_single_page_too_large_for_the_transport_fails_its_obligation(
    fusion_compare,
):
    """No finer batch exists: the operation fails, naming the transport limit."""
    fusion_compare.fail_over_pages = 0

    outcome = _run(_pages(2))

    assert outcome.ok is False
    assert outcome.pages == ()
    assert outcome.failure is not None
    assert outcome.failure.error_type == "ToolboxUploadTooLarge"
    assert str(MAX_REQUEST_BYTES) in outcome.failure.reason
    # Every retry was smaller than the first, and none of them succeeded.
    assert [len(request["pages"]) for request in fusion_compare.requests] == [2, 1]


def test_a_failed_batch_leaves_the_whole_operation_without_an_answer(
    fusion_compare,
):
    """A valid first batch does not stand in for the page the second lost."""
    fusion_compare.fail_over_pages = 1
    fusion_compare.fail_pages = {2}

    outcome = _run(_pages(2))

    assert outcome.ok is False
    assert outcome.pages == ()
    assert outcome.failure is not None
    assert outcome.failure.pages == (2,)
    assert outcome.failure.error_type == "ToolboxProviderUnavailable"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ToolboxInvalidInput("invalid input"), "ToolboxInvalidInput"),
        (ToolboxProviderUnavailable("provider unavailable"), "ToolboxProviderUnavailable"),
        (ToolboxTimeout("timeout"), "ToolboxTimeout"),
        (ToolboxUploadTooLarge("too large"), "ToolboxUploadTooLarge"),
    ],
)
def test_every_refusal_is_a_typed_failure_and_never_a_success(
    fusion_compare, error, expected
):
    fusion_compare.fail_with = error

    outcome = _run(_pages(1))

    assert outcome.ok is False
    assert outcome.pages == ()
    assert outcome.failure is not None
    assert outcome.failure.applied == "degraded"
    assert outcome.failure.error_type == expected


@pytest.mark.parametrize(
    "error",
    [
        ToolboxOperationCancelled("operation cancelled"),
        ToolboxProviderOutputInvalid("provider output invalid"),
    ],
    ids=["cancelled", "output-invalid"],
)
def test_a_terminal_outcome_propagates_instead_of_becoming_a_failure(
    fusion_compare, error
):
    fusion_compare.fail_with = error

    with pytest.raises(type(error)):
        _run(_pages(1))


def test_a_page_outside_the_published_bounds_never_reaches_the_wire(
    fusion_compare,
):
    element = build_element("p-1", "paragraph", text="Text.")
    element.page_number = 1
    oversized = page_input(
        1,
        primary=[
            element_payload(element.model_copy(update={"id": f"p-{index}"}), page_number=1)
            for index in range(2001)
        ],
    )

    outcome = _run([oversized])

    assert outcome.ok is False
    assert outcome.failure is not None
    assert outcome.failure.applied == "degraded"
    assert outcome.failure.retryable is False
    assert outcome.failure.error_type == "CompareRequestTooLarge"
    assert fusion_compare.requests == []


def test_the_evidence_of_a_failed_operation_names_the_pages_and_no_content(
    fusion_compare, tmp_path
):
    from acessilia_core.pipeline.fusion_compare_evidence import compare_telemetry

    fusion_compare.fail_over_pages = 1
    fusion_compare.fail_pages = {2}
    outcome = _run(_pages(2))
    element = build_element("p-1", "paragraph", text="The text of page one.")
    element.page_number = 1
    manifest = build_manifest([element], [])

    artifact = compare_telemetry(
        manifest, "ob-1", outcome, detail={}, data_dir=tmp_path
    )

    evidence = json.loads(Path(artifact.path).read_text(encoding="utf-8"))
    # AR-02: the artifact is telemetry, so it carries no applied state.
    assert "state" not in evidence
    assert "applied" not in evidence
    assert evidence["failure"]["pages"] == [2]
    assert evidence["failure"]["retryable"] is True
    assert evidence["obligation_id"] == "ob-1"
    serialized = json.dumps(evidence)
    assert "The text of page one." not in serialized
    assert "Text of page 2." not in serialized


# ── The durable record of each atomic unit (option B, §8 ruling) ─────────────


class _Store:
    """The run's ``CapabilityRecords`` port, kept in memory."""

    def __init__(self) -> None:
        self.records: list[dict] = []

    def record(self, decision: dict) -> None:
        self.records.append(dict(decision))


def _tracked_run(pages, store):
    ports = RunPorts.none()
    object.__setattr__(ports, "capability_records", store)
    return compare_operation(
        pages,
        operation="skeleton_order",
        context=_context(),
        toolbox=CONFIG.toolbox,
        ports=ports,
        target_id="ob-1",
        target_ids={page.page_number: tuple(page.primary_ids) for page in pages},
    )


def test_a_successful_operation_records_each_batch_as_the_operation_state(
    fusion_compare,
):
    store = _Store()
    outcome = _tracked_run(_pages(1), store)

    assert outcome.ok is True
    [record] = [decision.to_record() for decision in outcome.decisions(applied="adopted", reason="reordered")]
    assert record["capability"] == "document.fusion.compare@1"
    assert record["operation"] == "skeleton_order"
    assert record["applied"] == "adopted"
    assert record["reason"] == "reordered"
    assert record["input_digest"] == outcome.batches[0].input_digest
    assert record["scope"].startswith("pages:1|")
    assert record["target_ids"] == ["p-1"]
    assert record["response_fingerprint"].startswith("sha256:")
    assert set(record["versions"]) == {"composition", "docstruct", "provider", "strategy"}
    assert record["operation_id"] is None  # outside a job there is no journal row


def test_a_failed_operation_records_the_atomic_unit_not_applied(
    fusion_compare,
):
    """§8 ruling: the atomic unit is the whole operation.

    The batch that had answered is ``not_applied`` because nothing of the
    operation was applied, and the batch that failed is ``degraded`` with its
    own digest and no response fingerprint (H2).
    """
    fusion_compare.fail_over_pages = 1
    fusion_compare.fail_pages = {2}
    outcome = _tracked_run(_pages(2), fusion_compare_store := _Store())

    assert outcome.ok is False
    decisions = [d.to_record() for d in outcome.decisions(applied="adopted", reason="reordered")]
    assert [decision["applied"] for decision in decisions] == ["not_applied", "degraded"]
    assert [decision["reason"] for decision in decisions] == [
        "atomic_unit_not_applied",
        "ToolboxProviderUnavailable",
    ]
    assert decisions[1]["response_fingerprint"] is None
    assert decisions[1]["versions"] is None
    assert decisions[1]["input_digest"].startswith("sha256:")
    assert fusion_compare_store.records == []


def test_a_cancelled_operation_is_recorded_before_it_propagates(fusion_compare):
    fusion_compare.fail_with = ToolboxOperationCancelled("operation cancelled")
    store = _Store()

    with pytest.raises(ToolboxOperationCancelled):
        _tracked_run(_pages(1), store)

    [record] = store.records
    assert record["applied"] == "cancelled"
    assert record["operation"] == "skeleton_order"


def test_an_invalid_answer_is_recorded_as_failed_before_it_propagates(
    fusion_compare,
):
    fusion_compare.fail_with = ToolboxProviderOutputInvalid("provider output invalid")
    store = _Store()

    with pytest.raises(ToolboxProviderOutputInvalid):
        _tracked_run(_pages(1), store)

    [record] = store.records
    assert record["applied"] == "failed"


def test_a_split_then_unsplit_retry_keeps_one_record_identity(fusion_compare):
    """RV-07: the unit's identity is its page set, not one half's request.

    The transport splits the first call in halves; the second call of the same
    pages is not split. Both must produce the same record key, so the second
    replaces the first instead of adding a row.
    """
    pages = _pages(2)
    fusion_compare.fail_over_pages = 1
    split = _tracked_run(pages, _Store())
    fusion_compare.fail_over_pages = None
    unsplit = _tracked_run(pages, _Store())

    [split_decision] = [
        d.to_record() for d in split.decisions(applied="adopted", reason="confirmed")
    ]
    [unsplit_decision] = [
        d.to_record() for d in unsplit.decisions(applied="adopted", reason="confirmed")
    ]

    assert split.batches[0].retried is True
    assert split_decision["scope"] == unsplit_decision["scope"]
    assert split_decision["input_digest"] == unsplit_decision["input_digest"]
    # Two journal rows answered for the split unit: the record names none of them.
    assert split_decision["operation_id"] is None


def test_a_wait_timeout_writes_no_state(fusion_compare):
    """RV-08: the outcome is unknown, so no durable decision is asserted."""
    fusion_compare.fail_with = ToolboxOperationWaitTimeout("operation wait timed out")
    store = _Store()

    with pytest.raises(ToolboxOperationWaitTimeout):
        _tracked_run(_pages(1), store)

    assert store.records == []


def test_a_pending_recovery_writes_no_state(fusion_compare):
    from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired

    fusion_compare.fail_with = ToolboxRecoveryRequired("recovery required")
    store = _Store()

    with pytest.raises(ToolboxRecoveryRequired):
        _tracked_run(_pages(1), store)

    assert store.records == []


def test_a_jobless_call_keeps_its_operation_context_but_names_no_journal_row(
    monkeypatch,
):
    """RV-09: outside a job the call still carries its headers; the record does not."""
    from acessilia_sdk.toolbox.operation import current_operation

    seen: list = []

    async def compare(self, request, *, use_remote_cache=True):
        seen.append(current_operation())
        from fusion_compare_support import fake_fusion_compare_envelope

        return fake_fusion_compare_envelope(request)

    monkeypatch.setattr(ToolboxFusionCompareClient, "compare", compare)
    store = _Store()
    outcome = _tracked_run(_pages(1), store)

    assert outcome.ok is True
    assert seen and seen[0] is not None
    store = _Store()
    ports = RunPorts.none()
    object.__setattr__(ports, "capability_records", store)
    outcome = compare_operation(
        _pages(1),
        operation="skeleton_order",
        context=_context(),
        toolbox=CONFIG.toolbox,
        ports=ports,
        target_id="ob-1",
        target_ids={1: ("p-1",)},
    )
    [record] = [d.to_record() for d in outcome.decisions(applied="adopted", reason="confirmed")]
    assert record["operation_id"] is None
