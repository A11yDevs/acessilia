"""The causal loop with the pilot's readers: declines are local, budgets are the capability's (#934 PR 3c-2)."""

from __future__ import annotations

import pytest
from causal_support import SearchPlanner
from pddl_support import build_manifest
from reading_support import (
    AGREEING,
    PLAIN,
    READERS,
    TEXT_LAYER,
    candidate,
    crops_never_written,
    formula,
    refuse,
    registry,
    vision,
    with_crop,
)

from acessilia_core.agents.model_calls import ModelCallClosed
from acessilia_core.execution import causal_actions
from acessilia_core.execution.causal_actions import (
    ActionOutcome,
    CausalActionRegistry,
    CausalCallInterrupted,
)
from acessilia_core.execution.causal_loop import run_causal_loop
from acessilia_core.pipeline.enrichment.formula_readers import ReaderUnavailable
from acessilia_core.pipeline.formula_conversions import (
    document_variables,
    record_conversion,
)
from acessilia_sdk.toolbox import ToolboxProviderExecutionFailed


def _writer(key, value):
    def handler(manifest, element_ids):
        variables = document_variables(manifest)
        for element in manifest.elements:
            if element.id in element_ids:
                element.metadata[key] = value
                record_conversion(element, key, value, variables)
        return ActionOutcome("succeeded")

    return handler


def _with_conversions(handlers):
    return CausalActionRegistry({
        **handlers,
        "math.convert@2": _writer("mathml", "<math><mi>x</mi></math>"),
        "math.verbalize@2": _writer("verbalization", "x sobre y"),
    })


def _loop(manifest, handlers, offered=READERS, **kwargs):
    return run_causal_loop(
        manifest, SearchPlanner(), _with_conversions(handlers), offered=offered, allow_degraded_delivery=False,
        **kwargs,
    )


def _actions(report, round_index=0):
    return [step.action for step in report.history[round_index].steps]


def _never(image, page):
    pytest.fail("the vision reader is not asked")


def test_the_loop_renders_and_recognizes_before_it_converts(tmp_path, toolbox):
    manifest = build_manifest([formula()], [])
    report = _loop(manifest, registry(tmp_path, reader=_never))
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert _actions(report) == [
        "crop-formula-region", "recognize-formula", "convert-formula-to-mathml", "verbalize-formula", "deliver-formula"
    ]


@pytest.mark.parametrize("reader", ["math", "vision"])
def test_a_reading_without_markup_is_converted_and_delivered(tmp_path, toolbox, reader):
    manifest = build_manifest([formula(text=PLAIN)], [])
    if reader == "math":
        toolbox.candidates = [[candidate(PLAIN)]]
        report = _loop(manifest, registry(tmp_path, reader=_never))
    else:
        report = _loop(manifest, registry(tmp_path, reader=lambda image, page: vision(latex=PLAIN)),
                       offered=READERS - {"math.recognize@2"})
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert manifest.elements[0].metadata["mathml"] and report.replans == 0


def test_the_planner_turns_to_vision_once_math_recognize_refused_the_formula(tmp_path, toolbox):
    toolbox.candidates = [[candidate(r"\alpha")]]
    manifest = build_manifest([formula()], [])
    report = _loop(manifest, registry(tmp_path, reader=lambda image, page: vision()), max_replans=0)
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert report.calls == {
        "pdf.render@3": 1, "math.recognize@2": 1, "vision.formula@1": 1, "math.convert@2": 1, "math.verbalize@2": 1,
    }
    # One crop for both readers; the refusal spent nothing and no counted replan.
    assert toolbox.calls == ["crop", "recognize"] and report.withdrawn == {}
    assert manifest.elements[0].metadata["formula_recognition"]["method"] == "vision"


def test_without_math_recognize_the_vision_reader_is_planned_directly(tmp_path, toolbox):
    manifest = build_manifest([formula()], [])
    report = _loop(manifest, registry(tmp_path, reader=lambda image, page: vision()),
                   offered=READERS - {"math.recognize@2"})
    assert report.outcome == "completed" and report.replans == 0
    assert "math.recognize@2" not in report.calls and toolbox.calls == ["crop"]


