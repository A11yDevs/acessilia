"""Test-only stand-in for ``document.structure.arrange@1`` (#804 F1a, G02/G03).

The Core no longer arranges a document: it asks the Toolbox once, between the
extraction and the obligations. The capability's ``docstruct-arrange`` provider
is the code the Core used to run, so this stand-in reruns it over the wire
request: the ``docstruct`` functions, and the slide rules copied in
``slide_structure_reference.py``.

- ``StructureArrangeRecorder`` replaces the SDK client's call and records what
  the Core sent; ``fail_with`` and ``mutate`` drive the failure tests.
- ``build_processing_manifest`` arranges an extraction with the stand-in and
  builds its manifest, for the tests about what the manifest derives.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError
from slide_structure_reference import (
    SlideOptions,
    split_across_slides,
    structure_as_slides,
    sync_page_element_ids,
)

from acessilia_core.manifest import builder
from acessilia_core.manifest.detectors import oriented_bbox
from acessilia_core.manifest.models import (
    ManifestElement,
    PageDescriptor,
    ProcessingManifest,
)
from acessilia_core.manifest.toolbox_docstruct_capabilities import (
    digest,
    request_digest,
)
from acessilia_core.manifest.toolbox_extractor import ToolboxExtraction
from acessilia_core.manifest.toolbox_structure_arrange import (
    COMPOSITION,
    CONTRACT,
    SlideArrangement,
    adopt_arrangement,
    arrange_request,
    operation_slot,
)
from acessilia_sdk.toolbox.clients import ToolboxStructureArrangeClient
from acessilia_sdk.toolbox.clients.json_document import JsonDocumentCapabilityClient
from acessilia_sdk.toolbox.errors import ToolboxInvalidInput
from docstruct.fusion.payload import normalize_element_ids, route_pages
from docstruct.geometry import ReadingItem, order_reading_items, reading_role
from docstruct.manifest import document_invariant_findings
from docstruct.sections import find_heading_gaps
from docstruct.text.equations import preserve_equation_number
from docstruct.text.latex import has_latex_markup

#: The defaults of ``DocumentConfig``'s slide options.
SLIDE_VISUAL_COVERAGE = 0.5
SLIDE_FOLD_FIGURE_LABELS = True


def refined_reading_order(elements: list[ManifestElement]) -> list[ManifestElement]:
    """The same elements, ordered and renumbered as the capability does."""
    by_id = {element.id: element for element in elements}
    order = order_reading_items(
        [
            ReadingItem(
                key=element.id,
                page=element.page_number,
                role=reading_role(element.type, element.raw_label),
                box=oriented_bbox(element),
                rank=element.reading_order,
            )
            for element in elements
        ]
    ) if elements else []
    refined = [by_id[cast(str, key)] for key in order]
    for index, element in enumerate(refined, start=1):
        element.reading_order = index
    return refined


def _route(
    structure: dict[str, Any], routing: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    routed = route_pages(
        {"document": structure},
        {"document": routing["secondary"]},
        routing["page_evidence"],
        secondary_provider=routing["secondary_provider"],
    )
    return routed.payload["document"], {
        "secondary_provider": routing["secondary_provider"],
        "routed_pages": list(routed.routed_pages),
        "missing_pages": sorted(routed.missing_pages),
        "replaced_primary_pages": [
            {"page_number": number, "elements": elements}
            for number, elements in sorted(routed.replaced.items())
        ],
        "page_evidence": routed.page_evidence,
    }


def _heading_gaps(elements: list[ManifestElement]) -> list[dict[str, Any]]:
    headings = [
        (item.id, 1 if item.type == "title" else item.hierarchy_level)
        for item in sorted(elements, key=lambda item: item.reading_order)
        if item.type in {"title", "heading"}
    ]
    return [
        {
            "element_id": headings[gap.index][0],
            "previous_level": gap.previous_level,
            "current_level": gap.current_level,
        }
        for gap in find_heading_gaps([level for _, level in headings])
    ]


def _models(
    structure: dict[str, Any],
) -> tuple[list[PageDescriptor], list[ManifestElement]]:
    try:
        pages = [PageDescriptor.model_validate(item) for item in structure["pages"]]
        elements = [ManifestElement.model_validate(item) for item in structure["elements"]]
    except (TypeError, ValidationError) as exc:
        raise ToolboxInvalidInput(f"invalid structure: {exc}") from exc
    if findings := document_invariant_findings(pages, elements):
        raise ToolboxInvalidInput(f"invalid document structure: {findings[0][0]}")
    return pages, elements


def _separate_equation_number(element: ManifestElement) -> None:
    """As ``operations/structure_arrange.py`` does for each extracted formula."""
    if element.type != "formula" or not element.text:
        return
    original = element.text
    element.text = preserve_equation_number(original, element.metadata)
    if element.text != original and has_latex_markup(original) and not has_latex_markup(element.text):
        element.metadata["latex_markup"] = True


def fake_structure_arrange(request: dict[str, Any]) -> dict[str, Any]:
    """One ``structure-arrange@1`` result, computed by the stand-in."""
    if request.get("contract") != CONTRACT:
        raise ToolboxInvalidInput(f"unsupported contract: {request.get('contract')!r}")
    request = json.loads(json.dumps(request, allow_nan=False))
    structure, routing = deepcopy(request["structure"]), None
    if request["page_routing"] is not None:
        structure, routing = _route(structure, request["page_routing"])
    pages, elements = _models(normalize_element_ids(structure))
    for element in elements:
        _separate_equation_number(element)
    slides = request["presentation"]
    if slides is not None:
        elements = split_across_slides(pages, elements)
    if request["refine_reading_order"]:
        elements = refined_reading_order(elements)
        sync_page_element_ids(pages, elements)
    if slides is not None:
        elements = structure_as_slides(
            pages,
            elements,
            SlideOptions(
                visual_coverage=slides["visual_coverage"],
                fold_figure_labels=slides["fold_figure_labels"],
                fallback_title=slides["file_stem"],
                heading=slides["texts"]["heading"],
                heading_with_title=slides["texts"]["heading_with_title"],
            ),
            check_deadline=lambda: None,
        )
    document = {
        "pages": [page.model_dump(mode="json") for page in pages],
        "elements": [element.model_dump(mode="json") for element in elements],
    }
    versions = {"composition": COMPOSITION, "provider": "1.0.0", "docstruct": "0.0.0-test"}
    return {
        "contract": CONTRACT,
        "binding": {
            "request_fingerprint": digest({"request": request, "versions": versions}),
            "input_digest": request_digest(request),
            "document_digest": digest(document),
            "versions": versions,
        },
        "document": document,
        "counts": {
            "page_count": len(pages),
            "element_count": len(elements),
            "element_types": dict(Counter(element.type for element in elements)),
        },
        "facts": {
            "reading_order": [
                item.id for item in sorted(elements, key=lambda item: item.reading_order)
            ],
            "heading_gaps": _heading_gaps(elements),
        },
        "page_routing": routing,
    }


def fake_structure_arrange_envelope(request: dict[str, Any]) -> dict[str, Any]:
    """The HTTP answer the SDK client returns: the result under ``document``."""
    return {"status": "succeeded", "document": fake_structure_arrange(request)}


class StructureArrangeRecorder:
    """The capability's stand-in, recording what the Core sent."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.fail_with: BaseException | None = None
        #: Rewrites each answer before it is returned, for the contract cases.
        self.mutate: Callable[[dict[str, Any]], object] | None = None

    def install(self, monkeypatch: pytest.MonkeyPatch) -> StructureArrangeRecorder:
        recorder = self

        async def execute_document(
            self: object, request: dict[str, Any], *, use_remote_cache: bool = True
        ) -> dict[str, Any]:
            recorder.requests.append(request)
            if recorder.fail_with is not None:
                raise recorder.fail_with
            envelope = fake_structure_arrange_envelope(request)
            if recorder.mutate is not None:
                recorder.mutate(envelope["document"])
            return envelope

        monkeypatch.setattr(
            ToolboxStructureArrangeClient, "execute_document", execute_document
        )
        return recorder


