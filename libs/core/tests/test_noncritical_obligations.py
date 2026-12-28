"""An obligation that no automatic method satisfies must not block the others.

Staging regression: with PDDL running live, `refine-reading-order` exhausted its
methods (XY-cut, skeleton, human review) and the executor stopped at that step,
so the independent heading repairs never ran. The executor now runs them, and a
job whose only open obligations are refinements finishes with a warning. A wrong
reading order is not a refinement: it still fails the job.
"""

from types import SimpleNamespace

import pytest
from assembly_support import delivered
from core_config_support import core_config
from pddl_support import (
    build_element,
    build_manifest,
    build_obligation,
    build_orchestrator,
)
from structure_repair_support import structure_toolbox

from acessilia_core.agents.model_calls import current_model_calls
from acessilia_core.execution.models import MethodResult
from acessilia_core.i18n import t
from acessilia_core.i18n.obligation_messages import (
    MSG_OPEN_OBLIGATIONS,
    OBLIGATION_NAMES,
)
from acessilia_core.i18n.stage_messages import (
    STAGE_PAGE,
    STAGE_PAGE_UNKNOWN,
    STAGE_PAGES,
)
from acessilia_core.logger import logger
from acessilia_core.manifest.builder import _derive_processing_needs
from acessilia_core.manifest.models import Obligation
from acessilia_core.pipeline import preflight as pipeline_preflight
from acessilia_core.pipeline.handlers import (
    pictures as picture_method,
    tables as table_method,
)
from acessilia_core.pipeline.obligations import _unsatisfied_summary
from acessilia_core.ports import RunPorts


async def _no_tables_read(*_args, **_kwargs) -> int:
    return 0


def _failing(_manifest, _obligation_id):
    return MethodResult(success=False, validated=False, message="falha controlada")


def _succeeding(_manifest, _obligation_id):
    return MethodResult(success=True, validated=True, message="ok")


def _open_obligation(obligation_id, kind, methods):
    """An obligation over the headings whose automatic methods all fail."""
    return Obligation(
        id=obligation_id,
        kind=kind,
        target_ids=[f"heading-{i}" for i in range(3)],
        admissible_methods=methods,
        method_costs={
            method: 100 if method == "human-review" else 1 for method in methods
        },
        rationale="Obrigação sem método automático que funcione",
    )


def _reading_order():
    return _open_obligation(
        "o-order", "refine-reading-order", ["xycut-order", "human-review"]
    )


def _text_refinement(methods=("norm-fix", "human-review")):
    return _open_obligation("o-refine", "normalize-text", list(methods))


def _describe_image(methods, costs):
    return Obligation(
        id="o-describe",
        kind="describe-image",
        target_ids=["image"],
        admissible_methods=methods,
        method_costs=costs,
        rationale="Descrever a imagem",
    )


def _headings_manifest(*open_obligations, extra_elements=()):
    """Three flat H1 headings, as the extractor reports them; the heading repairs
    are derived from them and `open_obligations` are planned first."""
    elements = [
        build_element(
            f"heading-{i}", "heading", text=f"Heading {i}", reading_order=i + 1
        )
        for i in range(3)
    ]
    _, repairs = _derive_processing_needs(elements, toolbox=structure_toolbox())
    return build_manifest(
        [*elements, *extra_elements], [*open_obligations, *repairs]
    )


def _orchestrator(max_replans: int):
    orchestrator = build_orchestrator(max_replans=max_replans)
    orchestrator.executor.registry.register("xycut-order", _failing)
    orchestrator.executor.registry.register("norm-fix", _failing)
    return orchestrator


async def _run(orchestrator, manifest, monkeypatch, tmp_path):
    orchestrator.information_structural = SimpleNamespace(
        process=lambda *a, **k: manifest
    )

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(pipeline_preflight, "inspect_source_media", noop)
    monkeypatch.setattr(picture_method, "_enrich_picture_descriptions", noop)
    # The tables are read inside the plan, by ``table-enrichment`` (#640, M2).
    monkeypatch.setattr(table_method, "_enrich_table_structures", _no_tables_read)
    return delivered(await orchestrator.execute(
        tmp_path / "doc.pdf", tmp_path,
        config=core_config(), model_calls=current_model_calls(), ports=RunPorts.none()
    )).payload


