"""The causal formula stage: catalogue, source, strict evidence, review routing (#934 PR 3c-3c-1)."""

from __future__ import annotations

import copy
import hashlib
from dataclasses import dataclass, field

import pytest
from causal_support import SearchPlanner
from core_config_support import default_core_config
from pddl_support import build_element, build_manifest
from reading_support import BOX
from test_causal_catalogue import pilot_snapshot
from test_causal_checkpoint_store import MemoryCheckpoints

from acessilia_core.execution.causal_actions import (
    ActionOutcome,
    CausalActionRegistry,
    FormulaSourceMismatch,
)
from acessilia_core.execution.causal_checkpoint import content_digest
from acessilia_core.execution.causal_checkpoint_store import JobCausalCheckpointStore
from acessilia_core.execution.causal_loop import run_causal_loop
from acessilia_core.hashing import json_sha256
from acessilia_core.manifest.derived import FORMULA_CAUSAL_DELIVERY
from acessilia_core.manifest.models import (
    Obligation,
    ProcessingManifest,
    Provenance,
    validate_delivered_manifest,
)
from acessilia_core.pipeline import causal_stage
from acessilia_core.pipeline.causal_stage import (
    UNVALIDATED,
    CausalStageFailed,
    route_causal_report,
    run_causal_formula_stage,
)
from acessilia_core.pipeline.enrichment.common import FORMULA_READING_REFUSED
from acessilia_core.pipeline.enrichment.formula_evidence import (
    CROP_REF,
    crop_reference,
    crop_scope,
    refusal_record,
)
from acessilia_core.pipeline.formula_conversions import (
    FORMULA_CONVERSION_CONTEXT,
    conversion_is_current,
    document_variables,
    record_conversion,
)
from acessilia_core.pipeline.obligations import (
    _blocks_delivery,
    _unsatisfied_obligations,
)
from acessilia_core.planning.causal_catalogue import CausalCatalogueUnavailable
from acessilia_core.planning.causal_engine import CausalPlanningResult
from acessilia_core.planning.causal_formulas import (
    compile_formula_problem,
    formula_facts,
    strict_evidence,
)
from acessilia_core.ports import PHASE_CAUSAL

LATEX = r"a(b+c) = \frac{1}{2}"
MATHML = "<math><mi>a</mi></math>"


def _writer(key, value, calls):
    def handler(manifest, element_ids):
        calls.append(key)
        variables = document_variables(manifest)
        for element in manifest.elements:
            if element.id in element_ids:
                element.metadata[key] = value
                record_conversion(element, key, value, variables)
        return ActionOutcome("succeeded")

    return handler


@dataclass
class Registry:
    """The stand-in for the production registry: the conversions it made, and what it was built with."""

    made: list[str] = field(default_factory=list)
    seen: dict = field(default_factory=dict)
    failing: bool = False


@pytest.fixture
def registry(monkeypatch):
    """The stage's registry, replaced by stand-ins that record their calls."""
    stand_in = Registry()

    def build(config, *, source=None, vision=None):
        stand_in.seen.update(source=source, vision=vision)
        convert = _writer("mathml", MATHML, stand_in.made)
        if stand_in.failing:
            def convert(manifest, element_ids):
                raise RuntimeError("a handler defect")
        return CausalActionRegistry({
            "math.convert@2": convert,
            "math.verbalize@2": _writer("verbalization", "a times b", stand_in.made),
        })

    monkeypatch.setattr(causal_stage, "formula_action_registry", build)
    return stand_in


@pytest.fixture
def calls(registry):
    """The conversions the stage's registry made."""
    return registry.made


def _obligation(element_id, status="failed"):
    return Obligation(id=f"obligation-{element_id}", kind="verbalize-formula", status=status, selected=True,
                      target_ids=[element_id], admissible_methods=["mathml", "latex-verbalizer", "human-review"],
                      rationale="formula")


