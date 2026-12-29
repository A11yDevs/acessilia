"""The one call that arranges an extracted structure (#804 F1a, G02/G03).

Between the extraction and the obligations the Core computes nothing about the
document: it asks ``document.structure.arrange@1`` once, and the answer carries
the final pages and elements -- after page routing, usable ids, equation
numbers, slides and reading order -- with the facts that hold of them. The Core
keeps what is its own: the options, the translated slide headings, the
verification of the answer and everything derived from it.

There is no local fallback (ADR-0032, #804 MG-07). A refused, cancelled,
unavailable or invalid answer raises with its SDK type, naming the capability,
and the manifest is not built.

The call is journaled like the extraction calls (ADR-0019, #1124), in a slot
derived from the request's digest: a retry or a resumed job that asks the same
finds the row the first attempt reserved instead of admitting a second
operation, and one that asks something else, because the slide options changed,
is another operation.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    MSG_SLIDE_HEADING,
    MSG_SLIDE_HEADING_WITH_TITLE,
)
from acessilia_core.logger import logger
from acessilia_core.manifest.heading_gaps import correlates, headings_in_reading_order
from acessilia_core.manifest.models import ManifestElement, PageDescriptor
from acessilia_core.manifest.structure_repair_wire import (
    HeadingGap,
    parse_detect_heading_gaps,
)
from acessilia_core.manifest.toolbox_docstruct_capabilities import (
    digest,
    invalid_answer,
    open_client,
    request_digest,
    verified_binding,
)
from acessilia_core.ports import (
    CallOperationSlot,
    RemoteOperations,
    operation_fingerprint,
    remote_operation,
)
from acessilia_core.remote_call_correlation import call_target_slot
from acessilia_core.toolbox.toolbox_client import resume_config
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox.clients import ToolboxStructureArrangeClient
from acessilia_sdk.toolbox.errors import ToolboxError, ToolboxProviderOutputInvalid
from docstruct.manifest import document_invariant_findings

if TYPE_CHECKING:
    from acessilia_core.config import ToolboxConfig
    from acessilia_core.manifest.toolbox_extractor import ToolboxExtraction

CAPABILITY = "document.structure.arrange"
CONTRACT = "structure-arrange@1"
#: The composition this Core was checked against; another one may order or
#: structure a document differently, so its answer is refused.
COMPOSITION = "structure-arrange/1.0.0"

#: The ``stats.route`` that sends a page to the secondary provider, whatever its
#: name: it is the name docstruct gives the decision.
SECONDARY_ROUTE = "mineru"

_LABEL = "structure arrangement"


def operation_slot(request: Mapping[str, Any]) -> CallOperationSlot:
    """The journal slot of ``request``, the same for the same request."""
    return call_target_slot(CAPABILITY, request_digest(request))


@dataclass(frozen=True)
class SlideArrangement:
    """The run's options for a presentation (``DocumentConfig``)."""

    visual_coverage: float
    fold_figure_labels: bool


@dataclass(frozen=True)
class ArrangedExtraction:
    """An extraction whose document is final, with the facts that hold of it."""

    extraction: ToolboxExtraction
    heading_gaps: tuple[HeadingGap, ...]


def _structure(payload: Mapping[str, Any]) -> dict[str, Any]:
    """The payload's pages and elements as received; the Toolbox validates them."""
    document = payload["document"]
    return {"pages": document.get("pages"), "elements": document.get("elements")}


def _evidence_pages(envelope: Mapping[str, Any]) -> list[dict[str, Any]]:
    evidence = envelope.get("fusion_evidence")
    return list(evidence.get("pages") or []) if isinstance(evidence, Mapping) else []


def deck_file_title(source_path: Path) -> str:
    """The title of a deck whose first slide has none: the file's name.

    The service stores an upload under a random name, and the delivery puts the
    uploaded name in its place (``pipeline.delivery``).

    A name that is only an extension (``.pdf``) is kept whole, because the
    Toolbox refuses a blank title.
    """
    stem = source_path.name.rsplit(".", 1)[0]
    return stem if stem.strip() else source_path.name