def test_local_refusals_do_not_withdraw_a_healthy_reader_from_the_other_formulas(tmp_path, toolbox):
    # Two formulas math.recognize and vision both refuse, one they can read:
    # the third is still read by math.recognize, with the default budgets.
    toolbox.candidates = [[candidate(r"\alpha")], [candidate(r"\alpha")], [candidate(AGREEING)]]
    manifest = build_manifest([formula("f1"), formula("f2", reading_order=2), formula("f3", reading_order=3)], [])
    report = _loop(manifest, registry(tmp_path, reader=lambda image, page: vision(latex=r"\beta")))
    assert report.outcome == "completed"
    assert report.formulas == {"f1": "needs-review", "f2": "needs-review", "f3": "delivered"}
    assert report.withdrawn == {}
    assert manifest.elements[2].metadata["formula_recognition"]["method"] == "math.recognize"
    assert report.calls["math.recognize@2"] == 3 and report.calls["vision.formula@1"] == 2


class Store:
    """A job's checkpoint in memory."""

    def __init__(self):
        self.payload = None

    def load(self):
        return self.payload

    def save(self, payload):
        self.payload = payload


def _three():
    return build_manifest([formula("f1"), formula("f2", reading_order=2), formula("f3", reading_order=3)], [])


FAILED = ToolboxProviderExecutionFailed("no_formula_recognized")


@pytest.mark.parametrize("failing", [0, 1, 2])
def test_a_provider_that_fails_on_one_formula_still_reads_the_others(tmp_path, toolbox, failing):
    toolbox.candidates = [[candidate(AGREEING)] for _ in range(3)]
    toolbox.candidates[failing] = FAILED
    manifest = _three()
    report = _loop(manifest, registry(tmp_path, reader=lambda image, page: vision()), failure_budget=1, max_replans=0)
    assert report.outcome == "completed" and set(report.formulas.values()) == {"delivered"}
    methods = [element.metadata["formula_recognition"]["method"] for element in manifest.elements]
    assert sorted(methods) == ["math.recognize", "math.recognize", "vision"]
    # Asked once per formula, and nothing was charged to the capability.
    assert report.calls["math.recognize@2"] == 3 and report.calls["vision.formula@1"] == 1
    assert report.withdrawn == {}


def _unanswered(image, page):
    return None


def _down(image, page):
    raise ReaderUnavailable("breaker open")


@pytest.mark.parametrize("reader, withdrawn", [
    (lambda image, page: vision(latex=r"\beta"), {}),
    (_unanswered, {"vision.formula@1": "failures-exhausted"}),
    (_down, {"vision.formula@1": "unavailable"}),
    (None, {"vision.formula@1": "no-handler"}),
], ids=["refuses", "gives-no-answer", "is-down", "is-missing"])
def test_a_failed_formula_the_vision_reader_does_not_read_ends_in_review(tmp_path, toolbox, reader, withdrawn):
    toolbox.candidates = [FAILED, [candidate(AGREEING)], [candidate(AGREEING)]]
    manifest = _three()
    report = _loop(manifest, registry(tmp_path, reader=reader), review_allowed=True, max_replans=4)
    assert report.outcome == "completed" and report.withdrawn == withdrawn
    assert sorted(report.formulas.values()) == ["delivered", "delivered", "needs-review"]
    assert report.calls["math.recognize@2"] == 3
    (left,) = [element for element in manifest.elements if report.formulas[element.id] == "needs-review"]
    assert left.text == TEXT_LAYER and left.metadata["formula_recognition_failure"] == "recognizer_failed"
    assert "math.recognize" not in left.metadata.get("formula_reading_refused", {})