def _job(tmp_path, *elements):
    """A manifest about a source file written under ``tmp_path``, and that file."""
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF- the document")
    manifest = build_manifest(list(elements), [_obligation(element.id) for element in elements])
    manifest.source.sha256 = hashlib.sha256(source.read_bytes()).hexdigest()
    return manifest, source


def _stage(manifest, source, tmp_path, *, snapshot="default", store=None, vision=None):
    config = default_core_config()
    return run_causal_formula_stage(
        manifest, config=config, snapshot=pilot_snapshot(config) if snapshot == "default" else snapshot,
        source_file=source, data_dir=tmp_path, planner=SearchPlanner(),
        store=store or JobCausalCheckpointStore(MemoryCheckpoints()), vision=vision,
    )


def _formula(element_id="f1", text=LATEX, reading_order=1, **metadata):
    return build_element(element_id, "formula", text=text, metadata=dict(metadata), reading_order=reading_order)


def _unread_formula(manifest, element_id, tmp_path):
    """A formula with no LaTeX whose crop ``math.recognize`` refused, in ``manifest``'s source."""
    element = _formula(element_id, text="a plus b", reading_order=2)
    element.page_number = 1
    element.provenance = [Provenance(page_number=1, bbox=BOX)]
    content = b"png"
    digest = hashlib.sha256(content).hexdigest()
    relative = f"artifacts/regions/{crop_scope(manifest.source.sha256, element_id)}/{digest}.png"
    (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / relative).write_bytes(content)
    element.metadata[CROP_REF] = crop_reference(element, artifact_id="artifact-1", path=relative, sha256=digest,
                                                source_sha256=manifest.source.sha256)
    element.metadata[FORMULA_READING_REFUSED] = {
        "math.recognize": refusal_record(element, "math.recognize", {}, manifest.source.sha256),
    }
    manifest.elements.append(element)
    manifest.obligations.append(_obligation(element_id))
    manifest.summary.element_count = len(manifest.elements)
    manifest.summary.obligation_count = len(manifest.obligations)
    return element


# --- gates before any call -------------------------------------------------------------


def test_without_a_catalogue_snapshot_the_stage_calls_nothing(tmp_path, calls):
    manifest, source = _job(tmp_path, _formula())
    with pytest.raises(CausalCatalogueUnavailable):
        _stage(manifest, source, tmp_path, snapshot=None)
    assert calls == []


def test_a_source_file_that_is_not_the_manifests_document_calls_nothing(tmp_path, calls):
    manifest, source = _job(tmp_path, _formula())
    source.write_bytes(b"%PDF- another document")
    with pytest.raises(FormulaSourceMismatch, match="is about the document"):
        _stage(manifest, source, tmp_path)
    assert calls == []


def test_a_manifest_without_a_source_digest_has_no_source_to_bind(tmp_path, calls):
    manifest, source = _job(tmp_path, _formula())
    manifest.source.sha256 = ""
    with pytest.raises(FormulaSourceMismatch, match="no source digest"):
        _stage(manifest, source, tmp_path)


# --- the run and its routing --------------------------------------------------------------


def test_a_formula_is_delivered_and_its_obligation_satisfied_by_the_causal_profile(tmp_path, registry):
    calls = registry.made
    manifest, source = _job(tmp_path, _formula())
    result = _stage(manifest, source, tmp_path)
    assert result.report.outcome == "completed" and result.report.formulas == {"f1": "delivered"}
    assert sorted(calls) == ["mathml", "verbalization"]
    obligation = manifest.obligations[0]
    assert obligation.status == "satisfied" and obligation.attempts == []  # no non-catalogue attempt
    assert manifest.elements[0].metadata[FORMULA_CAUSAL_DELIVERY]["status"] == "delivered"
    validate_delivered_manifest(manifest)
    assert result.routing.satisfied == ("f1",) and _unsatisfied_obligations(manifest) == []
    metadata = result.to_metadata()
    assert metadata["profile"] == "causal@1" and metadata["formulas"] == {"f1": "delivered"}
    assert metadata["catalogue"]["withheld"] == {"vision.formula@1": ["no vision reader for formulas is configured"]}
    assert registry.seen["source"].source_file == source and registry.seen["vision"] is None


