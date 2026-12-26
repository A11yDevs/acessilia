"""The projection into and the answers out of ``visual-context@1`` (#1135).

The capability computes the visual-text decisions the Core used to run in
process (``docstruct.visual_text.{analyze_visual_text_ownership,
collect_picture_context,deduplicate_picture_description}``). This module builds
what the seam sends and verifies and types what it parses; the call, the durable
record and the retryable marker are
:mod:`acessilia_core.manifest.toolbox_visual_context`.

Requests follow the published limits (2,000 pages, 20,000 elements and 8 MiB
per request) and are split only at a page boundary -- an element with no page
belongs to page 1 -- because the capability decides ownership and context per
page, so the split does not change the answer. Every request carries exactly the
pages its elements reference (their own page and the page of their box), so an
element whose box belongs to another page keeps the geometry the single-request
form would give it, and the pages array stays within the published 2,000-page
bound even for a larger manifest. A page that alone does not fit raises
:class:`VisualContextRequestTooLarge`: the caller degrades it explicitly, never
by sending a partial page and never by computing it locally.

A request carries exactly the closed schema's properties: the element
projection is the inverse of the capability's own ``_docstruct_element``
(``operations/visual_context.py``), and the parity test fixes the two together.
The answer is verified, not trusted: the ids it returns must be exactly the
ids the request carried (no gap, duplicate, extra, or a picture among the
ownership entries), the vocabulary is the published one, and
``repetition_collapsed`` must be ``false`` -- the Core never asks for the
collapse, so an answer that reports it contradicts the request and fails
closed (spec §6 of #1135).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from acessilia_core.hashing import json_size
from acessilia_core.manifest.models import (
    ManifestElement,
    MediaFacts,
    ProcessingManifest,
)
from acessilia_sdk.toolbox.errors import ToolboxProviderOutputInvalid

#: The capability id, at the version the SDK allowlist binds.
CAPABILITY = "document.visual.context@1"
CONTRACT = "visual-context@1"
COMPOSITION = "visual-context/1.0.0"


#: The published request bounds (``schemas/visual-context-request@1.json``).
MAX_PAGES = 2_000
MAX_ELEMENTS = 20_000
MAX_REQUEST_BYTES = 8 * 1024 * 1024
MAX_DESCRIPTION = 100_000
#: The characters of a formula's LaTeX, and of its text layer.
MAX_FORMULA_CHARS = 100_000
MAX_ELEMENT_TEXT = 1_000_000

#: The published answer vocabulary (``visual-context-result@1``).
ROLES = frozenset(
    {"document_text", "scene_text", "figure_label", "caption", "decorative", "uncertain"}
)
REASONS = frozenset(
    {
        "slide_structure",
        "caption_element",
        "standalone_scene_ocr",
        "contained_scene_fragment",
        "ambiguous_contained_text",
        "independent_content",
    }
)
CONFIDENCES = (0.5, 1.0)


class VisualContextRequestTooLarge(ValueError):
    """A unit the published request bounds cannot carry.

    ``unit`` is the page (or element) that alone exceeds the bounds. The caller
    degrades it explicitly: it is never sent partially, and never computed
    locally.
    """

    def __init__(self, unit: str, element_ids: Sequence[str] = ()) -> None:
        super().__init__(f"{unit} does not fit the published visual-context request bounds")
        self.unit = unit
        self.element_ids = tuple(element_ids)


# ── Typed answers ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class OwnershipDecision:
    """The capability's decision about one non-picture element."""

    element_id: str
    role: str
    owner_picture_id: str | None
    confidence: float
    reason: str


@dataclass(frozen=True)
class PictureContext:
    """The raw text around and inside one picture, as the capability reports it.

    The raw docstruct context: clearing ``surrounding_text`` for a slide or an
    injected picture stays a Core policy (spec §5.1).
    """

    picture_id: str
    scene_text: tuple[str, ...]
    surrounding_text: tuple[str, ...]


@dataclass(frozen=True)
class OwnershipAnswer:
    """One verified ``analyze_ownership`` operation: every decision it covers."""

    ownership: Mapping[str, OwnershipDecision]
    contexts: Mapping[str, PictureContext]


@dataclass(frozen=True)
class DeduplicateAnswer:
    """One verified ``deduplicate_description`` answer: the text to adopt."""

    text: str


@dataclass(frozen=True)
class FormulaReading:
    """A formula's LaTeX without its equation number, and what was observed of it."""

    latex: str
    equation_number: str | None
    #: From 0 to 1; ``None`` when there was nothing to compare.
    agreement: float | None


# ── Request projection ───────────────────────────────────────────────────────