def arrange_request(
    source_path: Path,
    extraction: ToolboxExtraction,
    *,
    refine_reading_order: bool,
    slides: SlideArrangement | None,
) -> dict[str, Any]:
    """The closed ``structure-arrange-request@1`` for one extraction.

    Raises:
        TypeError: When the extraction is not a Toolbox JSON response.
    """
    document = getattr(extraction, "document", None)
    if not isinstance(document, dict):
        raise TypeError(
            "arrange_request expects the Toolbox JSON extraction, "
            f"got {type(document).__name__}"
        )
    secondary = extraction.secondary
    return {
        "contract": CONTRACT,
        "structure": _structure(extraction.document),
        "page_routing": None
        if secondary is None or not secondary.route_pages
        else {
            "secondary_provider": secondary.provider,
            "secondary": _structure(secondary.payload),
            "page_evidence": _evidence_pages(extraction.document),
        },
        "refine_reading_order": refine_reading_order,
        "presentation": None
        if slides is None
        else {
            "visual_coverage": slides.visual_coverage,
            "fold_figure_labels": slides.fold_figure_labels,
            "file_stem": deck_file_title(source_path),
            # Translated here, for this run's locale; the Toolbox only fills
            # in the numbers and the title.
            "texts": {
                "heading": t(MSG_SLIDE_HEADING),
                "heading_with_title": t(MSG_SLIDE_HEADING_WITH_TITLE),
            },
        },
    }


async def _fetch(
    request: dict[str, Any],
    toolbox: ToolboxConfig,
    operations: RemoteOperations | None,
) -> Any:
    toolbox = resume_config(toolbox, operations)
    async with open_client(ToolboxStructureArrangeClient, toolbox) as client:
        with remote_operation(
            operations,
            operation_slot(request),
            authority=getattr(client, "authority_id", None),
            capability=CAPABILITY,
            request_fingerprint=operation_fingerprint(
                CAPABILITY,
                input_digest=request_digest(request),
                use_remote_cache=toolbox.use_remote_cache,
            ),
            verify_authority=toolbox.verify_authority,
        ):
            return await client.execute_document(
                request, use_remote_cache=toolbox.use_remote_cache
            )


_invalid = partial(invalid_answer, f"{_LABEL} answered")


