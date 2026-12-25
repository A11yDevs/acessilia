"""The causal formula pilot: facts and goals projected from observed formulas (#934 PR 2)."""

from __future__ import annotations

import math

import pytest
from pddl_support import READ, build_element, build_manifest
from reading_support import refuse, with_crop

from acessilia_core.manifest.builder import DEFAULT_METHOD_COSTS
from acessilia_core.manifest.models import BoundingBox, Provenance
from acessilia_core.pipeline.formula_conversions import (
    conversion_is_current,
    document_variables,
    is_mathml,
    record_conversion,
)
from acessilia_core.planning.causal_formulas import (
    CORE_CAPABILITIES,
    DOMAIN_NAME,
    compile_formula_problem,
    full_route,
    production_fragments,
)
from acessilia_core.planning.fragments import ActionBinding
from acessilia_core.planning.toolbox_gate import capability_ref

FULL = {"pdf.render@3", "math.recognize@2", "vision.formula@1", "math.convert@2", "math.verbalize@2"}
PARTIAL = {"pdf.render@3", "math.recognize@2", "math.convert@2"}
LATEX = r"\frac{a}{b}"
BOX = BoundingBox(left=10, top=10, right=90, bottom=40, coord_origin="TOPLEFT")


def _formula(element_id="f1", *, text=LATEX, reading_order=1, box=BOX, page=1, **metadata):
    element = build_element(element_id, "formula", text=text, metadata=metadata, reading_order=reading_order)
    element.page_number = page
    if box is not None:
        element.provenance = [Provenance(page_number=page or 1, bbox=box)]
    return element


def _problem(*elements, offered=FULL, allow=True, media_type=None):
    manifest = build_manifest(list(elements), [])
    if media_type:
        manifest.source.media_type = media_type
    return compile_formula_problem(manifest, offered=offered, allow_degraded_delivery=allow)


def _facts(*elements, **kwargs):
    return set(_problem(*elements, **kwargs).facts)


def _converted(element, variables, *, key="mathml", value="<math/>"):
    element.metadata[key] = value
    record_conversion(element, key, value, variables)
    return element


def _action(problem, name):
    return problem.domain.text.split(f"(:action {name}", 1)[1].split("\n  )", 1)[0]


# --- production fragments -------------------------------------------------


def test_production_fragments_bind_a_version_the_sdk_selects():
    """Each fragment binds a contract version the SDK allowlist carries (#1131).

    A capability id may be selected at several versions, so the fragment names
    its own and the allowlist has to carry exactly that one: the fragment's
    action binding and the wire version cannot drift apart.
    """
    base, capabilities = production_fragments()
    assert base.owner.kind == "core"
    for fragment in capabilities:
        if fragment.owner.name in CORE_CAPABILITIES:
            continue
        assert fragment.owner.label == capability_ref(
            fragment.owner.name, fragment.owner.version
        )
    # The vision reader is the core's own model: no Toolbox contract version.
    assert {fragment.owner.label for fragment in capabilities} >= {
        "vision.formula@1",
        "pdf.render@3",
        "math.recognize@2",
    }


def test_the_full_route_is_derived_from_what_the_fragments_produce():
    assert full_route() == {"math.convert@2", "math.verbalize@2"}


@pytest.mark.parametrize(
    ("action", "cost_key"),
    [
        ("recognize-formula", "formula-recognizer"),
        ("read-formula-by-vision", "vision-description"),
        ("convert-formula-to-mathml", "mathml"),
        ("verbalize-formula", "latex-verbalizer"),
    ],
)
def test_action_costs_match_the_legacy_method_costs(action, cost_key):
    # The legacy route stays comparable: the same preference, stated as action costs.
    assert f"(increase (total-cost) {DEFAULT_METHOD_COSTS[cost_key]})" in _action(_problem(), action)