def _nature(value: Any) -> str | None:
    """A nature string the closed schema accepts, or ``None``."""
    if isinstance(value, str) and value:
        return value
    return None


def metadata_flags(element: ManifestElement) -> dict[str, Any]:
    """The ``metadata_flags`` of one element, from its Core metadata.

    The inverse mapping the capability applies is
    ``operations/visual_context.py::_docstruct_element``; the parity test fixes
    the two together (spec §5.1).
    """
    metadata = element.metadata
    inspection = metadata.get("media_inspection")
    return {
        "injected_picture": bool(metadata.get("injected_picture")),
        "has_slide_role": "slide_role" in metadata,
        "enumerated": bool(metadata.get("enumerated")),
        "furniture": metadata.get("content_layer") == "furniture",
        "artifact_nature": _nature(metadata.get("artifact_nature")),
        "inspection_artifact_nature": (
            _nature(inspection.get("artifact_nature"))
            if isinstance(inspection, Mapping)
            else None
        ),
    }


def element_bbox(element: ManifestElement) -> dict[str, Any] | None:
    """The element's first provenance box, with **its own** page number.

    The same choice ``pipeline.elements._element_bbox`` makes, in the shape the
    request needs: the capability converts to page fractions itself.
    """
    for item in element.provenance:
        box = getattr(item, "bbox", None)
        if box is None:
            continue
        return {
            "page_number": item.page_number,
            "left": box.left,
            "top": box.top,
            "right": box.right,
            "bottom": box.bottom,
            "coord_origin": box.coord_origin,
        }
    return None


def _element_payload(element: ManifestElement) -> dict[str, Any]:
    """One request element: exactly the closed schema's properties."""
    return {
        "id": element.id,
        "type": element.type,
        "raw_label": element.raw_label,
        "text": element.text,
        "page_number": element.page_number,
        "bbox": element_bbox(element),
        "metadata_flags": metadata_flags(element),
    }


def _page_payload(page: Any) -> dict[str, Any]:
    return {
        "page_number": page.page_number,
        "width": page.width,
        "height": page.height,
    }


def _page_groups(elements: Sequence[ManifestElement]) -> list[tuple[int, list[ManifestElement]]]:
    """``elements`` grouped by page, in the order each page first appears."""
    order: list[int] = []
    groups: dict[int, list[ManifestElement]] = {}
    for element in elements:
        page = element.page_number or 1
        if page not in groups:
            order.append(page)
            groups[page] = []
        groups[page].append(element)
    return [(page, groups[page]) for page in order]


def _referenced_pages(elements: Sequence[ManifestElement]) -> set[int]:
    """The pages ``elements`` reference: their own page and the page of their box."""
    referenced = {element.page_number or 1 for element in elements}
    for element in elements:
        box = element_bbox(element)
        if box is not None:
            referenced.add(box["page_number"])
    return referenced


def _request(
    manifest: ProcessingManifest, facts: MediaFacts, elements: Sequence[ManifestElement]
) -> dict[str, Any]:
    """One ``analyze_ownership`` request over ``elements``.

    ``pages`` carries exactly the pages the batch references, in manifest order:
    the capability reads a page's geometry only through an element that points
    at it, so a page no element references changes no answer -- and sending the
    whole document made every request invalid on a manifest over the published
    2,000-page bound (RV-01).
    """
    referenced = _referenced_pages(elements)
    return {
        "contract": CONTRACT,
        "operation": "analyze_ownership",
        "media_facts": {
            "document_artifact": facts.document_artifact,
            "scene_artifact": facts.scene_artifact,
            "artifact_nature": facts.artifact_nature,
        },
        "pages": [
            _page_payload(page)
            for page in manifest.pages
            if page.page_number in referenced
        ],
        "elements": [_element_payload(element) for element in elements],
    }


def _oversized(group: Sequence[ManifestElement], request_bytes: int) -> bool:
    return len(group) > MAX_ELEMENTS or request_bytes > MAX_REQUEST_BYTES