def use_real_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Undo the suite's session answer, for a test that mocks the HTTP transport."""
    monkeypatch.setattr(
        ToolboxStructureArrangeClient,
        "execute_document",
        JsonDocumentCapabilityClient.execute_document,
    )


@pytest.fixture
def structure_arrange(monkeypatch: pytest.MonkeyPatch) -> StructureArrangeRecorder:
    """The capability's recorded stand-in, for tests that call it."""
    return StructureArrangeRecorder().install(monkeypatch)


def build_processing_manifest(
    source_path: Path,
    extraction: ToolboxExtraction,
    *,
    refine_reading_order: bool = False,
    presentation: bool = False,
    slide_visual_coverage: float = SLIDE_VISUAL_COVERAGE,
    slide_fold_figure_labels: bool = SLIDE_FOLD_FIGURE_LABELS,
    **options: Any,
) -> ProcessingManifest:
    """The manifest of ``extraction``, arranged by the stand-in without a client."""
    slides = SlideArrangement(slide_visual_coverage, slide_fold_figure_labels)
    request = arrange_request(
        source_path,
        extraction,
        refine_reading_order=refine_reading_order,
        slides=slides if presentation else None,
    )
    arranged = adopt_arrangement(
        extraction, request, fake_structure_arrange_envelope(request)
    )
    return builder.build_processing_manifest(source_path, arranged, **options)


__all__ = [
    "SLIDE_FOLD_FIGURE_LABELS",
    "SLIDE_VISUAL_COVERAGE",
    "StructureArrangeRecorder",
    "build_processing_manifest",
    "fake_structure_arrange",
    "fake_structure_arrange_envelope",
    "operation_slot",
    "refined_reading_order",
    "structure_arrange",
    "use_real_client",
]
