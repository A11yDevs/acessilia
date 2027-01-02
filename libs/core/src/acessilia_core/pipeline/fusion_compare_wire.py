"""The ``fusion-compare@1`` wire: strict projections in, verified evidence out.

Since #1130 (C-05 of the accepted F2/F3 design for #804) the Toolbox computes
the four dual-source comparisons the Core used to run over
``docstruct.fusion.{skeleton,similarity,noise,judge}``,
``docstruct.fusion.adjudication`` and ``docstruct.tables.ast``: the page's
reading order (``skeleton_order``), the source of each table
(``table_select``), the primary-only text a routed page lost
(``rescue_omitted``) and whether two transcriptions diverge enough to need the
VLM judge (``judge_prefilter``). This module builds the requests the published
``document.fusion.compare@1`` contract accepts and verifies the answers; it
never computes a comparison itself.

Division of work (ADR-0032, ``D-F2-3``):

- **The capability compares.** One operation per request, ``strategy="default"``,
  an opaque calibrated bundle the Core never sets. ``context.input_digest`` is
  the digest of the ``pages`` array exactly as serialized, and the capability
  echoes it in ``binding``.
- **The Core adopts.** What a recommendation changes, the ids it generates, the
  splice, the renumbering and the obligation it replans for all stay in the
  Core (:mod:`acessilia_core.pipeline.handlers.{order,fusion,rescue,judge}`);
  the capability returns evidence and a recommendation only. The
  calibrated-pair guard runs before every call and never reads a direction from
  ``context.primary_provider``/``secondary_provider``: those are provenance.
- **Nothing local replaces it.** A refused or unavailable capability is the
  method's existing failure through
  :mod:`acessilia_core.pipeline.toolbox_fusion_compare`, never a local
  ``docstruct`` computation (fail closed, #804 MG-07).

Roles. ``primary_elements`` is the page *as the manifest carries it*, the page
the result applies to; ``secondary_elements`` is the other transcription, used
to compare against or to recover from. The projection is strict -- ``id``,
``type``, ``text``, ``parent_id``, ``bbox`` and ``table_ast`` -- and the array
order *is* the reading order: no per-element ``reading_order``,
``page_number`` or ``metadata`` travels. The page geometry travels once, as
``primary_size``/``secondary_size``, because the pairing normalizes the boxes
with it.

Batching bounds: 12 MiB of serialized request, 2,000 pages, and 2,000 elements
per side summed over the pages. A logical operation is split into whole-page
batches in reading order (see
:func:`acessilia_core.pipeline.toolbox_fusion_compare.compare_operation`); a
single page that alone exceeds a bound degrades its obligation explicitly
instead of being split in the middle of a per-page decision.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from acessilia_core.hashing import canonical_json
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest

#: The published contract this module speaks.
CONTRACT = "fusion-compare@1"
#: The only strategy the Core asks for: the calibrated default bundle.
STRATEGY = "default"
#: The published per-request bounds (contract section 8).
MAX_REQUEST_BYTES = 12 * 1024 * 1024
MAX_ELEMENT_ID_LENGTH = 256
MAX_ELEMENTS_PER_SIDE = 2_000
MAX_PAGES = 2_000
#: The composition the result must have been produced by.
COMPOSITION = "fusion-compare/1.0.0"
#: ``binding.versions`` keys the published contract carries. A version outside
#: them is a later contract, not this one.
VERSION_KEYS = ("composition", "docstruct", "provider", "strategy")

Operation = Literal["skeleton_order", "table_select", "rescue_omitted", "judge_prefilter"]
OPERATIONS: tuple[Operation, ...] = (
    "skeleton_order",
    "table_select",
    "rescue_omitted",
    "judge_prefilter",
)

#: The element types the published contract accepts.
ELEMENT_TYPES = frozenset(
    {
        "title",
        "heading",
        "paragraph",
        "list_item",
        "table",
        "picture",
        "formula",
        "code",
        "caption",
        "footnote",
        "page_header",
        "page_footer",
        "checkbox",
        "key_value",
        "form",
        "group",
        "unknown",
    }
)
SCOPES = frozenset({"none", "row", "col", "rowgroup", "colgroup"})
COORD_ORIGINS = frozenset({"TOPLEFT", "BOTTOMLEFT", "UNKNOWN"})
TABLE_SECTIONS = ("header", "body", "footer")


class CompareRequestTooLarge(ValueError):
    """One page alone exceeds the published request bounds.

    The obligation degrades explicitly: the Core refuses to split a single
    page's decision in the middle, and reports the unit that does not fit.
    """

    def __init__(self, unit: str) -> None:
        super().__init__(
            f"fusion-compare cannot carry {unit} within the published request bounds"
        )
        self.unit = unit


# ── The page as the request carries it ───────────────────────────────────────

@dataclass(frozen=True)
class PageInput:
    """One page as submitted, and the ids the answer must refer to.

    Parsers verify a page's answer against exactly this: the ids it sent, in
    the order it sent them, so a stale or foreign answer is never applied.
    """

    page_number: int
    payload: dict[str, Any]
    primary_ids: tuple[str, ...]
    primary_types: tuple[str, ...]
    secondary_ids: tuple[str, ...]
    secondary_types: tuple[str, ...]


def page_input(
    page_number: int,
    *,
    primary: Sequence[dict[str, Any]],
    secondary: Sequence[dict[str, Any]] = (),
    primary_size: dict[str, float] | None = None,
    secondary_size: dict[str, float] | None = None,
) -> PageInput:
    """One ready-to-send page and the ids its answer must refer to."""
    return PageInput(
        page_number=page_number,
        payload={
            "page_number": page_number,
            "primary_size": primary_size,
            "secondary_size": secondary_size,
            "primary_elements": list(primary),
            "secondary_elements": list(secondary),
        },
        primary_ids=tuple(str(item["id"]) for item in primary),
        primary_types=tuple(str(item["type"]) for item in primary),
        secondary_ids=tuple(str(item["id"]) for item in secondary),
        secondary_types=tuple(str(item["type"]) for item in secondary),
    )


# ── Projection ───────────────────────────────────────────────────────────────

def _decimal(value: Any) -> float | None:
    """A finite number as it will be serialized, or ``None``.

    ``isfinite`` states the intent: the contract refuses NaN and the infinities,
    and a value the Core cannot serialize as a finite number is not sent.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def page_size(width: Any, height: Any) -> dict[str, float] | None:
    """The published ``PageSize`` of one page, or ``None`` when unknown.

    The pairing needs the geometry to normalize a box; without it the
    capability compares by text only, exactly as the Core did.
    """
    size_width, size_height = _decimal(width), _decimal(height)
    if size_width is None or size_height is None:
        return None
    if size_width <= 0 or size_height <= 0:
        return None
    return {"width": size_width, "height": size_height}