def ownership_requests(
    manifest: ProcessingManifest, facts: MediaFacts
) -> tuple[dict[str, Any], ...]:
    """Every request one ``analyze_ownership`` operation needs, in order.

    Split only at a page boundary, within the published page, element and byte
    bounds. A group that alone exceeds them raises
    :class:`VisualContextRequestTooLarge`: the caller degrades that page
    explicitly, and nothing is applied for the page.
    """
    groups = _page_groups(manifest.elements)
    if not groups:
        return (_request(manifest, facts, []),)
    base = json_size(_request(manifest, facts, []))
    requests: list[dict[str, Any]] = []
    current: list[ManifestElement] = []
    current_pages: set[int] = set()
    size = base
    for page, group in groups:
        candidate = _request(manifest, facts, group)
        page_bytes = json_size(candidate) - base
        group_pages = _referenced_pages(group)
        if _oversized(group, json_size(candidate)) or len(group_pages) > MAX_PAGES:
            raise VisualContextRequestTooLarge(
                f"page {page}", [element.id for element in group]
            )
        if current and (
            len(current_pages | group_pages) > MAX_PAGES
            or len(current) + len(group) > MAX_ELEMENTS
            or size + page_bytes > MAX_REQUEST_BYTES
        ):
            requests.append(_request(manifest, facts, current))
            current, current_pages, size = [], set(), base
        current.extend(group)
        current_pages |= group_pages
        size += page_bytes
    if current:
        requests.append(_request(manifest, facts, current))
    return tuple(requests)


def deduplicate_request(
    *,
    element_id: str,
    description: str,
    scene_text: Sequence[str],
    surrounding_text: Sequence[str],
    mentioned_elements: Sequence[str],
    classified_as_logo: bool | None,
) -> dict[str, Any]:
    """One ``deduplicate_description`` request; ``collapse_repetition`` is off.

    Turning it on would change the text of every description (spec §6 of
    #1135). Only a salvaged answer asks for it (:func:`collapse_request`).
    """
    if len(description) > MAX_DESCRIPTION:
        raise VisualContextRequestTooLarge(
            f"element {element_id} description ({len(description)} characters)",
            [element_id],
        )
    return {
        "contract": CONTRACT,
        "operation": "deduplicate_description",
        "description": description,
        "scene_text": list(scene_text),
        "surrounding_text": list(surrounding_text),
        "mentioned_elements": list(mentioned_elements),
        "described": True,
        "classified_as_logo": classified_as_logo,
        "collapse_repetition": False,
    }


def collapse_request(*, element_id: str, text: str) -> dict[str, Any]:
    """A ``deduplicate_description`` request that only cuts ``text``'s repetition.

    No adjacent text and no scene text: nothing is deduplicated, and no
    repetition is excused as the source's own (#1305). Without them the
    capability's bound is the description's, so the text goes whole.
    """
    if len(text) > MAX_DESCRIPTION:
        raise VisualContextRequestTooLarge(
            f"element {element_id} cut description ({len(text)} characters)", [element_id]
        )
    return {
        "contract": CONTRACT,
        "operation": "deduplicate_description",
        "description": text,
        "scene_text": [],
        "surrounding_text": [],
        "mentioned_elements": [],
        "described": True,
        "classified_as_logo": None,
        "collapse_repetition": True,
    }


def formula_reading_request(*, element_id: str, latex: str, text_layer: str | None) -> dict[str, Any]:
    """The ``check_formula_reading`` request of one formula the vision model read (#1305)."""
    if max(len(latex), len(text_layer or "")) > MAX_FORMULA_CHARS:
        raise VisualContextRequestTooLarge(f"formula {element_id}", (element_id,))
    return {
        "contract": CONTRACT,
        "operation": "check_formula_reading",
        "latex": latex,
        "text_layer": text_layer,
    }


# ── Answer verification ──────────────────────────────────────────────────────


def _string_list(item: Mapping[str, Any], key: str) -> tuple[str, ...]:
    value = item.get(key)
    if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value):
        raise _invalid(f"answered a {key} that is not a list of strings")
    return tuple(value)


def _invalid(detail: str) -> Exception:
    return ToolboxProviderOutputInvalid(
        f"The Toolbox visual context capability {detail}"
    )