@pytest.mark.parametrize("action", ["recognize-formula", "read-formula-by-vision"])
def test_recognition_drops_what_the_old_content_produced_as_the_handler_does(action):
    # _record_formula_recognition sets the new LaTeX and invalidate_derived_results
    # drops mathml and verbalization; recognition is recorded once, so the crop is consumed.
    effect = _action(_problem(), action).split(":effect", 1)[1]
    for deleted in ("has-crop", "awaits-math-reading", "has-mathml", "has-speech"):
        assert f"(not ({deleted} ?f))" in effect


def test_both_readers_read_the_crop_that_rendering_makes():
    problem = _problem()
    assert "(has-crop ?f)" in _action(problem, "crop-formula-region").split(":effect", 1)[1]
    for reader in ("recognize-formula", "read-formula-by-vision"):
        assert "(has-crop ?f)" in _action(problem, reader).split(":effect", 1)[0]
    # math.recognize is asked once per formula; vision is not gated by its refusal.
    assert "awaits-math-reading" in _action(problem, "recognize-formula").split(":effect", 1)[0]
    assert "awaits-math-reading" not in _action(problem, "read-formula-by-vision").split(":effect", 1)[0]


def test_the_composed_domain_resolves_actions_to_capability_versions():
    problem = _problem()
    assert problem.domain.name == DOMAIN_NAME
    assert problem.domain.bindings["convert-formula-to-mathml"] == ActionBinding("math.convert", 2)
    assert problem.domain.bindings["verbalize-formula"] == ActionBinding("math.verbalize", 2)
    assert problem.domain.bindings["deliver-formula"] is None


# --- goals ----------------------------------------------------------------------


def test_one_goal_per_formula_and_no_obligation_or_order():
    problem = _problem(_formula("f1"), _formula("f2", reading_order=2), build_element("p", "paragraph", text="x"))
    assert "(:goal (and (formula-delivered f1) (formula-delivered f2)))" in problem.text
    assert dict(problem.objects) == {"f1": "f1", "f2": "f2"}
    assert "obligation" not in problem.text


def test_an_unresolved_formula_is_left_out():
    # A gate of the wiring (#1012): it must stay pending for human review there.
    problem = _problem(_formula(formula_classification={"status": "unresolved"}))
    assert not problem.objects and "(:goal (and))" in problem.text


def test_element_ids_become_unique_pddl_symbols():
    problem = _problem(_formula("Eq_1"), _formula("eq-1", reading_order=2))
    assert sorted(problem.objects.values()) == ["Eq_1", "eq-1"]
    assert len(set(problem.objects)) == 2


# --- has-latex ---------------------------------------------------------------------


def test_latex_comes_from_the_markup_or_the_recorded_flag():
    assert "(has-latex f1)" in _facts(_formula())
    assert "(has-latex f1)" in _facts(_formula(text="x = y", latex_markup=True))


def test_the_flag_without_text_is_not_latex():
    assert "(has-latex f1)" not in _facts(_formula(text="  ", latex_markup=True))


# --- has-region ---------------------------------------------------------------------


def test_a_formula_without_latex_has_its_region_when_a_crop_is_possible():
    assert _facts(_formula(text="x mais y")) == {"(has-region f1)", "(awaits-math-reading f1)"}


def test_a_formula_with_latex_has_no_region():
    # As formulas_needing_recognition: only formulas without LaTeX are recognized.
    assert "(has-region f1)" not in _facts(_formula())


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda e: setattr(e, "provenance", []), id="no-provenance-box"),
        pytest.param(lambda e: setattr(e, "provenance", [Provenance(page_number=1)]), id="box-missing"),
        pytest.param(
            lambda e: setattr(e, "provenance", [Provenance(page_number=1, bbox=BOX.model_copy(update={"left": math.nan}))]),
            id="box-not-finite",
        ),
        pytest.param(lambda e: e.metadata.update(formula_recognition={"method": "math.recognize", "confidence": 0.4}),
                     id="already-recognized"),
    ],
)
def test_no_region_without_crop_evidence_or_once_recognized(change):
    formula = _formula(text="x mais y")
    change(formula)
    assert "(has-region f1)" not in _facts(formula)