def _open_ids(payload):
    return [
        item["id"]
        for item in payload["canonical_metadata"]["pddl_unsatisfied_obligations"]
    ]


def _heading_levels(payload):
    return [
        block["level"]
        for page in payload["pages"]
        for block in page["blocks"]
        if block["type"] == "heading"
    ]


def test_failed_obligation_does_not_stop_independent_ones(structure_repair):
    manifest = _headings_manifest(_reading_order())
    orchestrator = _orchestrator(max_replans=0)
    plan, _ = orchestrator._build_plan(manifest)
    # The staging plan ran the reading order before the heading repairs.
    executed = [step.obligation_id for step in plan.steps if step.obligation_id]
    assert executed[0] == "o-order"

    updated, report = orchestrator.executor.execute(plan, manifest, dry_run=False)

    assert report.status == "replan-required"
    statuses = {item.id: item.status for item in updated.obligations}
    assert statuses.pop("o-order") == "pending"
    assert statuses and set(statuses.values()) == {"satisfied"}
    levels = [
        element.hierarchy_level
        for element in sorted(updated.elements, key=lambda item: item.reading_order)
    ]
    assert levels == [1, 2, 2]
    # The first failure is the one reported, not the complete-job that follows.
    failed = next(step for step in report.steps if step.status == "failed")
    assert report.failed_step_index == failed.index
    assert failed.obligation_id == "o-order"


def test_failed_step_cause_is_logged(structure_repair):
    manifest = _headings_manifest(_reading_order())
    orchestrator = _orchestrator(max_replans=0)
    plan, _ = orchestrator._build_plan(manifest)
    messages: list[str] = []
    sink = logger.add(messages.append, level="WARNING", format="{message}")
    try:
        orchestrator.executor.execute(plan, manifest, dry_run=False)
    finally:
        logger.remove(sink)

    assert any(
        "o-order" in message
        and "xycut-order" in message
        and "falha controlada" in message
        for message in messages
    )


@pytest.mark.asyncio
async def test_job_finishes_with_warning_when_only_refinements_remain(
    monkeypatch, tmp_path, structure_repair
):
    payload = await _run(
        _orchestrator(max_replans=2),
        _headings_manifest(_text_refinement()),
        monkeypatch,
        tmp_path,
    )

    assert payload["canonical_metadata"]["pddl_execution_status"] in {
        "failed", "replan-required",
    }
    assert any(t(OBLIGATION_NAMES["normalize-text"]) in warning for warning in payload["technical_warnings"])
    assert _open_ids(payload) == ["o-refine"]
    assert _heading_levels(payload) == [1, 2, 2]


@pytest.mark.asyncio
async def test_an_omitted_block_left_open_fails_the_job(monkeypatch, tmp_path):
    """`rescue-omitted` restores the block (#236), so one still open lost content.

    Without the secondary extraction the method cannot read the primary page
    it would restore from; the block is gone from the document, and the job
    fails instead of delivering it without a word.
    """
    rescue = _open_obligation(
        "o-rescue", "rescue-omitted-block", ["rescue-omitted", "human-review"]
    )

    with pytest.raises(RuntimeError, match=t(OBLIGATION_NAMES["rescue-omitted-block"])):
        await _run(
            _orchestrator(max_replans=2), _headings_manifest(rescue), monkeypatch, tmp_path
        )


def test_the_job_error_groups_open_obligations_by_kind_and_page():
    """006.pdf's e-mail listed every obligation id with all its target elements."""
    order = _reading_order()
    # A second obligation of the same kind: its page merges into the group.
    second_order = _open_obligation(
        "o-order-2", "refine-reading-order", ["xycut-order", "human-review"]
    )
    second_order.target_ids = ["heading-1"]
    describe = _describe_image(["human-review"], {"human-review": 100})
    for obligation in (order, second_order, describe):
        obligation.status = "failed"
    manifest = _headings_manifest(
        order,
        second_order,
        describe,
        extra_elements=[build_element("image", "picture", reading_order=10)],
    )
    open_ids = {"o-order", "o-order-2", "o-describe"}
    for obligation in manifest.obligations:
        obligation.selected = obligation.id in open_ids
    elements = {element.id: element for element in manifest.elements}
    elements["heading-1"].page_number = 2
    elements["image"].page_number = None

    summary = _unsatisfied_summary(manifest)

    expected = "; ".join([
        f"{t(OBLIGATION_NAMES['refine-reading-order'])} ({t(STAGE_PAGES).format(pages='1, 2')})",
        f"{t(OBLIGATION_NAMES['describe-image'])} ({t(STAGE_PAGE_UNKNOWN)})",
    ])
    assert summary == t(MSG_OPEN_OBLIGATIONS).format(items=expected)


