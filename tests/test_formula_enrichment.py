"""Testes do enriquecimento de fórmulas: MathML, verbalização, renderização e PDDL.

MathML e texto falado vêm só da Toolbox (math.convert, math.verbalize; ADR-0007):
os testes simulam essas capacidades e conferem que a indisponibilidade é
explícita, sem conversão local.
"""

from datetime import datetime, timezone

import httpx
import pytest

from acessilia_core.formula_tools import label_spoken_formula
from acessilia_core.pipeline.handlers import formula as formula_handlers
from acessilia_core.pipeline.validators import validate_canonical_document
from acessilia_core.toolbox.toolbox_math_tools import MathCapabilityUnavailable
from acessilia_sdk.toolbox import ToolboxProviderUnavailable
from docstruct.export.html import _render_block as render_html_block
from docstruct.export.txt import _render_block as render_txt_block
from docstruct.text.latex import bare_latex as normalize_latex
from tests.core_config_support import core_config, toolbox_config

FAKE_MATHML = '<math xmlns="http://www.w3.org/1998/Math/MathML"><mi>E</mi></math>'


def _unavailable(capability):
    def call(latex, **_kwargs):
        call.calls.append(latex)
        raise MathCapabilityUnavailable(capability, ToolboxProviderUnavailable("offline"))

    call.calls = []
    return call


@pytest.fixture
def toolbox_math(monkeypatch):
    """Simula math.convert e math.verbalize no builder canônico e no PDDL."""
    from acessilia_core.pipeline import canonical_builder

    calls = {"convert": [], "verbalize": []}

    def convert(latex, direction="latex-to-mathml", *, toolbox):
        calls["convert"].append(latex)
        return FAKE_MATHML

    def verbalize(latex, language="pt-BR", *, toolbox):
        calls["verbalize"].append(latex)
        return "maiúscula e é igual a, m c ao quadrado"

    for module in (canonical_builder, formula_handlers):
        monkeypatch.setattr(module, "toolbox_convert_latex", convert)
        monkeypatch.setattr(module, "toolbox_verbalize_latex", verbalize)
    return calls


# ── formula_tools ──


def test_normalize_latex_strips_delimiters():
    assert normalize_latex("$E=mc^2$") == "E=mc^2"
    assert normalize_latex("$$x+y$$") == "x+y"
    assert normalize_latex(r"\[a-b\]") == "a-b"
    assert normalize_latex("  x  =  1  ") == "x = 1"


def test_normalize_latex_strips_one_equation_environment():
    """#1121: bare_latex now sees through \\begin{equation}, like strip_latex_delimiters."""
    assert normalize_latex(r"\begin{equation}E=mc^2\end{equation}") == "E=mc^2"
    assert normalize_latex(r"\begin{equation*}E=mc^2\end{equation*}") == "E=mc^2"
    assert normalize_latex(r"\begin{equation}   \end{equation}") == ""


def test_label_spoken_formula():
    assert label_spoken_formula("a sobre b") == "Fórmula: a sobre b"
    assert label_spoken_formula("  ") == ""


def test_core_has_no_local_converter_or_verbalizer():
    from acessilia_core import formula_tools

    assert not hasattr(formula_tools, "latex_to_mathml")
    assert not hasattr(formula_tools, "verbalize_latex_fallback")


# ── canonical_builder: enriquecimento ──


def test_enrichment_skips_non_math_without_changing_document(monkeypatch):
    from copy import deepcopy

    from acessilia_core.pipeline import canonical_builder

    def unexpected(*args):
        pytest.fail("Non-math blocks must not invoke formula helpers")

    for name in ("normalize_latex", "latex_to_mathml", "verbalize_latex"):
        monkeypatch.setattr(canonical_builder, name, unexpected)
    sections = [{"blocks": [{"type": "paragraph", "text": "Texto"}],
                 "children": [{"blocks": [{"type": "code", "text": "x=1"}]}]}]
    before = deepcopy(sections)
    canonical_builder._enrich_math_blocks(sections, toolbox=toolbox_config())
    canonical_builder._enrich_math_blocks([], toolbox=toolbox_config())
    assert sections == before


def test_enrichment_reaches_nested_math_and_preserves_alt_text(monkeypatch):
    from acessilia_core.pipeline import canonical_builder

    calls = []

    def convert(latex, _toolbox):
        calls.append(latex)
        return ""

    monkeypatch.setattr(canonical_builder, "latex_to_mathml", convert)
    block = {"type": "math", "text": "$x=1$", "alt_text": "Descrição existente"}
    sections = [{"blocks": [], "children": [{"blocks": [block]}]}]
    canonical_builder._enrich_math_blocks(sections, toolbox=toolbox_config())
    assert calls == ["$x=1$"]
    assert block == {"type": "math", "text": "x=1", "alt_text": "Descrição existente"}


def test_canonical_document_enriches_math_blocks(toolbox_math):
    from acessilia_core.pipeline.canonical_builder import build_canonical_document

    document = build_canonical_document(
        "# Física\n\nConsidere:\n\n$E=mc^2$\n", title="Física",
        toolbox=toolbox_config(),
    )
    assert validate_canonical_document(document) == []

    math_blocks = [
        b
        for section in document["sections"]
        for b in section.get("blocks", [])
        if b.get("type") == "math"
    ]
    assert len(math_blocks) == 1
    block = math_blocks[0]
    assert block["text"] == "E=mc^2"  # delimiters stripped for canonical display
    assert toolbox_math == {"convert": ["$E=mc^2$"], "verbalize": ["$E=mc^2$"]}
    assert block["metadata"]["mathml"] == FAKE_MATHML
    assert block["alt_text"] == "Fórmula: maiúscula e é igual a, m c ao quadrado"
    assert not document.get("technical_warnings")


