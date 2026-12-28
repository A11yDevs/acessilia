"""The document's prose inline math as a planned action (#640, M4b).

Until 0.3.19 the orchestrator marked the prose's inline math before
planning, and again in a pass after execution over the blocks the plan added
(#599). Now a ``mark-inline-math`` obligation, added when a PDF has prose to
mark, is satisfied by the ``inline-math-marker`` method. A block the plan adds
gets it on a replan, and the formula conversions wait for it.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from core_config_support import core_config, document_config
from inline_math_support import InlineMathRecorder
from pddl_support import READ, build_element, build_manifest, build_obligation
from test_inline_math_marking import (
    DISPLAY_LINE,
    PARAGRAPH_LINE,
    RUN_TOOLBOX,
    _element,
    _manifest,
    _page,
)

from acessilia_core.i18n import n, t
from acessilia_core.i18n.obligation_messages import OBLIGATION_NAMES
from acessilia_core.manifest.derived import content_revision, invalidate_derived_results
from acessilia_core.manifest.models import validate_obligation_graph
from acessilia_core.pipeline.document_obligations import (
    INLINE_MATH,
    reconcile_document_step,
    reconcile_document_steps,
)
from acessilia_core.pipeline.formula_conversions import (
    carries_inline_math,
    record_conversion,
)
from acessilia_core.pipeline.handlers.messages import MSG_INLINE_MATH_MARKED
from acessilia_core.pipeline.handlers.registry import build_method_registry
from acessilia_core.pipeline.obligations import _document_work_found, _reopen
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.errors import (
    ToolboxArtifactNotFound,
    ToolboxAuthorityMismatch,
    ToolboxCapabilityNotFound,
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxProviderUnavailable,
    ToolboxTimeout,
)
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired

CONFIG = replace(core_config(), toolbox=RUN_TOOLBOX)
MARKED = r"inicial ´ e $s_0\in\mathbb{R}$, $h\neq0$"


@pytest.fixture
def recorder(monkeypatch):
    return InlineMathRecorder(spans={1: _page(PARAGRAPH_LINE, DISPLAY_LINE)}).install(monkeypatch)


def _by_id(manifest, item_id):
    return next(item for item in [*manifest.elements, *manifest.obligations] if item.id == item_id)


def _verbalize(target: str):
    obligation = build_obligation("verbalize-formula", [target], ["mathml", "human-review"])
    obligation.id = f"verbalize-{target}"
    obligation.method_costs = {"mathml": 10, "human-review": 100}
    return obligation


def _mark(manifest, obligation_id, *, config=CONFIG):
    return build_method_registry().get("inline-math-marker")(
        manifest, obligation_id, config=config, ports=RunPorts.none()
    )


# The obligation.


def test_the_obligation_covers_the_prose_to_mark() -> None:
    """A PDF's prose with boxes and text: the paragraph (``p1``) and the
    detached slash (``slash``). A formula is not prose."""
    manifest = _manifest()

    marking = reconcile_document_step(manifest, INLINE_MATH)

    assert (marking.id, marking.kind) == ("obligation-mark-inline-math", "mark-inline-math")
    assert marking.target_ids == ["p1", "slash"]
    assert marking.admissible_methods == ["inline-math-marker", "human-review"]


@pytest.mark.parametrize("case", ["docx", "no-boxes", "marked"])
def test_prose_with_nothing_to_mark_gets_no_obligation(case) -> None:
    manifest = build_manifest([build_element("p", "paragraph", text="s ( t ) = t 3")], [])
    if case == "docx":
        manifest = _manifest()
        manifest.source.media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    elif case == "marked":
        manifest = _manifest()
        for element in manifest.elements:
            element.metadata["inline_math_detection"] = {"marked": 0, "unmatched": 0}

    assert reconcile_document_step(manifest, INLINE_MATH) is None


def test_the_formula_conversions_wait_for_the_inline_math() -> None:
    """``verbalize-formula`` depends on it although they share no element;
    another obligation does not. A legacy ``normalize-formula`` is retired
    (#804) instead of waiting. Reconciled twice, the graph is the same DAG,
    and the plan marks first."""
    manifest = _manifest()
    normalize = build_obligation("normalize-formula", ["f1"], ["latex-normalizer", "human-review"])
    normalize.id = "normalize-f1"
    normalize.method_costs = {"latex-normalizer": 10, "human-review": 100}
    review = build_obligation("review-structure", ["p1"], ["human-review"])
    review.id = "review-p1"
    manifest.obligations.extend([_verbalize("f1"), normalize, review])
    manifest.summary.obligation_count = len(manifest.obligations)

    reconcile_document_steps(manifest)
    once = manifest.model_dump()
    reconcile_document_steps(manifest, replan=True)

    assert manifest.model_dump() == once
    validate_obligation_graph(manifest)
    marking = "obligation-mark-inline-math"
    assert marking in _by_id(manifest, "verbalize-f1").dependencies
    assert all(item.id != "normalize-f1" for item in manifest.obligations)
    assert _by_id(manifest, "review-p1").dependencies == [marking]  # it shares p1
    _, plan = PlannerAgent().plan(manifest)
    order = [step.obligation_id for step in plan.steps if step.method]
    assert order.index(marking) < order.index("verbalize-f1")


# The method.


def test_the_method_marks_its_prose_and_reports_it(recorder) -> None:
    manifest = _manifest()
    marking = reconcile_document_step(manifest, INLINE_MATH)

    result = _mark(manifest, marking.id)

    assert _by_id(manifest, "p1").text == MARKED
    assert result.message == n(*MSG_INLINE_MATH_MARKED, 2).format(
        count=2, marked=2, elements=1, unmatched=0, detection="fonts"
    )
    assert recorder.pages_seen == [[1]]


def test_with_the_detection_off_the_method_changes_nothing(recorder) -> None:
    manifest = _manifest()
    marking = reconcile_document_step(manifest, INLINE_MATH)
    off = replace(CONFIG, document=document_config(inline_math_detection="off"))

    result = _mark(manifest, marking.id, config=off)

    assert recorder.pages_seen == [] and _by_id(manifest, "p1").text == "inicial ´ e s 0 ∈ R , h = 0"
    assert result.success and result.message.endswith("detection: off")


def test_without_the_capability_the_method_succeeds_unavailable(recorder) -> None:
    """B2 (option a): ``document.math.mark_inline`` is an optional call, so a
    Toolbox without it degrades the method instead of failing it."""
    recorder.error = ToolboxCapabilityNotFound("capability_not_found")
    manifest = _manifest()
    marking = reconcile_document_step(manifest, INLINE_MATH)

    result = _mark(manifest, marking.id)

    assert result.success and result.validated
    assert _by_id(manifest, "p1").text == "inicial ´ e s 0 ∈ R , h = 0"
    assert result.message == n(*MSG_INLINE_MATH_MARKED, 2).format(
        count=2, marked=0, elements=0, unmatched=0, detection="unavailable"
    )


@pytest.mark.parametrize(
    "error",
    [
        ToolboxInvalidInput("invalid_input"),
        ToolboxAuthorityMismatch("authority"),
        ToolboxOperationCancelled("operation_cancelled"),
        # #1162: an outage or a missing artifact is not the optional call's absence.
        ToolboxProviderUnavailable("down"),
        ToolboxArtifactNotFound("artifact_not_found"),
        ToolboxTimeout("timed out"),
    ],
)
def test_a_contract_authority_cancellation_or_operational_error_fails_the_method(
    recorder, error
) -> None:
    recorder.error = error
    manifest = _manifest()
    marking = reconcile_document_step(manifest, INLINE_MATH)

    with pytest.raises(type(error)):
        _mark(manifest, marking.id)

    assert _by_id(manifest, "p1").text == "inicial ´ e s 0 ∈ R , h = 0"
    assert "inline_math_detection" not in manifest.extractor.configuration


def _marking_plan(manifest):
    """The plan of a manifest whose only obligation is the inline math."""
    obligation = build_obligation(
        "mark-inline-math", ["p1", "slash"], ["inline-math-marker", "human-review"]
    )
    obligation.id = "obligation-mark-inline-math"
    obligation.method_costs = {"inline-math-marker": 1, "human-review": 100}
    manifest.obligations.append(obligation)
    manifest.summary.obligation_count = len(manifest.obligations)
    _, plan = PlannerAgent().plan(manifest)
    return obligation, plan


def test_a_pre_admission_outage_defers_the_step_instead_of_degrading(monkeypatch) -> None:
    """#1162 through the real executor: a connect failure is provably before
    admission, so PL-04 defers the step (no failed attempt, no "unavailable"
    detection) instead of the step skipping gracefully."""
    from pddl_support import build_orchestrator

    error = ToolboxProviderUnavailable("refused")
    error.__cause__ = httpx.ConnectError("refused")
    InlineMathRecorder(spans={1: _page(PARAGRAPH_LINE)}).install(monkeypatch).error = error
    manifest = _manifest()
    obligation, plan = _marking_plan(manifest)

    updated, report = build_orchestrator().executor.execute(
        plan, manifest, inline_math_policy="fonts"
    )

    step = next(item for item in report.steps if item.obligation_id == obligation.id)
    assert step.failure_kind == "provider_unavailable"
    marking = next(item for item in updated.obligations if item.id == obligation.id)
    assert marking.attempts == []
    assert updated.extractor.configuration.get("inline_math_detection") != "unavailable"


def test_a_missing_artifact_consumes_a_failed_attempt(monkeypatch) -> None:
    """#1162 through the real executor: a missing source artifact is an
    operational failure, so the method counts as tried and the alternative
    stays eligible -- never a graceful skip."""
    from pddl_support import build_orchestrator

    InlineMathRecorder(spans={1: _page(PARAGRAPH_LINE)}).install(monkeypatch).error = (
        ToolboxArtifactNotFound("artifact_not_found")
    )
    manifest = _manifest()
    obligation, plan = _marking_plan(manifest)

    updated, report = build_orchestrator().executor.execute(
        plan, manifest, inline_math_policy="fonts"
    )

    marking = next(item for item in updated.obligations if item.id == obligation.id)
    assert [(item.method, item.status) for item in marking.attempts] == [
        ("inline-math-marker", "failed")
    ]
    assert marking.status == "pending"  # ``human-review`` stays eligible
    assert report.replan_required
    assert updated.extractor.configuration.get("inline_math_detection") != "unavailable"


def test_an_uncertain_outage_suspends_for_recovery(monkeypatch) -> None:
    """#1162 through the real executor: a read timeout may hide an admitted
    operation, so the run suspends for recovery by identity instead of
    recording an attempt or a degraded detection."""
    from pddl_support import build_orchestrator

    error = ToolboxTimeout("read timed out")
    error.__cause__ = httpx.ReadTimeout("read")
    InlineMathRecorder(spans={1: _page(PARAGRAPH_LINE)}).install(monkeypatch).error = error
    manifest = _manifest()
    _, plan = _marking_plan(manifest)

    with pytest.raises(ToolboxRecoveryRequired) as raised:
        build_orchestrator().executor.execute(plan, manifest, inline_math_policy="fonts")

    assert raised.value.reason == "uncertain_outcome"
    assert raised.value.__cause__ is error


def _long_document(page_count: int):
    """One paragraph on each of ``page_count`` pages, all with inline math."""
    from acessilia_core.manifest.models import PageDescriptor

    paragraphs = []
    for page in range(1, page_count + 1):
        paragraph = _element(f"p{page}", "paragraph", "inicial ´ e s 0 ∈ R , h = 0", 210, 232)
        paragraph.provenance[0].page_number = page
        paragraphs.append(paragraph)
    manifest = build_manifest(paragraphs, [])
    manifest.pages = [
        PageDescriptor(page_number=page, height=792.0, width=612.0, element_ids=[f"p{page}"])
        for page in range(1, page_count + 1)
    ]
    return manifest


def test_a_document_past_the_page_bound_is_marked_in_bounded_calls(monkeypatch) -> None:
    """B1 regression: ``inline-math-request@1`` takes at most 200 pages, so a
    250-page document is sent in two calls (200 + 50 pages) and every page's
    prose is marked, instead of one call the Toolbox would refuse."""
    spans = {page: _page(PARAGRAPH_LINE) for page in range(1, 251)}
    recorder = InlineMathRecorder(spans=spans).install(monkeypatch)
    manifest = _long_document(250)
    marking = reconcile_document_step(manifest, INLINE_MATH)

    result = _mark(manifest, marking.id)

    assert result.success
    assert [len(pages) for pages in recorder.pages_seen] == [200, 50]
    assert [page for pages in recorder.pages_seen for page in pages] == list(range(1, 251))
    assert all(_by_id(manifest, f"p{page}").text == MARKED for page in (1, 200, 201, 250))
    assert manifest.extractor.configuration["inline_math_detection"] == "fonts"


def test_a_divergent_recorded_policy_does_not_enable_the_handler(recorder) -> None:
    """R19: the job config is authoritative; a recovered manifest recording
    `fonts` cannot make an `off` job read the text layer."""
    manifest = _manifest()
    marking = reconcile_document_step(manifest, INLINE_MATH)
    manifest.extractor.configuration["inline_math_detection_policy"] = "fonts"
    off = replace(CONFIG, document=document_config(inline_math_detection="off"))

    _mark(manifest, marking.id, config=off)

    assert recorder.pages_seen == []
    assert _by_id(manifest, "p1").text == "inicial ´ e s 0 ∈ R , h = 0"


def test_a_divergent_recorded_policy_does_not_disable_the_handler(recorder) -> None:
    """R19: a recovered manifest recording `off` cannot suppress an `fonts`
    job that admitted this marking obligation."""
    manifest = _manifest()
    marking = reconcile_document_step(manifest, INLINE_MATH)
    manifest.extractor.configuration["inline_math_detection_policy"] = "off"

    _mark(manifest, marking.id)

    assert recorder.pages_seen == [[1]]
    assert _by_id(manifest, "p1").text == MARKED


def test_marking_leaves_the_conversion_to_the_payload_projection(recorder) -> None:
    """ADR-0036: the handler never drops a conversion. The payload projection
    compares the delivered context with each result's provenance and drops
    only the one the final variables change."""
    from assembly_support import delivered_payload

    manifest = _manifest()
    paragraph = _by_id(manifest, "p1")
    paragraph.text = "seja $h \\neq 0$"
    formula = _by_id(manifest, "f1")
    formula.text = "h(12+h)"
    formula.metadata.update({**READ, "mathml": "<math/>", "verbalization": "h doze"})
    record_conversion(formula, "mathml", "<math/>")
    record_conversion(formula, "verbalization", "h doze")
    marking = reconcile_document_step(manifest, INLINE_MATH)

    off = replace(CONFIG, document=document_config(inline_math_detection="off"))
    _mark(manifest, marking.id, config=off)

    # The marking step did not touch the conversions, even with the detection
    # off; the final context decides at delivery.
    assert formula.metadata["mathml"] == "<math/>"
    assert formula.metadata["verbalization"] == "h doze"

    delivered_payload(
        file_path=Path("/tmp/doc.pdf"),
        manifest=manifest,
        plan=SimpleNamespace(plan_id="p", planner="internal", expected_total_cost=0),
        planner_backend="internal",
        execution_report=SimpleNamespace(status="completed", execution_id="e"),
        comparison=None,
    )

    assert "mathml" not in formula.metadata
    assert "verbalization" not in formula.metadata
    assert "formula_conversion" not in formula.metadata


def test_currency_is_not_inline_math_evidence() -> None:
    """``R$ 10,00`` has the ``$`` character but no inline math span: it must
    not make the step weigh a block as variable evidence (#871)."""
    currency = build_element("p-money", "paragraph", text="Custa R$ 10,00")
    prose = build_element("p-formula", "paragraph", text="seja $h \\neq 0$")

    assert not carries_inline_math(currency)
    assert carries_inline_math(prose)


def test_a_table_whose_marks_went_stale_is_marked_again(monkeypatch) -> None:
    """``select-table-source`` adopted the secondary's cells after the table
    enrichment marked the primary's: the table is flagged, the inline math
    step marks it again, and the flag goes."""
    InlineMathRecorder(spans={1: _page(PARAGRAPH_LINE)}).install(monkeypatch)
    table = _element("t1", "table", "", 210, 232)
    table.metadata["table_ast"] = {"body": [{"cells": [{"text": "inicial ´ e s 0 ∈ R , h = 0"}]}]}
    table.metadata["inline_math_stale"] = True
    manifest = build_manifest([table], [])
    manifest.pages[0].height = 792.0

    marking = reconcile_document_step(manifest, INLINE_MATH)
    _mark(manifest, marking.id)

    assert marking.target_ids == ["t1"]
    assert "inline_math_stale" not in table.metadata
    assert table.metadata["table_ast"]["body"][0]["cells"][0]["text"] == MARKED


# A run that completed with work for the document steps.


def test_a_completed_run_with_an_added_block_replans_for_it() -> None:
    """``rescue-omitted`` added a paragraph to a completed run: the
    reconciliation gives it the inline math, selected. Finding it does not
    reopen the job; the replan loop does, once the replan is allowed
    (``_reopen``)."""
    manifest = _manifest()
    first = reconcile_document_step(manifest, INLINE_MATH)
    first.status = "satisfied"
    for element in manifest.elements:
        element.metadata["inline_math_detection"] = {"marked": 0, "unmatched": 0}
    manifest.status = "completed"
    manifest.elements.append(_element("p2", "paragraph", "h = 0", 240, 260, reading_order=4))
    manifest.pages[0].element_ids.append("p2")
    manifest.summary.element_count = len(manifest.elements)

    assert _document_work_found(manifest)

    second = _by_id(manifest, "obligation-mark-inline-math-2")
    assert (second.target_ids, second.selected) == (["p2"], True)
    assert manifest.status == "completed"
    _reopen(manifest)
    assert manifest.status == "processing"


def test_a_completed_run_with_nothing_new_does_not_replan() -> None:
    """Every document step ran (its obligations satisfied), and its elements
    stay covered even those it found nothing in: nothing new, no replan."""
    manifest = _manifest()
    reconcile_document_steps(manifest)
    for item in manifest.obligations:
        item.status = "satisfied"
    manifest.status = "completed"

    assert not _document_work_found(manifest)
    assert manifest.status == "completed"


def test_an_obligation_left_open_does_not_fail_the_job() -> None:
    """The step is non-critical: a block left without its marks keeps the
    extractor's text, as with the detection off."""
    from acessilia_core.pipeline.obligations import NON_CRITICAL_OBLIGATION_KINDS

    assert INLINE_MATH.kind in NON_CRITICAL_OBLIGATION_KINDS


# What a run finds after its complete-job, with the discovery budget spent
# (#867 review): the job is not reopened, and what was found follows the
# delivery policy.

PROSE = " ".join(["A long sentence of plain prose, with nothing visual in it."] * 8)


def _finding_run(monkeypatch, tmp_path, added):
    """A run whose one step adds ``added`` (an element, with no obligation),
    with ``max_discovery_replans=0``. Returns the manifest the run built."""
    from pddl_support import build_orchestrator
    from test_changed_obligations import _obligation, _run

    from acessilia_core.execution.models import MethodResult as Result

    manifest = build_manifest([build_element("a", "paragraph", text=PROSE)], [_obligation("o-1", "review-structure", ["a"])])
    orchestrator = build_orchestrator()
    orchestrator.max_discovery_replans = 0
    seen = []

    def review(run_manifest, obligation_id):
        if all(element.id != added.id for element in run_manifest.elements):
            run_manifest.elements.append(added.model_copy(deep=True))
            run_manifest.pages[0].element_ids.append(added.id)
            run_manifest.summary.element_count = len(run_manifest.elements)
        seen.append(run_manifest)
        return Result(success=True, validated=True)

    orchestrator.executor.registry.register("human-review", review)
    _run(orchestrator, manifest, tmp_path, monkeypatch)
    return seen[-1]


def test_a_critical_step_found_with_the_budget_spent_fails_the_job(monkeypatch, tmp_path) -> None:
    """A table added without obligations gets ``enrich-tables`` from the
    reconciliation after the run completed: with no replan left, the job
    fails instead of shipping the table unread."""
    table = build_element("t-added", "table", text="a b", reading_order=2)

    with pytest.raises(RuntimeError, match=t(OBLIGATION_NAMES["enrich-tables"])):
        _finding_run(monkeypatch, tmp_path, table)


def test_a_refinement_found_with_the_budget_spent_is_delivered_as_completed(monkeypatch, tmp_path) -> None:
    """Only the non-critical inline math is found: the document is delivered
    (with a warning), and the job keeps the completed status."""
    evidence = _element("p-added", "paragraph", "com $h \\neq 0$ aqui", 210, 232, reading_order=2)

    manifest = _finding_run(monkeypatch, tmp_path, evidence)

    assert manifest.status == "completed"
    marking = _by_id(manifest, "obligation-mark-inline-math")
    assert marking.target_ids == ["p-added"] and marking.status != "satisfied"


# A table marked, then adopted again (#867 review).


def _stale_table(monkeypatch):
    InlineMathRecorder(spans={1: _page(PARAGRAPH_LINE)}).install(monkeypatch)
    table = _element("t1", "table", "", 210, 232)
    table.metadata["table_ast"] = {"body": [{"cells": [{"text": "inicial ´ e s 0 ∈ R , h = 0"}]}]}
    table.metadata["inline_math_stale"] = True
    manifest = build_manifest([table], [])
    manifest.pages[0].height = 792.0
    reconcile_document_steps(manifest)
    # The table enrichment ran before: only the inline math is left.
    _by_id(manifest, "obligation-enrich-tables").status = "satisfied"
    return manifest, table, _by_id(manifest, "obligation-mark-inline-math")


def test_a_table_stale_again_after_its_marks_joins_a_new_obligation(monkeypatch) -> None:
    """The step marked the table (its obligation satisfied); a later adoption
    replaced the cells and flagged it again. The satisfied obligation no
    longer covers it: a new one, selected, marks the new cells. Reconciled
    again, nothing more is created."""
    manifest, table, first = _stale_table(monkeypatch)
    _mark(manifest, first.id)
    first.status = "satisfied"
    before = content_revision(table)
    table.metadata["table_ast"] = {"body": [{"cells": [{"text": "inicial ´ e s 0 ∈ R , h = 0"}]}]}
    invalidate_derived_results(table, before=before)
    assert "inline_math_detection" not in table.metadata
    assert table.metadata["inline_math_stale"] is True

    assert _document_work_found(manifest)
    second = _by_id(manifest, "obligation-mark-inline-math-2")
    assert (second.target_ids, second.selected) == (["t1"], True)
    once = manifest.model_dump()
    reconcile_document_steps(manifest, replan=True)
    assert manifest.model_dump() == once

    _mark(manifest, second.id)
    second.status = "satisfied"
    assert "inline_math_stale" not in table.metadata
    assert table.metadata["table_ast"]["body"][0]["cells"][0]["text"] == MARKED
    assert not _document_work_found(manifest)


def test_prose_stale_after_a_satisfied_obligation_joins_a_new_one() -> None:
    """A paragraph whose mark a later handler invalidated is renewed even
    when a satisfied obligation of the step covered its previous revision."""
    manifest = _manifest()
    first = reconcile_document_step(manifest, INLINE_MATH)
    paragraph = _by_id(manifest, "p1")
    paragraph.metadata["inline_math_detection"] = {"marked": 1, "unmatched": 0}
    first.status = "satisfied"
    before = content_revision(paragraph)
    paragraph.text = "s ( t ) = t 3"
    invalidate_derived_results(paragraph, before=before)

    assert paragraph.metadata["inline_math_stale"] is True
    assert _document_work_found(manifest)
    second = _by_id(manifest, "obligation-mark-inline-math-2")
    assert second.target_ids == ["p1"] and second.selected is True
    once = manifest.model_dump()
    reconcile_document_steps(manifest, replan=True)
    assert manifest.model_dump() == once


def test_stale_prose_an_exhausted_obligation_covers_is_not_reopened() -> None:
    manifest = _manifest()
    first = reconcile_document_step(manifest, INLINE_MATH)
    paragraph = _by_id(manifest, "p1")
    paragraph.metadata["inline_math_detection"] = {"marked": 1, "unmatched": 0}
    first.status = "failed"
    before = content_revision(paragraph)
    paragraph.text = "s ( t ) = t 3"
    invalidate_derived_results(paragraph, before=before)
    reconcile_document_steps(manifest, replan=True)

    assert [item.id for item in manifest.obligations if item.kind == INLINE_MATH.kind] == [first.id]


def test_a_stale_table_an_exhausted_obligation_covers_is_not_reopened(monkeypatch) -> None:
    """A failed attempt keeps covering it: no obligation is created again and
    again for a table the step could not mark."""
    manifest, _, first = _stale_table(monkeypatch)
    first.status = "failed"

    assert not _document_work_found(manifest)
    assert [item.id for item in manifest.obligations if item.kind == INLINE_MATH.kind] == [first.id]


def test_a_block_without_boxes_that_carries_inline_math_is_not_a_target() -> None:
    """With ADR-0036 the payload projection reads the delivered spans; a
    rescued paragraph without boxes has nothing the step can mark."""
    manifest = _manifest()
    added = build_element("p-added", "paragraph", text="com $h \\neq 0$", reading_order=4)
    manifest.elements.append(added)
    manifest.pages[0].element_ids.append("p-added")
    manifest.summary.element_count = len(manifest.elements)

    marking = reconcile_document_step(manifest, INLINE_MATH, replan=True)

    assert marking is not None
    assert "p-added" not in marking.target_ids


def test_a_block_without_boxes_or_inline_math_is_not_a_target() -> None:
    manifest = build_manifest([build_element("p", "paragraph", text="no math here")], [])

    assert reconcile_document_step(manifest, INLINE_MATH) is None


# The step is non-critical (#867 review).


def test_an_exhausted_inline_math_does_not_block_the_formula_conversions() -> None:
    """The marker failed with no method left: the conversions that waited for
    it lose that edge and are planned without its variables, instead of
    being left out of the replan and failing the job."""
    from acessilia_core.pipeline.obligations import _replannable_obligation_ids

    manifest = _manifest()
    manifest.obligations.append(_verbalize("f1"))
    reconcile_document_steps(manifest)
    marking = _by_id(manifest, "obligation-mark-inline-math")
    marking.status, marking.selected = "failed", False
    verbalize = _by_id(manifest, "verbalize-f1")
    verbalize.selected = True

    reconcile_document_steps(manifest, replan=True)

    assert marking.id not in verbalize.dependencies
    assert "verbalize-f1" in _replannable_obligation_ids(manifest)
    validate_obligation_graph(manifest)


def test_a_critical_step_exhausted_still_blocks_its_dependents() -> None:
    """Only a non-critical step releases them: an exhausted table enrichment
    still holds the table's own obligations."""
    from acessilia_core.pipeline.document_obligations import TABLE_ENRICHMENT

    assert TABLE_ENRICHMENT.critical and not INLINE_MATH.critical


@pytest.mark.parametrize(
    ("media", "detection", "recorded", "expected"),
    [
        ("application/pdf", "fonts", None, "fonts"),
        ("application/pdf", "fonts", "unavailable", "unavailable"),
        ("application/pdf", "off", None, "off"),
        ("text/html", "fonts", None, "off"),
    ],
)
def test_the_detection_status_both_steps_report(media, detection, recorded, expected) -> None:
    from acessilia_core.pipeline.enrichment.inline_math import (
        inline_math_detection_status,
    )

    manifest = _manifest()
    manifest.source.media_type = media
    if recorded:
        manifest.extractor.configuration["inline_math_detection"] = recorded

    assert inline_math_detection_status(manifest, document_config(inline_math_detection=detection)) == expected
