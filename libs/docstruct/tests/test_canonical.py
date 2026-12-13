"""The public contract of ``build_canonical_document`` (#647)."""

from docstruct.canonical import (
    MathEnricher,
    build_canonical_document,
    payload_math_variables,
)
from docstruct.text.implicit_products import INVISIBLE_TIMES
from docstruct.text.latex import bare_latex


def test_payload_math_variables_match_the_canonical_math_context() -> None:
    """The invalidation before the build reads the same projected blocks the
    canonical enrichment reads (#871 review)."""
    payload = {
        "pages": [
            {
                "blocks": [
                    {"type": "paragraph", "text": "seja $h \\neq 0$"},
                    {"type": "math", "text": "h(1+h)"},
                    {"type": "paragraph", "text": "$g = 7$"},
                ]
            }
        ]
    }

    assert payload_math_variables(payload) == frozenset({"g", "h"})


def test_payload_math_variables_ignore_text_outside_the_pages() -> None:
    payload = {
        "text": "outside the projection: $g = 7$",
        "pages": [{"blocks": [{"type": "paragraph", "text": "no math"}]}],
    }

    assert payload_math_variables(payload) == frozenset()


def test_id_factory_takes_no_arguments() -> None:
    """The declared factory is zero-argument, like every caller passes."""
    document = build_canonical_document("text", id_factory=lambda: "doc-custom")

    assert document["id"] == "doc-custom"


def test_the_default_id_is_used_without_a_factory() -> None:
    assert build_canonical_document("text")["id"] == "doc-default"


def test_a_single_heading_is_the_title() -> None:
    document = build_canonical_document(
        {
            "pages": [
                {
                    "blocks": [
                        {"type": "heading", "level": 1, "text": "Introduction"},
                    ]
                }
            ]
        }
    )

    assert document["title"] == "Introduction"


def test_a_chapter_heading_takes_the_first_subheading_as_its_title() -> None:
    document = build_canonical_document(
        {
            "pages": [
                {
                    "blocks": [
                        {"type": "heading", "level": 1, "text": "CAPÍTULO 1"},
                        {"type": "heading", "level": 2, "text": "Introdução"},
                        {"type": "paragraph", "text": "Conteúdo."},
                    ]
                }
            ]
        }
    )

    assert document["title"] == "CAPÍTULO 1 - Introdução"


class _StandaloneLegacyEnricher(MathEnricher):
    """Standalone enricher relying on default ``handles_wire_preparation = False``."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def normalize(self, latex: str) -> str:
        return bare_latex(latex)

    def to_mathml(self, latex: str) -> str:
        self.calls.append(("to_mathml", latex))
        return f"<math>{latex}</math>"

    def verbalize(self, latex: str) -> str:
        self.calls.append(("verbalize", latex))
        return f"Formula: {latex}"

    def verbalize_inline(self, latex: str) -> str:
        self.calls.append(("verbalize_inline", latex))
        return f"inline: {latex}"


class _DuckLegacyEnricher:
    """Duck-typed enricher without ``handles_wire_preparation`` attribute."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def normalize(self, latex: str) -> str:
        return bare_latex(latex)

    def to_mathml(self, latex: str) -> str:
        self.calls.append(("to_mathml", latex))
        return f"<math>{latex}</math>"

    def verbalize(self, latex: str) -> str:
        self.calls.append(("verbalize", latex))
        return f"Formula: {latex}"

    def verbalize_inline(self, latex: str) -> str:
        self.calls.append(("verbalize_inline", latex))
        return f"inline: {latex}"


class _WirePreparingEnricher(_StandaloneLegacyEnricher):
    """Opt-in enricher declaring ``handles_wire_preparation = True`` (#1128)."""

    handles_wire_preparation: bool = True


