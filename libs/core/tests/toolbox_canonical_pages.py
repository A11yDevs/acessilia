"""Test-only copy of the Toolbox's ``operations/canonical_pages.py``.

Copied from A11yDevs/acessilia-toolbox at ``647a9d8``; only this docstring and
the models' import differ. It answers ``document.canonical.prepare@1`` for the
tests (``canonical_prepare_support.py``), because the Core has no assembly of its
own. Do not edit it here: copy it again when the capability's version changes.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from acessilia_core.manifest.models import ManifestElement, PageDescriptor
from docstruct.blocks.callouts import callout_titles, dedupe_callout_titles
from docstruct.blocks.lists import (
    marker_numbering,
    merge_list_blocks,
    recover_empty_lettered_list_items,
)
from docstruct.export.page_text import blocks_text
from docstruct.fusion.noise import (
    PAGE_NUMBER_MARGIN,
    element_role,
    is_bare_page_number,
    is_decorated_page_number,
    is_page_number_in_margin,
    select_page_numbers,
)
from docstruct.geometry import OrientedBox, reading_role
from docstruct.placeholders import has_meaningful_text, is_unstructured_page_placeholder
from docstruct.regions.letterhead import PlacedItem, letterhead_groups
from docstruct.tables.ast import raw_rows_from_table_ast, table_ast_from_rows
from docstruct.tables.structured import normalize_strict_table_ast
from docstruct.text.code_reflow import normalize_code_text
from docstruct.visual_text import (
    TextOwnership,
    analyze_visual_text_ownership,
    collect_picture_context,
    deduplicate_picture_description,
    is_confirmed_logo_description,
    is_document_artifact,
    scene_text_residue,
)

Block = dict[str, Any]
Box = tuple[float, float, float, float]

_WARNING_CALLOUT_TYPES = frozenset({"warning", "aviso", "importante", "caution"})
_NON_CALLOUT_SLIDE_ROLES = frozenset({"slide_heading", "deck_title"})
#: Types a page number can arrive as. A number inside a table, list, heading
#: or formula is content, wherever it sits on the page.
_PAGE_NUMBER_TYPES = frozenset({"paragraph", "page_header", "page_footer", "unknown"})
#: Pictures times elements on one page. Docstruct compares each picture with
#: every text of its page and cannot be interrupted: this is about 10 s.
MAX_PAGE_COMPARISONS = 4_000_000
#: Read to assemble the pages, and kept by the caller: never written to a block.
_UNRETURNED_KEYS = frozenset({"negation_overlay", "media_inspection"})


@dataclass(frozen=True)
class AssemblyTexts:
    letterhead: str
    scene_text: str
    undescribed_picture_with_text: str
    undescribed_picture: str
    image_in_page_text: str
    table_detected: str
    formula_detected: str


@dataclass(frozen=True)
class AssembledDocument:
    pages: list[Block]
    #: ``(element id, reason)`` of each element without a block, in input order.
    omitted: list[tuple[str, str]]
    #: ``(block id, element ids)`` of each list made of several items.
    merged_lists: list[tuple[str, list[str]]]


def assemble_pages(
    pages: list[PageDescriptor],
    elements: list[ManifestElement],
    texts: AssemblyTexts,
    check_deadline: Callable[[], None],
) -> AssembledDocument:
    return _Assembly(pages, elements, texts, check_deadline).run()


@dataclass
class _Assembly:
    pages: list[PageDescriptor]
    elements: list[ManifestElement]
    texts: AssemblyTexts
    check_deadline: Callable[[], None]
    omitted: dict[str, str] = field(default_factory=dict)
    merged_lists: list[tuple[str, list[str]]] = field(default_factory=list)

    def __post_init__(self) -> None:
        sizes = {page.page_number: page for page in self.pages}
        self.by_id = {element.id: element for element in self.elements}
        self.boxes = {
            element.id: box
            for element in self.elements
            if (box := _unit_box(element, sizes)) is not None
        }

    def run(self) -> AssembledDocument:
        self._refuse_dense_pages()
        for element in self.elements:
            if reason := _left_out(element):
                self.omitted[element.id] = reason
        page_numbers = self._page_number_ids()
        self._omit(page_numbers, "page_number")
        letterheads = self._letterheads()
        self._omit(
            (member.id for members in letterheads.values() for member in members[1:]),
            "letterhead_member",
        )
        letterhead_blocks = {
            key: self._letterhead_block(members) for key, members in letterheads.items()
        }
        self.check_deadline()
        ownership = self._ownership()
        self.check_deadline()
        letterhead_ids = {member.id for members in letterheads.values() for member in members}
        scene_text = self._scene_text_by_owner(ownership, letterhead_ids)
        residues = self._scene_text_residues(scene_text)
        self._omit(
            (member.id for members in scene_text.values() for member in members), "scene_text"
        )
        assembled = []
        for number, members in self._page_members():
            self.check_deadline()
            assembled.append(self._page(number, members, letterhead_blocks, ownership, residues))
        self._account_for_every_element(assembled)
        return AssembledDocument(
            pages=assembled,
            omitted=[
                (element.id, self.omitted[element.id])
                for element in self.elements
                if element.id in self.omitted
            ],
            merged_lists=self.merged_lists,
        )

    def _refuse_dense_pages(self) -> None:
        on_page = Counter(element.page_number for element in self.elements)
        pictures = Counter(
            element.page_number for element in self.elements if element.type == "picture"
        )
        if any(count * on_page[page] > MAX_PAGE_COMPARISONS for page, count in pictures.items()):
            raise PageTooDenseError

    def _omit(self, element_ids: Iterable[str], reason: str) -> None:
        for element_id in element_ids:
            self.omitted.setdefault(element_id, reason)

    # -- Page numbers and letterheads ------------------------------------------

    def _page_number_ids(self) -> set[str]:
        """Elements that are page numbers rather than body text.

        A number the extractor marked as furniture is one. Otherwise the top or
        bottom margin decides, and only on a page without a marked number and
        with a single candidate, so axis labels and footnote markers stay.
        """
        candidates: list[tuple[str, int, bool]] = []
        for element in self.elements:
            if element.type not in _PAGE_NUMBER_TYPES:
                continue
            page = element.page_number or 1
            if _is_marked_furniture(element):
                if is_decorated_page_number(element.text or ""):
                    candidates.append((element.id, page, True))
            elif is_bare_page_number(element.text) and is_page_number_in_margin(
                element.text, self.boxes.get(element.id)
            ):
                candidates.append((element.id, page, False))
        return select_page_numbers(candidates)

    def _letterheads(self) -> dict[str, list[ManifestElement]]:
        """Logos and the page header lines beside them, keyed by the first in reading order."""
        pictures: list[PlacedItem] = []
        lines: list[PlacedItem] = []
        for element in self.elements:
            box = self.boxes.get(element.id)
            if element.id in self.omitted or box is None:
                continue
            item = PlacedItem(element.id, element.page_number or 1, element.reading_order, box)
            if element.type == "picture":
                classification = element.metadata.get("vision_institutional_logo")
                if is_confirmed_logo_description(
                    element.text,
                    element.metadata.get("vision_elements") or (),
                    described=bool(element.metadata.get("vision_description_complete")),
                    classified_as_logo=(
                        classification if isinstance(classification, bool) else None
                    ),
                ):
                    pictures.append(item)
            elif _is_page_header_line(element, box):
                lines.append(item)
        return {
            key: [self.by_id[member] for member in members]
            for key, members in letterhead_groups(pictures, lines).items()
        }

    def _letterhead_block(self, members: list[ManifestElement]) -> Block:
        """One paragraph for a logo and its header lines, in place of the first of them.

        It replaces the picture too: the outputs never showed the logo's pixels.
        ``role`` and ``letterhead_members`` record the merge for audit.
        """
        block = self._block(members[0])
        lines = [
            (member.text or "").strip().rstrip(".,;")
            for member in members
            if member.type != "picture"
        ]
        block["type"] = "paragraph"
        block["text"] = self.texts.letterhead.format(lines=", ".join(lines))
        block.pop("alt_text", None)
        block["metadata"]["role"] = "header"
        block["metadata"]["letterhead_members"] = [member.id for member in members]
        return block

    # -- Text inside images ----------------------------------------------------

    def _ownership(self) -> dict[str, TextOwnership]:
        """Which picture owns each text; a decision recorded on the element wins."""
        standalone = any(
            element.type == "picture"
            and bool(element.metadata.get("injected_picture"))
            and not is_document_artifact(element.metadata.get("media_inspection"))
            and not is_document_artifact(element.metadata)
            for element in self.elements
        )
        ownership = analyze_visual_text_ownership(
            self.elements, page_boxes=self.boxes, standalone_image=standalone
        )
        for element in self.elements:
            recorded = element.metadata.get("visual_text_ownership")
            if recorded is not None:
                ownership[element.id] = TextOwnership(
                    element_id=element.id,
                    role=recorded["role"],
                    owner_id=recorded.get("owner_id"),
                    confidence=float(recorded.get("confidence", 1.0)),
                    reason=recorded.get("reason", ""),
                )
        return ownership

    def _scene_text_by_owner(
        self, ownership: Mapping[str, TextOwnership], letterhead_ids: set[str]
    ) -> dict[str, list[ManifestElement]]:
        """Texts read off an image, in reading order, by the picture that owns them.

        They leave the page flow whether or not the picture was described: what
        its description lacks goes to its alternative text. A picture merged
        into a letterhead is not rendered as an image, so it owns no text.
        """
        pictures = {
            element.id
            for element in self.elements
            if element.type == "picture" and element.id not in letterhead_ids
        }
        grouped: dict[str, list[ManifestElement]] = {}
        for element in sorted(self.elements, key=lambda item: item.reading_order):
            decision = ownership.get(element.id)
            if (
                element.type != "picture"
                and decision is not None
                and decision.role == "scene_text"
                and decision.owner_id in pictures
            ):
                grouped.setdefault(decision.owner_id, []).append(element)
        return grouped

    def _scene_text_residues(
        self, scene_text: Mapping[str, list[ManifestElement]]
    ) -> dict[str, tuple[str, ...]]:
        """Per picture, the text read off it that its description does not carry."""
        residues = {}
        for owner_id, members in scene_text.items():
            owner = self.by_id[owner_id]
            residue = scene_text_residue(
                (member.text for member in members),
                owner.text,
                owner.metadata.get("vision_elements") or (),
                described=_has_usable_description(owner),
            )
            if residue:
                residues[owner_id] = residue
        return residues

    def _with_scene_text(
        self, element: ManifestElement, residues: Mapping[str, tuple[str, ...]]
    ) -> ManifestElement:
        """A picture with the rest of its scene text appended to its own text, once."""
        residue = residues.get(element.id) if element.type == "picture" else None
        if not residue:
            return element
        base = (element.text or "").strip() or self.texts.undescribed_picture_with_text
        if not base.endswith((".", "!", "?", "\u2026")):
            base = f"{base}."
        line = self.texts.scene_text.format(fragments="; ".join(residue))
        return element.model_copy(update={"text": f"{base} {line}"})

    # -- Pages -----------------------------------------------------------------

    def _page_members(self) -> list[tuple[int, list[ManifestElement]]]:
        """Each page's elements; a page the document describes is kept even when empty."""
        if not self.pages:
            grouped: dict[int, list[ManifestElement]] = {}
            for element in self.elements:
                if element.id not in self.omitted:
                    grouped.setdefault(element.page_number or 1, []).append(element)
            return sorted(grouped.items())
        members = []
        for page in sorted(self.pages, key=lambda item: item.page_number):
            # A page can come without element ids; its number then tells them.
            listed = [self.by_id[key] for key in page.element_ids if key in self.by_id] or [
                element
                for element in self.elements
                if (element.page_number or 1) == page.page_number
            ]
            members.append(
                (page.page_number, [item for item in listed if item.id not in self.omitted])
            )
        return members

    def _page(
        self,
        number: int,
        members: list[ManifestElement],
        letterhead_blocks: Mapping[str, Block],
        ownership: dict[str, TextOwnership],
        residues: Mapping[str, tuple[str, ...]],
    ) -> Block:
        ordered = sorted(members, key=lambda item: item.reading_order)
        prepared = [
            self._with_scene_text(element, residues)
            for element in _without_repeated_descriptions(ordered, letterhead_blocks, ownership)
        ]
        blocks = self._blocks(prepared, letterhead_blocks)
        dedupe_callout_titles(blocks)
        # Read before the captions move: ``blocks_text`` leaves out a table's own caption.
        text = blocks_text(blocks, image_text=self.texts.image_in_page_text)
        blocks = self._with_table_captions(blocks)
        return {
            "page_number": number,
            "text": text,
            "blocks": blocks,
        }

    def _blocks(
        self, elements: list[ManifestElement], replacements: Mapping[str, Block]
    ) -> list[Block]:
        """Blocks of ``elements`` in order, with the text an undescribed picture held."""
        titles = callout_titles(elements)
        recovery = recover_empty_lettered_list_items(elements)
        on_page = {element.id: element for element in elements}
        blocks: list[Block] = []
        for element in elements:
            if element.id in replacements:
                blocks.append(replacements[element.id])
                continue
            if preamble := recovery.preambles.get(element.id):
                source_id, text = preamble
                source = on_page[source_id].model_copy(update={"text": text})
                blocks.append(self._block(source, titles))
            rest = recovery.consumed.get(element.id)
            if rest is not None:
                if not rest:
                    self.omitted[element.id] = "consumed_by_list"
                    continue
                element = element.model_copy(update={"text": rest})
            if recovered := recovery.items.get(element.id):
                text, marker = recovered
                metadata = {**element.metadata, "enumerated": True, "marker": marker}
                element = element.model_copy(update={"text": text, "metadata": metadata})
            block = self._block(element, titles)
            if block["type"] != "list" or any(item.strip() for item in block["items"]):
                blocks.append(block)
            else:
                self.omitted[element.id] = "empty_list_item"
            blocks.extend(self._block(kept) for kept in _text_kept_by_picture(element))
        return self._merged(blocks)

    def _with_table_captions(self, blocks: list[Block]) -> list[Block]:
        """Move the caption the extractor tied to a table on this page into the table.

        The exporters tie a caption to its table only from ``table_ast``. A table
        with several captions, or that already has another one, keeps them as
        paragraphs: none is lost, and which one names the table stays open.
        """
        tables = {block["id"]: block for block in blocks if block["type"] == "table"}
        captions: dict[str, list[Block]] = {}
        for block in blocks:
            element = self.by_id.get(block["id"])
            if element is None or element.type != "caption" or block["type"] != "paragraph":
                continue
            parent = element.parent_id
            if parent is not None and parent in tables and (element.text or "").strip():
                captions.setdefault(parent, []).append(block)
        moved = set()
        for table_id, found in captions.items():
            table = tables[table_id]
            text = found[0]["text"].strip()
            current = str(table["table_ast"].get("caption") or "").strip()
            if len(found) > 1 or current not in ("", text):
                continue
            table["table_ast"] = {**table["table_ast"], "caption": text}
            if spans := found[0]["metadata"].get("inline_math"):
                own = table["metadata"].get("inline_math") or []
                table["metadata"]["inline_math"] = [*own, *(s for s in spans if s not in own)]
            moved.add(found[0]["id"])
        self._omit(moved, "table_caption")
        return [block for block in blocks if block["id"] not in moved]

    def _merged(self, blocks: list[Block]) -> list[Block]:
        """Join each list's items, recording the ones that lost their own block."""
        sources = [(block, block["metadata"]["manifest_element_id"]) for block in blocks]
        merged = merge_list_blocks(blocks)
        kept = {id(block) for block in merged}
        groups: list[tuple[str, list[str]]] = []
        for block, element_id in sources:
            if id(block) in kept:
                groups.append((block["id"], [element_id]))
            else:
                groups[-1][1].append(element_id)
        self.merged_lists.extend(group for group in groups if len(group[1]) > 1)
        return merged

    # -- One block -------------------------------------------------------------

    def _block(self, element: ManifestElement, titles: Mapping[str, str] | None = None) -> Block:
        metadata = _block_metadata(element)
        block: Block = {
            "id": element.id,
            "source_location": _source_location(element),
            "metadata": metadata,
        }
        text = element.text or ""
        if element.type == "code":
            text = normalize_code_text(text)
        if callout := _callout_fields(metadata, text, titles or {}):
            if element.type == "code":
                # The callout still carries code for sanitation and the exporters.
                metadata["content_type"] = "code"
            return {**block, **callout}
        return {**block, **self._fields(element, text, metadata)}

    def _fields(self, element: ManifestElement, text: str, metadata: dict[str, Any]) -> Block:
        match element.type:
            case "title" | "heading":
                level = 1 if element.type == "title" else max(1, element.hierarchy_level)
                return {"type": "heading", "level": level, "text": text or element.raw_label}
            case "list_item":
                return _list_fields(text, metadata)
            case "table":
                return self._table_fields(text, metadata)
            case "picture":
                return {"type": "image", "alt_text": text or self.texts.undescribed_picture}
            case "code":
                return {"type": "code", "text": text}
            case "formula":
                if text:
                    return {"type": "math", "text": text}
                return {"type": "paragraph", "text": self.texts.formula_detected}
            case _:
                return {"type": "paragraph", "text": text or element.raw_label}

    def _table_fields(self, text: str, metadata: dict[str, Any]) -> Block:
        table_ast = normalize_strict_table_ast(metadata.get("table_ast"))
        rows = raw_rows_from_table_ast(table_ast) if table_ast else None
        if not rows:
            rows = [[text or self.texts.table_detected]]
            if table_ast is None:
                table_ast = table_ast_from_rows(rows)
        return {"type": "table", "rows": rows, "table_ast": table_ast}

    # -- Coverage --------------------------------------------------------------

    def _account_for_every_element(self, pages: list[Block]) -> None:
        """Every element has a block, is part of a list, or is omitted with a reason.

        An element may be listed on no page (a group, or one read across
        slides): it is reported, not refused.
        """
        shown = {
            block["metadata"]["manifest_element_id"] for page in pages for block in page["blocks"]
        }
        shown.update(key for _, members in self.merged_lists for key in members)
        # An empty item's picture text or a recovered preamble still shows it.
        self.omitted = {key: why for key, why in self.omitted.items() if key not in shown}
        listed = {key for page in self.pages for key in page.element_ids}
        for element in self.elements:
            if element.id in shown or element.id in self.omitted:
                continue
            if element.id in listed or not self.pages:
                raise LostElementError(element.id)
            self.omitted[element.id] = "not_on_a_page"


