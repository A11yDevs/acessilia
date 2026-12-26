"""An unread formula is delivered as text with a notice, never as a formula (#1068).

The text layer of ½at² is ``1 2 a t 2``: ``math.convert`` accepts it and gives
valid MathML with another meaning. Only LaTeX with a known origin is converted.
"""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from assembly_support import OPTIONS, assembled_pages, delivered, delivered_payload
from canonical_document_support import build_canonical_document
from core_config_support import core_config, toolbox_config
from pddl_support import (
    READ,
    build_element,
    build_manifest,
    build_obligation,
    build_orchestrator,
    install_formula_recognizer,
)

from acessilia_core.agents.model_calls import current_model_calls
from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.execution.models import MethodResult
from acessilia_core.i18n import t
from acessilia_core.manifest.models import (
    BoundingBox,
    ObligationAttempt,
    ProcessingManifest,
    Provenance,
    validate_obligation_graph,
)
from acessilia_core.pipeline import canonical_builder, preflight
from acessilia_core.pipeline.delivery import ExecutedRun, deliver_cached
from acessilia_core.pipeline.enrichment import formulas as formula_stage
from acessilia_core.pipeline.formula_conversions import record_conversion
from acessilia_core.pipeline.formula_crop import FormulaCrop
from acessilia_core.pipeline.handlers import (
    formula as formula_handlers,
    formula_recognition,
    formula_regions as regions_method,
)
from acessilia_core.pipeline.handlers.formula import FORMULA_METHOD_HANDLERS
from acessilia_core.pipeline.unread_formulas import (
    MSG_UNREAD_FORMULA_TEXT,
    is_unread_formula,
    send_unread_to_review,
)
from acessilia_core.ports import NoRegionCache, RunPorts
from acessilia_core.toolbox.toolbox_math_tools import MathCapabilityUnavailable
from acessilia_sdk.i18n.context import reset_request_locale, set_request_locale
from docstruct.export.html import document_to_html
from docstruct.export.markdown import document_to_markdown
from docstruct.export.pandoc_ast import build_pandoc_ast
from docstruct.export.txt import document_to_txt_lines

PDF = "application/pdf"
FLAT = "s = 1 2 a t 2"
NOTICE = MSG_UNREAD_FORMULA_TEXT.format(text="")


def _formula(text: str = FLAT, **metadata):
    return build_element("f-1", "formula", text=text, metadata=metadata)


def _manifest(formula, *, status: str = "pending", media_type: str = PDF, language: str = "en-US"):
    obligation = build_obligation("verbalize-formula", ["f-1"], ["mathml", "human-review"])
    obligation.method_costs = {"mathml": 10, "human-review": 100}
    obligation.status = status
    obligation.selected = True
    prose = build_element("prose", "paragraph", text="A paragraph before the formula.")
    formula.reading_order = 2
    manifest = build_manifest([prose, formula], [obligation])
    manifest.source.media_type = media_type
    manifest.language = language
    return manifest


def _payload(manifest: ProcessingManifest) -> dict:
    return delivered_payload(
        file_path=Path("/tmp/doc.pdf"),
        manifest=manifest,
        plan=SimpleNamespace(plan_id="p", planner="internal", expected_total_cost=0),
        planner_backend="internal",
        execution_report=SimpleNamespace(status="completed", execution_id="e"),
        comparison=None,
    )


class _Enricher:
    def __init__(self) -> None:
        self.converted: list[str] = []

    def normalize(self, latex: str) -> str:
        return latex

    def to_mathml(self, latex: str) -> str:
        self.converted.append(latex)
        return "<math><mi>x</mi></math>"

    def verbalize(self, latex: str) -> str:
        return "fala"


# --- what is LaTeX by origin ---------------------------------------------------------


@pytest.mark.parametrize(
    "metadata",
    [
        pytest.param(
            {"formula_recognition": {"method": "text-layer", "rejected": {"math.recognize": 0.3}}}, id="refused"
        ),
        pytest.param({"formula_recognition_failure": "recognizer_failed"}, id="provider-failed"),
        pytest.param({"formula_recognition_failure": "crop_unavailable"}, id="no-crop"),
        pytest.param({}, id="not-run"),
        pytest.param({"formula_classification": {"status": "math"}}, id="classified-only"),
        pytest.param(
            {"formula_recognition": {"method": "math.recognize", "revision": "of-another-text"}}, id="stale-reading"
        ),
    ],
)
def test_the_text_layer_alone_is_unread(metadata):
    assert is_unread_formula(_formula(**metadata), PDF)


