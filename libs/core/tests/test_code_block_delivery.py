"""Code blocks are delivered with their significant whitespace (#998).

Since ``pandoc-code`` was retired (#993), the payload builder is the only
place code is normalized, with Docstruct ``normalize_code_text``. That
normalization is conservative (#998): line endings are canonicalized and only
code flattened by OCR is re-flowed. These tests check the payload's code
blocks keep indentation, TABs, blank lines and the spacing inside literals,
for a plain block, a callout's content, and a checkpoint whose text was
already normalized.
"""

from __future__ import annotations

import pytest
from pddl_support import build_element

from acessilia_core.pipeline.elements import _element_to_block
from docstruct.canonical import (
    MathEnricher,
    build_canonical_document,
    sanitize_canonical_document,
)
from docstruct.export.html import document_to_html
from docstruct.export.markdown import document_to_markdown
from docstruct.export.pandoc_ast import build_pandoc_ast
from docstruct.export.txt import document_to_txt_lines
from docstruct.text.code_reflow import normalize_code_text

JAVA = "public class A { private int x; public void m() { if (x > 0) { x--; } else { x++; } } }"
SAMPLES = {
    "flattened-java": JAVA,
    "trailing-newline": "public class A { int x; }\n",
    "crlf-tabs": "public class A {\r\n\tint x;\r\n}\r\n",
    "tab-linearized-python": "def f(x):\n\treturn x\t+ 1\n",
    "blank-line-runs": "  int a = 1;  \n\n\n  int b = 2;\n\n",
    "long-line": "public static void main(String[] a) { " + 'System.out.println("v"); ' * 8 + "}",
    "spaced-literal": 'print("a  b")\n',
}


def _code(text: str, **metadata) -> object:
    return build_element("c1", "code", text=text, metadata=metadata)


@pytest.mark.parametrize("text", list(SAMPLES.values()), ids=list(SAMPLES))
def test_a_code_block_is_delivered_as_the_normalization(text: str) -> None:
    block = _element_to_block(_code(text))

    assert block["type"] == "code"
    assert block["text"] == normalize_code_text(text)


@pytest.mark.parametrize("text", list(SAMPLES.values()), ids=list(SAMPLES))
def test_a_callout_code_block_is_normalized_too(text: str) -> None:
    """The callout branch runs before the type's builder; code inside a
    callout is normalized all the same."""
    block = _element_to_block(_code(text, callout_id="c-1", callout_role="content"))

    assert block["type"] != "code"  # a callout's content block
    assert block["text"] == normalize_code_text(text)


@pytest.mark.parametrize("text", list(SAMPLES.values()), ids=list(SAMPLES))
def test_a_legacy_checkpoint_already_normalized_is_delivered_the_same(text: str) -> None:
    """A checkpoint saved after normalization holds its output; the payload
    delivers what a fresh run delivers, because the function is idempotent."""
    legacy = _element_to_block(_code(normalize_code_text(text)))

    assert legacy["text"] == _element_to_block(_code(text))["text"]


def test_indentation_and_tabs_survive_the_payload() -> None:
    source = "def f(x):\n\tif x:\n\t\treturn x\n"

    assert _element_to_block(_code(source))["text"] == source


def test_an_empty_code_block_stays_a_code_block() -> None:
    block = _element_to_block(_code(""))

    assert (block["type"], block["text"]) == ("code", "")


@pytest.mark.parametrize("kind", ["note", "warning"])
@pytest.mark.parametrize(("source", "expected"), [
    ("\t# title\n  **literal**`code`\nSystem: literal\n\n\n$keep$ <tag>\n",
     "\t# title\n  **literal**`code`\nSystem: literal\n\n\n$keep$ <tag>\n"),
    ('public class A { String s = "a\tb"; /* a\tb */ }',
     'public class A {\n    String s = "a\tb";\n    /* a\tb */\n}'),
    ('message = "public class A { int x; }"\n',
     'message = "public class A { int x; }"\n'),
    ("", ""),
])
def test_callout_code_survives_canonicalization_and_export(
    kind: str, source: str, expected: str,
) -> None:
    from html import escape

    from acessilia_core.manifest.models import Provenance

    element = _code(source, callout_id="c-1", callout_role="content", callout_type=kind)
    element.provenance = [Provenance(page_number=1)]
    element.source_ref = "#/code/1"
    payload_block = _element_to_block(element, callout_titles={"c-1": "Code example"})
    payload = {"pages": [{"blocks": [payload_block]}]}
    document = build_canonical_document(
        payload, title="Examples", language="en", math_enricher=MathEnricher(),
    )
    document = sanitize_canonical_document(document)
    block = document["sections"][0]["blocks"][0]

    assert block["type"] == kind
    assert block["text"] == expected
    assert block["title"] == "Code example"
    assert block["id"] == "c1"
    assert block["source_location"] == {"page_number": 1}
    assert block["metadata"]["source_ref"] == "/code/1"
    assert block["metadata"]["manifest_element_id"] == "c1"
    assert block["metadata"]["callout_id"] == "c-1"
    assert "inline_math" not in block["metadata"]
    html = document_to_html(document, profile="html")
    assert f'<aside id="c1" class="{kind}" role="note"' in html
    assert "Code example" in html
    assert f"<pre><code>{escape(expected)}</code></pre>" in html
    assert f"```\n{expected}\n```" in document_to_markdown(document)
    assert expected in document_to_txt_lines(document)
    quote = next(item for item in build_pandoc_ast(document)["blocks"] if item["t"] == "BlockQuote")
    assert quote["c"] == [{"t": "CodeBlock", "c": [["c1", [""], []], expected]}]