def test_a_recorded_recognition_failure_keeps_the_region_as_the_step_retries():
    formula = _formula(text="x mais y", formula_recognition_failure="model_failed")
    assert "(has-region f1)" in _facts(formula)


def test_the_crop_page_may_come_from_the_provenance_only():
    assert "(has-region f1)" in _facts(_formula(text="x mais y", page=None))


def test_no_region_in_a_source_that_cannot_be_rendered_unless_a_crop_was_saved(tmp_path):
    assert "(has-region f1)" not in _facts(_formula(text="x mais y"), media_type="text/html")
    saved = with_crop(_formula(text="x mais y"), tmp_path, write=False)
    saved.provenance[0] = Provenance(page_number=1, bbox=BOX)
    assert _facts(saved, media_type="text/html") == {"(has-crop f1)", "(awaits-math-reading f1)"}


def test_a_saved_crop_is_the_crop_not_a_region_to_render(tmp_path):
    saved = with_crop(_formula(text="x mais y"), tmp_path, write=False)
    assert _facts(saved) == {"(has-crop f1)", "(awaits-math-reading f1)"}


def test_math_recognize_is_not_asked_again_once_it_refused_the_formula(tmp_path):
    refused = refuse(with_crop(_formula(text="x mais y"), tmp_path, write=False), "math.recognize", {"m": 0.2})
    assert _facts(refused) == {"(has-crop f1)"}


# --- the validity of crops and refusals (#1048) -----------------------------------------


def test_a_legacy_crop_path_alone_is_no_crop_so_the_region_is_cropped_again():
    assert _facts(_formula(text="x mais y", region_crop="/tmp/crops/f1.png")) == {
        "(has-region f1)", "(awaits-math-reading f1)"
    }


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda e: setattr(e, "text", "x menos y"), id="content-changed"),
        pytest.param(lambda e: setattr(e, "provenance", [Provenance(page_number=1, bbox=BOX.model_copy(
            update={"left": 20}))]), id="region-changed"),
        pytest.param(lambda e: e.metadata["region_crop_ref"].update(source_sha256="b" * 64), id="other-source"),
        pytest.param(lambda e: e.metadata["region_crop_ref"].update(path="/etc/f1.png"), id="absolute-path"),
        pytest.param(lambda e: e.metadata["region_crop_ref"].update(path="../f1.png"), id="escapes"),
        pytest.param(lambda e: e.metadata["region_crop_ref"].update(sha256="nope"), id="bad-digest"),
    ],
)
def test_a_crop_that_is_no_longer_about_the_formula_is_no_crop(tmp_path, change):
    formula = with_crop(_formula(text="x mais y"), tmp_path, write=False)
    change(formula)
    assert "(has-crop f1)" not in _facts(formula)


def test_a_refusal_of_older_content_is_no_refusal(tmp_path):
    refused = refuse(with_crop(_formula(text="x mais y"), tmp_path, write=False), "math.recognize")
    refused.metadata["formula_reading_refused"]["math.recognize"]["revision"] = "0" * 64
    assert "(awaits-math-reading f1)" in _facts(refused)


def test_a_refusal_of_another_crop_is_no_refusal(tmp_path):
    refused = refuse(with_crop(_formula(text="x mais y"), tmp_path, write=False), "math.recognize")
    with_crop(refused, tmp_path, content=b"another crop", write=False)
    assert "(awaits-math-reading f1)" in _facts(refused)


def test_a_region_the_renderer_refused_leaves_the_goals_until_the_region_changes():
    refused = refuse(_formula(text="x mais y"), "pdf.render", {"reason": "a sliver"})
    assert _facts(refused) == frozenset() and _problem(refused).objects == {}
    refused.provenance = [Provenance(page_number=1, bbox=BOX.model_copy(update={"left": 20}))]
    assert _facts(refused) == {"(has-region f1)", "(awaits-math-reading f1)"}