def test_a_formula_without_a_route_is_reviewed_and_never_blocks_the_others(tmp_path, calls):
    manifest, source = _job(tmp_path, _formula())
    _unread_formula(manifest, "f2", tmp_path)
    result = _stage(manifest, source, tmp_path)
    # Without the vision reader nothing can read f2 any more: it is routed to review, f1 is delivered.
    assert result.report.outcome == "completed"
    assert result.report.formulas == {"f1": "delivered", "f2": "needs-review"}
    assert result.routing.escalated == ("f2",) and result.routing.satisfied == ("f1",)
    [open_item] = _unsatisfied_obligations(manifest)
    assert open_item["target_ids"] == ["f2"] and open_item["escalated"] is True
    assert open_item["last_method"] == "human-review"


def test_without_the_review_policy_the_same_job_is_unsolvable(tmp_path):
    manifest, _ = _job(tmp_path, _formula())
    _unread_formula(manifest, "f2", tmp_path)
    registry = CausalActionRegistry({"math.convert@2": _writer("mathml", MATHML, []),
                                     "math.verbalize@2": _writer("verbalization", "x", [])})
    report = run_causal_loop(manifest, SearchPlanner(), registry, offered={"math.convert@2", "math.verbalize@2"},
                             allow_degraded_delivery=False)
    assert report.outcome == "unsolvable" and report.formulas["f1"] == "pending"


def test_an_unresolved_formula_is_escalated(tmp_path, calls):
    unresolved = _formula(formula_classification={"status": "unresolved"})
    manifest, source = _job(tmp_path, unresolved)
    result = _stage(manifest, source, tmp_path)
    assert result.report.formulas == {"f1": "needs-review"} and calls == []
    assert manifest.obligations[0].attempts[-1].method == "human-review"


def test_a_formula_without_an_obligation_gets_one_to_be_reviewed(tmp_path, calls):
    manifest, source = _job(tmp_path, _formula(formula_classification={"status": "unresolved"}))
    manifest.obligations = []
    _stage(manifest, source, tmp_path)
    [obligation] = manifest.obligations
    assert obligation.target_ids == ["f1"] and obligation.kind == "verbalize-formula"
    assert obligation.status == "failed" and obligation.attempts[-1].method == "human-review"


# --- strict evidence ------------------------------------------------------------------------


def _with_unproven_results(element):
    element.metadata.update(mathml=MATHML, verbalization="a times b")  # extractor results: no provenance
    return element


def test_the_stage_derives_again_a_result_without_provenance(tmp_path, calls):
    manifest, source = _job(tmp_path, _with_unproven_results(_formula()))
    result = _stage(manifest, source, tmp_path)
    assert strict_evidence(manifest) and sorted(calls) == ["mathml", "verbalization"]
    assert result.report.formulas == {"f1": "delivered"}


def test_without_the_strict_mode_a_result_without_provenance_is_kept(tmp_path):
    manifest, _ = _job(tmp_path, _with_unproven_results(_formula()))
    made: list[str] = []
    registry = CausalActionRegistry({"math.convert@2": _writer("mathml", MATHML, made),
                                     "math.verbalize@2": _writer("verbalization", "x", made)})
    report = run_causal_loop(manifest, SearchPlanner(), registry, offered={"math.convert@2", "math.verbalize@2"},
                             allow_degraded_delivery=False)
    assert report.formulas == {"f1": "delivered"} and made == [] and not strict_evidence(manifest)