def _object(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise _invalid(f"without a {name} object")
    return value


def _verified_document(
    answer: Mapping[str, Any],
) -> tuple[dict[str, Any], list[ManifestElement]]:
    """The arranged pages and elements, once their references hold together."""
    document = _object(answer.get("document"), "document")
    binding = _object(answer.get("binding"), "binding")
    if binding.get("document_digest") != digest(document):
        raise _invalid("a document that is not the one its digest describes")
    try:
        pages = [PageDescriptor.model_validate(page) for page in document["pages"]]
        elements = [ManifestElement.model_validate(item) for item in document["elements"]]
    except (KeyError, TypeError, ValidationError) as exc:
        raise _invalid("a document outside the structured-document model") from exc
    if document_invariant_findings(pages, elements):
        raise _invalid("a document with inconsistent references")
    members: dict[int, list[str]] = {}
    for element in elements:
        if element.page_number is not None:
            members.setdefault(element.page_number, []).append(element.id)
    for page in pages:
        if sorted(page.element_ids) != sorted(members.get(page.page_number, [])):
            raise _invalid("pages that do not list their own elements")
    counts = {
        "page_count": len(pages),
        "element_count": len(elements),
        "element_types": dict(Counter(element.type for element in elements)),
    }
    if answer.get("counts") != counts:
        raise _invalid("counts that are not its document's")
    return {"pages": document["pages"], "elements": document["elements"], "summary": counts}, elements


def _verified_gaps(
    answer: Mapping[str, Any], elements: Sequence[ManifestElement]
) -> tuple[HeadingGap, ...]:
    facts = _object(answer.get("facts"), "facts")
    in_order = [item.id for item in sorted(elements, key=lambda item: item.reading_order)]
    if facts.get("reading_order") != in_order:
        raise _invalid("a reading order that is not its document's")
    try:
        gaps = parse_detect_heading_gaps(dict(facts), headings_in_reading_order(elements))
    except ToolboxProviderOutputInvalid as exc:
        raise _invalid("malformed heading gaps") from exc
    if not correlates(elements, gaps):
        raise _invalid("heading gaps that are not its document's")
    return gaps


@dataclass(frozen=True)
class _Routing:
    """What the page routing did: the only outcome the request admits."""

    page_evidence: list[dict[str, Any]]
    replaced: dict[int, list[dict[str, Any]]]
    routed_pages: list[int]
    missing_pages: list[int]


def _requested_routing(request: Mapping[str, Any]) -> _Routing:
    """What the routing decisions the Core sent amount to, page by page.

    The decision is the evidence's ``stats.route``, taken before this call; it
    applies where the secondary provider has an element on the page.
    """
    requested = request["page_routing"]
    provider = requested["secondary_provider"]
    decided = {
        page["page_number"]
        for page in requested["page_evidence"]
        if page["stats"].get("route") == SECONDARY_ROUTE
    }
    routed = decided & {
        item.get("page_number") for item in requested["secondary"]["elements"]
    }
    replaced: dict[int, list[dict[str, Any]]] = {number: [] for number in sorted(routed)}
    for item in sorted(request["structure"]["elements"], key=lambda item: item["reading_order"]):
        if (number := item.get("page_number")) in routed:
            replaced[number].append(item)
    return _Routing(
        page_evidence=[
            {**page, "stats": {**page["stats"], "applied": provider}}
            if page["page_number"] in routed
            else page
            for page in requested["page_evidence"]
        ],
        replaced=replaced,
        routed_pages=sorted(routed),
        missing_pages=sorted(decided - routed),
    )


def _verified_routing(
    answer: Mapping[str, Any],
    request: Mapping[str, Any],
    elements: Sequence[ManifestElement],
) -> _Routing | None:
    if request["page_routing"] is None:
        if answer.get("page_routing") is not None:
            raise _invalid("a page routing nobody asked for")
        return None
    provider = request["page_routing"]["secondary_provider"]
    expected = _requested_routing(request)
    if answer.get("page_routing") != {
        "secondary_provider": provider,
        "routed_pages": expected.routed_pages,
        "missing_pages": expected.missing_pages,
        "replaced_primary_pages": [
            {"page_number": number, "elements": replaced}
            for number, replaced in expected.replaced.items()
        ],
        "page_evidence": expected.page_evidence,
    }:
        raise _invalid("a page routing that is not the requested one")
    # The document itself must hold that provider's elements on those pages.
    # Slides add elements of their own, and are never routed by this Core.
    if request["presentation"] is None:
        origins = {number: set[Any]() for number in expected.routed_pages}
        for element in elements:
            if element.page_number in origins:
                origins[element.page_number].add(element.metadata.get("provider"))
        if any(found != {provider} for found in origins.values()):
            raise _invalid("a routed page without the secondary provider's elements")
    return expected


def _log_routing(routing: _Routing, provider: str) -> None:
    if routing.missing_pages:
        logger.warning(
            "Fusion: {} has no elements on pages {} the router sent to it; "
            "they stay with the primary provider",
            provider,
            routing.missing_pages,
        )
    if routing.routed_pages:
        logger.info(
            "Fusion: {} pages taken from {} by the deterministic router: {}",
            len(routing.routed_pages),
            provider,
            routing.routed_pages,
        )


def persist_secondary_extraction(
    payload: dict[str, Any],
    provider: str,
    replaced_primary: dict[int, list[dict[str, Any]]] | None = None,
    *,
    data_dir: Path,
) -> dict[str, str]:
    """Keep the secondary provider's extraction for the planning methods.

    The fusion evidence only carries per-page statistics, but the methods that
    resolve the obligations it raises (table source, skeleton order, page
    routing) decide between the two providers' blocks. The file is named by its
    content hash and the hash is recorded, so a reader can tell it was not
    replaced afterwards.

    A write failure does not fail the extraction: the manifest goes without the
    artifact and those methods report it as unavailable.
    """
    record: dict[str, Any] = {"provider": provider, "document": payload}
    if replaced_primary:
        # The primary provider's elements of the pages taken from this provider,
        # so the VLM judge can still compare both transcriptions of those pages.
        record["replaced_primary_pages"] = {
            str(page): elements for page, elements in replaced_primary.items()
        }
    content = json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8")
    sha256 = hashlib.sha256(content).hexdigest()
    path = data_dir / "artifacts" / "fusion" / f"secondary-{sha256[:16]}.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    except OSError as exc:
        logger.warning(
            "Secondary extraction of {} was not written ({}): {}",
            provider,
            type(exc).__name__,
            exc,
        )
        return {}
    return {"provider": provider, "path": str(path), "sha256": sha256}


def adopt_arrangement(
    extraction: ToolboxExtraction, request: Mapping[str, Any], envelope: Any
) -> ArrangedExtraction:
    """The extraction with the arranged document, once the answer is verified.

    Everything is checked before anything is written or replaced.
    """
    answer = _object(_object(envelope, "response").get("document"), "document")
    if answer.get("contract") != CONTRACT:
        raise _invalid(f"with contract {answer.get('contract')!r}, not {CONTRACT!r}")
    binding = verified_binding(
        answer, request, composition=COMPOSITION, capability=CAPABILITY
    )
    arranged, elements = _verified_document(answer)
    gaps = _verified_gaps(answer, elements)
    routing = _verified_routing(answer, request, elements)
    logger.info("Structure arranged by the Toolbox: {}", binding.versions)

    source = extraction.document
    document = {**source, "document": {**source["document"], **arranged}}
    if routing is not None:
        document["fusion_evidence"] = {
            **source["fusion_evidence"],
            "pages": routing.page_evidence,
        }
    if (secondary := extraction.secondary) is not None:
        if routing is not None:
            _log_routing(routing, secondary.provider)
        document["secondary_extraction"] = persist_secondary_extraction(
            secondary.payload,
            secondary.provider,
            None if routing is None else routing.replaced,
            data_dir=secondary.data_dir,
        )
    return ArrangedExtraction(
        extraction=replace(extraction, document=document, secondary=None),
        heading_gaps=gaps,
    )


def arrange_extraction(
    source_path: Path,
    extraction: ToolboxExtraction,
    *,
    toolbox: ToolboxConfig,
    operations: RemoteOperations | None,
    refine_reading_order: bool,
    slides: SlideArrangement | None,
) -> ArrangedExtraction:
    """Arrange ``extraction`` with one Toolbox call (synchronous).

    ``slides`` is given for a presentation only. ``operations`` is the job's
    registry of remote calls, ``None`` outside a job.
    """
    request = arrange_request(
        source_path,
        extraction,
        refine_reading_order=refine_reading_order,
        slides=slides,
    )
    try:
        return adopt_arrangement(
            extraction, request, run_sync(_fetch(request, toolbox, operations))
        )
    except ToolboxError as exc:
        exc.capability = CAPABILITY
        raise


__all__ = [
    "CAPABILITY",
    "COMPOSITION",
    "CONTRACT",
    "ArrangedExtraction",
    "SlideArrangement",
    "adopt_arrangement",
    "deck_file_title",
    "arrange_extraction",
    "arrange_request",
    "operation_slot",
    "persist_secondary_extraction",
]