def test_math_enricher_defaults_to_legacy_single_stage_contract() -> None:
    """Default ``handles_wire_preparation = False`` preserves standalone behavior (#1128)."""
    assert MathEnricher.handles_wire_preparation is False

    for enricher in (_StandaloneLegacyEnricher(), _DuckLegacyEnricher()):
        payload = {
            "pages": [
                {
                    "blocks": [
                        {"type": "paragraph", "text": r"Seja $h \neq 0$ e $\operatorname{D o m}(v m_2)$."},
                        {"type": "math", "text": r"$\operatorname{D o m}(h(1+h))$"},
                    ]
                }
            ]
        }

        document = build_canonical_document(payload, math_enricher=enricher)

        paragraph, math_block = document["sections"][0]["blocks"]
        assert math_block["text"] == r"\operatorname{D o m}(h(1+h))"
        expected_mathml = rf"\operatorname{{Dom}}(h{INVISIBLE_TIMES}(1+h))"
        expected_speech = rf"\mathop{{\text{{domínio}}}}(h{INVISIBLE_TIMES}(1+h))"
        assert ("to_mathml", expected_mathml) in enricher.calls
        assert ("verbalize", expected_speech) in enricher.calls
        assert ("to_mathml", r"\operatorname{Dom}(v m_2)") in enricher.calls
        assert ("verbalize_inline", r"\mathop{\text{domínio}}(v m_2)") in enricher.calls
        assert paragraph["metadata"]["inline_math"][1]["latex"] == r"\operatorname{D o m}(v m_2)"


def test_math_enricher_wire_preparation_opt_in_separates_display_and_wire() -> None:
    """When ``handles_wire_preparation = True``, display normalizes once and wire skips local prep (#1128)."""
    enricher = _WirePreparingEnricher()
    payload = {
        "pages": [
            {
                "blocks": [
                    {
                        "type": "paragraph",
                        "text": (
                            r"Seja $h \neq 0$, \(\begin{equation}$a$\end{equation}\) "
                            r"e $\operatorname{D o m}(h(1+h))$."
                        ),
                    },
                    {"type": "math", "text": r"  $$$h(1+h)$$$  "},
                    {"type": "math", "text": r"\begin{equation}$a$\end{equation}"},
                ]
            }
        ]
    }

    document = build_canonical_document(payload, math_enricher=enricher)

    paragraph, nested_block, env_block = document["sections"][0]["blocks"]
    assert nested_block["text"] == "$h(1+h)$"
    assert env_block["text"] == "$a$"
    assert paragraph["metadata"]["inline_math"][1]["latex"] == "$a$"
    assert paragraph["metadata"]["inline_math"][2]["latex"] == r"\operatorname{D o m}(h(1+h))"

    assert enricher.calls == [
        ("to_mathml", r"h \neq 0"),
        ("verbalize_inline", r"h \neq 0"),
        ("to_mathml", r"\begin{equation}$a$\end{equation}"),
        ("verbalize_inline", r"\begin{equation}$a$\end{equation}"),
        ("to_mathml", rf"\operatorname{{D o m}}(h{INVISIBLE_TIMES}(1+h))"),
        ("verbalize_inline", rf"\operatorname{{D o m}}(h{INVISIBLE_TIMES}(1+h))"),
        ("to_mathml", f"$$$h{INVISIBLE_TIMES}(1+h)$$$"),
        ("verbalize", f"$$$h{INVISIBLE_TIMES}(1+h)$$$"),
        ("to_mathml", r"\begin{equation}$a$\end{equation}"),
        ("verbalize", r"\begin{equation}$a$\end{equation}"),
    ]


def test_math_enricher_wire_preparation_skips_empty_after_strip() -> None:
    """Empty-after-strip formulas skip wire calls when ``handles_wire_preparation = True`` (#1128)."""
    enricher = _WirePreparingEnricher()
    payload = {
        "pages": [
            {
                "blocks": [
                    {"type": "paragraph", "text": r"Vazio \($ $\) e \(\begin{equation}   \end{equation}\)."},
                    {"type": "math", "text": "$ $"},
                    {"type": "math", "text": r"\begin{equation}   \end{equation}"},
                ]
            }
        ]
    }

    document = build_canonical_document(payload, math_enricher=enricher)

    paragraph, empty_dollar, empty_env = document["sections"][0]["blocks"]
    assert empty_dollar["text"] == ""
    assert empty_env["text"] == ""
    assert "mathml" not in empty_dollar.get("metadata", {})
    assert "mathml" not in empty_env.get("metadata", {})
    assert empty_dollar["alt_text"] == ""
    assert empty_env["alt_text"] == ""
    assert paragraph["metadata"]["inline_math"] == [
        {"source": "$ $", "latex": ""},
        {"source": r"\begin{equation}   \end{equation}", "latex": ""},
    ]
    assert enricher.calls == []
