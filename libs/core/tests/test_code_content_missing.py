"""A code region with an area but no text is observed as possibly lost (#998).

Since #993 an empty code block no longer fails the job, and the payload still
delivers it. But missing text may also mean the extractor lost the code
example, so the manifest records the evidence -- a code-labelled region with a
positive area and no recovered text -- as a ``code-content-missing``
observation. A later OCR or vision recovery can act on it under the quality
policy; nothing here turns the block into a critical error.
"""

from __future__ import annotations

import pytest
from pddl_support import build_element

from acessilia_core.manifest.builder import _derive_processing_needs
from acessilia_core.manifest.models import BoundingBox, ManifestElement, Provenance

BOX = BoundingBox(left=10.0, top=20.0, right=110.0, bottom=60.0)


def _code(
    text: str | None,
    *,
    provenance: list[Provenance] | None = None,
) -> ManifestElement:
    return ManifestElement(
        id="element-c1",
        type="code",
        raw_label="code",
        reading_order=1,
        hierarchy_level=1,
        text=text,
        page_number=1,
        provenance=provenance if provenance is not None else [],
    )


def _missing_content_observations(element: ManifestElement):
    observations, _ = _derive_processing_needs([element])
    return [item for item in observations if item.kind == "code-content-missing"]


@pytest.mark.parametrize("text", ["", "  \n\t"], ids=["empty", "whitespace-only"])
def test_a_code_region_with_an_area_and_no_text_is_observed(text: str) -> None:
    element = _code(text, provenance=[Provenance(page_number=2, bbox=BOX)])

    [observation] = _missing_content_observations(element)

    assert observation.severity == "warning"
    assert observation.target_ids == ["element-c1"]
    assert observation.evidence["page_number"] == 2
    assert observation.evidence["bbox"] == BOX.model_dump(mode="json")


def test_a_code_block_with_text_is_not_observed_as_missing() -> None:
    element = _code("public class A { int x; }", provenance=[Provenance(page_number=1, bbox=BOX)])

    assert _missing_content_observations(element) == []


@pytest.mark.parametrize(
    "provenance",
    [
        [],
        [Provenance(page_number=1)],
        [Provenance(page_number=1, bbox=BoundingBox(left=5.0, top=5.0, right=5.0, bottom=9.0))],
    ],
    ids=["no-provenance", "no-bbox", "zero-width"],
)
def test_a_code_block_without_an_area_is_not_observed_as_missing(
    provenance: list[Provenance],
) -> None:
    element = _code("", provenance=provenance)

    assert _missing_content_observations(element) == []


def test_a_code_block_with_no_text_still_keeps_the_requires_processing_observation() -> None:
    element = _code("", provenance=[Provenance(page_number=1, bbox=BOX)])

    observations, obligations = _derive_processing_needs([element])

    assert [item.kind for item in observations] == [
        "code-requires-processing",
        "code-content-missing",
    ]
    assert obligations == []


def test_a_code_block_without_geometry_still_gets_the_requires_processing_observation() -> None:
    element = build_element("c1", "code", text="")

    observations, _ = _derive_processing_needs([element])

    assert [item.kind for item in observations] == ["code-requires-processing"]
