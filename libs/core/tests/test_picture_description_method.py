"""The document's picture descriptions as a planned action (#640, M1).

Until 0.3.13 the orchestrator described the pictures before planning. Now a
``describe-images`` obligation, added when the document has pictures to
describe, is satisfied by the ``picture-description`` method, which runs the
same step. These tests pin the obligation, its place in the plan, the method,
and the obligations it changes while the plan runs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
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

from acessilia_core.agents.model_calls import ModelCallRejected, current_model_calls
from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.i18n import n, t
from acessilia_core.i18n.stage_messages import STAGE_ENRICHING_IMAGE_DESCRIPTIONS
from acessilia_core.manifest.models import (
    MediaFacts,
    ProcessingManifest,
    validate_obligation_graph,
)
from acessilia_core.pipeline import orchestrator as pddl, preflight
from acessilia_core.pipeline.document_obligations import (
    PICTURE_DESCRIPTION,
    TABLE_ENRICHMENT,
    reconcile_document_step,
    reconcile_document_steps,
)
from acessilia_core.pipeline.enrichment import pictures as picture_stage
from acessilia_core.pipeline.handlers import (
    formula_recognition as formula_method,
    formula_regions as regions_method,
)
from acessilia_core.pipeline.handlers.messages import (
    MSG_PICTURES_DESCRIBED,
    MSG_VISION_NO_PICTURE,
)
from acessilia_core.pipeline.handlers.registry import bind_run, build_method_registry
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import RunPorts

CONFIG = core_config(vision={"retry_pass_delay_seconds": 0})
_PROSE = "A paragraph with enough words to make the document read as text, not as a picture."


def _describe_image(target: str) -> object:
    obligation = build_obligation("describe-image", [target], ["vision-description", "human-review"])
    obligation.id = f"describe-{target}"
    obligation.method_costs = {"vision-description": 20, "human-review": 100}
    return obligation


def _pictures_manifest(*pictures: str, described: tuple[str, ...] = ()) -> ProcessingManifest:
    elements = [build_element("prose", "paragraph", text=_PROSE)]
    for picture in pictures:
        metadata = {"vision_description_complete": True} if picture in described else {}
        elements.append(build_element(picture, "picture", text="A chart" if metadata else "", metadata=metadata))
    return build_manifest(elements, [_describe_image(picture) for picture in pictures])


def _by_id(manifest: ProcessingManifest, obligation_id: str):
    return next(item for item in manifest.obligations if item.id == obligation_id)


def _answers(monkeypatch, answers: dict[str, VisionOutput | None]) -> list[str]:
    """The vision model answers each picture by its id; a missing one gets no answer."""
    calls: list[str] = []

    class Vision:
        def __init__(self, mode, *, region_cache, toolbox, models):
            pass

        async def describe_region(self, *, image_bytes, **_kwargs):
            element_id = image_bytes.decode()
            calls.append(element_id)
            return answers.get(element_id)

    monkeypatch.setattr(picture_stage, "VisionAgent", Vision)
    monkeypatch.setattr(
        picture_stage, "_extract_picture_bytes",
        lambda source, element, fallback, *rest, **_kwargs: (element.id.encode(), fallback or 1),
    )
    return calls


def _description(text: str) -> VisionOutput:
    return VisionOutput(kind="description", description=text, language="en", confidence=0.9)


def _formula(latex: str) -> VisionOutput:
    return VisionOutput(kind="formula", description="", formula_latex=latex, language="und", confidence=0.9)


def _in_executor(manifest, *, config=CONFIG, ports=None):
    """Plan and execute ``manifest`` as a run does: the executor works on a copy."""
    reconcile_document_steps(manifest)
    executor = build_orchestrator().executor
    executor.registry = bind_run(build_method_registry(), config, ports or RunPorts.none())
    _, plan = PlannerAgent().plan(manifest)
    return executor.execute(plan, manifest)


def _step(report, obligation_id):
    return next(step for step in report.steps if step.obligation_id == obligation_id)


# The obligation.


def test_a_document_without_pictures_to_describe_gets_no_obligation() -> None:
    prose = build_manifest([build_element("prose", "paragraph", text=_PROSE)], [])
    described = _pictures_manifest("p-1", described=("p-1",))

    assert reconcile_document_step(prose, PICTURE_DESCRIPTION) is None
    assert reconcile_document_step(described, PICTURE_DESCRIPTION) is None


def test_the_obligation_covers_the_pictures_to_describe_and_precedes_their_obligations() -> None:
    manifest = _pictures_manifest("p-1", "p-2", "p-3", described=("p-2",))

    enrichment = reconcile_document_step(manifest, PICTURE_DESCRIPTION)

    assert enrichment.id == "obligation-describe-images"
    assert (enrichment.kind, enrichment.target_ids) == ("describe-images", ["p-1", "p-3"])
    assert enrichment.admissible_methods == ["picture-description", "human-review"]
    assert _by_id(manifest, "describe-p-1").dependencies == [enrichment.id]
    assert _by_id(manifest, "describe-p-2").dependencies == []
    assert manifest.summary.obligation_count == len(manifest.obligations)


def test_reconciling_twice_changes_nothing() -> None:
    manifest = _pictures_manifest("p-1")
    reconcile_document_steps(manifest)
    once = manifest.model_dump()

    reconcile_document_steps(manifest)

    assert manifest.model_dump() == once


def test_a_mostly_visual_one_page_document_has_its_first_element_described() -> None:
    """The rule of the stage before planning, kept: without pictures or
    placeholder visuals, a one-page mostly visual document has its first
    element described."""
    manifest = build_manifest([build_element("h", "heading", text="Titulo")], [])

    enrichment = reconcile_document_step(manifest, PICTURE_DESCRIPTION)

    assert enrichment.target_ids == ["h"]


def test_described_pictures_do_not_send_the_step_to_the_placeholders() -> None:
    """Before 0.3.14 a document whose pictures were all described moved on
    to its placeholder visuals; the candidates are now chosen first."""
    manifest = build_manifest(
        [build_element("p-1", "picture", text="A chart", metadata={"vision_description_complete": True})],
        [],
    )

    assert picture_stage._pictures_to_describe(manifest) == []


def test_the_plan_describes_the_pictures_before_it_validates_them() -> None:
    manifest = _pictures_manifest("p-1")
    reconcile_document_steps(manifest)

    _, plan = PlannerAgent().plan(manifest)

    order = [step.obligation_id for step in plan.steps if step.method]
    assert order.index("obligation-describe-images") < order.index("describe-p-1")


def _lone_table() -> ProcessingManifest:
    """A one-page mostly visual document whose only element is a table: the
    descriptions' one-page fallback took it before the review of #845."""
    linearize = build_obligation("linearize-table", ["t-1"], ["pandoc-table", "human-review"])
    linearize.id = "o-linearize"
    return build_manifest([build_element("t-1", "table", text="a b")], [linearize])


