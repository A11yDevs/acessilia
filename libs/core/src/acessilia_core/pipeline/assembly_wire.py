"""What travels to ``document.canonical.prepare@1`` and what stays in the Core.

The capability reads a closed list of metadata and refuses anything else. The
Core sends those keys, reduced to what the contract accepts, and keeps the
others: it puts back the ones it knows by ``manifest_element_id`` once the
answer is accepted. A key it does not know stays in the manifest, and only its
name is logged. No local path, error text or image byte is ever sent.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    LOG_ASSEMBLY_SOURCE_REFERENCES_LEFT_OUT,
    LOG_ASSEMBLY_TABLE_KEYS_LEFT_OUT,
    LOG_ASSEMBLY_UNKNOWN_KEYS,
)
from acessilia_core.logger import logger
from acessilia_core.manifest.derived import (
    FORMULA_CAUSAL_DELIVERY,
    FORMULA_CONVERSION_CONTEXT,
    FORMULA_READING_FAILED,
    FORMULA_UNVALIDATED,
)
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.enrichment.common import FORMULA_READING_REFUSED
from acessilia_core.pipeline.enrichment.formula_evidence import CROP_REF
from acessilia_core.pipeline.unread_formulas import UNREAD_FORMULA

#: The metadata the composition reads and returns as received.
SENT_KEYS = frozenset({
    "artifact_nature", "blank_page", "callout_id", "callout_role", "callout_title",
    "callout_type", "content_layer", "content_type", "enumerated", "equation_number",
    "figure_labels", "injected_picture", "inline_math", "marker", "mathml",
    "original_heading_level", "replaced_text", "role", "slide_role", "surrounding_text",
    "table_ast", "unstructured_page", "verbalization", "vision_description_complete",
    "vision_elements", "vision_failure_reason", "vision_institutional_logo",
    "visual_text_ownership",
})
#: Sent with an element, reduced to the fact that is read, and never returned.
REDUCED_KEYS = frozenset({"media_inspection", "negation_overlay"})
#: What a block says of its element. In an element these are fields, not metadata.
ELEMENT_KEYS = frozenset({
    "confidence", "manifest_element_id", "parent_id", "raw_label", "source_ref",
})
#: What the composition writes in a block.
WRITTEN_KEYS = frozenset({
    "inline_math_promoted", "kept_from_undescribed_picture", "letterhead_members",
})
#: Kept in the Core and put back in the document: known, delivered, and not read
#: by the composition.
RETAINED_KEYS = REDUCED_KEYS | frozenset({
    "chunk_count", "chunk_index", "chunk_verse", "confidence_available", "data_confidence",
    "data_language", "data_warnings", "demoted_from_heading", "docling_class",
    "figure_label_ids", "formula_classification", "formula_commitment",
    "formula_recognition", "formula_recognition_failure", "formula_text_layer",
    "fusion_provider", "heading_repaired", "inline_math_detection", "inline_math_stale",
    "is_callout_title", "latex_markup", "line_numbers", "merged_picture_ids",
    "negation_overlays", "norm_fixed", "original_parent_ref", "original_raw_label",
    "original_text", "original_type", "page_inspection", "page_judgement", "provider",
    "region_inspection", "replaced_element_ids", "rescued_by", "rotation_degrees",
    "slide_title", "slide_visual", "split_from", "src", "table_ast_replaced",
    "table_column_count", "table_has_header", "table_linearization_hint",
    "table_read_failure", "table_review", "table_row_count", "table_source",
    "table_source_reason", "tailjoin_sources", "tailjoined", "unicode_repair",
    UNREAD_FORMULA, "verse",
    "verse_blocks", "verse_chunk", "verse_kind", "verse_lines", "verse_nums",
    "vision_confidence", "vision_language", "vision_warnings",
})
#: Kept in the manifest and never delivered: how a result was produced, where a
#: crop was saved, and errors as a provider raised them, which may name a host.
UNDELIVERED_KEYS = frozenset({
    CROP_REF, FORMULA_CAUSAL_DELIVERY, FORMULA_CONVERSION_CONTEXT, FORMULA_READING_FAILED,
    FORMULA_READING_REFUSED, FORMULA_UNVALIDATED, "region_crop", "vision_failure_detail",
})

#: The reason sent for a picture whose recorded one is no code. The key's
#: presence is what tells the composition that the picture was not described.
UNKNOWN_FAILURE = "unknown_failure"

_FLAGS = frozenset({
    "blank_page", "injected_picture", "unstructured_page", "vision_description_complete",
})
_SOURCE_REF = re.compile(
    r"#?/(?:body|furniture|(?:texts|groups|pictures|tables|key_value_items|form_items"
    r"|field_regions|field_items|tracks|elements|teleocr)/[0-9]{1,9})"
)
_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_SCOPES = frozenset({"none", "row", "col", "rowgroup", "colgroup"})
_SPAN_LIMITS = {"rowspan": 10_000, "colspan": 1_000}
_SECTIONS = ("header", "body", "footer")


class AssemblyRequestError(ValueError):
    """An element whose metadata would override what a block says of its element."""


@dataclass
class Projection:
    """A request's ``structure`` and what the Core keeps out of it, by element id."""

    structure: dict[str, Any]
    retained: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Names of keys nobody listed, of table properties outside the contract and
    #: ids of elements whose ``source_ref`` points outside the extraction.
    unknown_keys: set[str] = field(default_factory=set)
    table_keys: set[str] = field(default_factory=set)
    outside_references: set[str] = field(default_factory=set)

    def log(self) -> None:
        """Say what was left out, by name only."""
        for message, names in (
            (LOG_ASSEMBLY_UNKNOWN_KEYS, self.unknown_keys),
            (LOG_ASSEMBLY_TABLE_KEYS_LEFT_OUT, self.table_keys),
            (LOG_ASSEMBLY_SOURCE_REFERENCES_LEFT_OUT, self.outside_references),
        ):
            if names:
                logger.warning(t(message).format(names=", ".join(sorted(names))))