def test_canonical_document_strips_equation_environment_wrapper(toolbox_math):
    """#1121/#1128: canonical_builder.normalize (bare_latex) strips a
    \\begin{equation} wrapper for display block['text'], while forwarding the
    raw wrapper to math.*@2 so Toolbox strips outer delimiters once."""
    from acessilia_core.pipeline.canonical_builder import build_canonical_document

    document = build_canonical_document(
        {"pages": [{"blocks": [
            {"type": "math", "text": r"\begin{equation}E=mc^2\end{equation}"},
        ]}]},
        title="t", toolbox=toolbox_config(),
    )

    block = document["sections"][0]["blocks"][0]
    assert block["text"] == "E=mc^2"
    assert toolbox_math == {
        "convert": [r"\begin{equation}E=mc^2\end{equation}"],
        "verbalize": [r"\begin{equation}E=mc^2\end{equation}"],
    }


def test_rejected_formula_keeps_latex_and_is_counted(monkeypatch, toolbox_math):
    """LaTeX que a Toolbox rejeita fica sem MathML; o documento conta as fórmulas."""
    from acessilia_core.pipeline import canonical_builder

    monkeypatch.setattr(canonical_builder, "toolbox_convert_latex", lambda latex, **_kw: "")
    document = canonical_builder.build_canonical_document("$x=1$\n\n$y=2$", toolbox=toolbox_config())
    block = document["sections"][0]["blocks"][0]
    assert block["text"] == "x=1"
    assert "mathml" not in block.get("metadata", {})
    assert block["alt_text"].startswith("Fórmula:")
    # Rejection is not an outage: every formula is still tried.
    assert toolbox_math["verbalize"] == ["$x=1$", "$y=2$"]
    warnings = document["technical_warnings"]
    assert len(warnings) == 1
    assert "math.convert" in warnings[0] and "2" in warnings[0]


def test_unavailable_capabilities_are_reported_once(monkeypatch):
    """Sem fallback local: a fórmula fica com o LaTeX e o documento avisa."""
    from acessilia_core.pipeline import canonical_builder

    convert = _unavailable("math.convert")
    verbalize = _unavailable("math.verbalize")
    monkeypatch.setattr(canonical_builder, "toolbox_convert_latex", convert)
    monkeypatch.setattr(canonical_builder, "toolbox_verbalize_latex", verbalize)

    document = canonical_builder.build_canonical_document("$x=1$\n\n$y=2$\n\n$z=3$", toolbox=toolbox_config())

    math_blocks = [
        b for section in document["sections"] for b in section.get("blocks", [])
        if b.get("type") == "math"
    ]
    assert [b["text"] for b in math_blocks] == ["x=1", "y=2", "z=3"]
    assert all("mathml" not in b.get("metadata", {}) for b in math_blocks)
    assert all(not b.get("alt_text") for b in math_blocks)
    # One attempt per capability: an outage costs one timeout, not one per formula.
    assert convert.calls == ["$x=1$"]
    assert verbalize.calls == ["$x=1$"]
    warnings = document["technical_warnings"]
    assert len(warnings) == 2
    assert any("math.convert" in w and "ToolboxProviderUnavailable" in w for w in warnings)
    assert any("math.verbalize" in w for w in warnings)


def _broken_then_good(respx_mock, capability: str, key: str, good: str):
    """``math.{capability}`` answers ``{key: null}`` (outside the contract), then ``good``."""
    from backend.config.settings import settings

    answers = iter([{key: None}, {key: good}, {key: good}])
    return respx_mock.post(
        f"{settings.toolbox_base_url.rstrip('/')}/v1/capabilities/math.{capability}:execute"
    ).mock(side_effect=lambda request: httpx.Response(
        200, json={"status": "succeeded", "document": next(answers)}
    ))


def test_an_answer_outside_the_contract_turns_the_capability_off_for_the_document(respx_mock):
    """A broken answer is a broken provider: the rest of the document skips it, and says why.

    Declared in #470 phase 3 (PR 3): on develop, ``mathml: null`` left only that
    formula without MathML and the next one was converted.
    """
    from acessilia_core.pipeline import canonical_builder

    convert = _broken_then_good(respx_mock, "convert", "mathml", FAKE_MATHML)
    verbalize = _broken_then_good(respx_mock, "verbalize", "verbalized", "x igual a 1")
    verbalize.mock(return_value=httpx.Response(
        200, json={"status": "succeeded", "document": {"verbalized": "x igual a 1"}}
    ))

    document = canonical_builder.build_canonical_document("$x=1$\n\n$y=2$", toolbox=toolbox_config())

    blocks = [b for s in document["sections"] for b in s.get("blocks", []) if b.get("type") == "math"]
    assert convert.call_count == 1
    assert all("mathml" not in b.get("metadata", {}) for b in blocks)
    # The other capability is not affected.
    assert verbalize.call_count == 2
    assert all(b.get("alt_text") for b in blocks)
    assert any(
        "math.convert" in w and "ToolboxContractViolation" in w
        for w in document["technical_warnings"]
    )


def test_an_answer_outside_the_contract_fails_the_mathml_handler(respx_mock):
    from acessilia_core.pipeline.handlers.formula import _handle_mathml_method

    convert = _broken_then_good(respx_mock, "convert", "mathml", FAKE_MATHML)
    manifest = _manifest_with_formulas("x=1", "y=2")

    result = _handle_mathml_method(manifest, "o-f", config=core_config())

    assert not result.success
    assert "ToolboxContractViolation" in result.message
    assert convert.call_count == 1
    assert all("mathml" not in element.metadata for element in manifest.elements)


# ── renderers ──


def _math_block() -> dict:
    return {
        "id": "blk-1",
        "type": "math",
        "text": "E=mc^2",
        "alt_text": "Fórmula: E igual a m c elevado a 2",
        "metadata": {"mathml": '<math xmlns="http://www.w3.org/1998/Math/MathML"><mi>E</mi></math>'},
    }


def test_html_renderer_embeds_mathml_with_aria_label():
    html = render_html_block(_math_block(), {})
    assert (
        '<div id="blk-1"><math xmlns="http://www.w3.org/1998/Math/MathML" '
        'aria-label="Fórmula: E igual a m c elevado a 2" display="block">' in html
    )
    assert 'role="math"' not in html
    assert "&lt;math" not in html