def _crop(image: bytes = b"crop", artifact_id: str = "sha256:" + "a" * 64):
    """The crop the stage reads: bytes for the vision model and an artifact."""
    from acessilia_core.pipeline.formula_crop import FormulaCrop

    return FormulaCrop(image, 1, (0.0, 0.0, 100.0, 40.0), artifact_id=artifact_id)


@pytest.mark.parametrize("table_first", [False, True], ids=["together", "tables-first"])
def test_a_table_is_left_to_the_table_step(table_first) -> None:
    """#845 review, items 2.1 and 2.2: the descriptions shared the table with
    ``enrich-tables`` and the two came to depend on each other, a cycle; the
    table could also be retyped as a picture. A table is not describable, so
    the steps never share an element. Reconciled twice, the graph is the
    same, a DAG, and the table is read before it is linearized."""
    manifest = _lone_table()
    if table_first:
        reconcile_document_step(manifest, TABLE_ENRICHMENT)

    reconcile_document_steps(manifest)
    once = manifest.model_dump()
    reconcile_document_steps(manifest, replan=True)

    assert manifest.model_dump() == once
    validate_obligation_graph(manifest)
    assert [item.kind for item in manifest.obligations] == ["linearize-table", TABLE_ENRICHMENT.kind]
    _, plan = PlannerAgent().plan(manifest)
    order = [step.obligation_id for step in plan.steps if step.method]
    assert order.index("obligation-enrich-tables") < order.index("o-linearize")


def test_the_edge_rule_never_makes_a_cycle_between_document_steps() -> None:
    """Incidental target overlap cannot invent a dependency in either direction.

    No current candidate rule creates this overlap; neither step declares the
    other as a predecessor, regardless of reconciliation/registration order.
    """
    from acessilia_core.manifest.models import Obligation
    from acessilia_core.pipeline.document_obligations import _reconcile_edges

    manifest = build_manifest([build_element("x", "table", text="a b")], [])
    for kind, obligation_id in ((PICTURE_DESCRIPTION.kind, "d"), (TABLE_ENRICHMENT.kind, "e")):
        manifest.obligations.append(Obligation(
            id=obligation_id, kind=kind, target_ids=["x"],
            admissible_methods=["human-review"], method_costs={"human-review": 100},
            rationale="test",
        ))
    manifest.summary.obligation_count = len(manifest.obligations)

    for step in (TABLE_ENRICHMENT, PICTURE_DESCRIPTION, TABLE_ENRICHMENT):
        _reconcile_edges(manifest, step)

    by_id = {item.id: item for item in manifest.obligations}
    assert by_id["d"].dependencies == [] and by_id["e"].dependencies == []
    validate_obligation_graph(manifest)