@pytest.mark.asyncio
async def test_a_judge_verdict_for_the_secondary_provider_does_not_fail_the_job(
    monkeypatch, tmp_path, structure_repair
):
    """The page swap is not applied, so the verdict is a warning, not a failure."""
    orchestrator = _orchestrator(max_replans=2)
    orchestrator.executor.registry.register("vlm-pairwise-judge", _failing)
    adjudication = _open_obligation(
        "o-adjudicate", "adjudicate-page", ["vlm-pairwise-judge", "human-review"]
    )

    payload = await _run(
        orchestrator, _headings_manifest(adjudication), monkeypatch, tmp_path
    )

    assert _open_ids(payload) == ["o-adjudicate"]
    assert any(t(OBLIGATION_NAMES["adjudicate-page"]) in warning for warning in payload["technical_warnings"])


@pytest.mark.asyncio
async def test_open_reading_order_still_fails_the_job(monkeypatch, tmp_path):
    with pytest.raises(RuntimeError, match=t(OBLIGATION_NAMES["refine-reading-order"])):
        await _run(
            _orchestrator(max_replans=2),
            _headings_manifest(_reading_order()),
            monkeypatch,
            tmp_path,
        )


@pytest.mark.asyncio
async def test_job_still_fails_when_a_critical_obligation_remains(
    monkeypatch, tmp_path
):
    table = Obligation(
        id="o-table",
        kind="linearize-table",
        target_ids=["table"],
        admissible_methods=["human-review"],
        method_costs={"human-review": 100},
        rationale="Linearizar a tabela",
    )
    manifest = _headings_manifest(
        _text_refinement(),
        table,
        extra_elements=[build_element("table", "table", reading_order=10)],
    )

    with pytest.raises(RuntimeError, match=t(OBLIGATION_NAMES["linearize-table"])):
        await _run(_orchestrator(max_replans=2), manifest, monkeypatch, tmp_path)


def _two_images_manifest():
    """A picture on page 23 and one on page 24, each with its own obligation."""
    images = []
    obligations = []
    for name, page in (("image", 23), ("other", 24)):
        image = build_element(name, "picture", reading_order=page)
        image.page_number = page
        images.append(image)
        obligation = _describe_image(
            ["vision-description", "human-review"],
            {"vision-description": 20, "human-review": 100},
        )
        obligation.id = f"o-describe-{name}"
        obligation.target_ids = [name]
        obligations.append(obligation)
    return _headings_manifest(*obligations, extra_elements=images)


def _describes(*described_ids):
    def handler(manifest, obligation_id):
        if obligation_id in described_ids:
            return _succeeding(manifest, obligation_id)
        return _failing(manifest, obligation_id)

    return handler


@pytest.mark.asyncio
async def test_an_image_the_model_could_not_describe_does_not_fail_the_job(
    monkeypatch, tmp_path, structure_repair
):
    """006.pdf: two degenerate vision answers out of 40 failed 42 pages."""
    orchestrator = _orchestrator(max_replans=2)
    orchestrator.executor.registry.register(
        "vision-description", _describes("o-describe-other")
    )

    payload = await _run(orchestrator, _two_images_manifest(), monkeypatch, tmp_path)

    assert _open_ids(payload) == ["o-describe-image"]
    alt_texts = [
        block["alt_text"]
        for page in payload["pages"]
        for block in page["blocks"]
        if block["type"] == "image"
    ]
    assert len(alt_texts) == 2 and all(alt_texts)
    summary = payload["canonical_metadata"]["pddl_unsatisfied_summary"]
    assert f"{t(OBLIGATION_NAMES['describe-image'])} ({t(STAGE_PAGE).format(page=23)})" in summary