@pytest.mark.parametrize("provider, calls", [("pp-formulanet", 1), ("rapid-latex-ocr", 2)])
def test_a_resumed_job_repeats_a_failed_reading_only_on_another_provider(tmp_path, toolbox, provider, calls):
    def closed(image, page):
        raise ModelCallClosed("shutting down")

    store = Store()
    toolbox.candidates = [FAILED]
    with pytest.raises(CausalCallInterrupted):
        _loop(build_manifest([formula()], []), registry(tmp_path, reader=closed), checkpoint=store,
              recognize_provider="pp-formulanet")
    assert toolbox.calls.count("recognize") == 1
    report = _loop(build_manifest([formula()], []), registry(tmp_path, reader=lambda image, page: vision()),
                   checkpoint=store, recognize_provider=provider)
    assert report.resume.kind == "resumed" and report.formulas == {"f1": "delivered"}
    assert toolbox.calls.count("recognize") == calls


def test_a_drawing_leaves_the_goals_without_spending_the_vision_budget(tmp_path, toolbox):
    toolbox.candidates = [[], [], [candidate(AGREEING)]]
    manifest = build_manifest([formula("f1"), formula("f2", reading_order=2), formula("f3", reading_order=3)], [])
    drawing = vision(kind="description", description="a bar chart")
    report = _loop(manifest, registry(tmp_path, reader=lambda image, page: drawing), failure_budget=1)
    assert report.outcome == "completed" and report.withdrawn == {}
    assert report.formulas == {"f3": "delivered"}
    assert [element.type for element in manifest.elements] == ["picture", "picture", "formula"]


def test_repeated_no_answer_spends_the_vision_budget_and_ends(tmp_path, toolbox):
    toolbox.candidates = [[]]
    answers = []
    manifest = build_manifest([formula()], [])
    report = _loop(manifest, registry(tmp_path, reader=lambda image, page: answers.append(page)), max_replans=5)
    assert report.withdrawn == {"vision.formula@1": "failures-exhausted"} and len(answers) == 2
    assert report.outcome == "unsolvable" and report.formulas == {"f1": "pending"}


def test_an_outage_of_the_vision_reader_withdraws_it(tmp_path, toolbox):
    toolbox.candidates = [[]]

    def down(image, page):
        raise ReaderUnavailable("breaker open")

    report = _loop(build_manifest([formula()], []), registry(tmp_path, reader=down))
    assert report.withdrawn == {"vision.formula@1": "unavailable"} and report.outcome == "unsolvable"


def test_a_lost_crop_is_cropped_again_without_withdrawing_the_reader(tmp_path, toolbox):
    manifest = build_manifest([with_crop(formula(), tmp_path, write=False)], [])
    report = _loop(manifest, registry(tmp_path), offered=READERS - {"vision.formula@1"}, failure_budget=1)
    assert report.history[0].steps[0].action == "recognize-formula"
    assert report.history[0].steps[0].status == "declined"
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert report.withdrawn == {} and toolbox.calls == ["crop", "recognize"]


def test_a_crop_lost_every_time_ends_within_the_budget(tmp_path, toolbox, monkeypatch):
    monkeypatch.setattr(causal_actions, "write_atomic_artifact", crops_never_written(tmp_path))
    manifest = build_manifest([formula()], [])
    report = _loop(manifest, registry(tmp_path), offered=READERS - {"vision.formula@1"}, failure_budget=1,
                   max_replans=10)
    # The first loss is free; the second is a failure, and spends the budget.
    assert report.withdrawn == {"math.recognize@2": "failures-exhausted"}
    assert report.outcome == "unsolvable" and report.calls["pdf.render@3"] == 2


def test_a_shutdown_interrupts_the_job_instead_of_ending_it_in_error(tmp_path, toolbox):
    class Store:
        payload = None

        def load(self):
            return self.payload

        def save(self, payload):
            self.payload = payload

    def closed(image, page):
        raise ModelCallClosed("shutting down")

    store = Store()
    toolbox.candidates = [[]]
    with pytest.raises(CausalCallInterrupted):
        _loop(build_manifest([formula()], []), registry(tmp_path, reader=closed), checkpoint=store)
    assert store.payload["outcome"] is None
    assert [call["binding"] for call in store.payload["pending"]] == ["vision.formula@1"]