def test_a_formula_is_never_a_picture_to_describe() -> None:
    """#845 review, item 2: the one-page fallback took a formula the step
    then dropped (``applies``), and recreated on the next reconciliation."""
    verbalize = build_obligation("verbalize-formula", ["f-1"], ["mathml", "human-review"])
    manifest = build_manifest([build_element("f-1", "formula", text="")], [verbalize])

    assert reconcile_document_step(manifest, PICTURE_DESCRIPTION) is None
    assert verbalize.dependencies == []


@pytest.mark.parametrize("elements", [
    [("h", "heading", "Titulo")],
    [("t-1", "table", "a b"), ("h", "heading", "Titulo")],
    [("f-1", "formula", ""), ("h", "heading", "Titulo")],
    [("p-1", "picture", ""), ("prose", "paragraph", _PROSE)],
])
def test_the_step_applies_to_every_element_it_takes(elements) -> None:
    manifest = build_manifest([build_element(i, kind, text=text) for i, kind, text in elements], [])
    by_id = {element.id: element for element in manifest.elements}

    pending = PICTURE_DESCRIPTION.pending(manifest)

    assert pending and all(PICTURE_DESCRIPTION.applies(by_id[item]) for item in pending)


def test_the_two_document_steps_keep_to_their_own_elements() -> None:
    manifest = _pictures_manifest("p-1")
    manifest.elements.append(build_element("t-1", "table", text="a b"))
    manifest.summary.element_count = len(manifest.elements)

    reconcile_document_steps(manifest)

    by_kind = {item.kind: item for item in manifest.obligations}
    assert by_kind[PICTURE_DESCRIPTION.kind].target_ids == ["p-1"]
    assert by_kind[TABLE_ENRICHMENT.kind].target_ids == ["t-1"]
    assert by_kind[PICTURE_DESCRIPTION.kind].dependencies == []
    assert by_kind[TABLE_ENRICHMENT.kind].dependencies == []


def test_a_picture_found_during_the_run_gets_a_new_selected_obligation() -> None:
    manifest = _pictures_manifest("p-1")
    first = reconcile_document_step(manifest, PICTURE_DESCRIPTION)
    first.status = "satisfied"
    manifest.elements[1].metadata["vision_description_complete"] = True
    manifest.elements.append(build_element("p-2", "picture", text=""))
    manifest.obligations.append(_describe_image("p-2"))
    manifest.summary.element_count = len(manifest.elements)

    second = reconcile_document_step(manifest, PICTURE_DESCRIPTION, replan=True)

    assert (second.id, second.target_ids, second.selected) == ("obligation-describe-images-2", ["p-2"], True)
    assert _by_id(manifest, "describe-p-2").dependencies == [second.id]


# The method.


def test_the_method_describes_its_pictures_and_reports_each_one(monkeypatch) -> None:
    calls = _answers(monkeypatch, {"p-1": _description("A bar chart of sales.")})
    manifest = _pictures_manifest("p-1", "p-2")

    updated, report = _in_executor(manifest)

    assert sorted(calls) == ["p-1", "p-2", "p-2"]  # p-2 again in the retry pass
    step = _step(report, "obligation-describe-images")
    assert step.status == "succeeded"
    assert step.message == n(*MSG_PICTURES_DESCRIBED, 2).format(
        count=2, described=1, formulas=0, already=0, left="model_failed: 1"
    )
    by_id = {element.id: element for element in updated.elements}
    assert by_id["p-1"].text == "A bar chart of sales."
    assert by_id["p-2"].metadata["vision_failure_reason"] == "model_failed"


def test_an_admission_rejection_defers_the_method(monkeypatch) -> None:
    """A full local runner is not a picture failure: the method stays
    available and the replan retries it (#828)."""

    class RejectingVision:
        def __init__(self, mode, *, region_cache, toolbox, models):
            pass

        async def describe_region(self, **_kwargs):
            raise ModelCallRejected("model-call execution capacity is full")

    monkeypatch.setattr(picture_stage, "VisionAgent", RejectingVision)
    monkeypatch.setattr(
        picture_stage, "_extract_picture_bytes",
        lambda source, element, fallback, *rest, **_kwargs: (element.id.encode(), fallback or 1),
    )
    manifest = _pictures_manifest("p-1")

    updated, report = _in_executor(manifest)

    step = _step(report, "obligation-describe-images")
    assert step.status == "failed"
    assert step.failure_kind == "admission_rejected"
    enrichment = _by_id(updated, "obligation-describe-images")
    assert enrichment.status == "pending"
    assert enrichment.attempts == []
    assert updated.elements[-1].metadata["vision_failure_reason"] == "admission_rejected"


