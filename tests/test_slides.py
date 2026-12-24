"""A presentation is structured slide by slide (acessilia_core.manifest.slides).

Every user-visible heading is resolved through acessilia_core.i18n.t, so the
assertions hold under any supported server locale.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime

import pytest

from acessilia_core.agents.model_calls import current_model_calls
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    MSG_SLIDE_HEADING,
    MSG_SLIDE_HEADING_WITH_TITLE,
)
from acessilia_core.manifest.builder import build_processing_manifest
from acessilia_core.manifest.contracts import CorePlanningManifest, start_in_contract
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.manifest.slides import is_slide_heading
from acessilia_core.manifest.toolbox_extractor import ToolboxExtraction
from acessilia_core.pipeline import preflight as pipeline_preflight
from acessilia_core.pipeline.checkpointing import checkpoint_manifest, manifest_payload
from acessilia_core.pipeline.enrichment import pictures as picture_stage
from acessilia_core.pipeline.handlers import tables as _table_method
from acessilia_core.ports import RunPorts
from tests.core_config_support import (
    core_config,
    fusion_config,
    model_config,
    paths_config,
    toolbox_config,
    vision_config,
)

NOW = datetime(2026, 10, 23, tzinfo=UTC)
WIDTH, HEIGHT = 960, 540


def _element(element_id, kind, page, order, box, text=None, level=0):
    left, top, right, bottom = box
    return {
        "id": element_id,
        "type": kind,
        "raw_label": kind,
        "reading_order": order,
        "hierarchy_level": level,
        "text": text,
        "page_number": page,
        "provenance": [
            {
                "page_number": page,
                "bbox": {
                    "left": left, "top": top, "right": right, "bottom": bottom,
                    "coord_origin": "TOPLEFT",
                },
            }
        ],
    }


def _deck() -> ToolboxExtraction:
    """Three slides: a titled text slide, a slide with a small picture, and a
    slide that is mostly one picture and has no title."""
    elements = [
        _element("e-1", "title", 1, 1, (60, 40, 900, 100), "Introduction", level=1),
        _element("e-2", "paragraph", 1, 2, (60, 140, 900, 200), "Course goals."),
        _element("e-3", "heading", 2, 3, (60, 40, 900, 100), "Results", level=1),
        _element("e-4", "heading", 2, 4, (60, 120, 900, 160), "Details", level=2),
        _element("e-5", "paragraph", 2, 5, (60, 180, 900, 240), "Growth of 10%."),
        _element("e-6", "picture", 2, 6, (700, 300, 900, 500)),
        _element("e-7", "picture", 3, 7, (60, 40, 900, 480)),
        _element("e-8", "paragraph", 3, 8, (60, 490, 300, 520), "Source: IBGE"),
    ]
    pages = [
        {
            "page_number": number,
            "width": WIDTH,
            "height": HEIGHT,
            "element_ids": [e["id"] for e in elements if e["page_number"] == number],
        }
        for number in (1, 2, 3)
    ]
    return ToolboxExtraction(
        document={
            "status": "succeeded",
            "provider": "docling",
            "document": {
                "elements": elements,
                "pages": pages,
                "title": "Deck",
                "summary": {
                    "page_count": 3,
                    "element_count": len(elements),
                    "observation_count": 0,
                    "obligation_count": 0,
                },
            },
            "provenance": {},
        },
        started_at=NOW,
        completed_at=NOW,
        duration_ms=1,
        version="test",
        configuration={"toolbox_provider": "docling"},
    )


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "lecture.pdf"
    path.write_bytes(b"%PDF-1.4 deck")
    return path


def _build(source, *, presentation=True):
    return build_processing_manifest(
        source, _deck(), refine_reading_order=True, presentation=presentation
    )


def _build_edited(source, extraction, **options):
    """Build an extraction whose elements or pages a test changed."""
    document = extraction.document["document"]
    document["summary"].update(
        page_count=len(document["pages"]), element_count=len(document["elements"])
    )
    return build_processing_manifest(
        source, extraction, refine_reading_order=True, presentation=True, **options
    )


def _headings(manifest):
    return [
        (element.hierarchy_level, element.text, element.page_number)
        for element in sorted(manifest.elements, key=lambda item: item.reading_order)
        if element.type in {"title", "heading"}
    ]


def test_each_slide_opens_with_its_position_and_title(source):
    manifest = _build(source)

    assert _headings(manifest) == [
        # One H1 for the deck: its first slide title.
        (1, "Introduction", 1),
        (2, t(MSG_SLIDE_HEADING_WITH_TITLE).format(number=1, total=3, title="Introduction"), 1),
        (2, t(MSG_SLIDE_HEADING_WITH_TITLE).format(number=2, total=3, title="Results"), 2),
        # The slide's other headings move under its own.
        (3, "Details", 2),
        (2, t(MSG_SLIDE_HEADING).format(number=3, total=3), 3),
    ]
    # The headings already form a valid hierarchy: nothing to repair.
    assert not [o for o in manifest.obligations if o.kind == "repair-heading-hierarchy"]


def test_reading_order_never_crosses_a_slide(source):
    manifest = _build(source)

    ordered = sorted(manifest.elements, key=lambda item: item.reading_order)
    pages = [element.page_number for element in ordered]
    assert pages == sorted(pages)
    assert [element.reading_order for element in ordered] == list(range(1, len(ordered) + 1))
    # Every element, the synthetic ones included, is listed by its page.
    for page in manifest.pages:
        assert page.element_ids == [e.id for e in ordered if e.page_number == page.page_number]


def test_a_mostly_visual_slide_becomes_one_picture_of_the_whole_slide(source):
    manifest = _build(source)

    slide = [e for e in manifest.elements if e.page_number == 3]
    heading, picture = slide
    assert heading.type == "heading"
    assert picture.type == "picture" and picture.metadata["slide_visual"] is True
    # No box: the whole page is rendered for the vision model.
    assert picture.provenance == []
    assert picture.metadata["replaced_element_ids"] == ["e-7", "e-8"]
    # The description replaces the extracted text, which is kept as evidence.
    assert not any(e.text == "Source: IBGE" for e in manifest.elements)
    assert picture.metadata["replaced_text"] == "Source: IBGE"
    [describe] = [o for o in manifest.obligations if o.target_ids == [picture.id]]
    assert describe.kind == "describe-image"


def test_a_slide_with_a_small_picture_keeps_its_content(source):
    manifest = _build(source)

    texts = [e.text for e in manifest.elements if e.page_number == 2]
    assert "Growth of 10%." in texts
    assert any(e.id == "e-6" and e.type == "picture" for e in manifest.elements)


@pytest.mark.parametrize(
    "beside",
    [
        _element("e-9", "list_item", 3, 9, (620, 60, 900, 200), "First point."),
        _element("e-9", "table", 3, 9, (620, 60, 900, 300), "A | B"),
    ],
    ids=["bullets", "table"],
)
def test_a_slide_with_text_beside_its_picture_keeps_its_content(source, beside):
    extraction = _deck()
    document = extraction.document["document"]
    # The picture alone covers 0.6 of the slide: only the text beside it keeps
    # the slide as text.
    document["elements"][6]["provenance"][0]["bbox"].update(
        left=0, top=0, right=WIDTH * 0.6, bottom=HEIGHT
    )
    control = _build_edited(source, copy.deepcopy(extraction))
    assert any(e.metadata.get("slide_visual") for e in control.elements)
    document["elements"].append(beside)
    document["pages"][2]["element_ids"].append("e-9")

    manifest = _build_edited(source, extraction)

    assert not any(e.metadata.get("slide_visual") for e in manifest.elements)
    assert any(e.id == "e-9" for e in manifest.elements)


def test_a_background_picture_does_not_turn_a_text_slide_into_a_picture(source):
    extraction = _deck()
    document = extraction.document["document"]
    document["elements"].append(_element("e-9", "picture", 1, 9, (0, 0, WIDTH, HEIGHT)))
    document["pages"][0]["element_ids"].append("e-9")

    manifest = _build_edited(source, extraction)

    assert "Course goals." in [e.text for e in manifest.elements if e.page_number == 1]
    assert not any(
        e.metadata.get("slide_visual") for e in manifest.elements if e.page_number == 1
    )


def test_overlapping_pictures_are_counted_once(source):
    """Two pictures of 0.3 of the slide that mostly overlap cover less than half."""
    extraction = _deck()
    document = extraction.document["document"]
    document["elements"][6]["provenance"][0]["bbox"].update(
        left=0, top=0, right=WIDTH * 0.6, bottom=HEIGHT * 0.5
    )
    document["elements"].append(
        _element("e-9", "picture", 3, 9, (WIDTH * 0.1, 0, WIDTH * 0.7, HEIGHT * 0.5))
    )
    document["pages"][2]["element_ids"].append("e-9")

    manifest = _build_edited(source, extraction)

    assert not any(e.metadata.get("slide_visual") for e in manifest.elements)


def test_a_slide_nothing_was_extracted_from_is_still_described(source):
    extraction = _deck()
    document = extraction.document["document"]
    document["pages"].append(
        {"page_number": 4, "width": WIDTH, "height": HEIGHT, "element_ids": []}
    )

    manifest = _build_edited(source, extraction)

    heading, picture = [e for e in manifest.elements if e.page_number == 4]
    assert heading.text == t(MSG_SLIDE_HEADING).format(number=4, total=4)
    assert picture.type == "picture" and picture.metadata["slide_visual"] is True
    [describe] = [o for o in manifest.obligations if o.target_ids == [picture.id]]
    assert describe.kind == "describe-image"


def test_the_deck_title_comes_from_the_first_slide_only(source):
    extraction = _deck()
    elements = extraction.document["document"]["elements"]
    elements[0]["type"] = elements[0]["raw_label"] = "paragraph"

    manifest = _build_edited(source, extraction)

    assert _headings(manifest)[0] == (1, "lecture", 1)


@pytest.mark.parametrize("value", ["0", "-0.1", "1.5"])
def test_a_slide_visual_coverage_out_of_range_is_refused_at_startup(monkeypatch, value):
    from backend.config.settings import Settings

    monkeypatch.setenv("SLIDE_VISUAL_COVERAGE", value)
    with pytest.raises(ValueError, match="SLIDE_VISUAL_COVERAGE"):
        Settings()


@pytest.mark.parametrize(
    "heading",
    ["1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18", "https://physics.nist.gov/cuu"],
    ids=["column-numbers", "url"],
)
def test_a_heading_that_does_not_read_as_a_title_is_not_the_slide_title(source, heading):
    """006.pdf: a periodic table's column numbers and a URL were labelled headings."""
    extraction = _deck()
    elements = extraction.document["document"]["elements"]
    elements[2]["text"] = heading

    manifest = build_processing_manifest(
        source, extraction, refine_reading_order=True, presentation=True
    )

    slide_two = [h for h in _headings(manifest) if h[2] == 2]
    # The next heading that reads as a title is the slide title instead.
    assert slide_two[0] == (
        2, t(MSG_SLIDE_HEADING_WITH_TITLE).format(number=2, total=3, title="Details"), 2
    )


