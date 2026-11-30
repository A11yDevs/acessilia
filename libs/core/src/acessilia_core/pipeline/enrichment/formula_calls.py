"""The optional Toolbox calls the formula steps will make for one document (#859).

The availability gate reports a missing optional capability only when the
document makes the call. The formula stages own that decision here, so the
gate and the steps share it:

- :func:`formula_recognition_calls` answers for ``formula-recognizer``
  (``math.recognize`` and ``pdf.render``);
- :func:`formula_regions_need_render` answers for
  ``formula-region-classifier`` (``pdf.render``).

Both mirror ``_formula_recognition_crop``: a readable saved ``region_crop``
is reused, a page below 1 has nothing to crop, and an unreadable saved crop
falls through to a render.
"""

from __future__ import annotations

from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.enrichment.common import (
    element_crop_page,
    saved_crop_is_readable,
)
from acessilia_core.pipeline.enrichment.formulas import (
    formulas_needing_classification,
    formulas_needing_recognition,
)


def formula_crop_plan(element: ManifestElement) -> tuple[bool, bool]:
    """``(will recognize, will render)`` for one formula's crop step."""
    if saved_crop_is_readable(element):
        return True, False
    if element_crop_page(element, element.page_number) >= 1:
        return True, True
    return False, False


def formula_recognition_calls(manifest: ProcessingManifest) -> tuple[bool, bool]:
    """``(will recognize, will render)`` for the formulas needing a reading.

    A formula without a page and without a readable saved crop is left
    ``no_page`` by the step, so it makes neither call."""
    recognize = render = False
    for element in formulas_needing_recognition(manifest):
        element_recognize, element_render = formula_crop_plan(element)
        recognize |= element_recognize
        render |= element_render
    return recognize, render


def formula_regions_need_render(manifest: ProcessingManifest) -> bool:
    """Whether the region classification will crop at least one region."""
    return any(
        formula_crop_plan(element)[1]
        for element in formulas_needing_classification(manifest)
    )


__all__ = [
    "formula_crop_plan",
    "formula_recognition_calls",
    "formula_regions_need_render",
]
