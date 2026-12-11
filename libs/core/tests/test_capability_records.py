"""The shared capability-decision helper and its retryable-failure marker (#1130).

Option B (spec §13 of #1130, D1/D9 of #1135): the journal carries the call in
flight, and this helper writes the durable record of what the Core did with the
answer, keyed before the call (H1), with a nullable response fingerprint (H2),
the ids in the scope (H3) and opaque versions (H4), in the canonical six states
only. RC-1 hangs off the same helper: a transient failure leaves a content-free
Observation that keeps the run out of the cache.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pddl_support import NOW, build_element, build_manifest

from acessilia_core.capability_records import (
    CAPABILITY_DECISION_STATES,
    CAPABILITY_FAILURE_KIND,
    CapabilityDecision,
    capability_failure_counts,
    clear_capability_failure,
    mark_capability_failure,
    record_decisions,
)
from acessilia_core.execution.models import ExecutionReport
from acessilia_core.pipeline.payload import (
    MSG_PICTURES_NOT_DESCRIBED,
    MSG_TABLES_NOT_READ,
    build_pddl_structured_payload,
)
from acessilia_core.pipeline.visual_failures import (
    _visual_failures,
    records_visual_failures,
)
from acessilia_core.planning.models import DomainIdentity, NominalPlan, PlanStep

CAPABILITY = "document.fusion.compare@1"
DIGEST = "sha256:" + "a" * 64


def _decision(**overrides):
    fields = {
        "capability": CAPABILITY,
        "operation": "skeleton_order",
        "input_digest": DIGEST,
        "target_ids": ("p-1", "p-2"),
        "applied": "adopted",
        "label": "pages:1",
    }
    fields.update(overrides)
    return CapabilityDecision(**fields)


class _Recorder:
    """The run's ``CapabilityRecords`` port, kept in memory."""

    def __init__(self, error: BaseException | None = None) -> None:
        self.records: list[dict] = []
        self.error = error

    def record(self, decision: dict) -> None:
        if self.error is not None:
            raise self.error
        self.records.append(dict(decision))


# ── The record and its key ───────────────────────────────────────────────────


def test_the_six_canonical_states_are_the_only_ones_the_helper_accepts() -> None:
    assert CAPABILITY_DECISION_STATES == (
        "adopted",
        "rejected",
        "not_applied",
        "degraded",
        "failed",
        "cancelled",
    )
    for state in CAPABILITY_DECISION_STATES:
        assert _decision(applied=state).applied == state
    for state in ("applied", "confirmed", "too_large", "ADOPTED", ""):
        with pytest.raises(ValueError, match="canonical vocabulary"):
            _decision(applied=state)


@pytest.mark.parametrize(
    "overrides",
    [
        {"capability": "  "},
        {"operation": ""},
        {"input_digest": ""},
        {"target_ids": ()},
        {"target_ids": ("p-1", "")},
        {"reason": " "},
    ],
    ids=["capability", "operation", "digest", "targets", "target-id", "reason"],
)
def test_a_record_needs_the_key_and_the_ids_it_covers(overrides) -> None:
    with pytest.raises(ValueError):
        _decision(**overrides)


def test_the_scope_carries_the_ids_so_identical_inputs_stay_apart() -> None:
    first = _decision(target_ids=("p-1", "p-2"))
    second = _decision(target_ids=("p-3",))

    assert first.scope == "pages:1|p-1,p-2"
    assert second.scope == "pages:1|p-3"
    assert first.scope != second.scope


def test_the_scope_without_a_label_is_the_ids_list() -> None:
    assert _decision(label="").scope == "p-1,p-2"


def test_the_record_keeps_the_response_fingerprint_versions_and_operation_id() -> None:
    record = _decision(
        response_fingerprint="sha256:" + "b" * 64,
        versions={"composition": "fusion-compare/1.0.0", "strategy": "default/1"},
        operation_id="operation-1",
        reason="reordered",
    ).to_record()

    assert record["response_fingerprint"].startswith("sha256:")
    assert record["versions"] == {
        "composition": "fusion-compare/1.0.0",
        "strategy": "default/1",
    }
    assert record["operation_id"] == "operation-1"
    assert record["target_ids"] == ["p-1", "p-2"]
    assert record["scope"] == "pages:1|p-1,p-2"
    assert record["applied"] == "adopted"


def test_versions_and_the_fingerprint_are_optional() -> None:
    record = _decision().to_record()

    assert record["response_fingerprint"] is None
    assert record["versions"] is None
    assert record["operation_id"] is None
    assert record["reason"] is None


def test_versions_are_opaque_to_the_helper() -> None:
    """H4: no key is required, and a capability without a binding is fine."""
    record = _decision(versions={"whatever": {"nested": [1, 2]}}).to_record()

    assert record["versions"] == {"whatever": {"nested": [1, 2]}}