def test_html_renderer_falls_back_to_text_without_mathml():
    block = _math_block()
    block["metadata"] = {}
    html = render_html_block(block, {})
    assert 'role="math"' in html
    assert "E=mc^2" in html


def test_txt_renderer_uses_verbalization():
    lines = render_txt_block(_math_block())
    assert lines == ["Fórmula: E igual a m c elevado a 2"]


def test_txt_renderer_falls_back_to_latex():
    block = _math_block()
    block["alt_text"] = ""
    lines = render_txt_block(block)
    assert lines == ["Fórmula: E=mc^2"]


# ── PDDL: handlers mathml e latex-verbalizer ──


def _manifest_with_formula():
    from acessilia_core.manifest.models import (
        ExtractorRun,
        ManifestElement,
        ManifestSummary,
        Obligation,
        PageDescriptor,
        ProcessingManifest,
        SourceDocument,
    )

    now = datetime(2026, 8, 19, tzinfo=timezone.utc)
    return ProcessingManifest(
        manifest_id="manifest-formula-1",
        created_at=now,
        source=SourceDocument(
            document_id="doc-f",
            filename="f.pdf",
            path="/tmp/f.pdf",
            media_type="application/pdf",
            byte_size=1,
            sha256="a" * 64,
        ),
        extractor=ExtractorRun(
            version="2.0.0",
            started_at=now,
            completed_at=now,
            duration_ms=1,
            configuration={},
        ),
        title="Doc",
        language="pt-BR",
        pages=[PageDescriptor(page_number=1, element_ids=["el-f"])],
        elements=[
            ManifestElement(
                id="el-f",
                type="formula",
                raw_label="formula",
                reading_order=1,
                hierarchy_level=1,
                text=r"$E=mc^2$",
                page_number=1,
            )
        ],
        obligations=[
            Obligation(
                id="o-f",
                kind="verbalize-formula",
                target_ids=["el-f"],
                admissible_methods=["mathml", "latex-verbalizer", "human-review"],
                method_costs={"mathml": 10, "latex-verbalizer": 20, "human-review": 100},
                rationale="Fórmula deve ser acessível",
            )
        ],
        summary=ManifestSummary(
            page_count=1,
            element_count=1,
            observation_count=0,
            obligation_count=1,
            element_types={"formula": 1},
        ),
    )


def test_pddl_mathml_handler_enriches_formula_element(toolbox_math):
    from acessilia_core.pipeline.handlers.formula import _handle_mathml_method

    manifest = _manifest_with_formula()
    result = _handle_mathml_method(manifest, "o-f", config=core_config())

    assert result.success
    assert toolbox_math["convert"] == ["$E=mc^2$"]
    assert manifest.elements[0].metadata["mathml"] == FAKE_MATHML


def test_pddl_latex_verbalizer_handler(toolbox_math):
    from acessilia_core.pipeline.handlers.formula import _handle_latex_verbalizer_method

    manifest = _manifest_with_formula()
    result = _handle_latex_verbalizer_method(manifest, "o-f", config=core_config())

    assert result.success
    assert manifest.elements[0].metadata["verbalization"] == (
        "Fórmula: maiúscula e é igual a, m c ao quadrado"
    )


@pytest.mark.parametrize(
    ("handler", "patched", "capability"),
    [
        ("_handle_mathml_method", "toolbox_convert_latex", "math.convert"),
        ("_handle_latex_verbalizer_method", "toolbox_verbalize_latex", "math.verbalize"),
    ],
)
def test_pddl_handlers_fail_explicitly_when_capability_unavailable(
    monkeypatch, handler, patched, capability
):
    monkeypatch.setattr(formula_handlers, patched, _unavailable(capability))
    manifest = _manifest_with_formula()
    result = getattr(formula_handlers, handler)(manifest, "o-f", config=core_config())

    assert not result.success
    assert capability in result.message
    assert manifest.elements[0].metadata == {}


def test_pddl_mathml_handler_rejected_formula_is_partial(monkeypatch, toolbox_math):
    monkeypatch.setattr(formula_handlers, "toolbox_convert_latex", lambda latex, **_kw: "")
    result = formula_handlers._handle_mathml_method(_manifest_with_formula(), "o-f", config=core_config())

    assert not result.success
    assert "0/1" in result.message


def test_pddl_handlers_fail_for_unknown_obligation():
    from acessilia_core.pipeline.handlers.formula import _handle_mathml_method

    manifest = _manifest_with_formula()
    result = _handle_mathml_method(manifest, "o-inexistente", config=core_config())

    assert not result.success


def test_html_renderer_mathml_sanitizado():
    """Reject active markup in MathML and preserve the readable formula fallback."""
    block = {
        "id": "blk-1",
        "type": "math",
        "text": "x=1",
        "alt_text": "Fórmula",
        "metadata": {
            "mathml": '<math><mi>x</mi><script>alert(1)</script></math>'
        },
    }
    html = render_html_block(block, {})
    assert "&lt;script&gt;" not in html
    assert ">x=1</p>" in html
    assert "<script>" not in html


