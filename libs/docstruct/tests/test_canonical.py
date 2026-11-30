"""The public contract of ``build_canonical_document`` (#647)."""

from docstruct.canonical import build_canonical_document, payload_math_variables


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
        "text": "fora da projeção: $g = 7$",
        "pages": [{"blocks": [{"type": "paragraph", "text": "sem matemática"}]}],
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