def test_a_decline_the_manifest_does_not_show_is_a_failure(tmp_path, toolbox):
    # A handler that says "declined" but leaves its target able to take the
    # action again has made no progress: the executor reads it as a failure.
    handlers = {
        "pdf.render@3": lambda manifest, ids: ActionOutcome("declined", "says so"),
        "math.recognize@2": lambda manifest, ids: pytest.fail("not reached"),
    }
    report = _loop(build_manifest([formula()], []), handlers, offered=READERS - {"vision.formula@1"},
                   failure_budget=1)
    step = report.history[0].steps[0]
    assert step.status == "failed" and "still holds" in step.message
    assert report.withdrawn["pdf.render@3"] == "failures-exhausted"


# --- readings recorded before the pilot's readers (#1043 review, round 2) ---------------


@pytest.mark.parametrize("method", ["math.recognize", "vision"])
@pytest.mark.parametrize(
    ("text", "metadata"),
    [
        pytest.param(PLAIN, {}, id="plain"),
        pytest.param("2^8", {}, id="power"),
        pytest.param(PLAIN, {"equation_number": "(2)"}, id="label-removed"),
    ],
)
def test_a_reading_the_legacy_step_accepted_is_delivered_without_reading_again(tmp_path, toolbox, method, text,
                                                                                 metadata):
    legacy = formula(text=text, formula_recognition={"method": method, "confidence": 0.9}, **metadata)
    manifest = build_manifest([legacy], [])
    report = _loop(manifest, registry(tmp_path, reader=_never))
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert toolbox.calls == [] and "pdf.render@3" not in report.calls and "math.recognize@2" not in report.calls
    assert _actions(report) == ["convert-formula-to-mathml", "verbalize-formula", "deliver-formula"]


def test_neither_a_terminal_refusal_nor_raw_text_is_an_accepted_reading(tmp_path, toolbox):
    refused = refuse(with_crop(formula("f1", text=PLAIN), tmp_path), "vision.formula")
    refused.metadata["formula_recognition"] = {"method": "text-layer", "rejected": {}}
    raw = formula("f2", text=TEXT_LAYER, reading_order=2)
    manifest = build_manifest([refused, raw], [])
    report = _loop(manifest, registry(tmp_path, reader=_never))
    assert report.formulas == {"f1": "needs-review", "f2": "delivered"}
    # The raw text was read, not taken as LaTeX.
    assert toolbox.calls == ["crop", "recognize"]


# --- a repeated decline: the observed status and the charge (#1043 review, round 2) ------


def test_a_repeated_decline_keeps_its_status_everywhere_and_is_charged_in_the_history(tmp_path, toolbox,
                                                                                       monkeypatch):
    monkeypatch.setattr(causal_actions, "write_atomic_artifact", crops_never_written(tmp_path))

    class Store:
        payload = None

        def load(self):
            return self.payload

        def save(self, payload):
            self.payload = payload

    journaled, store = [], Store()
    manifest = build_manifest([formula()], [])
    report = _loop(manifest, registry(tmp_path), offered=READERS - {"vision.formula@1"}, failure_budget=1,
                   max_replans=10, on_step=journaled.append, checkpoint=store)
    reads = [step for step in journaled if step.binding == "math.recognize@2"]
    history = [step for record in report.history for step in record.steps if step.binding == "math.recognize@2"]
    executed = [step for run in report.rounds if run.execution
                for step in run.execution.steps if step.binding == "math.recognize@2"]
    saved = [step for record in store.payload["history"] for step in record["steps"]
             if step["binding"] == "math.recognize@2"]
    assert [step.status for step in reads] == [step.status for step in executed] == ["declined", "declined"]
    assert [(step.status, step.charged) for step in history] == [("declined", False), ("declined", True)]
    assert [(step["status"], step["charged"]) for step in saved] == [("declined", False), ("declined", True)]
    assert report.withdrawn == {"math.recognize@2": "failures-exhausted"} and report.outcome == "unsolvable"
    # The free decline ended a round max_replans does not count; the charged one did.
    assert report.replans == 2 and "1 rounds" not in report.message