def test_the_strict_mode_reads_neither_a_legacy_reading_nor_the_latex_flag(tmp_path):
    from acessilia_core.manifest.derived import content_revision

    plain = _formula(text="x = 1", latex_markup=True)
    legacy = _formula("f2", text="y = 2", formula_recognition={"method": "math.recognize"})
    current = _formula("f3", text="z = 3")
    current.metadata["formula_recognition"] = {"method": "math.recognize", "revision": content_revision(current)}

    def latex(element, strict):
        return "has-latex" in formula_facts(element, renderable=True, variables=frozenset(), degradation_allowed=False,
                                            source_sha256="a" * 64, strict=strict)

    assert latex(plain, False) and latex(legacy, False) and latex(current, False)
    assert not latex(plain, True) and not latex(legacy, True) and latex(current, True)


def test_turning_the_strict_mode_on_migrates_the_job_and_forgets_its_deliveries(tmp_path, calls):
    manifest, source = _job(tmp_path, _with_unproven_results(_formula()))
    checkpoints = MemoryCheckpoints()
    registry = CausalActionRegistry({"math.convert@2": _writer("mathml", MATHML, []),
                                     "math.verbalize@2": _writer("verbalization", "x", [])})
    lenient = JobCausalCheckpointStore(checkpoints)
    first = run_causal_loop(manifest, SearchPlanner(), registry, offered={"math.convert@2", "math.verbalize@2"},
                            allow_degraded_delivery=True, review_allowed=True, checkpoint=lenient)
    assert first.formulas == {"f1": "delivered"}
    result = _stage(manifest, source, tmp_path, store=JobCausalCheckpointStore(checkpoints))
    assert result.report.resume.kind == "migrated" and "strict_evidence" in result.report.resume.reason
    assert sorted(calls) == ["mathml", "verbalization"]


# --- the job's checkpoint ---------------------------------------------------------------------


def test_a_stage_run_again_resumes_from_the_checkpoint_and_calls_nothing_again(tmp_path, calls):
    manifest, source = _job(tmp_path, _formula())
    checkpoints = MemoryCheckpoints()
    _stage(manifest, source, tmp_path, store=JobCausalCheckpointStore(checkpoints))
    made = len(calls)
    again = _stage(manifest, source, tmp_path, store=JobCausalCheckpointStore(checkpoints))
    assert again.report.resume.kind == "resumed" and len(calls) == made
    assert again.report.formulas == {"f1": "delivered"}


# --- the crop's artifact identity (#1053) -------------------------------------------------------


def test_a_crop_artifact_of_another_formula_is_no_crop_of_this_one(tmp_path):
    manifest, _ = _job(tmp_path, _formula())
    element = _unread_formula(manifest, "f2", tmp_path)
    facts = formula_facts(element, renderable=True, variables=frozenset(), degradation_allowed=False,
                          source_sha256=manifest.source.sha256)
    assert "has-crop" in facts
    ref = element.metadata[CROP_REF]
    ref["path"] = ref["path"].replace(crop_scope(manifest.source.sha256, "f2"), crop_scope(manifest.source.sha256, "f1"))
    facts = formula_facts(element, renderable=True, variables=frozenset(), degradation_allowed=False,
                          source_sha256=manifest.source.sha256)
    assert "has-crop" not in facts


# --- #1059 review: source, error, checkpoint upgrade ---------------------------------------


def test_a_missing_source_file_is_a_mismatch_with_its_cause(tmp_path, calls):
    manifest, source = _job(tmp_path, _formula())
    source.unlink()
    with pytest.raises(FormulaSourceMismatch, match="cannot be read") as raised:
        _stage(manifest, source, tmp_path)
    assert isinstance(raised.value.__cause__, OSError) and calls == []


def test_a_loop_that_ends_in_error_raises_and_writes_nothing_back(tmp_path, registry):
    registry.failing = True
    manifest, source = _job(tmp_path, _formula())
    before = manifest.obligations[0].model_copy(deep=True)
    with pytest.raises(CausalStageFailed, match="ended in error") as raised:
        _stage(manifest, source, tmp_path)
    assert raised.value.report.outcome == "error"
    assert manifest.obligations[0] == before