# ── Recording through the port ───────────────────────────────────────────────


def test_each_decision_is_written_once_through_the_port() -> None:
    recorder = _Recorder()

    record_decisions(recorder, [_decision(), _decision(operation="table_select")])

    assert [record["operation"] for record in recorder.records] == [
        "skeleton_order",
        "table_select",
    ]


def test_without_a_port_nothing_is_written_and_nothing_raises() -> None:
    record_decisions(None, [_decision()])


def test_a_refused_write_does_not_fail_the_document(caplog) -> None:
    """Observability explains the run; it never decides whether the run succeeds."""
    recorder = _Recorder(error=RuntimeError("database is locked"))

    record_decisions(recorder, [_decision()])

    assert recorder.records == []


# ── The retryable-failure marker (RC-1) ──────────────────────────────────────


def _manifest(*elements):
    manifest = build_manifest(list(elements), [])
    return manifest


def test_a_retryable_failure_leaves_one_content_free_marker() -> None:
    element = build_element("p-1", "paragraph", text="Body text.")
    manifest = _manifest(element)

    assert (
        mark_capability_failure(
            manifest,
            capability=CAPABILITY,
            operation="skeleton_order",
            target_ids=("p-1",),
            reason="ToolboxProviderUnavailable",
            retryable=True,
        )
        is True
    )

    [marker] = manifest.observations
    assert marker.kind == CAPABILITY_FAILURE_KIND
    assert marker.target_ids == ["p-1"]
    assert marker.evidence == {
        "capability": CAPABILITY,
        "operation": "skeleton_order",
        "reason": "ToolboxProviderUnavailable",
        "retryable": True,
    }
    assert manifest.summary.observation_count == 1
    # No document content in the marker.
    assert "Body text." not in marker.message
    assert "Body text." not in str(marker.evidence)


def test_the_same_failure_for_the_same_targets_keeps_one_marker() -> None:
    manifest = _manifest(build_element("p-1", "paragraph", text="Body text."))

    first = mark_capability_failure(
        manifest,
        capability=CAPABILITY,
        operation="skeleton_order",
        target_ids=("p-1",),
        reason="ToolboxTimeout",
        retryable=True,
    )
    again = mark_capability_failure(
        manifest,
        capability=CAPABILITY,
        operation="skeleton_order",
        target_ids=("p-1",),
        reason="ToolboxTimeout",
        retryable=True,
    )

    assert (first, again) == (True, False)
    assert len(manifest.observations) == 1


def test_a_deterministic_rejection_is_recorded_but_does_not_block_the_cache() -> None:
    manifest = _manifest(build_element("p-1", "paragraph", text="Body text."))

    mark_capability_failure(
        manifest,
        capability=CAPABILITY,
        operation="skeleton_order",
        target_ids=("p-1",),
        reason="ToolboxInvalidInput",
        retryable=False,
    )

    assert len(manifest.observations) == 1
    assert capability_failure_counts(manifest) == {}
    assert _visual_failures(manifest) is None


def test_a_successful_call_for_the_same_targets_clears_the_marker() -> None:
    manifest = _manifest(build_element("p-1", "paragraph", text="Body text."))
    mark_capability_failure(
        manifest,
        capability=CAPABILITY,
        operation="skeleton_order",
        target_ids=("p-1",),
        reason="ToolboxTimeout",
        retryable=True,
    )

    cleared = clear_capability_failure(
        manifest,
        capability=CAPABILITY,
        operation="skeleton_order",
        target_ids=("p-1",),
    )

    assert cleared is True
    assert manifest.observations == []
    assert manifest.summary.observation_count == 0


def test_clearing_another_targets_marker_is_not_clearing_this_one() -> None:
    manifest = _manifest(build_element("p-1", "paragraph", text="Body text."))
    mark_capability_failure(
        manifest,
        capability=CAPABILITY,
        operation="skeleton_order",
        target_ids=("p-1",),
        reason="ToolboxTimeout",
        retryable=True,
    )

    assert (
        clear_capability_failure(
            manifest,
            capability=CAPABILITY,
            operation="skeleton_order",
            target_ids=("p-2",),
        )
        is False
    )
    assert len(manifest.observations) == 1


def test_the_marker_is_counted_once_per_call_not_per_element() -> None:
    elements = [
        build_element(f"p-{index}", "paragraph", text=f"Body {index}.")
        for index in range(1, 4)
    ]
    manifest = _manifest(*elements)
    mark_capability_failure(
        manifest,
        capability=CAPABILITY,
        operation="judge_prefilter",
        target_ids=("p-1", "p-2", "p-3"),
        reason="ToolboxProviderUnavailable",
        retryable=True,
    )

    assert capability_failure_counts(manifest) == {"ToolboxProviderUnavailable": 1}
    assert _visual_failures(manifest) == {
        "capability": {"ToolboxProviderUnavailable": 1}
    }