def test_a_formula_found_before_an_admission_rejection_stays_selected(monkeypatch) -> None:
    """A mixed outcome keeps the work the step discovered (#594, #828)."""

    class Vision:
        def __init__(self, mode, *, region_cache, toolbox, models):
            pass

        async def describe_region(self, *, image_bytes, **_kwargs):
            if image_bytes.decode() == "p-1":
                return _formula("x")
            raise ModelCallRejected("model-call execution capacity is full")

    monkeypatch.setattr(picture_stage, "VisionAgent", Vision)
    monkeypatch.setattr(
        picture_stage, "_extract_picture_bytes",
        lambda source, element, fallback, *rest, **_kwargs: (element.id.encode(), fallback or 1),
    )
    manifest = _pictures_manifest("p-1", "p-2")

    updated, report = _in_executor(manifest)

    discovered = _by_id(updated, "obligation-verbalize-formula-p-1")
    assert discovered.selected is True
    assert discovered.status == "candidate"
    assert _step(report, "obligation-describe-images").failure_kind == "admission_rejected"

    # The selected work is actually served by the next plan, not just kept.
    from acessilia_core.execution.models import MethodResult

    calls: list[str] = []
    executor = build_orchestrator().executor
    registry = bind_run(build_method_registry(), CONFIG, RunPorts.none())
    for method in ("mathml", "latex-verbalizer", "human-review"):
        registry.register(
            method,
            lambda _manifest, obligation_id: (
                calls.append(obligation_id) or MethodResult(success=True, validated=True)
            ),
        )
    executor.registry = registry
    updated.status = "extracted"
    _, plan = PlannerAgent().plan(
        updated, selected_roots=["obligation-verbalize-formula-p-1"]
    )
    final, _ = executor.execute(plan, updated)

    assert calls == ["obligation-verbalize-formula-p-1"]
    assert _by_id(final, "obligation-verbalize-formula-p-1").status == "satisfied"


def test_the_method_without_pictures_fails_instead_of_raising() -> None:
    manifest = _pictures_manifest("p-1")
    enrichment = reconcile_document_step(manifest, PICTURE_DESCRIPTION)
    handler = build_method_registry().get("picture-description")
    manifest.elements = [element for element in manifest.elements if element.id != "p-1"]

    result = handler(manifest, enrichment.id, config=CONFIG, ports=RunPorts.none())

    assert (result.success, result.message) == (False, t(MSG_VISION_NO_PICTURE))


def test_a_second_obligation_describes_only_its_own_pictures(monkeypatch) -> None:
    """A picture an earlier obligation owns and left undescribed is not
    described again by a later one (#832): the step keeps to its targets."""
    calls = _answers(monkeypatch, {"p-2": _description("A map.")})
    manifest = _pictures_manifest("p-1")
    first = reconcile_document_step(manifest, PICTURE_DESCRIPTION)
    first.status = "satisfied"
    manifest.elements.append(build_element("p-2", "picture", text=""))
    manifest.obligations.append(_describe_image("p-2"))
    manifest.summary.element_count = len(manifest.elements)
    second = reconcile_document_step(manifest, PICTURE_DESCRIPTION, replan=True)
    handler = build_method_registry().get("picture-description")

    result = handler(manifest, second.id, config=CONFIG, ports=RunPorts.none())

    assert calls == ["p-2"]
    assert result.success


def test_the_method_reports_its_progress_through_the_run(monkeypatch) -> None:
    _answers(monkeypatch, {"p-1": _description("A chart.")})
    ports = RunPorts.none()
    messages: list[str] = []
    ports.services.progress = messages.append

    _in_executor(_pictures_manifest("p-1"), ports=ports)

    assert messages[0] == t(STAGE_ENRICHING_IMAGE_DESCRIPTIONS)


def test_the_method_annotates_with_the_manifest_media_facts(monkeypatch) -> None:
    """The second ownership annotation reads the facts the manifest records,
    not the run's services (#847)."""
    _answers(monkeypatch, {"p-1": _description("A chart.")})
    seen: list = []
    async def annotate(manifest, media_facts=None, **_kwargs):
        seen.append(media_facts)
        return True

    monkeypatch.setattr(picture_stage, "_annotate_visual_text_ownership", annotate)
    manifest = _pictures_manifest("p-1")
    manifest.extractor.configuration["media_facts"] = {
        "document_artifact": False,
        "scene_artifact": True,
    }

    _in_executor(manifest)

    assert seen
    assert all(item.scene_artifact and not item.document_artifact for item in seen)


def _heading_only() -> ProcessingManifest:
    """A one-page mostly visual document: the fallback describes its heading."""
    return build_manifest([build_element("h", "heading", text="Titulo")], [])