def _as_1_1_0(payload):
    """``payload`` as Core 0.3.59 wrote it: schema 1.1.0, an identity without the 1.2.0 policy fields."""
    old = copy.deepcopy(payload)
    old["$schema"] = "urn:a11y-devs:schema:causal-checkpoint:1.1.0"
    identity = {key: value for key, value in old["identity"].items() if key not in {"strict_evidence", "review_allowed"}}
    identity["checkpoint_schema"] = old["$schema"]
    old["identity"] = identity
    old["identity_sha256"] = json_sha256(identity)
    old["content_sha256"] = content_digest(old)
    return old


def test_a_1_1_0_checkpoint_is_upgraded_and_migrated_not_rejected(tmp_path, calls):
    manifest, source = _job(tmp_path, _formula())
    checkpoints = MemoryCheckpoints()
    registry_ = CausalActionRegistry({"math.convert@2": _writer("mathml", MATHML, []),
                                      "math.verbalize@2": _writer("verbalization", "x", [])})
    run_causal_loop(manifest, SearchPlanner(), registry_, offered={"math.convert@2", "math.verbalize@2"},
                    allow_degraded_delivery=True, checkpoint=JobCausalCheckpointStore(checkpoints))
    envelope = checkpoints.phases[PHASE_CAUSAL]
    envelope["checkpoint"] = _as_1_1_0(envelope["checkpoint"])
    result = _stage(manifest, source, tmp_path, store=JobCausalCheckpointStore(checkpoints))
    assert result.report.resume.kind == "migrated"
    assert "review_allowed" in result.report.resume.reason and "strict_evidence" in result.report.resume.reason


# --- #1059 review: routing --------------------------------------------------------------------


def _unproven(element):
    element.metadata.update(mathml=MATHML, verbalization="a times b")  # no provenance
    return element


class NoPlan:
    """A planner that ends at a limit without a plan."""

    def plan(self, manifest, *, offered, allow_degraded_delivery, delivered=(), review_allowed=False):
        problem = compile_formula_problem(manifest, offered=offered, allow_degraded_delivery=allow_degraded_delivery,
                                          delivered=delivered, review_allowed=review_allowed)
        return CausalPlanningResult("resource-limit", problem, "test:none", {}, message="the limit was reached")


@pytest.mark.parametrize("proven", [False, True], ids=["pending", "ready"])
def test_a_formula_the_loop_did_not_deliver_reopens_an_obligation_2_4_satisfied(tmp_path, calls, proven):
    element = _formula()
    manifest, source = _job(tmp_path, element)
    if proven:  # every representation current, but no delivery confirmed: ready
        for key, value in (("mathml", MATHML), ("verbalization", "a times b")):
            element.metadata[key] = value
            record_conversion(element, key, value, document_variables(manifest))
    else:
        _unproven(element)
    obligation = manifest.obligations[0]
    obligation.status = "satisfied"
    config = default_core_config()
    result = run_causal_formula_stage(manifest, config=config, snapshot=pilot_snapshot(config), source_file=source,
                                      data_dir=tmp_path, planner=NoPlan(),
                                      store=JobCausalCheckpointStore(MemoryCheckpoints()))
    status = "ready" if proven else "pending"
    assert result.report.formulas == {"f1": status} and result.routing.undelivered == ("f1",)
    assert obligation.status == "failed" and obligation.attempts == []
    delivery = element.metadata[FORMULA_CAUSAL_DELIVERY]
    assert delivery["status"] == status and "resource-limit" in delivery["message"]
    validate_delivered_manifest(manifest)
    [open_item] = _unsatisfied_obligations(manifest)
    assert open_item["target_ids"] == ["f1"]
    # The unproven results are kept as history, no longer as the formula's representation.
    assert ("mathml" in element.metadata) is proven
    assert result.routing.set_aside == (() if proven else ("f1",))
    if not proven:
        assert element.metadata[UNVALIDATED] == {"mathml": MATHML, "verbalization": "a times b"}