@pytest.mark.parametrize(
    ("text", "metadata", "media_type"),
    [
        pytest.param("x=2", READ, PDF, id="accepted-without-markup"),
        pytest.param("x=2", {"formula_recognition": {"method": "vision"}}, PDF, id="vision"),
        pytest.param("x=2", {"vision_description_complete": True}, PDF, id="picture-read-as-formula"),
        pytest.param(r"\frac{1}{2}at^{2}", {}, PDF, id="extractor-latex"),
        pytest.param("$x=2$", {}, PDF, id="extractor-delimiters"),
        pytest.param("x=y", {"latex_markup": True}, PDF, id="label-was-latex"),
        pytest.param("x=2", {}, "text/html", id="source-without-text-layer"),
        pytest.param("", {}, PDF, id="no-text"),
        pytest.param("$ $", {}, PDF, id="empty-delimiters"),
    ],
)
def test_latex_with_a_known_origin_is_not_unread(text, metadata, media_type):
    assert not is_unread_formula(_formula(text, **metadata), media_type)


@pytest.mark.parametrize("media_type", ["image/tiff", "image/webp", "application/octet-stream"])
def test_the_text_of_a_page_no_recognition_opens_is_unread(media_type):
    assert is_unread_formula(_formula("x=2"), media_type)


# --- delivery ------------------------------------------------------------------------


def test_the_notice_comes_before_the_original_text_and_nothing_internal_leaves():
    formula = _formula(
        equation_number="3",
        formula_recognition={"method": "text-layer", "rejected": {"math.recognize": 0.3}},
        formula_reading_refused={"math.recognize": {"rejected": {}}},
    )
    manifest = _manifest(formula)
    before = manifest.model_dump()

    payload = _payload(manifest)

    block = payload["pages"][0]["blocks"][1]
    assert (block["type"], block["text"]) == ("paragraph", f"{NOTICE}{FLAT} (3)")
    assert block["metadata"]["unread_formula"] is True
    for name in ("equation_number", "formula_recognition", "formula_reading_refused", "rejected"):
        assert name not in json.dumps(payload["pages"])
    assert f"{NOTICE}{FLAT} (3)" in payload["text"]
    assert any(warning.startswith("1 formula was not recognized") for warning in payload["technical_warnings"])
    assert manifest.model_dump() == before


def test_the_toolbox_is_sent_a_paragraph_and_asked_for_no_conversion(monkeypatch, canonical_prepare):
    def refuse(*_args, **_kwargs):
        raise AssertionError("the text layer was sent as LaTeX")

    monkeypatch.setattr(canonical_builder, "latex_to_mathml", refuse)
    monkeypatch.setattr(canonical_builder, "verbalize_latex", refuse)
    # As a formula, "g = 7" would make g a variable of the document.
    run = ExecutedRun(_manifest(_formula("g = 7")), {"technical_warnings": ["from the run"]})

    delivery = delivered(run)

    [request] = canonical_prepare.requests
    [_, sent] = request["structure"]["elements"]
    assert (sent["type"], sent["text"]) == ("paragraph", f"{NOTICE}g = 7")
    assert "unread_formula" not in sent["metadata"]
    [_, block] = delivery.document["sections"][0]["blocks"]
    assert (block["type"], block["text"]) == ("paragraph", f"{NOTICE}g = 7")
    assert block["metadata"]["unread_formula"] is True
    assert delivery.document["technical_warnings"] == [
        "from the run", "1 formula was not recognized: delivered as the original text, with a notice."
    ]


def test_a_cached_document_says_it_again_once():
    first = delivered(ExecutedRun(_manifest(_formula()), {}))
    again = deliver_cached(first.payload, OPTIONS, source_path="/tmp/report.pdf", toolbox=toolbox_config())

    assert again.document["technical_warnings"] == first.document["technical_warnings"]
    assert again.document["sections"][0]["blocks"] == first.document["sections"][0]["blocks"]


def test_an_unread_formula_over_a_picture_stays_in_the_text():
    """A short paragraph in a picture's area goes to its description; the notice is a sentence."""
    manifest = _manifest(_formula())
    picture = build_element("img", "picture", text="A chart.", reading_order=3)
    manifest.elements.append(picture)
    manifest.pages[0].element_ids.append("img")
    manifest.pages[0].width = manifest.pages[0].height = 100.0
    for element, box in ((picture, (0, 0, 90, 90)), (manifest.elements[1], (10, 10, 40, 20))):
        left, top, right, bottom = box
        element.provenance = [
            Provenance(page_number=1, bbox=BoundingBox(
                left=left, top=top, right=right, bottom=bottom, coord_origin="TOPLEFT"
            ))
        ]

    [_, formula, image] = _payload(manifest)["pages"][0]["blocks"]

    assert (formula["type"], formula["text"]) == ("paragraph", f"{NOTICE}{FLAT}")
    assert image["alt_text"] == "A chart."


