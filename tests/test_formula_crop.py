"""The crop a formula is recognized from, observed at the Toolbox's HTTP contract.

``_formula_recognition_crop`` is the core's policy around the render: a saved
``region_crop`` is reused, a formula without a page or a usable box is not
rendered (never the whole page), a source ``pdf.render@2`` cannot open is
refused before any request, and a failed render leaves the formula without a
crop instead of failing the job. The render itself (200 dpi, the box as the
clip, a sliver is no crop) is what the request and the answer show, whichever
module sends them.
"""

from __future__ import annotations

import hashlib
import math
from pathlib import Path

import fitz
import pytest
from loguru import logger

from acessilia_core.manifest.models import BoundingBox, ManifestElement, Provenance
from acessilia_core.pipeline.enrichment import formulas as formula_stage
from acessilia_sdk.toolbox.errors import (
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
)
from tests.core_config_support import toolbox_config
from tests.pddl_support import build_element

UNKNOWN_SOURCE = "sha256:" + "0" * 64


@pytest.fixture
def pdf(tmp_path: Path) -> Path:
    path = tmp_path / "doc.pdf"
    document = fitz.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((20, 50), "E = mc2", fontsize=24)
    document.save(path)
    document.close()
    return path


def _formula(
    *, page_number: int = 1, box=(10, 20, 110, 70), origin: str = "TOPLEFT"
) -> ManifestElement:
    element = build_element("formula-0", "formula")
    bbox = None
    if box is not None:
        left, top, right, bottom = box
        bbox = BoundingBox(left=left, top=top, right=right, bottom=bottom, coord_origin=origin)
    element.provenance = [Provenance(page_number=page_number, bbox=bbox)]
    return element


def test_the_box_is_rendered_at_200_dpi(fake_toolbox_render, pdf) -> None:
    crop, page_number = formula_stage._formula_recognition_crop(
        pdf, _formula(), media_type="application/pdf",
        toolbox=toolbox_config(),
    )

    assert page_number == 1
    assert crop is not None and crop.image is not None
    assert crop.image.startswith(b"\x89PNG")
    assert crop.artifact_id is not None
    assert fake_toolbox_render.parameters == [
        {
            "page_number": 1,
            "dpi": 200,
            "raw_clip": {
                "left": 10.0,
                "top": 20.0,
                "right": 110.0,
                "bottom": 70.0,
                "coord_origin": "TOPLEFT",
            },
            "clip_min_side": 4.0,
            "clip_policy": "best_effort",
        }
    ]
    assert fake_toolbox_render.requests[-1]["media_type"] == "application/pdf"


def test_a_bottom_left_box_is_sent_with_its_origin(fake_toolbox_render, pdf) -> None:
    crop, _ = formula_stage._formula_recognition_crop(pdf, _formula(box=(10, 822, 110, 772), origin="BOTTOMLEFT"), toolbox=toolbox_config())

    assert crop is not None and crop.image is not None
    assert (
        fake_toolbox_render.parameters[-1]["raw_clip"]["coord_origin"] == "BOTTOMLEFT"
    )


def test_a_stored_source_is_referenced_instead_of_uploaded(fake_toolbox_render, pdf) -> None:
    stored = "sha256:" + hashlib.sha256(pdf.read_bytes()).hexdigest()
    fake_toolbox_render.sources[stored] = (pdf.read_bytes(), "application/pdf")

    crop, _ = formula_stage._formula_recognition_crop(pdf, _formula(), artifact_id=stored, toolbox=toolbox_config())

    assert crop is not None and crop.image is not None
    assert [request["artifact_id"] for request in fake_toolbox_render.requests] == [stored]


def test_a_source_the_toolbox_lost_is_sent_again(fake_toolbox_render, pdf) -> None:
    """The fake records only the requests it serves: the resent file is the one."""
    crop, _ = formula_stage._formula_recognition_crop(pdf, _formula(), artifact_id=UNKNOWN_SOURCE, toolbox=toolbox_config())

    assert crop is not None and crop.image is not None
    assert [request["artifact_id"] for request in fake_toolbox_render.requests] == [None]


def test_a_saved_region_crop_is_reused_without_a_render(fake_toolbox_render, pdf, tmp_path) -> None:
    saved = tmp_path / "crop.png"
    saved.write_bytes(b"saved-crop")
    element = _formula()
    element.metadata["region_crop"] = str(saved)

    crop, page = formula_stage._formula_recognition_crop(pdf, element, toolbox=toolbox_config())
    assert (crop.image, crop.artifact_id, page) == (b"saved-crop", None, 1)
    assert fake_toolbox_render.requests == []


def test_an_unreadable_saved_crop_falls_back_to_the_render(fake_toolbox_render, pdf, tmp_path) -> None:
    element = _formula()
    element.metadata["region_crop"] = str(tmp_path / "missing.png")

    crop, page_number = formula_stage._formula_recognition_crop(pdf, element, toolbox=toolbox_config())

    assert crop is not None and crop.image is not None and page_number == 1
    assert len(fake_toolbox_render.requests) == 1