def test_a_deck_without_titles_is_named_after_the_file(source):
    extraction = _deck()
    for element in extraction.document["document"]["elements"]:
        if element["type"] in {"title", "heading"}:
            element["type"] = element["raw_label"] = "paragraph"

    manifest = build_processing_manifest(
        source, extraction, refine_reading_order=True, presentation=True
    )

    assert _headings(manifest)[0] == (1, "lecture", 1)


def test_a_document_is_not_restructured(source):
    manifest = _build(source, presentation=False)

    assert not any(e.metadata.get("slide_role") for e in manifest.elements)
    assert len(manifest.elements) == 8


# ── The pipeline around the slide structure ─────────────────────────────


def test_a_presentation_is_not_fused_with_a_second_provider(monkeypatch):
    from unittest.mock import AsyncMock

    from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
    from acessilia_sdk.toolbox.clients import ToolboxStructureClient
    from tests.test_toolbox_manifest_extractor import (
        FIXTURE_PDF,
        SAMPLE_TOOLBOX_RESPONSE,
    )

    client = AsyncMock(spec=ToolboxStructureClient)
    client.provider = "docling"
    client.base_url = "http://localhost:8002"
    client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)

    def no_secondary(*_args, **_kwargs):
        pytest.fail("the secondary provider was called for a presentation")

    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client", no_secondary
    )

    result = ToolboxManifestExtractor(client=client).extract(
        FIXTURE_PDF, dual_fusion=False,
        fusion=fusion_config(mode="dual"),
        toolbox=toolbox_config(use_artifact_store=False),
        paths=paths_config(), operations=None
    )

    assert "fusion_evidence" not in result.document


