"""Code blocks are delivered as before ``pandoc-code`` was retired (#993, #997 review).

Before the retirement a non-empty code block was normalized twice: by the
planned ``pandoc-code`` in the manifest, then by the payload builder. The
payload now normalizes once with an idempotent ``normalize_code_text``
(docstruct 0.6.1), which is that double pass. These tests compare the
delivered block with the old double pass for every path that builds one:
a plain block, a callout's content, and a legacy checkpoint whose text the
retired method had already normalized.
"""

from __future__ import annotations

import pytest
from pddl_support import build_element

from acessilia_core.pipeline.elements import _element_to_block
from docstruct.text.code_reflow import _normalize_once

JAVA = "public class A { private int x; public void m() { if (x > 0) { x--; } else { x++; } } }"
SAMPLES = {
    "flattened-java": JAVA,
    "trailing-newline": "public class A { int x; }\n",
    "crlf-tabs": "public class A {\r\n\tint x;\r\n}\r\n",
    "tab-linearized-python": "def f(x):\n\treturn x\t+ 1\n",
    "blank-line-runs": "  int a = 1;  \n\n\n  int b = 2;\n\n",
    "long-line": "public static void main(String[] a) { " + 'System.out.println("v"); ' * 8 + "}",
}


def _old_delivery(text: str) -> str:
    """The old double pass: ``pandoc-code``, then the payload builder."""
    return _normalize_once(_normalize_once(text))


def _code(text: str, **metadata) -> object:
    return build_element("c1", "code", text=text, metadata=metadata)


@pytest.mark.parametrize("text", list(SAMPLES.values()), ids=list(SAMPLES))
def test_a_code_block_is_delivered_as_the_old_double_pass(text) -> None:
    block = _element_to_block(_code(text))

    assert block["type"] == "code"
    assert block["text"] == _old_delivery(text)


@pytest.mark.parametrize("text", list(SAMPLES.values()), ids=list(SAMPLES))
def test_a_callout_code_block_is_normalized_too(text) -> None:
    """The callout branch runs before the type's builder; code inside a
    callout is normalized all the same."""
    block = _element_to_block(_code(text, callout_id="c-1", callout_role="content"))

    assert block["type"] != "code"  # a callout's content block
    assert block["text"] == _old_delivery(text)


@pytest.mark.parametrize("text", list(SAMPLES.values()), ids=list(SAMPLES))
def test_a_legacy_checkpoint_already_normalized_is_delivered_the_same(text) -> None:
    """A checkpoint saved after ``pandoc-code`` ran holds its single pass;
    the payload delivers what a fresh run delivers."""
    legacy = _element_to_block(_code(_normalize_once(text)))

    assert legacy["text"] == _element_to_block(_code(text))["text"] == _old_delivery(text)