def project_manifest(manifest: ProcessingManifest) -> Projection:
    """The accepted elements of ``manifest`` as ``representation: elements``."""
    projection = Projection({
        "representation": "elements",
        "pages": [
            page.model_dump(mode="json", include={"page_number", "width", "height", "element_ids"})
            for page in manifest.pages
        ],
        "elements": [],
    })
    for element in manifest.elements:
        if overriding := ELEMENT_KEYS & element.metadata.keys():
            raise AssemblyRequestError(
                f"element {element.id} repeats its own fields in its metadata: "
                + ", ".join(sorted(overriding))
            )
        projection.structure["elements"].append({
            **element.model_dump(mode="json", exclude={"metadata", "parent_ref"}),
            "source_ref": _source_ref(element.source_ref, element.id, projection),
            "metadata": {
                **_project_metadata(element.metadata, element.id, projection),
                **_reduced(element.metadata),
            },
        })
    return projection


def project_pages(pages: list[dict[str, Any]], text: str) -> Projection:
    """Pages assembled before, from the cache, as ``representation: pages``."""
    projection = Projection({"representation": "pages", "text": text, "pages": []})
    for page in pages:
        blocks = []
        for block in page["blocks"]:
            metadata = block["metadata"]
            element_id = metadata.get("manifest_element_id")
            sent = _project_metadata(metadata, element_id, projection)
            sent.update({
                key: metadata[key]
                for key in (ELEMENT_KEYS | WRITTEN_KEYS) - {"source_ref"}
                if key in metadata
            })
            if "source_ref" in metadata:
                sent["source_ref"] = _source_ref(metadata["source_ref"], element_id, projection)
            projected = {**block, "metadata": sent}
            if "table_ast" in block:
                projected["table_ast"] = _project_table(block["table_ast"], projection)
            blocks.append(projected)
        projection.structure["pages"].append({
            "page_number": page["page_number"], "text": page["text"], "blocks": blocks,
        })
    return projection


def _project_metadata(
    metadata: Mapping[str, Any], element_id: str | None, projection: Projection
) -> dict[str, Any]:
    """The keys the composition reads; the known others go to ``projection.retained``.

    A block that names no element, only in a cached page, has no id to be put
    back by, so nothing is kept of it.
    """
    sent: dict[str, Any] = {}
    kept: dict[str, Any] = {}
    for key, value in metadata.items():
        if key in SENT_KEYS:
            _project_value(sent, key, value, projection)
        elif key in RETAINED_KEYS:
            kept[key] = without_link_mark(value)
        elif key not in UNDELIVERED_KEYS | ELEMENT_KEYS | WRITTEN_KEYS:
            projection.unknown_keys.add(key)
    if not element_id:
        return sent
    before = projection.retained.setdefault(element_id, kept)
    if before != kept:
        # One element's blocks in a cached page: put back by id, they must agree.
        raise AssemblyRequestError(f"blocks of element {element_id} disagree on its metadata")
    return sent


def _reduced(metadata: Mapping[str, Any]) -> dict[str, Any]:
    """The fact the composition reads of each key in :data:`REDUCED_KEYS`."""
    facts: dict[str, Any] = {}
    if "negation_overlay" in metadata:
        facts["negation_overlay"] = bool(metadata["negation_overlay"])
    if isinstance(inspection := metadata.get("media_inspection"), Mapping):
        facts["media_inspection"] = {"artifact_nature": inspection.get("artifact_nature")}
    return facts


def _project_value(
    sent: dict[str, Any], key: str, value: Any, projection: Projection
) -> None:
    if key in _FLAGS:
        value = bool(value)
    elif key == "table_ast":
        value = _project_table(value, projection)
    elif key == "vision_failure_reason" and value is not None:
        value = value if _is_code(value) else UNKNOWN_FAILURE
    elif key == "visual_text_ownership" and value is not None:
        if not isinstance(value, Mapping) or not _is_code(value.get("role")):
            return
        value = {
            name: value[name]
            for name in ("role", "owner_id", "confidence", "reason")
            if name in value
        }
        if "reason" in value and not _is_code(value["reason"]):
            value["reason"] = ""
    sent[key] = value