def test_a_degraded_delivery_stays_open_as_a_warning(tmp_path, calls):
    config = default_core_config()
    manifest, source = _job(tmp_path, _formula())
    result = run_causal_formula_stage(
        manifest, config=config, snapshot=pilot_snapshot(config, without=("math.convert",)), source_file=source,
        data_dir=tmp_path, planner=SearchPlanner(), store=JobCausalCheckpointStore(MemoryCheckpoints()),
    )
    assert result.report.formulas == {"f1": "delivered-degraded"} and result.routing.degraded == ("f1",)
    obligation = manifest.obligations[0]
    assert obligation.status == "failed" and obligation.attempts == []
    assert "only as its LaTeX" in manifest.elements[0].metadata[FORMULA_CAUSAL_DELIVERY]["message"]
    validate_delivered_manifest(manifest)
    assert [item["target_ids"] for item in _unsatisfied_obligations(manifest)] == [["f1"]]
    assert not _blocks_delivery(obligation, manifest)  # the LaTeX is readable: a warning


def test_a_formula_with_only_invalid_mathml_has_nothing_readable(tmp_path, calls):
    unreadable = _formula(text="", formula_classification={"status": "unresolved"})
    unreadable.metadata["mathml"] = "<p>not MathML</p>"
    manifest, source = _job(tmp_path, unreadable)
    result = _stage(manifest, source, tmp_path)
    assert result.report.formulas == {"f1": "needs-review"} and result.routing.set_aside == ("f1",)
    assert _blocks_delivery(manifest.obligations[0], manifest)


def test_a_stale_conversion_is_derived_again_and_a_current_one_is_kept(tmp_path, calls):
    stale, current = _formula(), _formula("f2", text=r"x^2", reading_order=2)
    manifest, source = _job(tmp_path, stale, current)
    variables = document_variables(manifest)
    for element in (stale, current):
        for key, value in (("mathml", MATHML), ("verbalization", "old")):
            element.metadata[key] = value
            record_conversion(element, key, value, variables)
    stale.text = r"a(b+c) = \frac{1}{3}"  # replaced without the invalidation
    result = _stage(manifest, source, tmp_path)
    assert result.report.formulas == {"f1": "delivered", "f2": "delivered"}
    assert sorted(calls) == ["mathml", "verbalization"]  # f1 only
    assert current.metadata["verbalization"] == "old" and result.routing.set_aside == ()


def test_routing_applied_again_adds_no_attempt_and_clears_a_deferral(tmp_path, calls):
    manifest, source = _job(tmp_path, _formula(formula_classification={"status": "unresolved"}))
    obligation = manifest.obligations[0]
    obligation.deferred_reason = "failure-budget-exhausted"
    result = _stage(manifest, source, tmp_path)
    attempts = list(obligation.attempts)
    assert obligation.deferred_reason is None
    route_causal_report(manifest, result.report)
    assert obligation.attempts == attempts


def test_a_resumed_stage_with_a_reviewed_formula_repeats_no_history(tmp_path, calls):
    manifest, source = _job(tmp_path, _formula())
    _unread_formula(manifest, "f2", tmp_path)
    checkpoints = MemoryCheckpoints()
    _stage(manifest, source, tmp_path, store=JobCausalCheckpointStore(checkpoints))
    attempts = {item.id: len(item.attempts) for item in manifest.obligations}
    again = _stage(manifest, source, tmp_path, store=JobCausalCheckpointStore(checkpoints))
    assert again.report.resume.kind == "resumed"
    assert again.report.formulas == {"f1": "delivered", "f2": "needs-review"}
    assert {item.id: len(item.attempts) for item in manifest.obligations} == attempts


def test_an_obligation_created_for_a_delivered_formula_has_the_2_4_methods(tmp_path, calls):
    manifest, source = _job(tmp_path, _formula())
    manifest.obligations = []
    manifest.summary.obligation_count = 0
    _stage(manifest, source, tmp_path)
    [obligation] = manifest.obligations
    assert obligation.status == "satisfied" and obligation.admissible_methods == ["mathml", "latex-verbalizer",
                                                                                "human-review"]
    validate_delivered_manifest(manifest)