class PageTooDenseError(RuntimeError):
    """A page has more pictures and elements than can be compared in time."""


class LostElementError(RuntimeError):
    """The assembly dropped an element without a reason: a bug in this composition."""


def _unit_box(element: ManifestElement, pages: Mapping[int, PageDescriptor]) -> Box | None:
    """The element's first box as fractions of its page, top-left origin."""
    for item in element.provenance:
        if item.bbox is None:
            continue
        page = pages.get(item.page_number)
        if page is None:
            return None
        box = item.bbox
        return OrientedBox(
            box.left, box.top, box.right, box.bottom, box.coord_origin
        ).page_fractions(page.width, page.height)
    return None


def _left_out(element: ManifestElement) -> str | None:
    """Why an element adds nothing to the document, whatever surrounds it."""
    if element.metadata.get("blank_page"):
        return "blank_page"
    if element.metadata.get("negation_overlay"):
        return "negation_overlay"
    if is_unstructured_page_placeholder(element.raw_label, element.metadata):
        return "uninspected_page"
    return None


def _is_marked_furniture(element: ManifestElement) -> bool:
    return (
        element_role(element) in {"header", "footer", "page_number"}
        or reading_role(element.type, element.raw_label) != "body"
        or element.metadata.get("content_layer") == "furniture"
    )