@pytest.mark.parametrize("scenario", ["pictures-and-a-formula", "one-page-fallback"])
def test_the_method_leaves_the_pictures_as_the_step_before_planning_did(monkeypatch, scenario) -> None:
    """The differential test of the migration (ADR-0028): the same answers
    give the same elements, whether the step runs before planning, as until
    0.3.13, or as the method inside the plan.

    It compares the step, not the whole pipeline. The intended differences
    are listed in the 0.3.14 changelog: a formula or a table is never
    described, and a document whose pictures are all described does not move
    on to its placeholder visuals. A picture read as a formula gets the
    formula LaTeX step on the replan since 0.3.15 (M3,
    ``test_a_picture_read_as_a_formula_gets_the_formula_steps``)."""
    answers = {
        "p-1": _description("A bar chart of sales."),
        "p-2": _formula(r"\frac{a}{b}"),
        "h": _description("A road sign."),
    }
    _answers(monkeypatch, answers)
    build = {
        "pictures-and-a-formula": lambda: _pictures_manifest("p-1", "p-2", "p-3"),
        "one-page-fallback": _heading_only,
    }[scenario]
    before = build()
    asyncio.run(picture_stage._enrich_picture_descriptions(
        before, Path("doc.pdf"), mode="medio", vision=CONFIG.vision, toolbox=CONFIG.toolbox,
        models=CONFIG.models, region_cache=None,
    ))

    inside, _ = _in_executor(build())

    def elements(manifest):
        return [element.model_dump() for element in manifest.elements]

    assert elements(inside) == elements(before)


def test_the_method_tries_its_targets_even_when_the_candidates_changed(monkeypatch) -> None:
    """#845 review, item 2.3: the heading the one-page fallback took stops
    being a candidate once a picture appears; the method still describes it,
    because the plan's obligation decided its targets."""
    calls = _answers(monkeypatch, {"h": _description("A road sign."), "p-new": _description("x")})
    manifest = _heading_only()
    enrichment = reconcile_document_step(manifest, PICTURE_DESCRIPTION)
    manifest.elements.append(build_element("p-new", "picture", text=""))
    manifest.summary.element_count = len(manifest.elements)
    handler = build_method_registry().get("picture-description")

    result = handler(manifest, enrichment.id, config=CONFIG, ports=RunPorts.none())

    assert calls == ["h"]
    assert result.message == n(*MSG_PICTURES_DESCRIBED, 1).format(
        count=1, described=1, formulas=0, already=0, left="-"
    )


def test_a_target_another_step_now_reads_is_reported_not_described(monkeypatch) -> None:
    calls = _answers(monkeypatch, {})
    manifest = _pictures_manifest("p-1")
    enrichment = reconcile_document_step(manifest, PICTURE_DESCRIPTION)
    manifest.elements[1].type = "table"
    handler = build_method_registry().get("picture-description")

    result = handler(manifest, enrichment.id, config=CONFIG, ports=RunPorts.none())

    assert calls == []
    assert result.message == n(*MSG_PICTURES_DESCRIBED, 1).format(
        count=1, described=0, formulas=0, already=0, left="not_describable: 1"
    )


def test_the_method_does_not_inject_the_full_page_picture_again(monkeypatch) -> None:
    """#845 review, item 4.7: the injection is the bootstrap's; inside the
    plan the method only annotates and describes."""
    _answers(monkeypatch, {"h": _description("A photo.")})

    updated, _ = _in_executor(_heading_only())

    assert [element.id for element in updated.elements] == ["h"]


# The obligations the step changes while the plan runs.


def test_a_picture_read_as_a_formula_replaces_its_obligation(monkeypatch) -> None:
    """The model reads the picture as a formula: the element becomes a
    formula, its ``describe-image`` is replaced by the formula's obligation,
    and the executor skips the removed step and asks for a replan (M0)."""
    _answers(monkeypatch, {"p-1": _formula(r"\frac{a}{b}")})
    manifest = _pictures_manifest("p-1")

    updated, report = _in_executor(manifest)

    step = _step(report, "obligation-describe-images")
    assert step.message == n(*MSG_PICTURES_DESCRIBED, 1).format(
        count=1, described=0, formulas=1, already=0, left="-"
    )
    assert _step(report, "describe-p-1").status == "skipped"
    assert report.failed_step_index is None
    assert report.status == "replan-required"
    kinds = {item.kind for item in updated.obligations if "p-1" in item.target_ids}
    assert "verbalize-formula" in kinds and "describe-image" not in kinds


def _run(monkeypatch, manifest, tmp_path, *, register, recognize=False):
    """``recognize`` runs the real formula LaTeX step inside the plan."""
    async def nothing(*_args, **_kwargs):
        return None

    monkeypatch.setattr(preflight, "inspect_source_media", nothing)
    monkeypatch.setattr(regions_method, "_classify_formula_regions", nothing)
    if not recognize:
        monkeypatch.setattr(formula_method, "_enrich_formula_latex", nothing)
    orchestrator = build_orchestrator(max_replans=1)
    for method, handler in register.items():
        orchestrator.executor.registry.register(method, handler)
    orchestrator.information_structural = SimpleNamespace(process=lambda *a, **k: manifest)
    return delivered(asyncio.run(orchestrator.execute(
        tmp_path / "doc.pdf", tmp_path,
        config=CONFIG, model_calls=current_model_calls(), ports=RunPorts.none(),
    ))).payload