@pytest.mark.parametrize(
    ("variables", "current"),
    [pytest.param(None, False, id="missing"), pytest.param("x", False, id="not-a-list"),
     pytest.param([1], False, id="not-names"), pytest.param([], True, id="empty-is-valid")],
)
def test_the_strict_mode_needs_the_variable_context_a_conversion_was_made_under(variables, current):
    element = _formula()
    record_conversion(element, "mathml", MATHML, frozenset())
    element.metadata["mathml"] = MATHML
    entry = element.metadata[FORMULA_CONVERSION_CONTEXT]["mathml"]
    if variables is None:
        del entry["variables"]
    else:
        entry["variables"] = variables
    assert conversion_is_current(element, "mathml", frozenset(), strict=True) is current
    assert conversion_is_current(element, "mathml", frozenset()) is True  # the lenient mode is unchanged


def test_a_set_aside_never_overwrites_a_field_of_another_shape(tmp_path, calls):
    element = _unproven(_formula(formula_classification={"status": "unresolved"}))
    element.metadata[UNVALIDATED] = "an earlier note"
    manifest, source = _job(tmp_path, element)
    _stage(manifest, source, tmp_path)
    assert element.metadata[UNVALIDATED] == {
        "previous": "an earlier note", "mathml": MATHML, "verbalization": "a times b",
    }


# --- #1065 review: routing keeps the manifest valid for both profiles ------------------------------


def _report(formulas, outcome="completed"):
    from acessilia_core.execution.causal_checkpoint import ResumeDecision
    from acessilia_core.execution.causal_loop import CausalRunReport

    return CausalRunReport(outcome, (), {}, {}, formulas, resume=ResumeDecision("fresh"))


@pytest.mark.parametrize("existing", [True, False], ids=["existing-obligation", "created-obligation"])
def test_every_routed_status_leaves_a_manifest_valid_for_the_2_4_profile(tmp_path, existing):
    from acessilia_core.manifest.builder import OBLIGATION_BY_TYPE

    statuses = {"f1": "delivered", "f2": "delivered-degraded", "f3": "pending", "f4": "ready", "f5": "needs-review"}
    elements = [_formula(element_id, reading_order=index) for index, element_id in enumerate(statuses, 1)]
    manifest, _ = _job(tmp_path, *elements)
    if not existing:
        manifest.obligations = []
        manifest.summary.obligation_count = 0
    report = _report(statuses)
    route_causal_report(manifest, report)
    route_causal_report(manifest, report)  # applied again: nothing repeats
    validate_delivered_manifest(manifest)
    round_trip = ProcessingManifest.model_validate(manifest.model_dump(mode="json", by_alias=True))
    # The 2.4 profile turns every admissible method into a method it may plan:
    # only the formula template's methods may appear.
    _, _, catalogue = OBLIGATION_BY_TYPE["formula"]
    for obligation in round_trip.obligations:
        assert set(obligation.admissible_methods) <= set(catalogue)
        assert {attempt.method for attempt in obligation.attempts} <= set(catalogue)
    by_target = {obligation.target_ids[0]: obligation for obligation in round_trip.obligations}
    assert by_target["f1"].status == "satisfied"
    assert all(by_target[element_id].status == "failed" for element_id in ("f2", "f3", "f4", "f5"))
    assert [attempt.method for attempt in by_target["f5"].attempts] == ["human-review"]
    assert {element.id: element.metadata[FORMULA_CAUSAL_DELIVERY]["status"] for element in round_trip.elements} == statuses