def _is_page_header_line(element: ManifestElement, box: Box) -> bool:
    """A line marked as page header; ``furniture`` alone counts only in the top margin."""
    if not (element.text or "").strip():
        return False
    if (
        element_role(element) == "header"
        or reading_role(element.type, element.raw_label) == "header"
    ):
        return True
    return (
        element.metadata.get("content_layer") == "furniture"
        and (box[1] + box[3]) / 2 < PAGE_NUMBER_MARGIN
    )


def _has_usable_description(element: ManifestElement) -> bool:
    if element.type != "picture" or element.metadata.get("vision_failure_reason"):
        return False
    if element.metadata.get("vision_description_complete"):
        return bool((element.text or "").strip())
    return has_meaningful_text(element)


def _without_repeated_descriptions(
    elements: list[ManifestElement],
    letterhead_blocks: Mapping[str, Block],
    ownership: dict[str, TextOwnership],
) -> list[ManifestElement]:
    """Pictures without the sentences of their description the page already says."""
    updated = []
    for element in elements:
        if (
            element.type == "picture"
            and element.id not in letterhead_blocks
            and (element.text or "").strip()
        ):
            recorded = element.metadata.get("surrounding_text")
            surrounding = (
                tuple(recorded)
                if recorded
                else collect_picture_context(element.id, elements, ownership).surrounding_text
            )
            if surrounding:
                text = deduplicate_picture_description(element.text or "", surrounding)
                element = element.model_copy(update={"text": text})
        updated.append(element)
    return updated