@pytest.mark.asyncio
async def test_a_document_with_no_image_described_still_fails(monkeypatch, tmp_path):
    """No description at all is a broken model or key, not sampling."""
    orchestrator = _orchestrator(max_replans=2)
    orchestrator.executor.registry.register("vision-description", _describes())

    with pytest.raises(RuntimeError, match=t(OBLIGATION_NAMES["describe-image"])):
        await _run(orchestrator, _two_images_manifest(), monkeypatch, tmp_path)


FORMULA_OBLIGATION_METHODS = {
    "verbalize-formula": ["mathml", "latex-verbalizer", "human-review"],
    "normalize-formula": ["latex-normalizer", "mathml", "human-review"],
}


def _formula_manifest(text, kind="verbalize-formula"):
    """A formula-target obligation whose automatic methods all fail."""
    formula = build_element("formula", "formula", text=text)
    formula.page_number = 26
    methods = FORMULA_OBLIGATION_METHODS[kind]
    obligation = Obligation(
        id="o-formula",
        kind=kind,
        target_ids=["formula"],
        admissible_methods=methods,
        method_costs={
            method: 100 if method == "human-review" else 10 for method in methods
        },
        rationale="Formula must be accessible",
    )
    return build_manifest([formula], [obligation])


def _failing_formula_methods(orchestrator):
    for method in ("mathml", "latex-verbalizer"):
        orchestrator.executor.registry.register(method, _failing)


@pytest.mark.asyncio
async def test_an_unverbalized_formula_keeps_its_latex_and_does_not_fail_the_job(
    monkeypatch, tmp_path
):
    """006.pdf, page 26: chemical structures the Toolbox cannot verbalize.

    Both automatic methods fail and human review is the only option left. The
    formula is still exported as LaTeX, so the job delivers with a warning
    instead of failing the whole 42-page document.
    """
    orchestrator = _orchestrator(max_replans=2)
    _failing_formula_methods(orchestrator)

    payload = await _run(
        orchestrator, _formula_manifest("$E=mc^2$"), monkeypatch, tmp_path
    )

    assert _open_ids(payload) == ["o-formula"]
    assert any(
        t(OBLIGATION_NAMES["verbalize-formula"]) in warning for warning in payload["technical_warnings"]
    )
    summary = payload["canonical_metadata"]["pddl_unsatisfied_summary"]
    assert f"{t(OBLIGATION_NAMES['verbalize-formula'])} ({t(STAGE_PAGE).format(page=26)})" in summary


@pytest.mark.asyncio
async def test_a_legacy_normalize_formula_is_retired_before_planning(
    monkeypatch, tmp_path
):
    """A manifest saved before #804 still holds `normalize-formula` with the
    retired `latex-normalizer`: it is removed, not planned nor reported."""
    orchestrator = _orchestrator(max_replans=2)
    _failing_formula_methods(orchestrator)

    payload = await _run(
        orchestrator,
        _formula_manifest("$E=mc^2$", kind="normalize-formula"),
        monkeypatch,
        tmp_path,
    )

    assert _open_ids(payload) == []
    assert not any(
        "normalize-formula" in warning for warning in payload["technical_warnings"]
    )


@pytest.mark.asyncio
async def test_a_page_the_fusion_guarded_no_longer_fails_the_job(monkeypatch, tmp_path):
    """#986: the fusion already cut the loop (``"5 fim"`` is what it leaves),
    so a saved ``guard-repetition`` is retired instead of re-guarding the text
    without references, failing and taking the whole job with it."""
    paragraph = build_element("p1", "paragraph", text="5 fim", reading_order=1)
    guard = build_obligation("guard-repetition", ["p1"], ["rep-guard", "human-review"])

    payload = await _run(
        _orchestrator(max_replans=2), build_manifest([paragraph], [guard]), monkeypatch, tmp_path
    )

    assert _open_ids(payload) == []
    assert "5 fim" in payload["text"]
    assert not any("guard-repetition" in warning for warning in payload["technical_warnings"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "delivered"),
    [("", ""), ("\t\t", "\t\t")],
    ids=["empty", "whitespace"],
)
async def test_an_empty_code_block_no_longer_fails_the_job(
    monkeypatch, tmp_path, text, delivered
):
    """#993: a saved ``preserve-code-semantics`` on an empty code block is
    retired; ``pandoc-code`` used to fail on it and fail the whole job.
    #998: the block keeps its own whitespace instead of being emptied."""
    code = build_element("c1", "code", text=text, reading_order=1)
    java = build_element("c2", "code", text="public class A { int x; }\n", reading_order=2)
    preserve = []
    for item in (code, java):
        obligation = build_obligation("preserve-code-semantics", [item.id], ["pandoc-code", "human-review"])
        obligation.id = f"preserve-{item.id}"
        preserve.append(obligation)

    payload = await _run(
        _orchestrator(max_replans=2), build_manifest([code, java], preserve), monkeypatch, tmp_path
    )

    assert _open_ids(payload) == []
    assert not any("preserve-code-semantics" in item for item in payload["technical_warnings"])
    blocks = {block["id"]: block for page in payload["pages"] for block in page["blocks"]}
    # The empty block stays a code block with the text it had; the other one is
    # delivered normalized, as it was read.
    assert (blocks["c1"]["type"], blocks["c1"]["text"]) == ("code", delivered)
    assert (blocks["c2"]["type"], blocks["c2"]["text"]) == ("code", "public class A {\n    int x;\n}")