def test_a_delivered_formula_whose_obligation_waits_on_another_is_not_satisfied(tmp_path):
    manifest, _ = _job(tmp_path, _formula())
    prerequisite = _obligation("f1", status="failed")
    prerequisite.id, prerequisite.kind = "obligation-recognize-f1", "recognize-formulas"
    prerequisite.admissible_methods = ["formula-recognizer", "human-review"]
    manifest.obligations.insert(0, prerequisite)
    manifest.obligations[1].dependencies = [prerequisite.id]
    manifest.summary.obligation_count = len(manifest.obligations)
    routing = route_causal_report(manifest, _report({"f1": "delivered"}))
    assert routing.blocked == ("f1",) and routing.satisfied == ()
    assert manifest.obligations[1].status != "satisfied"
    assert "waiting for obligation-recognize-f1" in manifest.elements[0].metadata[FORMULA_CAUSAL_DELIVERY]["message"]
    validate_delivered_manifest(manifest)


def test_the_causal_delivery_record_is_never_exported():
    from acessilia_core.pipeline.elements import _build_block_metadata

    element = _formula()
    element.metadata[FORMULA_CAUSAL_DELIVERY] = {"profile": "causal@1", "status": "delivered"}
    assert FORMULA_CAUSAL_DELIVERY not in _build_block_metadata(element)


# --- #1065 re-review: the obligation graph stays valid whatever the routing changes ----------------


def _graph(tmp_path, statuses, dependencies):
    """Formulas f1..fn with their obligations in ``statuses``; ``dependencies`` maps an id to those it needs."""
    manifest, _ = _job(tmp_path, *[_formula(element_id, reading_order=index)
                                   for index, element_id in enumerate(statuses, 1)])
    for obligation in manifest.obligations:
        element_id = obligation.target_ids[0]
        obligation.status = statuses[element_id]
        obligation.dependencies = [f"obligation-{other}" for other in dependencies.get(element_id, [])]
    return manifest


def _statuses(manifest):
    return {obligation.target_ids[0]: obligation.status for obligation in manifest.obligations}


@pytest.mark.parametrize("order", [("f1", "f2"), ("f2", "f1")], ids=["predecessor-first", "dependent-first"])
def test_a_reopened_predecessor_blocks_a_delivered_dependent_in_either_order(tmp_path, order):
    manifest = _graph(tmp_path, {"f1": "satisfied", "f2": "failed"}, {"f2": ["f1"]})
    outcomes = {"f1": "delivered-degraded", "f2": "delivered"}
    routing = route_causal_report(manifest, _report({key: outcomes[key] for key in order}))
    assert _statuses(manifest) == {"f1": "failed", "f2": "pending"} and routing.blocked == ("f2",)
    validate_delivered_manifest(manifest)


@pytest.mark.parametrize("order", [("f1", "f2"), ("f2", "f1")], ids=["predecessor-first", "dependent-first"])
def test_a_predecessor_delivered_later_in_the_report_does_not_block_its_dependent(tmp_path, order):
    manifest = _graph(tmp_path, {"f1": "failed", "f2": "failed"}, {"f2": ["f1"]})
    routing = route_causal_report(manifest, _report({key: "delivered" for key in order}))
    assert _statuses(manifest) == {"f1": "satisfied", "f2": "satisfied"} and routing.blocked == ()
    validate_delivered_manifest(manifest)


def test_a_dependent_the_2_4_run_satisfied_is_reopened_with_its_reopened_predecessor(tmp_path):
    manifest = _graph(tmp_path, {"f1": "satisfied", "f2": "satisfied", "f3": "satisfied"},
                      {"f2": ["f1"], "f3": ["f2"]})
    # Only f1 is in the report (f2 and f3 are not goals of this run); the chain is reopened.
    routing = route_causal_report(manifest, _report({"f1": "pending"}, outcome="replan-limit"))
    assert _statuses(manifest) == {"f1": "failed", "f2": "pending", "f3": "pending"}
    assert routing.reopened == ("obligation-f2", "obligation-f3")
    validate_delivered_manifest(manifest)
    again = route_causal_report(manifest, _report({"f1": "pending"}, outcome="replan-limit"))
    assert _statuses(manifest) == {"f1": "failed", "f2": "pending", "f3": "pending"} and again.reopened == ()
    ProcessingManifest.model_validate(manifest.model_dump(mode="json", by_alias=True))