def manifest_page_size(
    manifest: ProcessingManifest, page_number: int | None
) -> dict[str, float] | None:
    """The size of one page of the manifest: the geometry of the page it carries."""
    page = next(
        (item for item in manifest.pages if item.page_number == page_number), None
    )
    return None if page is None else page_size(page.width, page.height)


def recorded_page_size(
    sizes: Mapping[int, tuple[float, float]], page_number: int | None
) -> dict[str, float] | None:
    """The size of one page of a recorded extraction (``_SecondaryExtraction.sizes``)."""
    size = sizes.get(page_number) if page_number is not None else None
    return None if size is None else page_size(size[0], size[1])


def _field(raw: Any, key: str) -> Any:
    """One field of a box, read from a mapping or from the manifest's model."""
    if isinstance(raw, Mapping):
        return raw.get(key)
    return getattr(raw, key, None)


def _bbox(raw: Any) -> dict[str, Any] | None:
    """The published ``BoundingBox`` of one provenance item, or ``None``."""
    corners: dict[str, Any] = {}
    for key in ("left", "top", "right", "bottom"):
        value = _decimal(_field(raw, key))
        if value is None:
            return None
        corners[key] = value
    origin = _field(raw, "coord_origin")
    corners["coord_origin"] = origin if origin in COORD_ORIGINS else "UNKNOWN"
    return corners


def _provenance_bbox(
    provenance: Iterable[Any], *, page_number: int, page_of: Any
) -> dict[str, Any] | None:
    """The first box of the element, when it lies on the page it belongs to.

    A box from another page is not sent: the request carries one geometry per
    side, so normalizing it with this page's would place the element where it
    is not, and the pairing would follow the wrong position.
    """
    for item in provenance:
        box = item.get("bbox") if isinstance(item, Mapping) else getattr(item, "bbox", None)
        if box is None:
            continue
        if page_of(item) != page_number:
            return None
        return _bbox(box)
    return None


