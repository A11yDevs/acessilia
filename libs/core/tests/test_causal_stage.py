"""The causal formula stage: catalogue, source, strict evidence, review routing (#934 PR 3c-3c-1)."""

from __future__ import annotations

import hashlib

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
from acessilia_core.execution.causal_checkpoint_store import JobCausalCheckpointStore
from acessilia_core.execution.causal_loop import run_causal_loop
from acessilia_core.manifest.models import Obligation, Provenance
from acessilia_core.pipeline import causal_stage
from acessilia_core.pipeline.causal_stage import CAUSAL_METHOD, run_causal_formula_stage
from acessilia_core.pipeline.enrichment.common import FORMULA_READING_REFUSED
from acessilia_core.pipeline.enrichment.formula_evidence import (
    CROP_REF,
    crop_reference,
    crop_scope,
    refusal_record,
)
from acessilia_core.pipeline.formula_conversions import (
    document_variables,
    record_conversion,
)
from acessilia_core.pipeline.obligations import _unsatisfied_obligations
from acessilia_core.planning.causal_catalogue import CausalCatalogueUnavailable
from acessilia_core.planning.causal_formulas import formula_facts, strict_evidence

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


@pytest.fixture
def calls(monkeypatch):
    """The conversions the stage's registry made; the production registry is replaced by stand-ins."""
    made = Calls()

    def registry(config, *, source=None, vision=None):
        made.seen.update(source=source, vision=vision)
        return CausalActionRegistry({
            "math.convert@1": _writer("mathml", MATHML, made),
            "math.verbalize@1": _writer("verbalization", "a times b", made),
        })

    monkeypatch.setattr(causal_stage, "formula_action_registry", registry)
    return made


class Calls(list):
    """The conversions made, and what the registry was built with (``seen``)."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: dict = {}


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
    assert calls == [] and calls.seen == {}


def test_a_manifest_without_a_source_digest_has_no_source_to_bind(tmp_path, calls):
    manifest, source = _job(tmp_path, _formula())
    manifest.source.sha256 = ""
    with pytest.raises(FormulaSourceMismatch, match="no source digest"):
        _stage(manifest, source, tmp_path)


# --- the run and its routing --------------------------------------------------------------


def test_a_formula_is_delivered_and_its_obligation_satisfied_by_the_causal_profile(tmp_path, calls):
    manifest, source = _job(tmp_path, _formula())
    result = _stage(manifest, source, tmp_path)
    assert result.report.outcome == "completed" and result.report.formulas == {"f1": "delivered"}
    assert sorted(calls) == ["mathml", "verbalization"]
    obligation = manifest.obligations[0]
    assert obligation.status == "satisfied" and obligation.attempts[-1].method == CAUSAL_METHOD
    assert result.routing.satisfied == ("f1",) and _unsatisfied_obligations(manifest) == []
    metadata = result.to_metadata()
    assert metadata["profile"] == "causal@1" and metadata["formulas"] == {"f1": "delivered"}
    assert metadata["catalogue"]["withheld"] == {"vision.formula@1": ["no vision reader for formulas is configured"]}
    assert calls.seen["source"].source_file == source and calls.seen["vision"] is None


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
    registry = CausalActionRegistry({"math.convert@1": _writer("mathml", MATHML, []),
                                     "math.verbalize@1": _writer("verbalization", "x", [])})
    report = run_causal_loop(manifest, SearchPlanner(), registry, offered={"math.convert@1", "math.verbalize@1"},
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
    registry = CausalActionRegistry({"math.convert@1": _writer("mathml", MATHML, made),
                                     "math.verbalize@1": _writer("verbalization", "x", made)})
    report = run_causal_loop(manifest, SearchPlanner(), registry, offered={"math.convert@1", "math.verbalize@1"},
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
    registry = CausalActionRegistry({"math.convert@1": _writer("mathml", MATHML, []),
                                     "math.verbalize@1": _writer("verbalization", "x", [])})
    lenient = JobCausalCheckpointStore(checkpoints)
    first = run_causal_loop(manifest, SearchPlanner(), registry, offered={"math.convert@1", "math.verbalize@1"},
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