def test_the_capability_category_is_a_visual_failure_so_the_run_is_not_cached() -> None:
    assert records_visual_failures({"capability": {"ToolboxTimeout": 1}}) is True
    assert records_visual_failures(None) is False


# ── RC-1 in the payload: skeleton-order fails, xycut-order satisfies it ──────


def _plan() -> NominalPlan:
    return NominalPlan(
        plan_id="plan-1",
        generated_at=NOW,
        manifest_id="manifest-actionability",
        manifest_revision=1,
        manifest_sha256="a" * 64,
        planner="heuristic",
        domain=DomainIdentity(
            name="acessilia",
            version="2.3",
            domain_sha256="b" * 64,
            description_sha256="c" * 64,
        ),
        problem_name="prob-1",
        problem_sha256="d" * 64,
        selected_obligations=[],
        expected_total_cost=0,
        steps=[PlanStep(index=0, action="complete-job")],
    )


def _report() -> ExecutionReport:
    return ExecutionReport(
        execution_id="exec-1",
        manifest_id="manifest-actionability",
        manifest_revision_before=1,
        manifest_revision_after=1,
        plan_id="plan-1",
        started_at=NOW,
        completed_at=NOW,
        status="completed",
        mode="live",
        replan_required=False,
        steps=[],
    )


def test_a_capability_failure_that_another_method_masked_keeps_the_run_uncached() -> None:
    """RC-1: ``skeleton-order`` failed, ``xycut-order`` satisfied the obligation.

    The execution completes, no obligation is left open, and the payload would
    be cacheable - except that the comparison failed transiently, so the next
    execution must be free to ask again. The picture and table warnings stay
    silent: this is not content that failed.
    """
    element = build_element("p-1", "paragraph", text="Body text long enough.")
    element.metadata = {"xycut_order": [1]}
    manifest = _manifest(element)
    mark_capability_failure(
        manifest,
        capability=CAPABILITY,
        operation="skeleton_order",
        target_ids=("p-1",),
        reason="ToolboxProviderUnavailable",
        retryable=True,
    )

    payload = build_pddl_structured_payload(
        file_path=Path("/tmp/doc.pdf"),
        manifest=manifest,
        plan=_plan(),
        planner_backend="heuristic",
        execution_report=_report(),
        comparison=None,
    )

    assert payload["cacheable"] is False
    assert payload["canonical_metadata"]["pddl_visual_failures"] == {
        "capability": {"ToolboxProviderUnavailable": 1}
    }
    warnings = payload["technical_warnings"]
    picture_warning = MSG_PICTURES_NOT_DESCRIBED[0].format(count=1)
    table_warning = MSG_TABLES_NOT_READ[0].format(count=1)
    assert picture_warning not in warnings
    assert table_warning not in warnings


def test_a_deterministic_rejection_alone_leaves_the_run_cacheable() -> None:
    element = build_element("p-1", "paragraph", text="Body text long enough.")
    manifest = _manifest(element)
    mark_capability_failure(
        manifest,
        capability=CAPABILITY,
        operation="skeleton_order",
        target_ids=("p-1",),
        reason="ToolboxInvalidInput",
        retryable=False,
    )

    payload = build_pddl_structured_payload(
        file_path=Path("/tmp/doc.pdf"),
        manifest=manifest,
        plan=_plan(),
        planner_backend="heuristic",
        execution_report=_report(),
        comparison=None,
    )

    assert payload["cacheable"] is True
    assert payload["canonical_metadata"]["pddl_visual_failures"] is None


def test_a_successful_rerun_clears_the_marker_and_the_run_is_cached_again() -> None:
    element = build_element("p-1", "paragraph", text="Body text long enough.")
    manifest = _manifest(element)
    mark_capability_failure(
        manifest,
        capability=CAPABILITY,
        operation="skeleton_order",
        target_ids=("p-1",),
        reason="ToolboxProviderUnavailable",
        retryable=True,
    )
    clear_capability_failure(
        manifest,
        capability=CAPABILITY,
        operation="skeleton_order",
        target_ids=("p-1",),
    )

    payload = build_pddl_structured_payload(
        file_path=Path("/tmp/doc.pdf"),
        manifest=manifest,
        plan=_plan(),
        planner_backend="heuristic",
        execution_report=_report(),
        comparison=None,
    )

    assert payload["cacheable"] is True
    assert payload["canonical_metadata"]["pddl_visual_failures"] is None