def _element_type(raw: Any) -> str:
    """The element type in the published enumeration (unknown otherwise)."""
    return raw if isinstance(raw, str) and raw in ELEMENT_TYPES else "unknown"


def _identifier(value: Any) -> str | None:
    """A run of 1 to 256 characters, as the schema asks; ``None`` otherwise."""
    if isinstance(value, str) and 1 <= len(value) <= 256:
        return value
    return None


def table_ast_payload(raw: Any) -> dict[str, Any] | None:
    """The published ``TableAst`` of a Core table, or ``None``.

    The Core keeps the table AST as metadata on a table element. Only the
    sections and cell fields the contract types travel, and a table without a
    body is not one the capability can rank: it is sent as no AST, exactly as
    an element the Core has no structure for.
    """
    if not isinstance(raw, Mapping):
        return None
    payload: dict[str, Any] = {}
    caption = raw.get("caption")
    if isinstance(caption, str) and caption.strip():
        payload["caption"] = caption.strip()
    for section in TABLE_SECTIONS:
        rows = raw.get(section)
        if not isinstance(rows, list):
            continue
        normalized = [
            {"cells": cells} for cells in (_cells(row) for row in rows) if cells
        ]
        if normalized:
            payload[section] = normalized
    return payload if payload.get("body") else None


def _cells(row: Any) -> list[dict[str, Any]]:
    """The cells of one table row in the published form (empty when unusable)."""
    if not isinstance(row, Mapping):
        return []
    raw_cells = row.get("cells")
    if not isinstance(raw_cells, list):
        return []
    return [cell for cell in (_cell(item) for item in raw_cells) if cell is not None]


def _cell(raw: Any) -> dict[str, Any] | None:
    """One table cell in the published form, or ``None`` when it cannot be read."""
    if not isinstance(raw, Mapping) or "text" not in raw:
        return None
    cell: dict[str, Any] = {"text": str(raw.get("text", "")).strip()}
    if isinstance(raw.get("header"), bool):
        cell["header"] = raw["header"]
    if raw.get("scope") in SCOPES:
        cell["scope"] = raw["scope"]
    for key in ("rowspan", "colspan"):
        span = raw.get(key)
        if type(span) is int and span >= 1:
            cell[key] = span
    return cell


def element_payload(
    element: ManifestElement, *, page_number: int
) -> dict[str, Any]:
    """The strict projection of one manifest element.

    ``metadata``, ``reading_order``, ``page_number`` and every other field stay
    in the Core: the array order is the reading order, and the element belongs
    to the page that carries it.
    """
    return _element(
        identifier=_identifier(element.id) or "",
        element_type=_element_type(element.type),
        text=element.text,
        parent_id=_identifier(element.parent_id),
        bbox=_provenance_bbox(
            element.provenance,
            page_number=page_number,
            page_of=lambda item: getattr(item, "page_number", None),
        ),
        table_ast=table_ast_payload((element.metadata or {}).get("table_ast")),
    )


def raw_element_payload(raw: Mapping[str, Any], *, page_number: int) -> dict[str, Any]:
    """The strict projection of one block of a recorded extraction.

    The blocks of the secondary extraction artifact (and the primary rows a
    routed page replaced) are raw Toolbox elements: same fields, read from a
    mapping instead of the manifest model.
    """
    return _element(
        identifier=_identifier(raw.get("id")) or "",
        element_type=_element_type(raw.get("type")),
        text=raw.get("text") if isinstance(raw.get("text"), str) else None,
        parent_id=_identifier(raw.get("parent_id")),
        bbox=_provenance_bbox(
            raw.get("provenance") or (),
            page_number=page_number,
            page_of=lambda item: _page_of(item, raw),
        ),
        table_ast=table_ast_payload((raw.get("metadata") or {}).get("table_ast"))
        if raw.get("type") == "table"
        else None,
    )


def _page_of(item: Any, raw: Mapping[str, Any]) -> Any:
    """The page a raw provenance item is on (the element's, when it omits it)."""
    if isinstance(item, Mapping) and item.get("page_number") is not None:
        return item.get("page_number")
    return raw.get("page_number")