def test_a_run_plans_the_formula_a_picture_became(monkeypatch, tmp_path) -> None:
    """End to end: the replan after the descriptions plans the formula's
    obligation, so the job finishes with it satisfied."""
    from acessilia_core.execution.models import MethodResult

    _answers(monkeypatch, {"p-1": _formula(r"\frac{a}{b}"), "p-2": _description("A map.")})
    verbalized: list[str] = []

    def mathml(_manifest, obligation_id):
        verbalized.append(obligation_id)
        return MethodResult(success=True, validated=True)

    payload = _run(monkeypatch, _pictures_manifest("p-1", "p-2"), tmp_path, register={"mathml": mathml})

    assert payload["canonical_metadata"]["pddl_execution_status"] == "completed"
    assert len(verbalized) == 1


def test_a_picture_read_as_a_formula_gets_the_formula_steps(monkeypatch, tmp_path) -> None:
    """The gap of M1 closed (#846): picture, then formula, then the formula
    LaTeX step, then the verbalization. The replan gives the formula a
    ``recognize-formulas`` obligation its ``verbalize-formula`` waits for,
    so the verbalization sees the equation number separated, as the step
    before planning gave it until 0.3.14."""
    from acessilia_core.execution.models import MethodResult

    _answers(monkeypatch, {"p-1": _formula(r"E = mc^{2} \qquad (3)")})
    seen: list[tuple[str, str | None]] = []

    def mathml(manifest, obligation_id):
        formula = next(element for element in manifest.elements if element.id == "p-1")
        seen.append((formula.text, formula.metadata.get("equation_number")))
        return MethodResult(success=True, validated=True)

    payload = _run(
        monkeypatch, _pictures_manifest("p-1"), tmp_path, register={"mathml": mathml}, recognize=True
    )

    assert payload["canonical_metadata"]["pddl_execution_status"] == "completed"
    assert seen == [("E = mc^{2}", "3")]


@pytest.mark.parametrize(
    ("latex", "read_again"),
    [("E = mc2", True), (r"E = mc^{2}", False)],
    ids=["no-markup", "latex"],
)
def test_a_found_formula_is_read_only_when_its_text_has_no_latex(monkeypatch, tmp_path, latex, read_again) -> None:
    """The scope of #846, as the review of #851 asked: a formula the
    descriptions find gets what the step before planning gave it. Without
    LaTeX markup, ``math.recognize`` reads it, before its verbalization; with
    markup it is not read again (a second, independent reading is #852)."""
    from pddl_support import install_formula_recognizer

    from acessilia_core.execution.models import MethodResult
    from acessilia_core.pipeline.enrichment import formulas as formula_stage

    _answers(monkeypatch, {"p-1": _formula(latex)})
    events: list[str] = []

    def recognize(_image, **_kwargs):
        events.append("math.recognize")
        return [{"latex": latex}]

    install_formula_recognizer(monkeypatch, recognize)
    monkeypatch.setattr(formula_stage, "_formula_recognition_crop", lambda *_a, **_k: (_crop(), 1))

    def mathml(manifest, obligation_id):
        formula = next(element for element in manifest.elements if element.id == "p-1")
        events.append(f"mathml:{formula.metadata.get('formula_recognition', {}).get('method')}")
        return MethodResult(success=True, validated=True)

    payload = _run(
        monkeypatch, _pictures_manifest("p-1"), tmp_path, register={"mathml": mathml}, recognize=True
    )

    assert payload["canonical_metadata"]["pddl_execution_status"] == "completed"
    expected = ["math.recognize", "mathml:math.recognize"] if read_again else ["mathml:None"]
    assert events == expected


def test_a_formula_read_as_a_picture_is_replanned_end_to_end(monkeypatch, tmp_path) -> None:
    """The inverse path (#846 acceptance): ``math.recognize`` gives nothing
    and the vision fallback describes a drawing. The formula becomes a
    described picture, its ``verbalize-formula`` is replaced by a
    ``describe-image``, the replan validates it, and the job completes
    without verbalizing anything."""
    from pddl_support import install_formula_recognizer

    from acessilia_core.execution.models import MethodResult
    from acessilia_core.pipeline.enrichment import formulas as formula_stage

    install_formula_recognizer(monkeypatch, lambda _image, **_kwargs: [])
    monkeypatch.setattr(formula_stage, "_formula_recognition_crop", lambda *_a, **_k: (_crop(), 1))

    class Vision:
        def __init__(self, mode, *, region_cache, toolbox, models):
            pass

        async def describe_region(self, **_kwargs):
            return _description("A ring of carbon atoms.")

    monkeypatch.setattr(formula_stage, "VisionAgent", Vision)
    verbalized: list[str] = []

    def mathml(_manifest, obligation_id):
        verbalized.append(obligation_id)
        return MethodResult(success=True, validated=True)

    verbalize = build_obligation("verbalize-formula", ["f-1"], ["mathml", "human-review"])
    verbalize.method_costs = {"mathml": 10, "human-review": 100}
    manifest = build_manifest(
        [build_element("prose", "paragraph", text=_PROSE), build_element("f-1", "formula", text="")],
        [verbalize],
    )

    payload = _run(monkeypatch, manifest, tmp_path, register={"mathml": mathml}, recognize=True)

    assert payload["canonical_metadata"]["pddl_execution_status"] == "completed"
    assert verbalized == []
    assert "A ring of carbon atoms." in payload["text"]