class _CountingEnricher:
    """A MathEnricher that records every call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def normalize(self, latex: str) -> str:
        return latex

    def to_mathml(self, latex: str) -> str:
        self.calls.append(("to_mathml", latex))
        return "<math/>"

    def verbalize(self, latex: str) -> str:
        self.calls.append(("verbalize", latex))
        return "Formula: new"


def test_canonical_enrichment_reuses_what_the_plan_produced():
    """The plan already called math.convert/math.verbalize; the canonical build
    must not call them again for the same formula (#257)."""
    from docstruct.canonical import _enrich_math_blocks

    planned = {"type": "math", "text": "x^2", "metadata": {
        "mathml": "<math>planned</math>", "verbalization": "Formula: x squared"}}
    unplanned = {"type": "math", "text": "y^2", "metadata": {}}
    sections = [{"blocks": [planned, unplanned], "children": []}]
    enricher = _CountingEnricher()

    _enrich_math_blocks(sections, enricher)

    assert planned["metadata"]["mathml"] == "<math>planned</math>"
    assert planned["alt_text"] == "Formula: x squared"
    assert unplanned["metadata"]["mathml"] == "<math/>"
    assert unplanned["alt_text"] == "Formula: new"
    assert enricher.calls == [("to_mathml", "y^2"), ("verbalize", "y^2")]


# ── implicit products (#332) ──

IT = "\u2062"


def _manifest_with_formulas(*texts):
    from acessilia_core.manifest.models import ManifestElement

    manifest = _manifest_with_formula()
    manifest.elements = [
        ManifestElement(
            id=f"el-f{index}",
            type="formula",
            raw_label="formula",
            reading_order=index,
            hierarchy_level=1,
            text=text,
            page_number=1,
            # An accepted reading: only LaTeX of known origin is converted.
            metadata={"formula_recognition": {"method": "math.recognize"}},
        )
        for index, text in enumerate(texts, start=1)
    ]
    manifest.obligations[0].target_ids = [element.id for element in manifest.elements]
    return manifest


@pytest.mark.parametrize(
    ("handler", "capability"),
    [
        ("_handle_mathml_method", "convert"),
        ("_handle_latex_verbalizer_method", "verbalize"),
    ],
)
def test_pddl_handlers_send_a_variable_product_as_a_product(toolbox_math, handler, capability):
    """h is a variable of the document (h \\neq 0), s a function (s(t)): only
    h( gets U+2062, so MathCAT says "h vezes", not "h de"."""
    texts = (r"h \neq 0", r"\frac{h(12 + 6h + h^2)}{h}", r"s(t) = t^3")
    manifest = _manifest_with_formulas(*texts)

    assert getattr(formula_handlers, handler)(manifest, "o-f", config=core_config()).success

    assert toolbox_math[capability] == [
        r"h \neq 0", r"\frac{h" + IT + r"(12 + 6h + h^2)}{h}", r"s(t) = t^3"
    ]
    # The document keeps the source's LaTeX.
    assert [element.text for element in manifest.elements] == list(texts)


def test_canonical_build_marks_products_in_blocks_and_inline_spans(toolbox_math):
    from acessilia_core.pipeline.canonical_builder import build_canonical_document

    payload = {
        "pages": [
            {
                "blocks": [
                    {"type": "paragraph", "text": r"Quando $h \to 0$, $s(t)$ e $h(1 + h)$."},
                    {"type": "math", "text": r"\frac{h(12 + h)}{h}"},
                ]
            }
        ]
    }

    document = build_canonical_document(payload, title="t", toolbox=toolbox_config())

    sent = toolbox_math["convert"] + toolbox_math["verbalize"]
    assert "h" + IT + "(1 + h)" in sent and "s(t)" in sent
    assert r"\frac{h" + IT + "(12 + h)}{h}" in sent
    blocks = document["sections"][0]["blocks"]
    assert all(IT not in str(block.get("text")) for block in blocks)


# ── named operators (#546) ──

DOMAIN = r"\operatorname{D o m}(v m_{2})=[-2,0)\cup(0,+\infty)"
DOMAIN_CANONICAL = r"\operatorname{Dom}(v m_{2})=[-2,0)\cup(0,+\infty)"
DOMAIN_SPOKEN = r"\mathop{\text{domínio}}(v m_{2})=[-2,0)\cup(0,+\infty)"


@pytest.mark.parametrize(
    ("handler", "capability"),
    [
        ("_handle_mathml_method", "convert"),
        ("_handle_latex_verbalizer_method", "verbalize"),
    ],
)
def test_pddl_handlers_delegate_named_operators_to_toolbox_v2(
    toolbox_math, handler, capability
):
    """#1112: Core no longer runs normalize_named_operators or speak_named_operators
    before calling math.convert@2 / math.verbalize@2; the Toolbox absorbs them."""
    manifest = _manifest_with_formulas(DOMAIN)

    assert getattr(formula_handlers, handler)(manifest, "o-f", config=core_config()).success

    assert toolbox_math[capability] == [DOMAIN]
    # The document keeps the source's LaTeX.
    assert manifest.elements[0].text == DOMAIN


def test_pddl_formula_handlers_consume_toolbox_v2_preparation_and_provenance():
    """#1112: Spaced named operators and pt-BR speech come from math.convert@2 /
    math.verbalize@2 on the Toolbox path, while Core keeps label_spoken_formula
    and document.latex stays canonical with docstruct provenance."""
    from acessilia_core.toolbox.toolbox_math_tools import toolbox_convert_latex
    from tests.differential.fake_toolbox import BASE_URL, installed
    from tests.differential.math_v2_fake import DOCSTRUCT_VERSION, MathV2FakeToolbox

    fake = MathV2FakeToolbox({"document": {"pages": [{}]}})
    cfg = core_config(toolbox={"base_url": BASE_URL})
    manifest = _manifest_with_formulas(DOMAIN)

    with installed(fake):
        assert formula_handlers._handle_mathml_method(manifest, "o-f", config=cfg).success
        assert formula_handlers._handle_latex_verbalizer_method(manifest, "o-f", config=cfg).success
        reverse = toolbox_convert_latex(
            "<math><mi>x</mi></math>", direction="mathml-to-latex", toolbox=cfg.toolbox
        )

    assert [call[:3] for call in fake.math_wire_calls] == [
        ("math.convert", 2, DOMAIN),
        ("math.verbalize", 2, DOMAIN),
        ("math.convert", 2, "<math><mi>x</mi></math>"),
    ]
    assert fake.math_engine_inputs == [
        ("math.convert", 2, DOMAIN_CANONICAL),
        ("math.verbalize", 2, DOMAIN_SPOKEN),
        ("math.convert", 2, "<math><mi>x</mi></math>"),
    ]
    # MathML and pt-BR speech reflect Toolbox @2 preparation; Core keeps its label.
    assert DOMAIN_CANONICAL in manifest.elements[0].metadata["mathml"]
    speech = manifest.elements[0].metadata["verbalization"]
    assert speech == label_spoken_formula(f"spoken {DOMAIN_SPOKEN}")
    assert manifest.elements[0].text == DOMAIN
    assert reverse == "<math><mi>x</mi></math>"
    # Provenance & cache identity: @2 latex-to-mathml and verbalize carry docstruct;
    # mathml-to-latex omits it.
    convert_prov, verbalize_prov, reverse_prov = fake.math_provenances
    assert convert_prov["capability_version"] == 2
    assert convert_prov["model_versions"]["docstruct"] == DOCSTRUCT_VERSION
    assert verbalize_prov["capability_version"] == 2
    assert verbalize_prov["model_versions"]["docstruct"] == DOCSTRUCT_VERSION
    assert "docstruct" not in reverse_prov["model_versions"]


def test_toolbox_v2_strips_delimiters_once_and_rejects_empty_delimited_formulas():
    """#1112: Core sends raw delimited formulas to math.convert@2 / math.verbalize@2
    without pre-stripping, avoiding double-strip on nested delimiters ($$$a$$$) and
    propagating 400 invalid_input on empty delimiters ($ $) cleanly as no result."""
    from tests.differential.fake_toolbox import BASE_URL, installed
    from tests.differential.math_v2_fake import MathV2FakeToolbox

    fake = MathV2FakeToolbox({"document": {"pages": [{}]}})
    cfg = core_config(toolbox={"base_url": BASE_URL})
    nested_manifest = _manifest_with_formulas("$$$a$$$")
    empty_manifest = _manifest_with_formulas("$ $")

    with installed(fake):
        assert formula_handlers._handle_mathml_method(nested_manifest, "o-f", config=cfg).success
        assert formula_handlers._handle_latex_verbalizer_method(
            nested_manifest, "o-f", config=cfg
        ).success
        empty_convert = formula_handlers._handle_mathml_method(empty_manifest, "o-f", config=cfg)
        empty_verbalize = formula_handlers._handle_latex_verbalizer_method(
            empty_manifest, "o-f", config=cfg
        )

    assert [call[:3] for call in fake.math_wire_calls] == [
        ("math.convert", 2, "$$$a$$$"),
        ("math.verbalize", 2, "$$$a$$$"),
        ("math.convert", 2, "$ $"),
        ("math.verbalize", 2, "$ $"),
    ]
    assert fake.math_engine_inputs == [
        ("math.convert", 2, "$a$"),
        ("math.verbalize", 2, "$a$"),
    ]
    assert (
        nested_manifest.elements[0].metadata["verbalization"]
        == label_spoken_formula("spoken $a$")
    )
    assert not empty_convert.success
    assert not empty_verbalize.success
    assert "mathml" not in empty_manifest.elements[0].metadata
    assert "verbalization" not in empty_manifest.elements[0].metadata


def test_math_v2_fake_keeps_v1_passthrough_separate_from_v2():
    """@1 stays strict passthrough without docstruct provenance; @2 prepares input
    and keeps document.latex canonical (never leaking speak_named_operators)."""
    import httpx

    from tests.differential.fake_toolbox import BASE_URL, installed
    from tests.differential.math_v2_fake import DOCSTRUCT_VERSION, MathV2FakeToolbox

    fake = MathV2FakeToolbox({"document": {"pages": [{}]}})
    with installed(fake), httpx.Client(base_url=BASE_URL) as http:
        v1 = http.post(
            "/v1/capabilities/math.verbalize:execute",
            data={"version": "1", "provider": "math-speech", "parameters": '{"language":"pt-BR"}'},
            files={"file": ("formula.tex", f"$ {DOMAIN} $".encode(), "text/plain")},
        ).json()
        v2 = http.post(
            "/v1/capabilities/math.verbalize:execute",
            data={"version": "2", "provider": "math-speech", "parameters": '{"language":"pt-BR"}'},
            files={"file": ("formula.tex", f"$ {DOMAIN} $".encode(), "text/plain")},
        ).json()

    assert v1["document"]["latex"] == f"$ {DOMAIN} $"
    assert v1["document"]["verbalized"] == f"spoken $ {DOMAIN} $"
    assert "docstruct" not in v1["provenance"]["model_versions"]

    assert v2["document"]["latex"] == DOMAIN_CANONICAL
    assert r"\mathop{\text{domínio}}" not in v2["document"]["latex"]
    assert v2["document"]["verbalized"] == f"spoken {DOMAIN_SPOKEN}"
    assert v2["provenance"]["model_versions"]["docstruct"] == DOCSTRUCT_VERSION


def test_canonical_build_names_the_domain_operator():
    """#1128: canonical_builder delegates named-operator normalization and pt-BR
    speech preparation to math.convert@2 / math.verbalize@2 on both display
    blocks and inline spans without duplicate local preparation."""
    from acessilia_core.pipeline.canonical_builder import build_canonical_document
    from tests.differential.fake_toolbox import BASE_URL, installed
    from tests.differential.math_v2_fake import MathV2FakeToolbox

    fake = MathV2FakeToolbox({"document": {"pages": [{}]}})
    payload = {
        "pages": [
            {
                "blocks": [
                    {"type": "math", "text": DOMAIN},
                    {"type": "paragraph", "text": r"O domínio é $\operatorname{D o m}(v m_2)$."},
                ]
            }
        ]
    }

    with installed(fake):
        document = build_canonical_document(
            payload, title="t", toolbox=toolbox_config(base_url=BASE_URL)
        )

    assert [call[:3] for call in fake.math_wire_calls] == [
        ("math.convert", 2, DOMAIN),
        ("math.verbalize", 2, DOMAIN),
        ("math.convert", 2, r"\operatorname{D o m}(v m_2)"),
        ("math.verbalize", 2, r"\operatorname{D o m}(v m_2)"),
    ]
    assert fake.math_engine_inputs == [
        ("math.convert", 2, DOMAIN_CANONICAL),
        ("math.verbalize", 2, DOMAIN_SPOKEN),
        ("math.convert", 2, r"\operatorname{Dom}(v m_2)"),
        ("math.verbalize", 2, r"\mathop{\text{domínio}}(v m_2)"),
    ]
    block, paragraph = document["sections"][0]["blocks"]
    assert DOMAIN_CANONICAL in block["metadata"]["mathml"]
    assert block["alt_text"] == label_spoken_formula(f"spoken {DOMAIN_SPOKEN}")
    inline = paragraph["metadata"]["inline_math"][0]
    assert r"\operatorname{Dom}(v m_2)" in inline["mathml"]
    assert inline["speech"] == r"spoken \mathop{\text{domínio}}(v m_2)"
    # Only the LaTeX sent for MathML and speech changes.
    assert block["text"] == DOMAIN
    assert r"$\operatorname{D o m}(v m_2)$" in paragraph["text"]
    assert not document.get("technical_warnings")


@pytest.mark.parametrize(
    ("raw", "expected_display"),
    [
        ("$$$a$$$", "$a$"),
        (r"\begin{equation}$a$\end{equation}", "$a$"),
        (r"\begin{equation}\[a\]\end{equation}", r"\[a\]"),
    ],
)
def test_canonical_build_strips_nested_and_mixed_wrappers_once_under_math_v2(
    raw, expected_display
):
    """#1128: canonical fallback sends raw LaTeX to math.*@2 so nested/mixed
    wrappers are stripped once, preserving block['text'] == MathML/speech parity
    and matching the PDDL handler path."""
    from acessilia_core.pipeline.canonical_builder import build_canonical_document
    from tests.differential.fake_toolbox import BASE_URL, installed
    from tests.differential.math_v2_fake import MathV2FakeToolbox

    canonical_fake = MathV2FakeToolbox({"document": {"pages": [{}]}})
    handler_fake = MathV2FakeToolbox({"document": {"pages": [{}]}})
    cfg = core_config(toolbox={"base_url": BASE_URL})
    payload = {"pages": [{"blocks": [{"type": "math", "text": raw}]}]}
    manifest = _manifest_with_formulas(raw)

    with installed(canonical_fake):
        document = build_canonical_document(payload, title="t", toolbox=cfg.toolbox)
    with installed(handler_fake):
        assert formula_handlers._handle_mathml_method(manifest, "o-f", config=cfg).success
        assert formula_handlers._handle_latex_verbalizer_method(manifest, "o-f", config=cfg).success

    block = document["sections"][0]["blocks"][0]
    assert block["text"] == expected_display
    assert [call[:3] for call in canonical_fake.math_wire_calls] == [
        ("math.convert", 2, raw),
        ("math.verbalize", 2, raw),
    ]
    assert canonical_fake.math_engine_inputs == [
        ("math.convert", 2, expected_display),
        ("math.verbalize", 2, expected_display),
    ]
    assert block["metadata"]["mathml"] == manifest.elements[0].metadata["mathml"]
    assert block["alt_text"] == manifest.elements[0].metadata["verbalization"]
    assert block["alt_text"] == label_spoken_formula(f"spoken {expected_display}")
    assert not document.get("technical_warnings")


@pytest.mark.parametrize(
    ("raw", "expected_display", "expected_wire", "expected_engine"),
    [
        ("$$$h(1+h)$$$", "$h(1+h)$", f"$$$h{IT}(1+h)$$$", f"$h{IT}(1+h)$"),
        (
            r"\begin{equation}$h(1+h)$\end{equation}",
            "$h(1+h)$",
            rf"\begin{{equation}}$h{IT}(1+h)$\end{{equation}}",
            f"$h{IT}(1+h)$",
        ),
    ],
)
def test_canonical_reenrichment_after_adr0036_invalidation_strips_once_under_math_v2(
    raw, expected_display, expected_wire, expected_engine
):
    """#1128: after ADR-0036 project_payload_conversions invalidates stale
    conversions, canonical re-enrichment sends raw marked LaTeX to @2 once."""
    from pathlib import Path
    from types import SimpleNamespace

    from acessilia_core.manifest.models import ManifestElement
    from acessilia_core.pipeline.canonical_builder import build_canonical_document
    from acessilia_core.pipeline.formula_conversions import record_conversion
    from acessilia_core.pipeline.payload import build_pddl_structured_payload
    from tests.differential.fake_toolbox import BASE_URL, installed
    from tests.differential.math_v2_fake import MathV2FakeToolbox

    manifest = _manifest_with_formulas(raw)
    formula = manifest.elements[0]
    formula.metadata["mathml"] = "<math>stale</math>"
    formula.metadata["verbalization"] = label_spoken_formula("stale")
    record_conversion(formula, "mathml", formula.metadata["mathml"], frozenset())
    record_conversion(formula, "verbalization", formula.metadata["verbalization"], frozenset())
    manifest.elements.append(
        ManifestElement(
            id="el-var",
            type="paragraph",
            raw_label="paragraph",
            reading_order=2,
            hierarchy_level=1,
            text=r"Seja $h \neq 0$.",
            page_number=1,
        )
    )
    manifest.pages[0].element_ids = ["el-f1", "el-var"]

    payload = build_pddl_structured_payload(
        file_path=Path("/tmp/f.pdf"),
        manifest=manifest,
        plan=SimpleNamespace(plan_id="p", planner="internal", expected_total_cost=0),
        planner_backend="internal",
        execution_report=SimpleNamespace(status="completed", execution_id="e"),
        comparison=None,
    )
    assert "mathml" not in formula.metadata
    assert "verbalization" not in formula.metadata

    fake = MathV2FakeToolbox({"document": {"pages": [{}]}})
    with installed(fake):
        document = build_canonical_document(
            payload, title="t", toolbox=toolbox_config(base_url=BASE_URL)
        )

    math_block = next(
        b for b in document["sections"][0]["blocks"] if b.get("type") == "math"
    )
    assert math_block["text"] == expected_display
    assert ("math.convert", 2, expected_wire) in [call[:3] for call in fake.math_wire_calls]
    assert ("math.verbalize", 2, expected_wire) in [call[:3] for call in fake.math_wire_calls]
    assert ("math.convert", 2, expected_engine) in fake.math_engine_inputs
    assert ("math.verbalize", 2, expected_engine) in fake.math_engine_inputs
    assert math_block["alt_text"] == label_spoken_formula(f"spoken {expected_engine}")
    assert not document.get("technical_warnings")


def test_canonical_preserve_equation_number_reenrichment_under_math_v2():
    """#1128: preserve_equation_number strips trailing tag, drops stale
    conversions, and re-enriches cleanly on the @2 wire."""
    from acessilia_core.pipeline.canonical_builder import build_canonical_document
    from tests.differential.fake_toolbox import BASE_URL, installed
    from tests.differential.math_v2_fake import MathV2FakeToolbox

    fake = MathV2FakeToolbox({"document": {"pages": [{}]}})
    payload = {
        "pages": [
            {
                "blocks": [
                    {
                        "type": "math",
                        "text": r"\begin{equation}x=y\tag{1}\end{equation}",
                        "metadata": {
                            "mathml": "<math>stale-tagged</math>",
                            "verbalization": label_spoken_formula("stale-tagged"),
                        },
                    }
                ]
            }
        ]
    }

    with installed(fake):
        document = build_canonical_document(
            payload, title="t", toolbox=toolbox_config(base_url=BASE_URL)
        )

    block = document["sections"][0]["blocks"][0]
    assert block["text"] == "x=y"
    assert block["metadata"]["equation_number"] == "1"
    assert [call[:3] for call in fake.math_wire_calls] == [
        ("math.convert", 2, "x=y"),
        ("math.verbalize", 2, "x=y"),
    ]
    assert block["alt_text"] == "(1) " + label_spoken_formula("spoken x=y")
    assert not document.get("technical_warnings")


def test_canonical_inline_math_strips_nested_and_mixed_wrappers_once_under_math_v2():
    """#1128: _enrich_inline_math applies the same single-strip wire contract."""
    from acessilia_core.pipeline.canonical_builder import build_canonical_document
    from tests.differential.fake_toolbox import BASE_URL, installed
    from tests.differential.math_v2_fake import MathV2FakeToolbox

    fake = MathV2FakeToolbox({"document": {"pages": [{}]}})
    payload = {
        "pages": [
            {
                "blocks": [
                    {
                        "type": "paragraph",
                        "text": r"Veja \($a$\) e \(\begin{equation}$a$\end{equation}\).",
                    }
                ]
            }
        ]
    }

    with installed(fake):
        document = build_canonical_document(
            payload, title="t", toolbox=toolbox_config(base_url=BASE_URL)
        )

    paragraph = document["sections"][0]["blocks"][0]
    entries = paragraph["metadata"]["inline_math"]
    assert [(e["source"], e["latex"], e["speech"]) for e in entries] == [
        ("$a$", "a", "spoken a"),
        (r"\begin{equation}$a$\end{equation}", "$a$", "spoken $a$"),
    ]
    assert [call[:3] for call in fake.math_wire_calls] == [
        ("math.convert", 2, "$a$"),
        ("math.verbalize", 2, "$a$"),
        ("math.convert", 2, r"\begin{equation}$a$\end{equation}"),
        ("math.verbalize", 2, r"\begin{equation}$a$\end{equation}"),
    ]
    assert fake.math_engine_inputs == [
        ("math.convert", 2, "a"),
        ("math.verbalize", 2, "a"),
        ("math.convert", 2, "$a$"),
        ("math.verbalize", 2, "$a$"),
    ]
    assert not document.get("technical_warnings")


def test_canonical_build_skips_math_v2_rpc_and_warnings_for_empty_after_strip():
    """#1128: delimiter-only / whitespace-only display and inline formulas
    normalize to '' and skip @2 RPCs without emitting rejected warnings."""
    from acessilia_core.pipeline.canonical_builder import build_canonical_document
    from tests.differential.fake_toolbox import BASE_URL, installed
    from tests.differential.math_v2_fake import MathV2FakeToolbox

    fake = MathV2FakeToolbox({"document": {"pages": [{}]}})
    payload = {
        "pages": [
            {
                "blocks": [
                    {"type": "math", "text": "$ $"},
                    {"type": "math", "text": "$$   $$"},
                    {"type": "math", "text": r"\begin{equation}   \end{equation}"},
                    {"type": "math", "text": r"\begin{equation*}  \end{equation*}"},
                    {
                        "type": "paragraph",
                        "text": r"Vazio \($ $\) e \(\begin{equation}   \end{equation}\).",
                    },
                ]
            }
        ]
    }

    with installed(fake):
        document = build_canonical_document(
            payload, title="t", toolbox=toolbox_config(base_url=BASE_URL)
        )

    blocks = document["sections"][0]["blocks"]
    math_blocks = [b for b in blocks if b.get("type") == "math"]
    paragraph = next(b for b in blocks if b.get("type") == "paragraph")
    assert [b["text"] for b in math_blocks] == ["", "", "", ""]
    assert all("mathml" not in b.get("metadata", {}) for b in math_blocks)
    assert all(not b.get("alt_text") for b in math_blocks)
    assert paragraph["metadata"]["inline_math"] == [
        {"source": "$ $", "latex": ""},
        {"source": r"\begin{equation}   \end{equation}", "latex": ""},
    ]
    assert fake.math_wire_calls == []
    assert fake.math_engine_inputs == []
    assert document["technical_warnings"] == []


@pytest.mark.parametrize('kind', ['cell', 'caption', 'replaced_text', 'figure_labels', 'described_picture', 'code'])
@pytest.mark.parametrize(('handler', 'capability'), [
    ('_handle_mathml_method', 'convert'),
    ('_handle_latex_verbalizer_method', 'verbalize'),
])
def test_plan_and_canonical_use_the_same_variable_sources(toolbox_math, kind, handler, capability):
    from copy import deepcopy

    from acessilia_core.manifest.models import ManifestElement
    from acessilia_core.pipeline.elements import (
        _element_to_block,
        _text_kept_by_picture,
    )
    from acessilia_core.pipeline.formula_conversions import document_variables
    from docstruct.canonical import _math_sources
    from docstruct.text.implicit_products import implicit_product_variables

    evidence = r'$h \neq 0$'
    metadata = {}
    element_type = 'picture'
    text = None
    if kind in {'cell', 'caption'}:
        element_type = 'table'
        metadata = {'table_ast': {
            'caption': evidence if kind == 'caption' else '',
            'body': [{'cells': [{'text': evidence if kind == 'cell' else 'value'}]}],
        }}
    elif kind == 'code':
        element_type, text = 'code', evidence
    elif kind == 'figure_labels':
        metadata = {'figure_labels': [evidence]}
    else:
        metadata = {'replaced_text': evidence}
        if kind == 'described_picture':
            metadata['vision_description_complete'] = True
            text = 'Description'
    manifest = _manifest_with_formulas('h(1+h)')
    manifest.elements.append(ManifestElement(
        id='evidence', type=element_type, raw_label=element_type,
        reading_order=2, hierarchy_level=1, text=text,
        page_number=1, metadata=metadata,
    ))
    before = deepcopy(manifest)
    blocks = []
    for element in manifest.elements:
        blocks.append(_element_to_block(element))
        blocks.extend(_element_to_block(kept)
                      for kept in _text_kept_by_picture(element))
    expected = frozenset() if kind in {'described_picture', 'code'} else frozenset({'h'})
    assert implicit_product_variables(_math_sources([{'blocks': blocks}])) == expected
    assert document_variables(manifest) == expected
    assert manifest == before
    assert getattr(formula_handlers, handler)(manifest, 'o-f', config=core_config()).success
    assert toolbox_math[capability] == ['h' + (IT if expected else '') + '(1+h)']


@pytest.mark.parametrize(('handler', 'capability'), [
    ('_handle_mathml_method', 'convert'),
    ('_handle_latex_verbalizer_method', 'verbalize'),
])
def test_a_late_inline_mark_invalidates_the_planned_formula_conversion(
    toolbox_math, handler, capability, monkeypatch
):
    """#599: a block restored after the handler adds variable evidence.

    The handler ran with no evidence that h is a variable, so it sent
    ``h(12+h)`` as a function call. The restored paragraph later marked by the
    inline math step of the replan (#640, M4b; the pass after execution until
    0.3.19) adds ``h \\neq 0``; the canonical build must redo the formula with
    the final variables instead of reusing the stale conversion.
    """
    from pathlib import Path
    from types import SimpleNamespace

    from acessilia_core.manifest.models import (
        BoundingBox,
        ManifestElement,
        PageDescriptor,
        Provenance,
    )
    from acessilia_core.pipeline import canonical_builder
    from acessilia_core.pipeline.payload import build_pddl_structured_payload
    from acessilia_core.ports import RunPorts

    manifest = _manifest_with_formulas('h(12+h)')
    assert getattr(formula_handlers, handler)(
        manifest, 'o-f', config=core_config()
    ).success
    assert toolbox_math[capability] == ['h(12+h)']
    restored = ManifestElement(
        id='restored', type='paragraph', raw_label='paragraph',
        reading_order=2, hierarchy_level=1, text='h = 0', page_number=1,
        provenance=[Provenance(page_number=1, bbox=BoundingBox(
            left=50, top=210, right=560, bottom=232, coord_origin='TOPLEFT',
        ))],
    )
    manifest.elements.append(restored)
    manifest.pages = [PageDescriptor(
        page_number=1, height=792.0, width=612.0,
        element_ids=[element.id for element in manifest.elements],
    )]

    def span(text, font, x, size=11.96, baseline=225.96):
        width = max(len(text), 1) * size * 0.5
        return {
            'text': text, 'font': font, 'size': size, 'flags': 4,
            'bbox': [x, baseline - size * 0.75, x + width, baseline + size * 0.25],
            'origin': [x, baseline],
        }

    from inline_math_support import InlineMathRecorder

    line = [span('h', 'CMMI12', 60), span('̸', 'CMSY10', 67), span(' = 0', 'CMR12', 67)]
    InlineMathRecorder(spans={1: {
        'page_number': 1, 'width': 612.0, 'height': 792.0, 'rotation': 0,
        'lines': [{'bbox': [0, 0, 0, 0], 'spans': line}],
    }}).install(monkeypatch)

    # The executor records the formula's obligation as satisfied; the inline
    # math step of the replan then marks the restored block.
    manifest.obligations[0].status = 'satisfied'
    from acessilia_core.pipeline.document_obligations import (
        INLINE_MATH,
        reconcile_document_step,
    )
    from acessilia_core.pipeline.handlers.registry import build_method_registry

    marking = reconcile_document_step(manifest, INLINE_MATH, replan=True)
    assert marking.target_ids == ['restored']
    build_method_registry().get('inline-math-marker')(
        manifest, marking.id, config=core_config(), ports=RunPorts.none()
    )

    formula = manifest.elements[0]
    assert restored.text == r'$h\neq0$'

    payload = build_pddl_structured_payload(
        file_path=Path('/tmp/f.pdf'), manifest=manifest,
        plan=SimpleNamespace(plan_id='p', planner='internal', expected_total_cost=0),
        planner_backend='internal',
        execution_report=SimpleNamespace(status='completed', execution_id='e'),
        comparison=None,
    )
    assert 'mathml' not in formula.metadata
    assert 'verbalization' not in formula.metadata
    canonical_builder.build_canonical_document(
        payload, title='t', toolbox=toolbox_config()
    )

    marked = 'h' + IT + '(12+h)'
    assert marked in toolbox_math['convert']
    assert marked in toolbox_math['verbalize']