def _text_kept_by_picture(element: ManifestElement) -> list[ManifestElement]:
    """The text a picture took from the slide, as paragraphs, when it went undescribed.

    Only the vision model's description stands for that text; an alternative
    text the extractor gave does not.
    """
    if element.type != "picture" or (
        element.metadata.get("vision_description_complete") and (element.text or "").strip()
    ):
        return []
    replaced = element.metadata.get("replaced_text")
    texts = (
        [line for line in replaced.splitlines() if line.strip()]
        if replaced and replaced.strip()
        else list(element.metadata.get("figure_labels") or [])
    )
    return [
        ManifestElement(
            id=f"{element.id}-kept-{index:03d}",
            type="paragraph",
            raw_label="paragraph",
            reading_order=element.reading_order,
            hierarchy_level=element.hierarchy_level,
            text=text,
            page_number=element.page_number,
            provenance=element.provenance,
            metadata={"kept_from_undescribed_picture": element.id},
        )
        for index, text in enumerate(texts, start=1)
    ]


def _block_metadata(element: ManifestElement) -> dict[str, Any]:
    metadata = {
        "raw_label": element.raw_label,
        "source_ref": element.source_ref,
        "parent_id": element.parent_id,
        "confidence": element.confidence,
        "manifest_element_id": element.id,
        **{key: value for key, value in element.metadata.items() if key not in _UNRETURNED_KEYS},
    }
    return {key: _without_link_mark(value) for key, value in metadata.items()}