def test_the_notice_is_in_the_documents_language():
    token = set_request_locale("pt_BR")
    try:
        expected = t(MSG_UNREAD_FORMULA_TEXT).format(text=FLAT)
    finally:
        reset_request_locale(token)
    payload = _payload(_manifest(_formula(), language="pt-BR"))
    assert payload["pages"][0]["blocks"][1]["text"] == expected != f"{NOTICE}{FLAT}"


@pytest.mark.parametrize("metadata", [READ, {"formula_recognition": {"method": "vision"}}])
def test_a_read_formula_is_delivered_as_before(metadata):
    payload = _payload(_manifest(_formula("x=2", **metadata)))
    block = payload["pages"][0]["blocks"][1]
    assert (block["type"], block["text"]) == ("math", "x=2")
    assert not any("not recognized" in warning for warning in payload["technical_warnings"])


def test_an_old_conversion_of_the_flattened_text_is_not_delivered():
    """A checkpoint from before the rule holds the wrong MathML and speech as this core's own results."""
    formula = _formula(mathml="<math><mn>12</mn></math>", verbalization="1 2 a t 2")
    for key in ("mathml", "verbalization"):
        record_conversion(formula, key, formula.metadata[key])
    manifest = _manifest(formula, status="satisfied")

    assert send_unread_to_review(manifest) == ["o-1"]
    payload = _payload(manifest)
    enricher = _Enricher()
    document = build_canonical_document(payload, title="t", math_enricher=enricher)

    assert enricher.converted == []
    assert "<math" not in json.dumps(document)
    [open_obligation] = payload["canonical_metadata"]["pddl_unsatisfied_obligations"]
    assert (open_obligation["kind"], open_obligation["status"]) == ("verbalize-formula", "failed")
    validate_obligation_graph(manifest)


def test_an_earlier_attempt_does_not_keep_the_conversion_of_an_unread_formula():
    manifest = _manifest(_formula())
    now = datetime.now(UTC)
    manifest.obligations[0].attempts.append(
        ObligationAttempt(method="mathml", status="failed", started_at=now, completed_at=now)
    )
    assert send_unread_to_review(manifest) == ["o-1"]
    assert manifest.obligations[0].admissible_methods == ["human-review"]
    assert send_unread_to_review(manifest) == []


def test_a_reopened_conversion_is_not_deferred():
    manifest = _manifest(_formula(), status="satisfied")
    manifest.obligations[0].deferred_reason = "outside-plan"
    send_unread_to_review(manifest)
    assert (manifest.obligations[0].status, manifest.obligations[0].deferred_reason) == ("failed", None)


@pytest.mark.parametrize(("replan", "expected"), [(True, ["o-1"]), (False, ["o-1", "o-2"])])
def test_a_step_that_asks_for_a_replan_gives_up_only_on_what_it_recorded(monkeypatch, replan, expected):
    refused = _formula(formula_recognition={"method": "text-layer", "rejected": {}})
    waiting = build_element("f-2", "formula", text=FLAT, reading_order=2)
    conversions = [
        build_obligation("verbalize-formula", [target], ["mathml"]).model_copy(update={"id": name})
        for name, target in (("o-1", "f-1"), ("o-2", "f-2"))
    ]
    step = build_obligation("recognize-formula", ["f-1", "f-2"], ["formula-recognizer"]).model_copy(update={"id": "o-3"})
    manifest = build_manifest([refused, waiting], [*conversions, step])
    manifest.source.media_type = PDF
    monkeypatch.setattr(
        formula_recognition, "_recognize_formula_obligation",
        lambda *_a, **_k: MethodResult(success=True, validated=True, replan=replan),
    )

    formula_recognition._handle_formula_recognizer_method(manifest, "o-3", config=core_config(), ports=RunPorts.none())

    assert [item.id for item in conversions if item.admissible_methods == ["human-review"]] == expected


@pytest.mark.parametrize("read", [False, True])
def test_an_unread_formula_is_no_variable_evidence(read):
    formula = _formula("g(12+g)", **READ)
    formula.metadata["mathml"] = "<math/>"
    record_conversion(formula, "mathml", "<math/>")
    evidence = _formula("g = 7", **(READ if read else {}))
    evidence.id = "evidence"
    evidence.reading_order = 3
    manifest = _manifest(formula)
    manifest.elements.append(evidence)
    manifest.pages[0].element_ids.append("evidence")
    assembled_pages(manifest)
    assert ("mathml" in formula.metadata) is not read



def _pandoc_nodes(value):
    if isinstance(value, dict):
        yield value
        value = value.get("c")
    if isinstance(value, list):
        for item in value:
            yield from _pandoc_nodes(item)