def test_a_result_of_replaced_content_is_not_current_without_the_invalidation():
    # A restored or externally edited manifest that skipped the #840 invalidation.
    formula = _formula()
    variables = document_variables(build_manifest([formula], []))
    _converted(formula, variables)
    assert "(has-mathml f1)" in _facts(formula)
    formula.text = r"rac{c}{d}"
    assert "(has-mathml f1)" not in _facts(formula)
    # A record from before the revision was recorded is read as before.
    del formula.metadata["formula_conversion"]["mathml"]["revision"]
    assert "(has-mathml f1)" in _facts(formula)


def test_a_formula_every_reader_refused_leaves_the_goals_for_review(tmp_path):
    # The vision reader's refusal is final while it is about this content and crop.
    unread = refuse(with_crop(_formula(text="x mais y"), tmp_path, write=False), "vision.formula", {"vision": 0.1})
    unread.metadata["formula_recognition"] = {"method": "text-layer", "rejected": {"vision": 0.1}}
    problem = _problem(unread, _formula("f2", reading_order=2))
    assert set(problem.objects.values()) == {"f2"}
    recognized = _formula(text=LATEX, formula_recognition={"method": "vision", "confidence": 0.9})
    assert set(_problem(recognized).objects.values()) == {"f1"}


def test_a_legacy_text_layer_record_alone_is_history_and_the_formula_is_read_again():
    legacy = _formula(text="x mais y", formula_recognition={"method": "text-layer", "rejected": {"vision": 0.1}})
    assert _facts(legacy) == {"(has-region f1)", "(awaits-math-reading f1)"}


# --- has-mathml / has-speech ---------------------------------------------------------


def test_results_this_core_produced_are_facts_while_current():
    formula = _formula(text=r"a(b+c) = \frac{1}{2}")
    variables = document_variables(build_manifest([formula], []))
    _converted(formula, variables)
    _converted(formula, variables, key="verbalization", value="a vezes b mais c")
    assert {"(has-mathml f1)", "(has-speech f1)"} <= _facts(formula)


def test_a_result_a_new_variable_changes_is_not_a_fact():
    formula = _formula(text=r"a(b+c) = \frac{1}{2}")
    _converted(formula, document_variables(build_manifest([formula], [])))
    variable = _formula("f2", text="a = 3", reading_order=2, **READ)
    assert "(has-mathml f1)" not in _facts(formula, variable)


@pytest.mark.parametrize("origin", ["unknown", "corrected"])
def test_results_of_unknown_or_corrected_origin_are_kept(origin):
    formula = _formula(text=r"a(b+c) = \frac{1}{2}")
    _converted(formula, document_variables(build_manifest([formula], [])))
    if origin == "unknown":
        del formula.metadata["formula_conversion"]
    else:
        formula.metadata["mathml"] = "<math>corrected</math>"
    variable = _formula("f2", text="a = 3", reading_order=2)
    assert "(has-mathml f1)" in _facts(formula, variable)


@pytest.mark.parametrize("value", ["  ", True, ["<math/>"], {"mathml": "<math/>"}, 1, "not mathml at all", "<mrow/>"])
def test_only_non_empty_text_is_a_representation(value):
    assert "(has-mathml f1)" not in _facts(_formula(mathml=value))


def test_conversion_is_current_never_changes_the_manifest():
    formula = _formula(text=r"a(b+c) = \frac{1}{2}")
    _converted(formula, frozenset())
    before = dict(formula.metadata)
    assert not conversion_is_current(formula, "mathml", frozenset({"a"}))
    assert formula.metadata == before


# --- snapshot, degradation policy and identity --------------------------------------


def test_with_the_full_route_degradation_is_not_allowed():
    assert not any("degradation-allowed" in fact for fact in _facts(_formula()))