def test_a_formula_without_a_page_is_not_rendered(fake_toolbox_render, pdf) -> None:
    element = build_element("formula-0", "formula")
    element.page_number = None

    assert formula_stage._formula_recognition_crop(pdf, element, toolbox=toolbox_config()) == (
        None,
        0,
    )
    assert fake_toolbox_render.requests == []


@pytest.mark.parametrize("box", [None, (math.nan, 20, 110, 70), (10, math.inf, 110, 70)])
def test_a_formula_without_a_usable_box_is_not_rendered(fake_toolbox_render, pdf, box) -> None:
    """Never the whole page: a recognizer would invent a formula from prose."""
    assert formula_stage._formula_recognition_crop(pdf, _formula(box=box), toolbox=toolbox_config()) == (None, 1)
    assert fake_toolbox_render.requests == []


@pytest.mark.parametrize("box", [None, (math.nan, 20, 110, 70)])
@pytest.mark.parametrize(
    ("name", "media_type"), [("doc.docx", None), ("scan.gif", None), ("doc.pdf", "image/png")]
)
def test_an_unusable_box_is_silent_whatever_the_source(
    fake_toolbox_render, tmp_path, pdf, box, name, media_type
) -> None:
    """The box is checked before the source: no request and no warning (as on develop)."""
    source = tmp_path / name
    source.write_bytes(pdf.read_bytes())
    messages: list[str] = []
    sink = logger.add(messages.append, level="WARNING", format="{message}")
    try:
        result = formula_stage._formula_recognition_crop(source, _formula(box=box), media_type=media_type, toolbox=toolbox_config())
    finally:
        logger.remove(sink)

    assert result == (None, 1)
    assert fake_toolbox_render.requests == []
    assert messages == []


def test_a_sliver_of_a_region_is_expanded_to_the_minimum_side(
    fake_toolbox_render, pdf
) -> None:
    """``clip_min_side`` is the Toolbox's: it grows the region, it does not drop it (#1131)."""
    crop, _ = formula_stage._formula_recognition_crop(
        pdf, _formula(box=(10, 20, 12, 70)), toolbox=toolbox_config()
    )

    assert crop is not None and crop.clip is not None
    left, top, right, bottom = crop.clip
    assert right - left >= 4.0
    assert len(fake_toolbox_render.requests) == 1
    assert fake_toolbox_render.parameters[-1]["clip_min_side"] == 4.0


def test_a_page_thinner_than_the_minimum_leaves_no_crop(fake_toolbox_render, tmp_path) -> None:
    """A page the minimum cannot fit is the one region the crop still refuses."""
    source = tmp_path / "thin.pdf"
    document = fitz.open()
    page = document.new_page(width=2, height=842)
    page.insert_text((0, 50), "|", fontsize=8)
    document.save(source)
    document.close()

    crop, page_number = formula_stage._formula_recognition_crop(
        source, _formula(box=(0, 20, 2, 70)), toolbox=toolbox_config()
    )

    assert (crop, page_number) == (None, 1)
    assert len(fake_toolbox_render.requests) == 1


def test_a_refused_render_leaves_the_formula_without_a_crop(fake_toolbox_render, pdf) -> None:
    """A box outside the page: the Toolbox refuses it, the job goes on."""
    element = _formula(box=(700, 900, 800, 950))

    assert formula_stage._formula_recognition_crop(pdf, element, toolbox=toolbox_config()) == (None, 1)
    assert len(fake_toolbox_render.requests) == 1


@pytest.mark.parametrize(
    "error",
    [ToolboxOperationCancelled("cancelled"), ToolboxProviderOutputInvalid("bad schema")],
    ids=["cancelled", "invalid-output"],
)
def test_a_cancelled_or_invalid_crop_escapes_instead_of_a_silent_degrade(
    monkeypatch, pdf, error
) -> None:
    # RV-08: unlike a refused box or any other render failure above and
    # below (both leave the formula without a crop), a cancellation (#1080,
    # terminal) or a contract violation on the render (ADR-0040) must not be
    # swallowed into a silent "no crop": it propagates instead.
    def raising(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(formula_stage, "_toolbox_formula_crop", raising)

    with pytest.raises(type(error)):
        formula_stage._formula_recognition_crop(pdf, _formula(), toolbox=toolbox_config())


def test_a_failed_render_is_logged(fake_toolbox_render, pdf) -> None:
    messages: list[str] = []
    sink = logger.add(messages.append, level="WARNING", format="{message}")
    try:
        formula_stage._formula_recognition_crop(pdf, _formula(box=(700, 900, 800, 950)), toolbox=toolbox_config())
    finally:
        logger.remove(sink)

    assert any(message.startswith("Formula crop failed for formula-0") for message in messages)


@pytest.mark.parametrize(
    ("name", "media_type"),
    [("doc.pdf", "image/png"), ("scan.gif", "image/gif"), ("doc.docx", None)],
)
def test_a_source_the_render_cannot_open_is_refused_before_any_request(
    fake_toolbox_render, tmp_path, pdf, name, media_type
) -> None:
    source = tmp_path / name
    source.write_bytes(pdf.read_bytes())

    assert formula_stage._formula_recognition_crop(source, _formula(), media_type=media_type, toolbox=toolbox_config()) == (None, 1)
    assert fake_toolbox_render.requests == []