def _pandoc_text(ast) -> str:
    return "".join(
        node["c"] if node.get("t") == "Str" else " "
        for node in _pandoc_nodes(ast["blocks"])
        if node.get("t") in {"Str", "Space"}
    )


def test_every_format_carries_the_notice_and_no_formula():
    document = build_canonical_document(
        _payload(_manifest(_formula())), title="t", language="en-US", math_enricher=_Enricher()
    )
    html = document_to_html(document, profile="html")
    assert f"{NOTICE}{FLAT}" in html
    assert "<math" not in html
    assert f"{NOTICE}{FLAT}" in document_to_markdown(document)
    assert any(f"{NOTICE}{FLAT}" in line for line in document_to_txt_lines(document))
    for target in ("docx", "pdf_ua"):  # the Toolbox renders both from this tree
        ast = build_pandoc_ast(document, target_format=target)
        assert f"{NOTICE}{FLAT}" in _pandoc_text(ast)
        assert not any(node.get("t") == "Math" for node in _pandoc_nodes(ast["blocks"]))


# --- the plan ------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["mathml", "latex-verbalizer"])
def test_the_conversion_handlers_never_send_the_flattened_text(monkeypatch, method):
    def refuse(*_args, **_kwargs):
        raise AssertionError("the text layer was sent as LaTeX")

    monkeypatch.setattr(formula_handlers, "toolbox_convert_latex", refuse)
    monkeypatch.setattr(formula_handlers, "toolbox_verbalize_latex", refuse)
    result = FORMULA_METHOD_HANDLERS[method](_manifest(_formula()), "o-1", config=core_config())
    assert not result.success


def _run_job(monkeypatch, manifest, recognize):
    """One real run of the plan; the vision fallback refuses to answer."""

    async def nothing(*_args, **_kwargs):
        return None

    class Vision:
        def __init__(self, **_kwargs):
            pass

        async def describe_region(self, **_kwargs):
            return VisionOutput(kind="formula", description="", formula_latex="z", language="und", confidence=0.9)

    converted: list[str] = []
    monkeypatch.setattr(preflight, "inspect_source_media", nothing)
    monkeypatch.setattr(regions_method, "_classify_formula_regions", nothing)
    monkeypatch.setattr(formula_stage, "VisionAgent", Vision)
    monkeypatch.setattr(
        formula_stage, "_formula_recognition_crop",
        lambda _source, element, **_kwargs: (
            FormulaCrop(element.id.encode(), 1, (0.0, 0.0, 100.0, 40.0), artifact_id="sha256:" + "a" * 64), 1
        ),
    )
    install_formula_recognizer(monkeypatch, recognize)
    monkeypatch.setattr(
        formula_handlers, "toolbox_convert_latex",
        lambda latex, **_kwargs: converted.append(latex) or "<math><mi>x</mi></math>",
    )
    orchestrator = build_orchestrator(max_replans=1)
    orchestrator.information_structural = SimpleNamespace(process=lambda *_a, **_k: deepcopy(manifest))
    run = asyncio.run(orchestrator.execute(
        Path("/tmp/doc.pdf"), Path("/tmp"), config=core_config(),
        model_calls=current_model_calls(),
        ports=RunPorts(region_cache=NoRegionCache(), checkpoints=None, operations=None),
    ))
    return delivered(run).payload, converted


def _unavailable(*_args, **_kwargs):
    raise MathCapabilityUnavailable("math.recognize", "down")


@pytest.mark.parametrize(
    "recognize",
    [
        pytest.param(lambda _image, **_k: [{"latex": "q", "confidence": 0.9}], id="refused"),
        pytest.param(_unavailable, id="outage"),
    ],
)
def test_the_job_delivers_the_text_and_leaves_the_conversion_to_a_person(monkeypatch, recognize):
    payload, converted = _run_job(monkeypatch, _manifest(_formula()), recognize)

    assert converted == []
    assert payload["pages"][0]["blocks"][1]["text"] == f"{NOTICE}{FLAT}"
    [open_obligation] = payload["canonical_metadata"]["pddl_unsatisfied_obligations"]
    assert (open_obligation["kind"], open_obligation["escalated"]) == ("verbalize-formula", True)


def test_the_job_converts_an_accepted_reading(monkeypatch):
    payload, converted = _run_job(
        monkeypatch, _manifest(_formula()),
        lambda _image, **_k: [{"latex": r"s=\frac{1}{2}at^{2}", "confidence": 0.9}],
    )
    assert converted == [r"s=\frac{1}{2}at^{2}"]
    assert payload["pages"][0]["blocks"][1]["type"] == "math"
    assert payload["canonical_metadata"]["pddl_unsatisfied_obligations"] == []