def test_without_the_full_route_the_policy_allows_degradation_for_every_formula():
    # Not tied to the initial LaTeX: recognition can produce it in the same plan,
    # and deliver-formula-degraded still requires has-latex.
    problem = _problem(_formula(), _formula("f2", text="x", reading_order=2), offered=PARTIAL)
    assert {"(degradation-allowed f1)", "(degradation-allowed f2)"} <= set(problem.facts)
    assert "(:action verbalize-formula" not in problem.domain.text
    assert "verbalize-formula" not in problem.domain.bindings


def test_a_restrictive_policy_never_allows_degradation():
    assert not any("degradation-allowed" in fact for fact in _facts(_formula(), offered=PARTIAL, allow=False))


def test_a_capability_at_another_version_is_not_the_one_the_fragment_binds():
    problem = _problem(_formula(), offered={"math.recognize@2", "math.convert@2", "math.verbalize@1"})
    assert "verbalize-formula" not in problem.domain.bindings
    assert "(degradation-allowed f1)" in problem.facts


def test_the_snapshot_is_required_and_identifies_the_problem():
    manifest = build_manifest([_formula()], [])
    with pytest.raises(ValueError, match="snapshot is required"):
        compile_formula_problem(manifest, offered=None, allow_degraded_delivery=True)  # type: ignore[arg-type]
    full = _problem(_formula())
    assert _problem(_formula(), offered=sorted(FULL)).snapshot_sha256 == full.snapshot_sha256
    assert _problem(_formula(), offered=FULL - {"math.recognize@2"}).snapshot_sha256 != full.snapshot_sha256
    empty = _problem(_formula(), offered=())
    assert [ref.owner for ref in empty.domain.fragments] == ["causal-formulas"]


def test_the_problem_is_deterministic_and_bound_to_the_observed_state():
    manifest = build_manifest([_formula()], [])
    first = compile_formula_problem(manifest, offered=FULL, allow_degraded_delivery=True)
    assert compile_formula_problem(manifest, offered=FULL, allow_degraded_delivery=True).sha256 == first.sha256
    manifest.elements[0].metadata["mathml"] = "<math/>"
    assert compile_formula_problem(manifest, offered=FULL, allow_degraded_delivery=True).sha256 != first.sha256


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("<math/>", True),
        ('<math xmlns="http://www.w3.org/1998/Math/MathML"><mi>x</mi></math>', True),
        ('<m:math xmlns:m="http://www.w3.org/1998/Math/MathML"><m:mi>x</m:mi></m:math>', True),
        ('<math xmlns="urn:other"/>', False),
        ("<mrow/>", False),
        ("<math><mi>x</math>", False),
        ("not mathml", False),
        ('<!DOCTYPE math [<!ENTITY a "b">]><math>&a;</math>', False),
        ("<math>" + "x" * 1_000_001 + "</math>", False),
    ],
)
def test_mathml_evidence_is_structural(value, expected):
    assert is_mathml(value) is expected


# --- #1050 review: every identity field, and no stale record as a fact ------------------


def test_a_region_the_renderer_refused_in_another_source_can_be_rendered():
    refused = refuse(_formula(text="x mais y"), "pdf.render", {"reason": "media"})
    manifest = build_manifest([refused], [])
    manifest.source.sha256 = "b" * 64
    problem = compile_formula_problem(manifest, offered=FULL, allow_degraded_delivery=False)
    assert set(problem.objects.values()) == {"f1"} and "(has-region f1)" in problem.facts


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda e, tmp: setattr(e, "text", "x menos y"), id="content-changed"),
        pytest.param(lambda e, tmp: setattr(e, "provenance", [Provenance(page_number=1, bbox=BOX.model_copy(
            update={"left": 20}))]), id="region-changed"),
        pytest.param(lambda e, tmp: with_crop(e, tmp, content=b"another crop", write=False), id="crop-replaced"),
    ],
)
def test_a_final_refusal_no_longer_about_the_formula_lets_it_be_read_again(tmp_path, change):
    refused = refuse(with_crop(_formula(text="x mais y"), tmp_path, write=False), "vision.formula")
    refused.metadata["formula_recognition"] = {"method": "text-layer", "rejected": {}}
    assert _problem(refused).objects == {}
    change(refused, tmp_path)
    assert set(_problem(refused).objects.values()) == {"f1"}
    assert _facts(refused) & {"(has-crop f1)", "(has-region f1)"}