# Resume across the migration.


def _ctx(enriched_state):
    saved: dict = {}

    class Checkpoints:
        def load(self, phase):
            return enriched_state

        def accept(self, phase):
            return None

        async def save(self, phase, build):
            saved[phase] = build()

    return SimpleNamespace(
        checkpoints=Checkpoints(), effective_mode="medio", config=CONFIG, ports=RunPorts.none(),
        source_path=Path("/tmp/doc.pdf"), status_callback=None,
    ), saved


def test_an_enrichment_checkpoint_from_before_the_migration_gets_no_obligation() -> None:
    """A 0.3.13 checkpoint has its pictures described already."""
    from acessilia_core.pipeline.checkpointing import manifest_payload

    checkpointed = _pictures_manifest("p-1", described=("p-1",))
    ctx, _ = _ctx({"manifest": manifest_payload(checkpointed)})

    resumed = asyncio.run(
        build_orchestrator()._load_or_enrich_manifest(ctx, _pictures_manifest("p-1"), None, {})
    )

    assert not any(item.kind == PICTURE_DESCRIPTION.kind for item in resumed.obligations)
    # Nor does the reconciliation before a replan (#845 review, item 3):
    # its pictures are described.
    reconcile_document_steps(resumed, replan=True)
    assert not any(item.kind == PICTURE_DESCRIPTION.kind for item in resumed.obligations)


def test_a_picture_a_0_3_13_run_left_undescribed_is_tried_again_on_a_replan() -> None:
    """The compatibility policy (#845 review, item 4.6): an enrichment
    checkpoint from 0.3.13 is resumed as it is, so its pictures the step
    left undescribed are not described before the first plan, as then. A
    replan's reconciliation gives them one obligation, selected, so the
    replan the run makes anyway tries them once more."""
    manifest = _pictures_manifest("p-1", "p-2", described=("p-1",))
    manifest.elements[2].metadata["vision_failure_reason"] = "model_failed"

    created = reconcile_document_step(manifest, PICTURE_DESCRIPTION, replan=True)

    assert (created.target_ids, created.selected) == (["p-2"], True)


def test_a_fresh_enrichment_adds_the_obligation_before_its_checkpoint(monkeypatch) -> None:
    async def no_enrichment(*_args, **_kwargs):
        return None

    orchestrator = build_orchestrator()
    monkeypatch.setattr(orchestrator, "_enrich_before_planning", no_enrichment)
    ctx, saved = _ctx(None)

    asyncio.run(orchestrator._load_or_enrich_manifest(ctx, _pictures_manifest("p-1"), None, {}))

    [state] = saved.values()
    assert any(item["kind"] == PICTURE_DESCRIPTION.kind for item in state["manifest"]["obligations"])


@pytest.mark.parametrize(
    ("media_inspection", "expected"),
    [
        (None, MediaFacts()),
        ({"is_image": False}, MediaFacts()),
        (
            {"is_image": True, "artifact_nature": "scanned_page"},
            MediaFacts(
                document_artifact=True,
                scene_artifact=False,
                artifact_nature="scanned_page",
            ),
        ),
        (
            {"is_image": True, "artifact_nature": "paginated_document"},
            MediaFacts(
                document_artifact=True,
                scene_artifact=False,
                artifact_nature="paginated_document",
            ),
        ),
        (
            {"is_image": True, "artifact_nature": "standalone_image"},
            MediaFacts(document_artifact=False, scene_artifact=True),
        ),
        (
            {"is_image": False, "artifact_nature": "scanned_page"},
            MediaFacts(
                document_artifact=True,
                scene_artifact=False,
                artifact_nature="scanned_page",
            ),
        ),
    ],
)
def test_the_media_configuration_records_the_media_facts(
    monkeypatch, media_inspection, expected
) -> None:
    """The raw inspection stays out; only the derived facts reach the configuration."""
    async def inspect(*_args, **_kwargs):
        return media_inspection, {"media_inspection": "toolbox"}

    monkeypatch.setattr(pddl, "_inspect_media", inspect)
    ctx, _ = _ctx(None)

    inspection, configuration = asyncio.run(
        build_orchestrator()._load_or_inspect_media(ctx)
    )

    assert inspection == media_inspection
    assert set(configuration) == {"media_inspection", "media_facts"}
    assert MediaFacts.from_configuration(configuration) == expected
    assert not hasattr(ctx.ports.services, "media_inspection")