def test_a_resumed_job_still_charges_a_decline_made_before_the_stop(tmp_path, toolbox, monkeypatch):
    monkeypatch.setattr(causal_actions, "write_atomic_artifact", crops_never_written(tmp_path))

    class Stop(Exception):
        pass

    class Store:
        payload = None

        def load(self):
            return self.payload

        def save(self, payload):
            self.payload = payload

    def stop_after_the_first_decline(step):
        if step.status == "declined":
            raise Stop

    store = Store()
    manifest = build_manifest([formula()], [])
    with pytest.raises(Stop):
        _loop(manifest, registry(tmp_path), offered=READERS - {"vision.formula@1"}, failure_budget=1,
              max_replans=10, checkpoint=store, on_step=stop_after_the_first_decline)
    report = _loop(manifest, registry(tmp_path), offered=READERS - {"vision.formula@1"}, failure_budget=1,
                   max_replans=10, checkpoint=store)
    assert report.resume.kind == "resumed"
    assert [step.charged for record in report.history for step in record.steps
            if step.binding == "math.recognize@2"] == [False, True]
    assert report.withdrawn == {"math.recognize@2": "failures-exhausted"} and report.outcome == "unsolvable"


def test_a_job_resumed_with_another_data_directory_crops_again(tmp_path, toolbox):
    # #1048: the crop is recorded relative to the data directory; a checkpoint
    # restored elsewhere finds no crop there, declines it once and crops again.
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    manifest = build_manifest([with_crop(formula(), first)], [])
    report = _loop(manifest, registry(second), offered=READERS - {"vision.formula@1"}, failure_budget=1)
    assert report.outcome == "completed" and report.withdrawn == {}
    assert manifest.elements[0].metadata["region_crop"].startswith(str(second))


# --- #1050 review: stale evidence in the closed loop -----------------------------------


def test_a_render_refusal_in_another_source_does_not_keep_the_formula_from_delivery(tmp_path, toolbox):
    refused = refuse(formula(), "pdf.render", {"reason": "media"})
    manifest = build_manifest([refused], [])
    manifest.source.sha256 = "b" * 64
    report = _loop(manifest, registry(tmp_path, reader=_never))
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert toolbox.calls == ["crop", "recognize"]


def test_a_final_refusal_of_older_content_does_not_keep_the_formula_from_delivery(tmp_path, toolbox):
    refused = refuse(with_crop(formula(text="x mais y"), tmp_path), "vision.formula")
    refused.metadata["formula_recognition"] = {"method": "text-layer", "rejected": {}}
    refused.text = TEXT_LAYER  # corrected outside the core
    manifest = build_manifest([refused], [])
    report = _loop(manifest, registry(tmp_path, reader=_never))
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}


def test_an_accepted_reading_edited_outside_the_core_is_read_again(tmp_path, toolbox):
    from acessilia_core.manifest.derived import content_revision

    read = formula(text=PLAIN)
    read.metadata["formula_recognition"] = {"method": "vision", "revision": content_revision(read)}
    read.text = TEXT_LAYER  # no LaTeX markup, and not the content the reading left
    manifest = build_manifest([read], [])
    report = _loop(manifest, registry(tmp_path, reader=_never))
    assert report.outcome == "completed" and toolbox.calls == ["crop", "recognize"]


def test_a_malformed_crop_path_is_cropped_again_not_an_error(tmp_path, toolbox):
    element = with_crop(formula(), tmp_path)
    element.metadata["region_crop_ref"]["path"] = "artifacts/regions/f1/a\x00b.png"
    manifest = build_manifest([element], [])
    report = _loop(manifest, registry(tmp_path, reader=_never))
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert toolbox.calls == ["crop", "recognize"]