def test_an_accepted_reading_stops_being_latex_once_the_content_is_edited():
    from acessilia_core.manifest.derived import content_revision

    read = _formula(text="x = 1")
    read.metadata["formula_recognition"] = {"method": "vision", "revision": content_revision(read)}
    assert "(has-latex f1)" in _facts(read)
    read.text = "x igual a um"
    assert "(has-latex f1)" not in _facts(read)
    # A legacy record (no revision) is read as before.
    del read.metadata["formula_recognition"]["revision"]
    assert "(has-latex f1)" in _facts(read)


@pytest.mark.parametrize(
    "path",
    ["artifacts/regions/f1/a\x00b.png", "artifacts/regions/./x.png", "artifacts/regions/f1", "x.png",
     "artifacts/other/f1/{sha}.png", "artifacts/regions/f1/other.png"],
)
def test_a_crop_path_that_is_not_the_artifact_of_its_digest_is_no_crop(tmp_path, path):
    formula = with_crop(_formula(text="x mais y"), tmp_path, write=False)
    ref = formula.metadata["region_crop_ref"]
    ref["path"] = path.format(sha=ref["sha256"])
    assert "(has-crop f1)" not in _facts(formula)


def _record(formula, **changes):
    from acessilia_core.manifest.derived import content_revision

    record = {"rejected": {}, "source_sha256": "a" * 64, "revision": content_revision(formula)}
    record.update(changes)
    return {key: value for key, value in record.items() if value is not ...}


@pytest.mark.parametrize(
    ("reader", "changes"),
    [
        pytest.param("math.recognize", {"source_sha256": ..., "revision": ...}, id="no-identity"),
        pytest.param("math.recognize", {}, id="reader-without-crop-digest"),
        pytest.param("math.recognize", {"crop_sha256": None}, id="reader-with-null-crop-digest"),
        pytest.param("pdf.render", {}, id="renderer-without-region"),
        pytest.param("pdf.render", {"region": None}, id="renderer-with-null-region"),
        pytest.param("math.recognize", {"rejected": "no"}, id="rejected-not-a-dict"),
        pytest.param("math.recognize", {"source_sha256": ...}, id="no-source"),
        pytest.param("some.reader", {"crop_sha256": None}, id="unknown-reader"),
    ],
)
def test_a_malformed_refusal_is_none(reader, changes):
    formula = _formula(text="x mais y")
    formula.metadata["formula_reading_refused"] = {reader: _record(formula, **changes)}
    # No current crop: the record must not suppress the render -> recognize route.
    assert _facts(formula) == {"(has-region f1)", "(awaits-math-reading f1)"}


def test_a_refusal_recorded_before_0_3_57_is_asked_again(tmp_path):
    formula = with_crop(_formula(text="x mais y"), tmp_path, write=False)
    formula.metadata["formula_reading_refused"] = {"math.recognize": {"math.recognize": 0.2}}
    assert _facts(formula) == {"(has-crop f1)", "(awaits-math-reading f1)"}


@pytest.mark.parametrize("key", ["mathml", "verbalization"])
def test_a_conversion_revision_that_is_null_is_legacy_and_one_that_is_malformed_is_stale(key):
    formula = _formula()
    variables = document_variables(build_manifest([formula], []))
    _converted(formula, variables, key=key, value="<math/>" if key == "mathml" else "a sobre b")
    predicate = "(has-mathml f1)" if key == "mathml" else "(has-speech f1)"
    record = formula.metadata["formula_conversion"][key]
    record["revision"] = None
    assert predicate in _facts(formula)
    record["revision"] = 5
    assert predicate not in _facts(formula)