def test_a_media_checkpoint_from_before_the_facts_is_upgraded_on_resume() -> None:
    """A media checkpoint written before #847 has the raw inspection but no
    facts; the resume derives them before the manifest is updated."""
    state = {
        "inspection": {"is_image": True, "artifact_nature": "scanned_page"},
        "configuration": {"media_inspection": "toolbox"},
    }

    class Checkpoints:
        def load(self, phase):
            return state

        def accept(self, phase):
            return None

    ctx = SimpleNamespace(
        checkpoints=Checkpoints(),
        effective_mode="medio",
        config=CONFIG,
        ports=RunPorts.none(),
        source_path=Path("/tmp/doc.pdf"),
        status_callback=None,
    )

    inspection, configuration = asyncio.run(
        build_orchestrator()._load_or_inspect_media(ctx)
    )

    assert inspection == state["inspection"]
    assert configuration["media_inspection"] == "toolbox"
    assert MediaFacts.from_configuration(configuration) == MediaFacts(
        document_artifact=True,
        scene_artifact=False,
        artifact_nature="scanned_page",
    )


@pytest.mark.parametrize("phase", ["manifest", "enriched"])
def test_a_manifest_checkpoint_from_before_the_facts_gets_them_on_resume(phase) -> None:
    """The manifest and enrichment checkpoints re-apply the media facts, as
    they already re-apply the mode and the inspection configuration (#847)."""
    from acessilia_core.pipeline.checkpointing import manifest_payload

    checkpointed = _pictures_manifest("p-1")
    ctx, _ = _ctx({"manifest": manifest_payload(checkpointed)})
    facts = {"document_artifact": False, "scene_artifact": True}
    media_configuration = {"media_facts": facts}
    orchestrator = build_orchestrator()

    if phase == "manifest":
        resumed = asyncio.run(
            orchestrator._load_or_extract_manifest(
                ctx, presentation=False, media_configuration=media_configuration
            )
        )
    else:
        resumed = asyncio.run(
            orchestrator._load_or_enrich_manifest(
                ctx, checkpointed, None, media_configuration
            )
        )

    assert resumed.extractor.configuration["media_facts"] == facts


def test_a_plan_checkpoint_from_before_the_facts_gets_them_on_resume() -> None:
    """A plan checkpoint carries the manifest the methods run on; it gets the
    facts the media phase records, even when the checkpoint predates them."""
    from acessilia_core.pipeline.checkpointing import RunCheckpoints
    from acessilia_core.planning.toolbox_gate import AvailabilityDecision

    manifest = _pictures_manifest("p-1")
    _, plan = PlannerAgent().plan(manifest)
    old = _pictures_manifest("p-1")

    class Store:
        options = {}

        def __init__(self):
            self.phases = {}

        def load(self, phase):
            return self.phases.get(phase)

        def save(self, phase, payload):
            self.phases[phase] = payload

        def remove(self, phase):
            self.phases.pop(phase, None)

    checkpoints = RunCheckpoints(Store(), CONFIG)
    asyncio.run(checkpoints.save_plan(
        plan, None, old,
        AvailabilityDecision(mode="off", catalog_revision=None), [], 0,
    ))
    ctx = SimpleNamespace(
        checkpoints=checkpoints, config=CONFIG, status_callback=None,
    )
    facts = {"document_artifact": False, "scene_artifact": True}

    state = asyncio.run(
        build_orchestrator()._load_or_build_plan(
            ctx, manifest, {"media_facts": facts}
        )
    )

    assert state.planning_manifest.extractor.configuration["media_facts"] == facts


def test_an_execution_checkpoint_from_before_the_facts_gets_them_on_resume() -> None:
    """The execution checkpoint's manifest is the one the step runs on; it
    inherits the facts from the plan's manifest (#847)."""
    from acessilia_core.pipeline.checkpointing import RunCheckpoints, manifest_payload

    manifest = build_manifest(
        [build_element("p", "paragraph", text=_PROSE)], []
    )
    manifest.extractor.configuration["media_facts"] = {
        "document_artifact": False,
        "scene_artifact": True,
    }
    _, plan = PlannerAgent().plan(manifest)
    old = build_manifest([build_element("p", "paragraph", text=_PROSE)], [])
    execution_state = {
        "plan_id": plan.plan_id,
        "manifest": manifest_payload(old),
        "results": [],
    }
    orchestrator = build_orchestrator()

    resumed, _ = asyncio.run(orchestrator._run_plan(
        plan, manifest, execution_state, RunCheckpoints(None, CONFIG), None,
        asyncio.new_event_loop(), executor=orchestrator.executor,
        inline_math_detection=CONFIG.document.inline_math_detection,
    ))

    assert resumed.extractor.configuration["media_facts"] == {
        "document_artifact": False,
        "scene_artifact": True,
    }