def _expectations(request: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    """The ids one request sent, split into non-pictures and pictures."""
    elements = {item["id"]: item["type"] for item in request["elements"]}
    return (
        {identifier for identifier, kind in elements.items() if kind != "picture"},
        {identifier for identifier, kind in elements.items() if kind == "picture"},
    )


def _decision(item: Any, non_pictures: set[str]) -> OwnershipDecision:
    """One ownership entry, verified against the elements the request sent."""
    if not isinstance(item, Mapping):
        raise _invalid("answered an ownership entry that is not an object")
    element_id = item.get("element_id")
    if not isinstance(element_id, str) or element_id not in non_pictures:
        raise _invalid(
            f"answered an ownership entry for an element it did not receive as a "
            f"non-picture ({element_id!r})"
        )
    role = item.get("role")
    if role not in ROLES:
        raise _invalid(f"answered role {role!r}")
    reason = item.get("reason")
    if reason not in REASONS:
        raise _invalid(f"answered reason {reason!r}")
    confidence = item.get("confidence")
    if isinstance(confidence, bool) or confidence not in CONFIDENCES:
        raise _invalid(f"answered confidence {confidence!r}")
    owner = item.get("owner_picture_id")
    if owner is not None and (not isinstance(owner, str) or not owner):
        raise _invalid(f"answered owner_picture_id {owner!r}")
    return OwnershipDecision(
        element_id=element_id,
        role=role,
        owner_picture_id=owner,
        confidence=float(confidence),
        reason=reason,
    )


def _context(item: Any, pictures: set[str]) -> PictureContext:
    """One picture context, verified against the pictures the request sent."""
    if not isinstance(item, Mapping):
        raise _invalid("answered a picture context that is not an object")
    picture_id = item.get("picture_id")
    if not isinstance(picture_id, str) or picture_id not in pictures:
        raise _invalid(
            f"answered a picture context for a picture it did not receive ({picture_id!r})"
        )
    return PictureContext(
        picture_id=picture_id,
        scene_text=_string_list(item, "scene_text"),
        surrounding_text=_string_list(item, "surrounding_text"),
    )


def parse_ownership(
    document: Mapping[str, Any], request: Mapping[str, Any]
) -> OwnershipAnswer:
    """The answer's decisions, covering exactly the elements the request sent.

    A missing element, a repeated one, a picture among the ownership entries or
    a non-picture among the contexts is a contract violation: an answer that
    does not describe the whole batch cannot be applied.
    """
    entries = document.get("ownership")
    contexts = document.get("picture_contexts")
    if not isinstance(entries, list) or not isinstance(contexts, list):
        raise _invalid("answered without an ownership/picture_contexts list")
    non_pictures, pictures = _expectations(request)
    ownership: dict[str, OwnershipDecision] = {}
    for item in entries:
        decision = _decision(item, non_pictures)
        if decision.element_id in ownership:
            raise _invalid(f"answered {decision.element_id!r} twice")
        ownership[decision.element_id] = decision
    parsed: dict[str, PictureContext] = {}
    for item in contexts:
        context = _context(item, pictures)
        if context.picture_id in parsed:
            raise _invalid(f"answered the context of {context.picture_id!r} twice")
        parsed[context.picture_id] = context
    if set(ownership) != non_pictures:
        raise _invalid(
            f"answered ownership {sorted(ownership)} for the elements {sorted(non_pictures)}"
        )
    if set(parsed) != pictures:
        raise _invalid(
            f"answered picture contexts {sorted(parsed)} for the pictures {sorted(pictures)}"
        )
    return OwnershipAnswer(ownership=ownership, contexts=parsed)


def parse_deduplicate(document: Mapping[str, Any]) -> DeduplicateAnswer:
    """The answer's text, with the ``repetition_collapsed`` contract guard.

    This request always sends ``collapse_repetition=false``; an answer that reports
    it collapsed the description contradicts the request and is a contract
    violation, never a text to adopt (spec §6, fail closed).
    """
    collapsed = document.get("repetition_collapsed")
    if collapsed is not False:
        raise _invalid(f"answered repetition_collapsed={collapsed!r} for a request that did not ask for it")
    text = document.get("text")
    if not isinstance(text, str):
        raise _invalid("answered without a text")
    return DeduplicateAnswer(text=text)


def parse_collapsed(document: Mapping[str, Any]) -> DeduplicateAnswer:
    """The text of a :func:`collapse_request`, cut or not."""
    text = document.get("text")
    if not isinstance(text, str) or type(document.get("repetition_collapsed")) is not bool:
        raise _invalid("answered without a text and whether its repetition was cut")
    return DeduplicateAnswer(text=text)


#: Every field of the published ``FormulaReadingResult``; all are required.
_FORMULA_READING_FIELDS = frozenset(
    {"contract", "operation", "binding", "latex", "equation_number", "text_layer_agreement"}
)


def parse_formula_reading(document: Mapping[str, Any]) -> FormulaReading:
    """The reading of a :func:`formula_reading_request`, its number and its agreement.

    As strict as the published schema: a field that is missing is not the same
    as one that is ``null``, and no other field is accepted.
    """
    if set(document) != _FORMULA_READING_FIELDS:
        raise _invalid(f"answered a reading with the fields {sorted(document)}")
    latex, number = document["latex"], document["equation_number"]
    score = document["text_layer_agreement"]
    if not isinstance(latex, str) or not (number is None or isinstance(number, str) and number):
        raise _invalid("answered without a reading and its equation number")
    if len(latex) > MAX_FORMULA_CHARS:
        raise _invalid(f"answered a reading over {MAX_FORMULA_CHARS} characters")
    if score is not None and (
        isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1
    ):
        raise _invalid("answered an agreement that is not between 0 and 1")
    return FormulaReading(latex, number, score)