@pytest.mark.asyncio
async def test_a_whole_slide_is_described_with_the_page_prompt(source, monkeypatch):
    from acessilia_core.agents.output_schemas import VisionOutput

    manifest = _build(source)
    classifications = {}

    class Vision:
        def __init__(self, **_kwargs):
            pass

        async def describe_region(self, *, classification, page_num, **_kwargs):
            classifications[page_num] = classification
            return VisionOutput(
                kind="description", description="A bar chart.",
                language="pt-BR", confidence=0.9,
            )

    monkeypatch.setattr(picture_stage, "VisionAgent", Vision)
    monkeypatch.setattr(picture_stage, "_extract_picture_bytes", lambda _s, element, page, *_a, **_k: (b"png", page))

    await picture_stage._enrich_picture_descriptions(manifest, source, mode="medio", vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    # Slide 3 is one picture of the whole slide; slide 2 keeps an embedded one.
    assert classifications == {3: "full_page_image", 2: "embedded_image"}


@pytest.mark.asyncio
async def test_media_inspection_decides_the_structure_before_extraction(
    source, monkeypatch, tmp_path
):
    from types import SimpleNamespace

    from acessilia_core.pipeline.canonical_builder import build_canonical_document
    from acessilia_core.pipeline.handlers import pictures as picture_method
    from docstruct.validation import validate_canonical_document
    from tests.pddl_support import build_orchestrator

    calls = []

    async def inspect(_path, *, toolbox):
        calls.append("media.inspect")
        return {"document_genre": "presentation", "genre_signals": ["creator:PowerPoint"]}

    def process(path, **kwargs):
        calls.append(("extract", kwargs.get("presentation")))
        manifest = _build(path, presentation=kwargs["presentation"])
        for element in manifest.elements:
            if element.type == "picture":
                element.text = "A bar chart of the growth per year."
                element.metadata["vision_description_complete"] = True
        return manifest

    async def noop(*_args, **_kwargs):
        return None

    orchestrator = build_orchestrator(max_replans=0)
    orchestrator.information_structural = SimpleNamespace(process=process)
    monkeypatch.setattr(pipeline_preflight, "inspect_source_media", inspect)
    monkeypatch.setattr(picture_method, "_enrich_picture_descriptions", noop)
    monkeypatch.setattr(_table_method, "_enrich_table_structures", noop)

    payload = await orchestrator.execute(source, tmp_path, structured_output=True, config=core_config(), model_calls=current_model_calls(), ports=RunPorts.none())

    assert calls == ["media.inspect", ("extract", True)]
    assert payload["canonical_metadata"]["pddl_media_inspection"] == {
        "status": "toolbox",
        "error": None,
        "document_genre": "presentation",
        "genre_signals": ["creator:PowerPoint"],
    }
    texts = [
        block.get("text")
        for page in payload["pages"]
        for block in page["blocks"]
        if block["type"] == "heading"
    ]
    assert t(MSG_SLIDE_HEADING_WITH_TITLE).format(number=2, total=3, title="Results") in texts
    canonical = build_canonical_document(payload, toolbox=toolbox_config())
    # One H1, then H2 per slide: the canonical document is valid.
    assert not validate_canonical_document(canonical)


def _with_labels(*extra):
    """The deck with ``extra`` elements added to slide 2, whose picture e-6
    spans (700, 300) to (900, 500)."""
    extraction = _deck()
    document = extraction.document["document"]
    document["elements"].extend(extra)
    document["pages"][1]["element_ids"].extend(element["id"] for element in extra)
    return extraction


def test_labels_on_a_picture_are_folded_into_it(source):
    """006.pdf slide 1: a scale diagram's labels stood as loose paragraphs."""
    extraction = _with_labels(
        _element("l-1", "paragraph", 2, 7, (720, 320, 760, 340), "1nm"),
        _element("l-2", "paragraph", 2, 8, (780, 320, 830, 340), "10nm"),
        _element("l-3", "paragraph", 2, 9, (720, 460, 880, 480), "Lithography resolution"),
    )

    manifest = _build_edited(source, extraction)

    [picture] = [e for e in manifest.elements if e.id == "e-6"]
    assert picture.metadata["figure_labels"] == ["1nm", "10nm", "Lithography resolution"]
    assert picture.metadata["figure_label_ids"] == ["l-1", "l-2", "l-3"]
    ids = {e.id for e in manifest.elements}
    assert not ids & {"l-1", "l-2", "l-3"}
    [page] = [p for p in manifest.pages if p.page_number == 2]
    assert not set(page.element_ids) & {"l-1", "l-2", "l-3"}
    assert not any(
        set(o.target_ids) & {"l-1", "l-2", "l-3"} for o in manifest.obligations
    )
    # The text beside the picture is the slide's own.
    assert "Growth of 10%." in [e.text for e in manifest.elements]


@pytest.mark.parametrize(
    "on_picture",
    [
        _element(
            "l-1", "paragraph", 2, 7, (710, 320, 890, 380),
            "The measured growth was steady across every region we surveyed.",
        ),
        _element("l-1", "formula", 2, 7, (710, 320, 890, 380), "x = y"),
        _element("l-1", "list_item", 2, 7, (710, 320, 890, 380), "First point."),
        _element("l-1", "caption", 2, 7, (710, 460, 890, 480), "Figure 3"),
        _element("l-1", "paragraph", 2, 7, (710, 320, 890, 340), "Grew 10%."),
        _element("l-1", "paragraph", 2, 7, (710, 320, 890, 340), "Source: IBGE, 2024"),
    ],
    ids=["sentence", "formula", "list-item", "caption", "short-sentence", "source-line"],
)
def test_content_on_a_picture_that_is_not_a_label_stays(source, on_picture):
    manifest = _build_edited(source, _with_labels(on_picture))

    assert any(e.id == "l-1" for e in manifest.elements)
    [picture] = [e for e in manifest.elements if e.id == "e-6"]
    assert "figure_labels" not in picture.metadata


def test_a_label_on_nested_pictures_goes_to_the_smallest(source):
    extraction = _with_labels(
        _element("p-2", "picture", 2, 7, (740, 340, 800, 400)),
        _element("l-1", "paragraph", 2, 8, (760, 360, 780, 380), "ADN"),
    )

    manifest = _build_edited(source, extraction)

    pictures = {e.id: e for e in manifest.elements if e.type == "picture"}
    assert pictures["p-2"].metadata["figure_labels"] == ["ADN"]
    assert "figure_labels" not in pictures["e-6"].metadata


def test_labels_stay_when_folding_is_off(source):
    extraction = _with_labels(
        _element("l-1", "paragraph", 2, 7, (720, 320, 760, 340), "1nm"),
    )

    manifest = _build_edited(source, extraction, slide_fold_figure_labels=False)

    assert any(e.id == "l-1" for e in manifest.elements)


def test_garbled_ocr_ending_in_a_period_is_still_a_label(source):
    """006.pdf slide 31 read "P3-" and "Sn4+" as "p3." and "4."."""
    extraction = _with_labels(
        _element("l-1", "paragraph", 2, 7, (720, 320, 760, 340), "p3."),
        _element("l-2", "paragraph", 2, 8, (780, 320, 830, 340), "4."),
    )

    manifest = _build_edited(source, extraction)

    [picture] = [e for e in manifest.elements if e.id == "e-6"]
    assert picture.metadata["figure_labels"] == ["p3.", "4."]


def test_text_on_a_background_picture_is_not_folded(source):
    extraction = _with_labels(
        # Slightly past the slide's edges, as an extractor reports a backdrop:
        # clipped to the slide, it still covers it all.
        _element("bg", "picture", 2, 7, (-10, -10, WIDTH + 10, HEIGHT + 10)),
        _element("l-1", "paragraph", 2, 8, (100, 300, 160, 320), "1nm"),
    )

    manifest = _build_edited(source, extraction)

    assert any(e.id == "l-1" for e in manifest.elements)
    [background] = [e for e in manifest.elements if e.id == "bg"]
    assert "figure_labels" not in background.metadata


def test_a_picture_without_a_box_hosts_no_label(source):
    extraction = _with_labels(
        _element("l-1", "paragraph", 2, 7, (720, 320, 760, 340), "1nm"),
    )
    [picture] = [
        e for e in extraction.document["document"]["elements"] if e["id"] == "e-6"
    ]
    picture["provenance"] = []

    manifest = _build_edited(source, extraction)

    assert any(e.id == "l-1" for e in manifest.elements)


def test_an_undescribed_picture_gives_its_labels_back_as_paragraphs(source):
    """The labels left the running text; a failed description must not drop them.

    006.pdf v5 listed them as the picture's alt text ("Aquecedor para vaporizar
    a; amostra; ..."); they go back to the slide after the picture instead.
    """
    from acessilia_core.pipeline.elements import MSG_UNDESCRIBED_PICTURE_ALT
    from acessilia_core.pipeline.payload import _manifest_pages_to_payload

    manifest = _build_edited(
        source,
        _with_labels(
            _element("l-1", "paragraph", 2, 7, (720, 320, 760, 340), "1nm"),
            _element("l-2", "paragraph", 2, 8, (780, 320, 830, 340), "10nm"),
        ),
    )

    [page] = [p for p in _manifest_pages_to_payload(manifest) if p["page_number"] == 2]
    blocks = [(b["type"], b.get("alt_text") or b.get("text")) for b in page["blocks"]]
    image = blocks.index(("image", t(MSG_UNDESCRIBED_PICTURE_ALT)))
    assert blocks[image + 1 : image + 3] == [("paragraph", "1nm"), ("paragraph", "10nm")]

    [picture] = [e for e in manifest.elements if e.id == "e-6"]
    picture.text = "A scale from 1nm to 10nm."
    picture.metadata["vision_description_complete"] = True
    [page] = [p for p in _manifest_pages_to_payload(manifest) if p["page_number"] == 2]
    texts = [b.get("alt_text") or b.get("text") for b in page["blocks"]]
    assert "A scale from 1nm to 10nm." in texts and "1nm" not in texts


@pytest.mark.asyncio
async def test_a_failed_description_gives_the_labels_back_past_the_extractor_alt(
    source, monkeypatch
):
    """A failed vision call leaves the extractor's alt in place; it carries no labels."""
    from acessilia_core.pipeline.enrichment.pictures import _enrich_picture_descriptions
    from acessilia_core.pipeline.payload import _manifest_pages_to_payload

    class FailingVision:
        def __init__(self, mode: str, *, region_cache, toolbox, models) -> None:
            pass

        async def describe_region(self, *, errors=None, **kwargs):
            return None

    monkeypatch.setattr("acessilia_core.pipeline.enrichment.pictures.VisionAgent", FailingVision)
    monkeypatch.setattr(
        "acessilia_core.pipeline.enrichment.pictures._extract_picture_bytes",
        lambda *_args, **_kwargs: (b"image-bytes", 2),
    )
    extraction = _with_labels(
        _element("l-1", "paragraph", 2, 7, (720, 320, 760, 340), "1nm"),
        _element("l-2", "paragraph", 2, 8, (780, 320, 830, 340), "10nm"),
    )
    [extracted] = [
        e for e in extraction.document["document"]["elements"] if e["id"] == "e-6"
    ]
    extracted["text"] = "Scale diagram"
    manifest = _build_edited(source, extraction)

    await _enrich_picture_descriptions(manifest, source, mode="medio", vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    [picture] = [e for e in manifest.elements if e.id == "e-6"]
    assert picture.metadata["vision_failure_reason"] == "model_failed"
    [page] = [p for p in _manifest_pages_to_payload(manifest) if p["page_number"] == 2]
    blocks = [(b["type"], b.get("alt_text") or b.get("text")) for b in page["blocks"]]
    image = blocks.index(("image", "Scale diagram"))
    assert blocks[image + 1 : image + 3] == [("paragraph", "1nm"), ("paragraph", "10nm")]


def test_an_undescribed_slide_picture_gives_back_the_text_it_replaced(source):
    """A slide read as one picture keeps its text when the picture goes undescribed."""
    from acessilia_core.pipeline.elements import MSG_UNDESCRIBED_PICTURE_ALT
    from acessilia_core.pipeline.payload import _manifest_pages_to_payload

    manifest = _build(source)
    [picture] = [e for e in manifest.elements if e.metadata.get("slide_visual")]

    [page] = [
        p for p in _manifest_pages_to_payload(manifest)
        if p["page_number"] == picture.page_number
    ]
    blocks = [(b["type"], b.get("alt_text") or b.get("text")) for b in page["blocks"]]
    image = blocks.index(("image", t(MSG_UNDESCRIBED_PICTURE_ALT)))
    assert ("paragraph", "Source: IBGE") in blocks[image + 1 :]


def _source_box(element):
    box = element.provenance[0].bbox
    return (box.left, box.top, box.right, box.bottom)


def test_a_label_beside_a_picture_grows_its_crop(source):
    """006.pdf slide 12: the nuclide notation sat beside the lamp it came with."""
    extraction = _with_labels(
        _element("l-1", "paragraph", 2, 7, (920, 360, 950, 400), "E Z"),
    )

    manifest = _build_edited(source, extraction)

    assert not any(e.id == "l-1" for e in manifest.elements)
    [picture] = [e for e in manifest.elements if e.id == "e-6"]
    assert picture.metadata["figure_labels"] == ["E Z"]
    # The crop the vision model describes now shows the notation.
    assert _source_box(picture) == (700, 300, 950, 500)


@pytest.mark.parametrize(
    "beside",
    [
        _element("l-1", "caption", 2, 7, (700, 510, 900, 530), "Figure 3"),
        _element("l-1", "paragraph", 2, 7, (700, 510, 900, 530), "Grew 10%."),
        # Within the margin, above: a heading naming the picture.
        _element("l-1", "heading", 2, 7, (700, 270, 900, 290), "Results 2024"),
    ],
    ids=["caption-under-one-picture", "sentence", "heading-above"],
)
def test_text_beside_a_picture_that_is_not_a_label_stays(source, beside):
    manifest = _build_edited(source, _with_labels(beside))

    assert any(e.id == "l-1" for e in manifest.elements)
    [picture] = [e for e in manifest.elements if e.id == "e-6"]
    assert _source_box(picture) == (700, 300, 900, 500)


def test_a_caption_across_two_pictures_merges_them(source):
    """006.pdf slide 18: the sources under four tiles were read across them."""
    extraction = _with_labels(
        _element("p-2", "picture", 2, 7, (500, 300, 680, 500)),
        _element("c-1", "caption", 2, 8, (520, 505, 880, 525), "Tabela CRC Handbook"),
        _element("c-2", "caption", 2, 9, (520, 525, 660, 535), "SBQ 2010"),
    )

    manifest = _build_edited(source, extraction)

    ids = {e.id for e in manifest.elements}
    assert "e-6" not in ids and not ids & {"c-1", "c-2"}
    [picture] = [e for e in manifest.elements if e.id == "p-2"]
    assert picture.metadata["merged_picture_ids"] == ["e-6"]
    assert picture.metadata["figure_labels"] == ["Tabela CRC Handbook", "SBQ 2010"]
    assert _source_box(picture) == (500, 300, 900, 535)


@pytest.mark.parametrize(
    "across",
    [
        _element("c-1", "paragraph", 2, 8, (520, 505, 880, 525), "Sources were checked twice."),
        # Read across stacked pictures, not side by side ones.
        _element("c-1", "caption", 2, 8, (520, 492, 880, 498), "Carbon tiles"),
    ],
    ids=["sentence", "stacked-pictures"],
)
def test_text_across_pictures_that_do_not_form_a_row_does_not_merge_them(source, across):
    extraction = _with_labels(
        (
            _element("p-2", "picture", 2, 7, (500, 300, 680, 500))
            if across["type"] == "paragraph"
            else _element("p-2", "picture", 2, 7, (700, 100, 900, 490))
        ),
        across,
    )
    if across["type"] == "caption":
        # e-6 sits right under p-2.
        [picture] = [
            e for e in extraction.document["document"]["elements"] if e["id"] == "e-6"
        ]
        picture["provenance"][0]["bbox"].update(top=500, bottom=540)

    manifest = _build_edited(source, extraction)

    ids = {e.id for e in manifest.elements}
    assert {"e-6", "p-2", "c-1"} <= ids
    assert not any(e.metadata.get("merged_picture_ids") for e in manifest.elements)


def test_a_chain_of_merges_keeps_every_picture_and_its_text(source):
    """Two caption rows: one merges p-b and e-6, the next merges p-a with the pair."""
    extraction = _with_labels(
        _element("p-a", "picture", 2, 7, (300, 300, 480, 500)),
        _element("p-b", "picture", 2, 8, (500, 300, 680, 500), "Crystal photo"),
        _element("l-1", "paragraph", 2, 9, (320, 320, 360, 340), "1nm"),
        _element("c-1", "caption", 2, 10, (510, 505, 890, 520), "Tabela CRC"),
        _element("c-2", "caption", 2, 11, (320, 525, 890, 535), "SBQ 2010"),
    )

    manifest = _build_edited(source, extraction)

    assert not {e.id for e in manifest.elements} & {"e-6", "p-b", "l-1", "c-1", "c-2"}
    [picture] = [e for e in manifest.elements if e.id == "p-a"]
    assert picture.metadata["merged_picture_ids"] == ["p-b", "e-6"]
    assert picture.metadata["figure_labels"] == ["1nm", "Crystal photo", "Tabela CRC", "SBQ 2010"]
    assert picture.metadata["figure_label_ids"] == ["l-1", "p-b", "c-1", "c-2"]
    assert _source_box(picture) == (300, 300, 900, 535)


def test_a_caption_under_one_picture_beside_a_merged_one_stays(source):
    extraction = _with_labels(
        _element("p-1", "picture", 2, 7, (100, 300, 200, 400)),
        _element("p-2", "picture", 2, 8, (250, 300, 350, 400)),
        _element("p-3", "picture", 2, 9, (400, 300, 500, 400)),
        _element("c-1", "caption", 2, 10, (100, 405, 350, 420), "Tabela SBQ 2010"),
        _element("c-2", "caption", 2, 11, (400, 405, 500, 420), "Fonte CRC"),
    )

    manifest = _build_edited(source, extraction)

    ids = {e.id for e in manifest.elements}
    assert {"p-3", "c-2"} <= ids
    [picture] = [e for e in manifest.elements if e.id == "p-1"]
    assert picture.metadata["figure_labels"] == ["Tabela SBQ 2010"]
    assert _source_box(picture) == (100, 300, 350, 420)


def test_labels_beside_a_picture_do_not_chain_across_the_slide(source):
    extraction = _with_labels(
        _element("p-1", "picture", 2, 7, (100, 250, 300, 350)),
        _element("l-1", "paragraph", 2, 8, (320, 280, 360, 300), "High rate"),
        _element("l-2", "paragraph", 2, 9, (420, 280, 460, 300), "Base case"),
        _element("l-3", "paragraph", 2, 10, (520, 280, 560, 300), "Low case"),
    )

    manifest = _build_edited(source, extraction)

    ids = {e.id for e in manifest.elements}
    assert "l-1" not in ids and {"l-2", "l-3"} <= ids
    [picture] = [e for e in manifest.elements if e.id == "p-1"]
    assert _source_box(picture) == (100, 250, 360, 350)


def test_a_box_of_unknown_origin_grows_along_its_own_axis(source):
    """A box with no origin whose top is above its bottom has y growing upwards."""
    extraction = _with_labels(
        _element("l-1", "paragraph", 2, 7, (920, 360, 950, 400), "E Z"),
    )
    elements = extraction.document["document"]["elements"]
    for element_id, (top, bottom) in {"e-6": (300, 500), "l-1": (360, 400)}.items():
        [element] = [e for e in elements if e["id"] == element_id]
        element["provenance"][0]["bbox"].update(
            coord_origin="UNKNOWN", top=HEIGHT - top, bottom=HEIGHT - bottom
        )

    manifest = _build_edited(source, extraction)

    [picture] = [e for e in manifest.elements if e.id == "e-6"]
    assert picture.metadata["figure_labels"] == ["E Z"]
    assert _source_box(picture) == (700, HEIGHT - 300, 950, HEIGHT - 500)


def test_pictures_with_different_origins_are_not_merged(source):
    extraction = _with_labels(
        _element("p-2", "picture", 2, 7, (500, 300, 680, 500)),
        _element("c-1", "caption", 2, 8, (520, 505, 880, 525), "Tabela CRC Handbook"),
    )
    [picture] = [
        e for e in extraction.document["document"]["elements"] if e["id"] == "p-2"
    ]
    bbox = picture["provenance"][0]["bbox"]
    bbox.update(coord_origin="BOTTOMLEFT", top=HEIGHT - 300, bottom=HEIGHT - 500)

    manifest = _build_edited(source, extraction)

    ids = {e.id for e in manifest.elements}
    assert {"e-6", "p-2", "c-1"} <= ids


def test_absorbing_is_off_with_the_folding(source):
    extraction = _with_labels(
        _element("l-1", "paragraph", 2, 7, (920, 360, 950, 400), "E Z"),
    )

    manifest = _build_edited(source, extraction, slide_fold_figure_labels=False)

    assert any(e.id == "l-1" for e in manifest.elements)


def test_the_slide_heading_is_never_reordered_after_a_grown_picture(source):
    """006.pdf slide 12: the lamp's crop grew to the notation and was read first."""
    extraction = _deck()
    document = extraction.document["document"]
    # Slide 12's boxes: a small title right of a lamp whose top is a little
    # higher, the notation beside the lamp, two paragraphs below.
    document["elements"][0]["provenance"][0]["bbox"].update(
        left=130, top=55, right=259, bottom=82
    )
    document["elements"][1]["provenance"][0]["bbox"].update(
        left=107, top=209, right=775, bottom=272
    )
    document["elements"].extend(
        [
            _element("p-1", "picture", 1, 3, (49, 52, 125, 158)),
            _element("l-1", "paragraph", 1, 4, (192, 108, 230, 157), "E Z"),
            _element("e-9", "paragraph", 1, 5, (107, 276, 773, 336), "A = mass number."),
        ]
    )
    document["pages"][0]["element_ids"].extend(["p-1", "l-1", "e-9"])

    manifest = _build_edited(source, extraction)

    [picture] = [e for e in manifest.elements if e.id == "p-1"]
    assert _source_box(picture) == (49, 52, 230, 158)
    slide_elements = [
        e
        for e in manifest.elements
        if e.page_number == 1 and e.metadata.get("slide_role") != "deck_title"
    ]
    assert is_slide_heading(slide_elements[0])
    assert slide_elements[0].type == "heading"
    headings = {
        e.id for e in manifest.elements
        if e.metadata.get("slide_role") in {"slide_heading", "deck_title"}
    }
    assert not any(
        set(o.target_ids) & headings
        for o in manifest.obligations
        if o.kind == "refine-reading-order"
    )


def _across(text, spans, kind="paragraph"):
    """An element whose provenance spans slides: (page, start, end, box) per entry."""
    element = _element("x-1", kind, spans[0][0], 20, spans[0][3], text)
    element["provenance"] = [
        {
            "page_number": page,
            "char_start": start,
            "char_end": end,
            "bbox": {"left": box[0], "top": box[1], "right": box[2], "bottom": box[3], "coord_origin": "TOPLEFT"},
        }
        for page, start, end, box in spans
    ]
    return element


def test_text_read_across_two_slides_is_split_back_into_each(source):
    """006.pdf: slide 29's caption and slide 41's text came out as one element (#291)."""
    caption = "Cela unitaria - agrupamento minimo de ions"
    other = "A formula quimica encontrada para a vitamina C"
    extraction = _deck()
    document = extraction.document["document"]
    document["elements"].append(
        _across(
            f"{caption} {other}",
            [
                (1, 0, len(caption), (60, 400, 900, 430)),
                (2, len(caption) + 1, len(caption) + 1 + len(other), (60, 260, 900, 290)),
            ],
        )
    )
    document["pages"][0]["element_ids"].append("x-1")

    manifest = _build_edited(source, extraction)

    parts = {e.page_number: e.text for e in manifest.elements if e.metadata.get("split_from") == "x-1"}
    assert parts == {1: caption, 2: other}
    assert not any(e.id == "x-1" for e in manifest.elements)
    # Slide 2 keeps its own text and gets the part of x-1 that is its.
    texts = [e.text for e in manifest.elements if e.page_number == 2]
    assert other in texts and "Growth of 10%." in texts


@pytest.mark.parametrize("top", [450, 510], ids=["on-picture", "beside-picture"])
def test_split_labels_stay_as_text_when_the_picture_is_described(source, top):
    """006.pdf 26/37: a split part can name pictures in separate columns."""
    from acessilia_core.pipeline.payload import _manifest_pages_to_payload

    labels = "Molecule macromolecule"
    exercise = "For vitamin C, calculate the following:"
    extraction = _with_labels(
        _element("left-picture", "picture", 2, 9, (60, 300, 300, 500)),
        _across(
            f"{labels} {exercise}",
            [
                (2, 0, 8, (80, top, 200, top + 20)),
                (2, 9, len(labels), (720, 450, 880, 480)),
                (3, len(labels) + 1, len(labels) + 1 + len(exercise), (60, 100, 650, 140)),
            ],
        ),
    )
    manifest = _build_edited(source, extraction)
    assert any(e.page_number == 2 and e.text == labels for e in manifest.elements)
    for element in manifest.elements:
        if element.page_number == 2 and element.type == "picture":
            element.text = "A chemical structure."
            element.metadata["vision_description_complete"] = True

    page = next(p for p in _manifest_pages_to_payload(manifest) if p["page_number"] == 2)
    assert page["text"].count(labels) == 1
    assert exercise not in page["text"]


def test_a_slide_whose_only_text_was_split_in_is_read_as_a_picture(source):
    """006.pdf slide 41: its text came out inside slide 29's caption, short a line."""
    caption = "Cela unitaria - agrupamento minimo de ions"
    other = "A formula quimica encontrada para a vitamina C"
    extraction = _deck()
    document = extraction.document["document"]
    document["pages"].append({"page_number": 4, "width": WIDTH, "height": HEIGHT, "element_ids": []})
    document["elements"].append(
        _across(
            f"{caption} {other}",
            [
                (1, 0, len(caption), (60, 400, 900, 430)),
                (4, len(caption) + 1, len(caption) + 1 + len(other), (60, 260, 900, 290)),
            ],
        )
    )
    document["pages"][0]["element_ids"].append("x-1")

    manifest = _build_edited(source, extraction)

    [picture] = [e for e in manifest.elements if e.page_number == 4 and e.type == "picture"]
    assert picture.metadata["slide_visual"] is True
    assert picture.metadata["replaced_text"] == other
    assert caption in [e.text for e in manifest.elements if e.page_number == 1]


@pytest.mark.parametrize(
    "spans",
    [
        [(1, 0, 10, (60, 400, 900, 430)), (2, None, None, (60, 260, 900, 290))],
        [(1, 0, 30, (60, 400, 900, 430)), (2, 20, 40, (60, 260, 900, 290))],
        [(1, 0, 10, (60, 400, 900, 430)), (2, 18, 37, (60, 260, 900, 290))],
        [(1, 5, 10, (60, 400, 900, 430)), (2, 11, 37, (60, 260, 900, 290))],
        [(1, 0, 10, (60, 400, 900, 430)), (2, 11, 25, (60, 260, 900, 290))],
    ],
    ids=["no-offsets", "overlapping-offsets", "text-between", "text-before", "text-after"],
)
def test_text_across_slides_without_usable_offsets_stays_whole(source, spans):
    extraction = _deck()
    document = extraction.document["document"]
    document["elements"].append(_across("Some text read across two slides here", spans))
    document["pages"][0]["element_ids"].append("x-1")

    manifest = _build_edited(source, extraction)

    assert any(e.id == "x-1" for e in manifest.elements)


def test_the_lines_of_each_slide_make_one_part(source):
    """Several provenance entries on a page, the lines of one slide, stay together."""
    lines = ["First line one", "first line two", "Second line one", "second line two"]
    text = " ".join(lines)
    spans, start = [], 0
    for page, line, top in zip((1, 1, 2, 2), lines, (400, 440, 260, 300), strict=True):
        spans.append((page, start, start + len(line), (60, top, 900, top + 30)))
        start += len(line) + 1
    extraction = _deck()
    document = extraction.document["document"]
    document["elements"].append(_across(text, spans))
    document["pages"][0]["element_ids"].append("x-1")

    manifest = _build_edited(source, extraction)

    parts = {e.page_number: e for e in manifest.elements if e.metadata.get("split_from") == "x-1"}
    assert parts[1].text == "First line one first line two"
    assert parts[2].text == "Second line one second line two"
    assert [entry.page_number for entry in parts[2].provenance] == [2, 2]


def test_a_part_is_read_where_it_lies_on_its_slide(source):
    """A part at the foot of slide 2 is read after that slide's own text."""
    extraction = _deck()
    document = extraction.document["document"]
    document["elements"].append(
        _across(
            "Opening words Closing words",
            [(1, 0, 13, (60, 400, 900, 430)), (2, 14, 27, (60, 460, 400, 490))],
        )
    )
    document["pages"][0]["element_ids"].append("x-1")

    manifest = _build_edited(source, extraction)

    slide = [e.text for e in manifest.elements if e.page_number == 2]
    assert slide.index("Details") < slide.index("Growth of 10%.") < slide.index("Closing words")


def test_a_split_heading_does_not_take_the_title_of_its_slide(source):
    extraction = _deck()
    document = extraction.document["document"]
    document["elements"].append(
        _across(
            "Overview Conclusion",
            [(1, 0, 8, (60, 400, 900, 430)), (2, 9, 19, (60, 460, 400, 490))],
            kind="heading",
        )
    )
    document["pages"][0]["element_ids"].append("x-1")

    manifest = _build_edited(source, extraction)

    [title] = [e for e in manifest.elements if e.page_number == 2 and is_slide_heading(e)]
    assert title.metadata["slide_title"] == "Results"


def test_a_table_read_across_slides_stays_whole(source):
    """A table is exported from its table_ast: cutting its text would duplicate it."""
    extraction = _deck()
    document = extraction.document["document"]
    document["elements"].append(
        _across("a b c d", [(1, 0, 3, (60, 400, 900, 430)), (2, 4, 7, (60, 260, 900, 290))], kind="table")
    )
    document["pages"][0]["element_ids"].append("x-1")

    manifest = _build_edited(source, extraction)

    assert any(e.id == "x-1" for e in manifest.elements)
    assert not any(e.metadata.get("split_from") for e in manifest.elements)


def test_an_element_with_children_is_not_split(source):
    """Its children would point at an id that no longer exists."""
    extraction = _deck()
    document = extraction.document["document"]
    document["elements"].append(
        _across("Opening words Closing words", [(1, 0, 13, (60, 400, 900, 430)), (2, 14, 27, (60, 460, 400, 490))])
    )
    child = _element("x-2", "list_item", 1, 21, (60, 440, 900, 460), "A point")
    child["parent_id"] = "x-1"
    document["elements"].append(child)
    document["pages"][0]["element_ids"].extend(["x-1", "x-2"])

    manifest = _build_edited(source, extraction)

    assert any(e.id == "x-1" for e in manifest.elements)
    ProcessingManifest.model_validate(manifest.model_dump(mode="json"))


def test_split_parts_do_not_share_metadata(source):
    extraction = _deck()
    document = extraction.document["document"]
    element = _across("Opening words Closing words", [(1, 0, 13, (60, 400, 900, 430)), (2, 14, 27, (60, 460, 400, 490))])
    element["metadata"] = {"unicode_repair": {"spans": [1]}}
    document["elements"].append(element)
    document["pages"][0]["element_ids"].append("x-1")

    manifest = _build_edited(source, extraction)

    first, second = (e for e in manifest.elements if e.metadata.get("split_from") == "x-1")
    first.metadata["unicode_repair"]["spans"].append(2)
    assert second.metadata["unicode_repair"] == {"spans": [1]}


def _slide_four(source, other_elements, spans_kind="paragraph"):
    caption, other = "Cela unitaria", "A formula quimica"
    extraction = _deck()
    document = extraction.document["document"]
    document["pages"].append(
        {"page_number": 4, "width": WIDTH, "height": HEIGHT, "element_ids": [e["id"] for e in other_elements]}
    )
    document["elements"].extend(other_elements)
    document["elements"].append(
        _across(
            f"{caption} {other}",
            [(1, 0, len(caption), (60, 400, 900, 430)), (4, len(caption) + 1, len(caption) + 1 + len(other), (60, 260, 900, 290))],
            kind=spans_kind,
        )
    )
    document["pages"][0]["element_ids"].append("x-1")
    return _build_edited(source, extraction)


def test_a_footer_and_a_logo_do_not_keep_a_split_in_slide_as_text(source):
    manifest = _slide_four(
        source,
        [
            {**_element("f-1", "page_footer", 4, 30, (900, 510, 940, 530), "41"), "raw_label": "page_footer"},
            _element("l-1", "picture", 4, 31, (20, 500, 80, 530)),
        ],
    )

    [picture] = [e for e in manifest.elements if e.page_number == 4 and e.metadata.get("slide_visual")]
    assert "A formula quimica" in picture.metadata["replaced_text"]


def test_a_slide_whose_only_split_in_text_is_its_title_stays_as_text(source):
    """The heading leaves the body; a whole-slide picture would replace nothing."""
    manifest = _slide_four(source, [], spans_kind="heading")

    assert not any(e.page_number == 4 and e.metadata.get("slide_visual") for e in manifest.elements)
    [title] = [e for e in manifest.elements if e.page_number == 4 and is_slide_heading(e)]
    assert title.metadata["slide_title"] == "A formula quimica"


@pytest.mark.parametrize("contract", [ProcessingManifest, CorePlanningManifest], ids=["historical", "core"])
def test_a_child_of_a_picture_its_slide_replaced_loses_the_parent_and_reloads(source, contract):
    """A title inside the picture that covers its slide outlives that picture.

    The manifest kept a reference to an element that had left it: a job in the
    Core's own contract could not start, and no checkpoint of it could be read.
    """
    extraction = _deck()
    elements = extraction.document["document"]["elements"]
    title = _element("e-title", "heading", 3, 9, (60, 50, 900, 90), "Rainfall", level=1)
    title["parent_id"] = "e-7"
    elements.append(title)
    next(item for item in elements if item["id"] == "e-5")["parent_id"] = "e-4"
    extraction.document["document"]["pages"][2]["element_ids"].append("e-title")

    manifest = start_in_contract(_build_edited(source, extraction), contract)

    by_id = {element.id: element for element in manifest.elements}
    assert "e-7" not in by_id and by_id["e-title"].parent_id is None
    assert by_id["e-5"].parent_id == "e-4"
    saved = manifest_payload(manifest)
    reloaded = checkpoint_manifest(saved, None)
    assert type(reloaded) is contract and manifest_payload(reloaded) == saved