@pytest.mark.asyncio
async def test_a_formula_with_no_readable_content_still_fails(monkeypatch, tmp_path):
    """With no LaTeX, MathML or speech there is nothing to deliver."""
    orchestrator = _orchestrator(max_replans=2)
    _failing_formula_methods(orchestrator)

    with pytest.raises(RuntimeError, match=t(OBLIGATION_NAMES["verbalize-formula"])):
        await _run(orchestrator, _formula_manifest(None), monkeypatch, tmp_path)


@pytest.mark.asyncio
async def test_replan_skips_exhausted_refinement_and_rescues_another_one(
    monkeypatch, tmp_path, structure_repair
):
    # One execution exhausts the refinement (human review only) while the image
    # description still has an alternative: the replan must leave the exhausted
    # obligation out instead of being rejected by the planner, and the warning
    # and the structured metadata must agree on what was left open.
    manifest = _headings_manifest(
        _text_refinement(methods=["human-review"]),
        _describe_image(
            ["vision-description", "pymupdf-region"],
            {"vision-description": 1, "pymupdf-region": 2},
        ),
        extra_elements=[build_element("image", "picture", reading_order=10)],
    )
    orchestrator = _orchestrator(max_replans=1)
    orchestrator.executor.registry.register("vision-description", _failing)
    orchestrator.executor.registry.register("pymupdf-region", _succeeding)

    payload = await _run(orchestrator, manifest, monkeypatch, tmp_path)

    assert payload["canonical_metadata"]["pddl_execution_status"] == "completed"
    assert any(t(OBLIGATION_NAMES["normalize-text"]) in warning for warning in payload["technical_warnings"])
    assert not any(
        t(OBLIGATION_NAMES["describe-image"]) in warning for warning in payload["technical_warnings"]
    )
    assert _open_ids(payload) == ["o-refine"]


@pytest.mark.asyncio
async def test_the_first_plan_and_the_replan_go_through_an_injected_engine(
    monkeypatch, tmp_path, structure_repair
):
    """The planning seam (#632): the coordinator plans and replans only through
    the injected engine, and the run reports that engine's identity."""
    from acessilia_core.planning.engine import PddlPlanningEngine

    class CountingEngine:
        identity = "counting"

        def __init__(self) -> None:
            self.inner = PddlPlanningEngine()
            self.problems = []

        def plan(self, problem):
            self.problems.append(problem)
            return self.inner.plan(problem)

    manifest = _headings_manifest(
        _describe_image(
            ["vision-description", "pymupdf-region"],
            {"vision-description": 1, "pymupdf-region": 2},
        ),
        extra_elements=[build_element("image", "picture", reading_order=10)],
    )
    orchestrator = _orchestrator(max_replans=1)
    orchestrator.executor.registry.register("vision-description", _failing)
    orchestrator.executor.registry.register("pymupdf-region", _succeeding)
    engine = CountingEngine()
    orchestrator.planning_engine = engine

    payload = await _run(orchestrator, manifest, monkeypatch, tmp_path)

    assert len(engine.problems) == 2
    assert engine.problems[1].selected_roots is not None
    assert payload["mode"] == "pddl-counting"
    assert payload["canonical_metadata"]["pddl_execution_status"] == "completed"
