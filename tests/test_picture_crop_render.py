"""A large standalone picture is cropped within the Toolbox's render limit.

The picture crop used to be rendered at 160 dpi without a ``max_side``. A
standalone image becomes a page sized in pixels, so a 4087x3072 photo asked
for ~54 MP, over the Toolbox's 20 MP limit: the crop failed, the picture was
left undescribed and a job whose only obligation was ``describe-image``
ended in error.
"""

from __future__ import annotations

import io
from pathlib import Path

import pymupdf
from PIL import Image

from acessilia_core.manifest.models import BoundingBox, ManifestElement, Provenance
from acessilia_core.pipeline.enrichment.common import (
    _IMAGE_SOURCE_MAX_SIDE,
    _PICTURE_MAX_SIDE,
    _extract_picture_bytes,
)
from acessilia_core.pipeline.enrichment.tables import _TABLE_MAX_SIDE
from tests.core_config_support import toolbox_config


def _picture(width: int, height: int) -> ManifestElement:
    return ManifestElement(
        id="pic-1",
        type="picture",
        raw_label="picture",
        reading_order=1,
        hierarchy_level=1,
        page_number=1,
        provenance=[
            Provenance(
                page_number=1,
                bbox=BoundingBox(
                    left=0,
                    top=height,
                    right=width,
                    bottom=0,
                    coord_origin="BOTTOMLEFT",
                ),
            )
        ],
    )


def _slides(tmp_path: Path) -> Path:
    source = tmp_path / "slides.pdf"
    with pymupdf.open() as document:
        document.new_page(width=1920, height=1080)
        document.save(source)
    return source


def test_a_large_standalone_image_is_rendered_below_the_pixel_limit(
    fake_toolbox_render, tmp_path
):
    width, height = 4087, 3072
    source = tmp_path / "photo.jpg"
    Image.new("RGB", (width, height), "white").save(source, "JPEG")

    image, page = _extract_picture_bytes(
        source, _picture(width, height), 1, media_type="image/jpeg",
        toolbox=toolbox_config(),
    )

    assert page == 1
    assert image is not None
    assert image.startswith(b"\x89PNG")
    assert fake_toolbox_render.parameters[-1]["max_side"] == _IMAGE_SOURCE_MAX_SIDE == 2000

    with Image.open(io.BytesIO(image)) as rendered:
        longest_side = max(rendered.size)
    assert longest_side <= _IMAGE_SOURCE_MAX_SIDE
    # The renderer scales the crop to the bound and rounds the other side.
    assert longest_side >= _IMAGE_SOURCE_MAX_SIDE - 1


def test_a_large_picture_of_a_document_is_rendered_smaller(fake_toolbox_render, tmp_path):
    source = _slides(tmp_path)

    image, page = _extract_picture_bytes(
        source, _picture(1920, 1080), 1, media_type="application/pdf",
        toolbox=toolbox_config(),
    )

    assert page == 1
    assert image is not None
    assert fake_toolbox_render.parameters[-1]["max_side"] == _PICTURE_MAX_SIDE == 1280
    with Image.open(io.BytesIO(image)) as rendered:
        assert _PICTURE_MAX_SIDE - 1 <= max(rendered.size) <= _PICTURE_MAX_SIDE


def test_a_table_crop_keeps_the_size_its_small_text_needs(fake_toolbox_render, tmp_path):
    # A document, whose pictures get the smaller bound: only ``max_side`` gives 2000.
    _extract_picture_bytes(
        _slides(tmp_path), _picture(1920, 1080), 1, media_type="application/pdf",
        toolbox=toolbox_config(), max_side=_TABLE_MAX_SIDE,
    )

    assert fake_toolbox_render.parameters[-1]["max_side"] == _TABLE_MAX_SIDE == 2000


def test_the_file_name_tells_an_image_source_without_a_media_type(
    fake_toolbox_render, tmp_path
):
    source = tmp_path / "photo.jpg"
    Image.new("RGB", (4087, 3072), "white").save(source, "JPEG")

    _extract_picture_bytes(source, _picture(4087, 3072), 1, toolbox=toolbox_config())

    assert fake_toolbox_render.parameters[-1]["max_side"] == _IMAGE_SOURCE_MAX_SIDE
