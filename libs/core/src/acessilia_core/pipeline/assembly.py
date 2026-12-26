"""The delivered document, assembled by ``document.canonical.prepare@1`` (AEP-0002, 12B).

The Core decides and the Toolbox assembles. The Core chooses the elements,
judges which formula conversions still hold (ADR-0036), asks for the missing
ones and accepts the answer; pages, blocks, sections and the document's
variables come from the Toolbox. There is no local assembly.

At most two calls are made. The first already answers with the whole document
and with what its formulas lack. The second repeats it with the conversions,
and only when there is something new to say. The two must agree on everything
the conversions do not change.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any, Protocol

from acessilia_core.config import ToolboxConfig
from acessilia_core.export.delivery_operations import delivery_call
from acessilia_core.i18n import locale_for_user, t
from acessilia_core.i18n.log_messages import (
    LOG_ASSEMBLY_ELEMENTS_ON_NO_PAGE,
    LOG_PDDL_EMPTY_LIST_ITEMS_DROPPED,
)
from acessilia_core.logger import logger
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.assembly_messages import (
    FORMULA_DETECTED,
    IMAGE_WITHOUT_TEXT,
    MSG_LETTERHEAD_TEXT,
    MSG_SCENE_TEXT_IN_PICTURE,
    MSG_UNDESCRIBED_PICTURE_ALT,
    NO_TEXT_IN_DOCUMENT,
    TABLE_DETECTED,
)
from acessilia_core.pipeline.assembly_wire import (
    ELEMENT_KEYS,
    SENT_KEYS,
    WRITTEN_KEYS,
    Projection,
    block_metadata,
    project_manifest,
    project_pages,
    put_back,
    section_metadata,
)
from acessilia_core.pipeline.formula_conversions import (
    CONVERSION_KINDS,
    drop_conversions,
    recorded_conversions,
)
from acessilia_core.pipeline.unread_formulas import with_unread_as_text
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.i18n.context import reset_request_locale, set_request_locale
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox.clients.canonical_export import document_digest
from acessilia_sdk.toolbox.clients.canonical_prepare import (
    CAPABILITY,
    ToolboxCanonicalPrepareClient,
)
from acessilia_sdk.toolbox.errors import ToolboxContractViolation

#: The ``(provider, composition, docstruct)`` versions whose documents the Core
#: accepts. A closed set: a new version enters after its output is compared.
SUPPORTED_ASSEMBLY_VERSIONS = (
    ("1.0.0", "canonical-prepare/1.0.0", "0.6.4"),
    ("1.0.0", "canonical-prepare/1.0.0", "0.6.5"),
    ("1.0.0", "canonical-prepare/1.0.0", "0.6.6"),
    # Puts the caption the extraction ties to a table into its ``table_ast`` (#1308).
    ("1.0.0", "canonical-prepare/1.1.0", "0.6.6"),
    ("1.0.0", "canonical-prepare/1.1.0", "0.6.7"),
    ("1.0.0", "canonical-prepare/1.1.0", "0.6.8"),
)
#: The Toolbox gets a fixed document id, so equal content is one cache entry.
_DOCUMENT_ID = "document"


class FormulaConverter(Protocol):
    """How a missing conversion is obtained; an empty string when there is none.

    It is asked once per formula, so it can count what it could not convert, and
    must answer the same for the same LaTeX.
    """

    def to_mathml(self, latex: str) -> str:
        """The MathML of ``latex``."""

    def verbalize(self, latex: str) -> str:
        """The speech of a formula in its own block."""

    def verbalize_inline(self, latex: str) -> str:
        """The speech of a formula inside a sentence."""


@dataclass(frozen=True)
class DocumentOptions:
    """What the caller decides about the document, besides its content."""

    title: str
    language: str
    verbosity: str
    source_name: str
    audience: tuple[str, ...] = ("reader",)


@dataclass(frozen=True)
class AssembledDocument:
    """The accepted answer, with what the Core had kept put back."""

    #: Without ``metadata``, ``technical_warnings`` and ``audit``.
    document: dict[str, Any]
    pages: list[dict[str, Any]]
    #: The document had no text and has one generated section.
    minimal_section: bool
    block_count: int


def assemble_manifest(
    manifest: ProcessingManifest,
    options: DocumentOptions,
    *,
    toolbox: ToolboxConfig,
    converter: FormulaConverter,
    check_cancelled: Callable[[], None] | None = None,
) -> AssembledDocument:
    """Assemble the accepted elements of ``manifest``.

    A conversion this Core made under other variables than the document ends up
    with is dropped from ``manifest`` and made again (#871).

    Raises:
        acessilia_core.pipeline.assembly_wire.AssemblyRequestError: When an element's metadata repeats the element's own fields.
        acessilia_sdk.toolbox.errors.ToolboxError: When the Toolbox cannot assemble the document or its answer is refused.
    """
    # The same elements but for the formulas nobody read, which go as text (#1068).
    manifest = manifest.model_copy(
        update={"elements": with_unread_as_text(manifest.elements, manifest)}
    )
    call = _Calls(options, manifest.language, toolbox, check_cancelled)
    projection = project_manifest(manifest)
    projection.log()
    recorded = recorded_conversions(manifest)
    first = call(projection, recorded=recorded)
    stale = {
        (item["element_id"], item["kind"])
        for item in first["recorded_conversions"]
        if item["affected"]
    }
    drop_conversions(manifest, stale)
    if stale:
        projection = project_manifest(manifest)
    conversions = _converted(first["math"]["expressions"], stale, converter)
    last = first
    if stale or conversions:
        last = call(projection, conversions=conversions)
        _check_same_reading(first, last, same_elements=not stale)
        _keep_in_pages(last["pages"], stale, first["math"]["expressions"], conversions)
    _check_every_element(last, projection)
    _log_left_out(last, manifest)
    return _completed(last, last["pages"], projection)


def assemble_pages(
    pages: list[dict[str, Any]],
    text: str,
    options: DocumentOptions,
    *,
    toolbox: ToolboxConfig,
    converter: FormulaConverter,
    check_cancelled: Callable[[], None] | None = None,
) -> AssembledDocument:
    """The document of pages assembled before, as the processing cache keeps them."""
    projection = project_pages(pages, text)
    projection.log()
    return _assemble_ready(
        projection, pages, options, toolbox=toolbox, converter=converter, check_cancelled=check_cancelled
    )


def assemble_text(
    text: str,
    options: DocumentOptions,
    *,
    toolbox: ToolboxConfig,
    converter: FormulaConverter,
    check_cancelled: Callable[[], None] | None = None,
) -> AssembledDocument:
    """The document of plain text, or Markdown, that no extraction gave a structure.

    The Toolbox joins the lines of a broken paragraph and reads the headings,
    lists and formulas. The document has no pages.

    Raises:
        ValueError: When ``text`` is blank.
        acessilia_sdk.toolbox.errors.ToolboxError: When the Toolbox cannot assemble the document or its answer is refused.
    """
    if not text.strip():
        raise ValueError("a document needs some text")
    projection = Projection({"representation": "text", "text": text})
    return _assemble_ready(
        projection, [], options, toolbox=toolbox, converter=converter, check_cancelled=check_cancelled
    )


def _assemble_ready(
    projection: Projection,
    pages: list[dict[str, Any]],
    options: DocumentOptions,
    *,
    toolbox: ToolboxConfig,
    converter: FormulaConverter,
    check_cancelled: Callable[[], None] | None,
) -> AssembledDocument:
    """The document of a structure whose pages, if any, need no assembly."""
    call = _Calls(options, options.language, toolbox, check_cancelled)
    first = call(projection)
    conversions = _converted(first["math"]["expressions"], set(), converter)
    last = first
    if conversions:
        last = call(projection, conversions=conversions)
        _check_same_reading(first, last, same_elements=True)
    return _completed(last, pages, projection)


# -- Calls --------------------------------------------------------------------


@dataclass(frozen=True)
class _Calls:
    """The calls of one assembly, each accepted before it is used."""

    options: DocumentOptions
    #: The language of the extracted text, which the added sentences follow.
    text_language: str | None
    toolbox: ToolboxConfig
    check_cancelled: Callable[[], None] | None

    def __call__(
        self,
        projection: Projection,
        *,
        conversions: Iterable[dict[str, Any]] = (),
        recorded: Iterable[dict[str, Any]] = (),
    ) -> dict[str, Any]:
        structure = projection.structure
        request: dict[str, Any] = {
            "document_id": _DOCUMENT_ID,
            "revision": document_digest(structure),
            "document": {
                "default_title": self.options.title,
                "language": self.options.language,
                "verbosity": self.options.verbosity,
                "audience": list(self.options.audience),
                "source_name": self.options.source_name,
            },
            "texts": _texts(self.text_language),
            "conversions": list(conversions),
            "recorded_conversions": list(recorded),
        }

        async def call() -> dict[str, Any]:
            client = make_toolbox_client(ToolboxCanonicalPrepareClient, self.toolbox)
            try:
                with delivery_call(
                    client,
                    client.capability,
                    json.dumps(request, sort_keys=True, ensure_ascii=False).encode("utf-8"),
                    toolbox=self.toolbox,
                ):
                    return await client.prepare(
                        structure, **request, use_remote_cache=self.toolbox.use_remote_cache
                    )
            finally:
                await client.close()

        if self.check_cancelled is not None:
            self.check_cancelled()
        envelope = run_sync(call())
        if self.check_cancelled is not None:
            self.check_cancelled()
        _check_versions(envelope)
        result: dict[str, Any] = envelope["document"]
        _check_metadata(result)
        provenance = envelope["provenance"]
        logger.info(
            "Toolbox: {} finished ({} blocks, cache_hit={}, {} ms)",
            CAPABILITY,
            result["counts"]["block_count"],
            provenance.get("cache_hit", False),
            provenance.get("duration_ms", "?"),
        )
        return result


def _texts(language: str | None) -> dict[str, str]:
    """The sentences the assembly may add.

    Three follow the document's language; the others are the ones the service
    has always written, in the interface's language or fixed (#410).
    """
    token = set_request_locale(locale_for_user(language))
    try:
        localized = {
            "letterhead": t(MSG_LETTERHEAD_TEXT),
            "scene_text": t(MSG_SCENE_TEXT_IN_PICTURE),
            "undescribed_picture_with_text": t(MSG_UNDESCRIBED_PICTURE_ALT),
        }
    finally:
        reset_request_locale(token)
    return {
        **localized,
        "undescribed_picture": t(MSG_UNDESCRIBED_PICTURE_ALT),
        "image_in_page_text": IMAGE_WITHOUT_TEXT,
        "table_detected": TABLE_DETECTED,
        "formula_detected": FORMULA_DETECTED,
        "no_text_in_document": NO_TEXT_IN_DOCUMENT,
    }


def _converted(
    expressions: Iterable[dict[str, Any]],
    stale: set[tuple[str, str]],
    converter: FormulaConverter,
) -> list[dict[str, Any]]:
    """What ``converter`` answers for each formula that lacks a conversion.

    A conversion in ``stale`` was still there when the expressions were listed,
    so it is asked for as well.
    """
    found: dict[tuple[bool, str], dict[str, Any]] = {}
    for item in expressions:
        latex, display = item["latex"], item["display"]
        if latex is None:
            continue
        lacking = set(item["missing"])
        if display:
            lacking.update(kind for owner, kind in stale if owner == item["block_id"])
        entry = found.setdefault((display, latex), {"display": display, "latex": latex})
        if "mathml" in lacking and (mathml := converter.to_mathml(latex)):
            entry["mathml"] = mathml
        speak = converter.verbalize if display else converter.verbalize_inline
        if "speech" in lacking and (speech := speak(latex)):
            entry["speech"] = speech
    return [entry for entry in found.values() if "mathml" in entry or "speech" in entry]


def _keep_in_pages(
    pages: Iterable[dict[str, Any]],
    stale: set[tuple[str, str]],
    expressions: Iterable[dict[str, Any]],
    conversions: Iterable[dict[str, Any]],
) -> None:
    """Give the pages the conversions made again, in place of the ones dropped.

    The pages are what the processing cache keeps: without them, every delivery
    from the cache would convert the same formulas again (#1305).
    """
    made = {item["latex"]: item for item in conversions if item["display"]}
    latex = {item["block_id"]: item["latex"] for item in expressions if item["display"]}
    for page in pages:
        for metadata in block_metadata(page["blocks"]):
            owner = metadata.get("manifest_element_id")
            entry = made.get(latex.get(owner), {})
            for key, kind in CONVERSION_KINDS.items():
                if (owner, kind) in stale and kind in entry:
                    metadata[key] = entry[kind]


# -- Acceptance ---------------------------------------------------------------


def _check_versions(envelope: dict[str, Any]) -> None:
    provider = (envelope.get("provenance") or {}).get("provider_version")
    versions = envelope["document"]["binding"].get("versions") or {}
    named = (versions.get("provider"), versions.get("composition"), versions.get("docstruct"))
    if named not in SUPPORTED_ASSEMBLY_VERSIONS or provider != named[0]:
        raise ToolboxContractViolation(
            f"{CAPABILITY} answered with versions this Core does not accept: provider={provider}, "
            f"composition={named[1]}, docstruct={named[2]}"
        )


def _check_metadata(result: dict[str, Any]) -> None:
    """No block brings back a key the Core did not send."""
    allowed = SENT_KEYS | ELEMENT_KEYS | WRITTEN_KEYS
    pages = result["pages"] or []
    for metadata in (
        *section_metadata(result["document"]["sections"]),
        *(item for page in pages for item in block_metadata(page["blocks"])),
    ):
        if unexpected := metadata.keys() - allowed:
            raise ToolboxContractViolation(
                f"{CAPABILITY} returned metadata it was not sent: {', '.join(sorted(unexpected))}"
            )


def _block_readings(sections: Iterable[dict[str, Any]]) -> Iterator[tuple[Any, ...]]:
    """Each block's id, type, text and table, but for a formula's text."""
    for section in sections:
        for block in section.get("blocks", ()):
            text = None if block["type"] == "math" else block.get("text")
            yield block["id"], block["type"], text, block.get("table_ast")
        yield from _block_readings(section.get("children", ()))


def _check_same_reading(
    first: dict[str, Any], last: dict[str, Any], *, same_elements: bool
) -> None:
    """The conversions change the formulas' results and nothing else."""

    def reading(result: dict[str, Any]) -> dict[str, Any]:
        return {
            "variables": result["math"]["variables"],
            "expressions": [
                {key: value for key, value in item.items() if key != "missing"}
                for item in result["math"]["expressions"]
            ],
            "title": result["document"]["title"],
            # Read apart from the pages, which only an extraction's answer brings.
            # A formula's text is compared by its expression, above.
            "blocks": list(_block_readings(result["document"]["sections"])),
            "pages": result["pages"] if same_elements else None,
            "omitted": result["omitted"],
            "merged_lists": result["merged_lists"],
        }

    before, after = reading(first), reading(last)
    if changed := [name for name in before if before[name] != after[name]]:
        raise ToolboxContractViolation(
            f"{CAPABILITY} read the same document differently in its second answer: "
            + ", ".join(changed)
        )


def _check_every_element(result: dict[str, Any], projection: Projection) -> None:
    """Every element sent is once in a block, in a merged list or left out with a reason."""
    sent = {element["id"] for element in projection.structure["elements"]}
    places = Counter(
        metadata["manifest_element_id"]
        for page in result["pages"]
        for metadata in block_metadata(page["blocks"])
        if "kept_from_undescribed_picture" not in metadata
    )
    places.update(item["element_id"] for item in result["omitted"])
    for item in result["merged_lists"]:
        # The first item's block is the list's, counted among the blocks above.
        places.update(key for key in item["element_ids"] if key != item["block_id"])
    if places != Counter(sent):
        raise ToolboxContractViolation(
            f"{CAPABILITY} accounts for {len(places.keys() & sent)} of the {len(sent)} elements "
            f"sent, for {len(places.keys() - sent)} that were not and for "
            f"{sum(count > 1 for count in places.values())} more than once"
        )


def _log_left_out(result: dict[str, Any], manifest: ProcessingManifest) -> None:
    """Tell the operator what the document goes without and the reader cannot see."""
    elements = {element.id: element for element in manifest.elements}
    left_out: dict[str, list[str]] = {}
    for item in result["omitted"]:
        left_out.setdefault(item["reason"], []).append(item["element_id"])
    empty: dict[int | None, list[str]] = {}
    for key in left_out.get("empty_list_item", ()):
        empty.setdefault(elements[key].page_number, []).append(key)
    for page, ids in empty.items():
        logger.warning(
            t(LOG_PDDL_EMPTY_LIST_ITEMS_DROPPED).format(
                count=len(ids), page=page, element_ids=", ".join(ids)
            )
        )
    unlisted = [
        key
        for key in left_out.get("not_on_a_page", ())
        if elements[key].type != "group" and (elements[key].text or "").strip()
    ]
    if unlisted:
        logger.warning(t(LOG_ASSEMBLY_ELEMENTS_ON_NO_PAGE).format(names=", ".join(unlisted)))


def _completed(
    result: dict[str, Any], pages: list[dict[str, Any]], projection: Projection
) -> AssembledDocument:
    document = result["document"]
    put_back(section_metadata(document["sections"]), projection.retained)
    if pages is result["pages"]:
        for page in pages:
            put_back(block_metadata(page["blocks"]), projection.retained)
    return AssembledDocument(
        document=document,
        pages=pages,
        minimal_section=result["minimal_section"],
        block_count=result["counts"]["block_count"],
    )


__all__ = [
    "SUPPORTED_ASSEMBLY_VERSIONS",
    "AssembledDocument",
    "DocumentOptions",
    "FormulaConverter",
    "assemble_manifest",
    "assemble_pages",
    "assemble_text",
]