def _is_code(value: Any) -> bool:
    return bool(isinstance(value, str) and _CODE.fullmatch(value))


def _source_ref(value: Any, element_id: str | None, projection: Projection) -> str | None:
    """A reference into the extraction; anything else may be a path and is not sent."""
    if value is None or (isinstance(value, str) and _SOURCE_REF.fullmatch(value)):
        return value
    projection.outside_references.add(element_id or "(no id)")
    return None


# -- Tables -------------------------------------------------------------------


def _project_table(raw: Any, projection: Projection) -> dict[str, Any] | None:
    """The properties of ``raw`` the contract has; ``None`` without a body to show.

    It never raises: what the assembly has always ignored, a cell without
    ``text`` and a row left without cells, is dropped here too.
    """
    if not isinstance(raw, Mapping):
        return None
    dropped = projection.table_keys
    dropped.update(f"table.{key}" for key in raw.keys() - {"caption", "metadata", *_SECTIONS})
    table: dict[str, Any] = {}
    if isinstance(raw.get("caption"), str):
        table["caption"] = raw["caption"]
    for name in _SECTIONS:
        rows = raw.get(name)
        cells = [_project_row(row, dropped) for row in rows] if isinstance(rows, list) else []
        if kept := [{"cells": row} for row in cells if row]:
            table[name] = kept
    if isinstance(metadata := raw.get("metadata"), Mapping):
        dropped.update(f"table.metadata.{key}" for key in metadata.keys() - {"warnings"})
        warnings = metadata.get("warnings")
        if isinstance(warnings, list) and all(isinstance(item, str) for item in warnings):
            table["metadata"] = {"warnings": warnings}
    return table if "body" in table else None


def _project_row(row: Any, dropped: set[str]) -> list[dict[str, Any]]:
    if not isinstance(row, Mapping) or not isinstance(row.get("cells"), list):
        return []
    dropped.update(f"row.{key}" for key in row.keys() - {"cells"})
    return [
        _project_cell(cell, dropped)
        for cell in row["cells"]
        if isinstance(cell, Mapping) and "text" in cell
    ]


def _project_cell(cell: Mapping[str, Any], dropped: set[str]) -> dict[str, Any]:
    # An empty cell stays: without it the others would move one column.
    text = cell["text"]
    projected: dict[str, Any] = {"text": "" if text is None else str(text)}
    if isinstance(cell.get("header"), bool):
        projected["header"] = cell["header"]
    if isinstance(cell.get("scope"), str) and cell["scope"] in _SCOPES:
        projected["scope"] = cell["scope"]
    for name, limit in _SPAN_LIMITS.items():
        if type(span := cell.get(name)) is int and 1 <= span <= limit:
            projected[name] = span
    metadata = cell.get("metadata")
    if not isinstance(metadata, Mapping):
        metadata = {}
    column = metadata.get("column_index")
    if type(column) is int and 0 <= column <= 999:
        projected["metadata"] = {"column_index": column}
        dropped.update(f"cell.metadata.{key}" for key in metadata.keys() - {"column_index"})
    dropped.update(
        f"cell.{key}" for key, value in cell.items() if key not in projected and value is not None
    )
    return projected


# -- Putting back -------------------------------------------------------------


def without_link_mark(value: Any) -> Any:
    """``#/texts/1`` as ``/texts/1``, at any depth, as every block carries it."""
    if isinstance(value, str) and value.startswith("#/"):
        return value[1:]
    if isinstance(value, list):
        return [without_link_mark(item) for item in value]
    if isinstance(value, dict):
        return {key: without_link_mark(item) for key, item in value.items()}
    return value


def block_metadata(blocks: Iterable[Mapping[str, Any]]) -> Iterator[dict[str, Any]]:
    """The metadata of each of ``blocks`` that names the element it came from."""
    for block in blocks:
        metadata = block.get("metadata")
        if isinstance(metadata, dict) and metadata.get("manifest_element_id"):
            yield metadata


def section_metadata(sections: Iterable[Mapping[str, Any]]) -> Iterator[dict[str, Any]]:
    """The same for ``sections``, their blocks and the sections inside them."""
    for section in sections:
        yield from block_metadata([section])
        yield from block_metadata(section.get("blocks", ()))
        yield from section_metadata(section.get("children", ()))


def put_back(metadata: Iterable[dict[str, Any]], retained: Mapping[str, Mapping[str, Any]]) -> None:
    """Complete each block's metadata with what the Core kept of its element."""
    for item in metadata:
        item.update(retained.get(item["manifest_element_id"], {}))


__all__ = [
    "RETAINED_KEYS",
    "SENT_KEYS",
    "AssemblyRequestError",
    "Projection",
    "block_metadata",
    "project_manifest",
    "project_pages",
    "put_back",
    "section_metadata",
    "without_link_mark",
]
