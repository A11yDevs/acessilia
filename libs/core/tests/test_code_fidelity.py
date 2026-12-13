"""Code blocks keep the source's meaning, and an empty one is still recorded (#998).

``normalize_code_text`` collapses significant whitespace: string literals and
comments lost their spacing, every run of TABs became one space (Python,
YAML, Makefiles), and blank-line runs were collapsed. The payload builder is
the only place code is normalized since ``pandoc-code`` was retired (#993), so
these tests pin what it delivers now: indentation, TABs, blank lines, literal
and comment text, alignment -- and an empty block, which stays an empty code
block while the manifest records that its region had an area.
"""

from __future__ import annotations

import pytest
from pddl_support import build_element

from acessilia_core.manifest.builder import _derive_processing_needs
from acessilia_core.manifest.models import BoundingBox, ManifestElement, Provenance
from acessilia_core.manifest.reconciliation import (
    CODE_CONTENT_MISSING_KIND,
    build_code_content_missing_observation,
    code_region_without_text,
)
from acessilia_core.pipeline.elements import _element_to_block

PYTHON = "def f(x):\n    if x:\n        return 1\n\n    return 0"
MAKEFILE = "build:\n\tpython -m build"
LITERAL = 'print("a  b")  # a  comment'
ALIGNED = "1   0   0\n0   1   0\n0   0   1"


def _code(text: str | None, **metadata) -> ManifestElement:
    return build_element("c1", "code", text=text, metadata=metadata)


def _with_region(element: ManifestElement, **box) -> ManifestElement:
    element.provenance = [
        Provenance(
            page_number=1,
            bbox=BoundingBox(
                **{"left": 10.0, "top": 20.0, "right": 90.0, "bottom": 60.0, **box}
            ),
        )
    ]
    return element


@pytest.mark.parametrize(
    "source", [PYTHON, MAKEFILE, LITERAL, ALIGNED], ids=["python", "makefile", "literal", "aligned"]
)
def test_the_payload_delivers_the_source_as_extracted(source) -> None:
    block = _element_to_block(_code(source))

    assert (block["type"], block["text"]) == ("code", source)


def test_the_payload_still_repairs_a_flattened_block() -> None:
    block = _element_to_block(_code("public class A { int x; }"))

    assert block["text"] == "public class A {\n    int x;\n}"


@pytest.mark.parametrize("text", ["", "   ", "\t\t"], ids=["empty", "spaces", "tabs"])
def test_an_empty_code_block_is_still_delivered_as_a_code_block(text) -> None:
    block = _element_to_block(_code(text))

    assert (block["type"], block["text"]) == ("code", "")


def test_an_empty_code_region_with_an_area_is_reported() -> None:
    element = _with_region(_code(""))

    observations, obligations = _derive_processing_needs([element])

    assert [item.kind for item in observations] == [
        "code-requires-processing",
        CODE_CONTENT_MISSING_KIND,
    ]
    assert obligations == []


def test_the_observation_carries_the_element_and_its_page() -> None:
    element = _with_region(_code(None))

    observation = build_code_content_missing_observation(element)

    assert observation.target_ids == [element.id]
    assert observation.severity == "warning"
    assert observation.evidence["page_number"] == 1
    assert observation.evidence["text_length"] == 0


def test_a_code_block_with_text_is_not_reported() -> None:
    element = _with_region(_code("x = 1"))

    observations, _ = _derive_processing_needs([element])

    assert [item.kind for item in observations] == ["code-requires-processing"]


def test_a_whitespace_only_block_counts_as_missing_text() -> None:
    assert code_region_without_text(_with_region(_code("  \n\t")))


def test_an_empty_code_block_without_a_region_is_not_reported() -> None:
    """No area, no evidence that content was lost."""
    assert not code_region_without_text(_code(""))


@pytest.mark.parametrize(
    "box", [{"right": 10.0}, {"bottom": 20.0}], ids=["zero-width", "zero-height"]
)
def test_an_empty_code_region_without_area_is_not_reported(box) -> None:
    assert not code_region_without_text(_with_region(_code(""), **box))


def test_another_element_type_is_not_reported() -> None:
    picture = build_element("p1", "picture", text="")

    assert not code_region_without_text(_with_region(picture))