def _without_link_mark(value: Any) -> Any:
    """``#/texts/1`` as ``/texts/1``, at any depth."""
    if isinstance(value, str) and value.startswith("#/"):
        return value[1:]
    if isinstance(value, list):
        return [_without_link_mark(item) for item in value]
    if isinstance(value, dict):
        return {key: _without_link_mark(item) for key, item in value.items()}
    return value


def _source_location(element: ManifestElement) -> dict[str, Any]:
    if not element.provenance:
        return {}
    provenance = element.provenance[0]
    location: dict[str, Any] = {"page_number": provenance.page_number}
    if provenance.bbox is not None:
        location["bbox"] = {
            side: getattr(provenance.bbox, side) for side in ("left", "top", "right", "bottom")
        }
    return location


def _callout_fields(
    metadata: Mapping[str, Any], text: str, titles: Mapping[str, str]
) -> Block | None:
    callout_id = metadata.get("callout_id")
    if (
        not callout_id
        or str(metadata.get("callout_role", "")).lower() == "title"
        or metadata.get("slide_role") in _NON_CALLOUT_SLIDE_ROLES
    ):
        return None
    kind = str(metadata.get("callout_type", "note")).lower()
    title = titles.get(callout_id) or str(metadata.get("callout_title", "")).strip()
    return {
        "type": "warning" if kind in _WARNING_CALLOUT_TYPES else "note",
        "title": title,
        "text": text,
    }


def _list_fields(text: str, metadata: Mapping[str, Any]) -> Block:
    ordered = bool(metadata.get("enumerated"))
    fields: Block = {"type": "list", "ordered": ordered, "items": [text] if text else []}
    numbering = marker_numbering(metadata.get("marker")) if ordered else None
    if numbering is not None:
        start, style = numbering
        if start > 1:
            fields["start"] = start
        if style != "decimal":
            fields["numbering"] = style
    return fields


__all__ = [
    "AssembledDocument",
    "AssemblyTexts",
    "LostElementError",
    "PageTooDenseError",
    "assemble_pages",
]