def _element(
    *,
    identifier: str,
    element_type: str,
    text: str | None,
    parent_id: str | None,
    bbox: dict[str, Any] | None,
    table_ast: dict[str, Any] | None,
) -> dict[str, Any]:
    """One published ``Element``, with every field the schema requires."""
    return {
        "id": identifier,
        "type": element_type,
        "text": text,
        "parent_id": parent_id,
        # A table AST outside a table is refused by the contract.
        "bbox": bbox,
        "table_ast": table_ast if element_type == "table" else None,
    }


def unique_ids(pages: Sequence[PageInput]) -> tuple[PageInput, ...]:
    """The request's pages with an id for every element, unique per side.

    The published contract requires 1 to 256 characters and no repetition
    across the whole request. A primary element keeps the manifest id the
    handlers resolve their answer against; one the contract cannot carry is
    refused rather than renamed, because renaming it would leave a
    recommendation the Core could not match to its element. A secondary block
    -- the recorded extraction's own element, or the primary rows a routed page
    replaced -- keeps its id when it is usable and unique, and is named after
    its position otherwise: the Core resolves it by index, so only its
    uniqueness matters.
    """
    seen_secondary: set[str] = set()
    result: list[PageInput] = []
    for page in pages:
        primary = [_checked_primary(element, page) for element in page.payload["primary_elements"]]
        secondary = [
            _positional(element, page, index, seen_secondary)
            for index, element in enumerate(page.payload["secondary_elements"])
        ]
        payload = {**page.payload, "primary_elements": primary, "secondary_elements": secondary}
        result.append(
            replace(
                page,
                payload=payload,
                primary_ids=tuple(str(element["id"]) for element in primary),
                secondary_ids=tuple(str(element["id"]) for element in secondary),
            )
        )
    return tuple(result)


def _checked_primary(element: dict[str, Any], page: PageInput) -> dict[str, Any]:
    """A primary element the contract can carry, under the manifest's own id."""
    identifier = element["id"]
    if not isinstance(identifier, str) or not 1 <= len(identifier) <= MAX_ELEMENT_ID_LENGTH:
        raise ValueError(
            "fusion-compare cannot carry element "
            f"{identifier!r} of page {page.page_number}: the contract accepts ids "
            f"of 1 to {MAX_ELEMENT_ID_LENGTH} characters"
        )
    return element


def _positional(
    element: dict[str, Any], page: PageInput, index: int, seen: set[str]
) -> dict[str, Any]:
    """A secondary element, named after its position when its id is unusable."""
    identifier = element["id"]
    if (
        not isinstance(identifier, str)
        or not 1 <= len(identifier) <= MAX_ELEMENT_ID_LENGTH
        or identifier in seen
    ):
        identifier = f"secondary-p{page.page_number}-{index + 1}"
    seen.add(identifier)
    return element if element["id"] == identifier else {**element, "id": identifier}


# ── Requests ─────────────────────────────────────────────────────────────────


def pages_digest(pages: Sequence[dict[str, Any]]) -> str:
    """``context.input_digest`` of the ``pages`` value exactly as it is sent.

    The capability recomputes it over the parsed ``pages`` of the request and
    refuses a mismatch (``invalid_input``), so this is the one place the Core
    binds a request to the pages it carries.
    """
    canonical = canonical_json(list(pages)).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def build_request(
    operation: Operation,
    context: Mapping[str, str],
    pages: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """One ``fusion-compare-request@1`` object for ``pages``."""
    return {
        "contract": CONTRACT,
        "operation": operation,
        "strategy": STRATEGY,
        "context": {**context, "input_digest": pages_digest(list(pages))},
        "pages": list(pages),
    }


__all__ = [
    "COMPOSITION",
    "CONTRACT",
    "ELEMENT_TYPES",
    "MAX_ELEMENT_ID_LENGTH",
    "MAX_ELEMENTS_PER_SIDE",
    "MAX_PAGES",
    "MAX_REQUEST_BYTES",
    "OPERATIONS",
    "STRATEGY",
    "VERSION_KEYS",
    "CompareRequestTooLarge",
    "Operation",
    "PageInput",
    "build_request",
    "element_payload",
    "manifest_page_size",
    "page_input",
    "page_size",
    "pages_digest",
    "raw_element_payload",
    "recorded_page_size",
        "table_ast_payload",
    "unique_ids",
]
