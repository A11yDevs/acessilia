"""Test-only stand-in for ``document.canonical.prepare@1``.

The capability's ``docstruct-canonical`` provider composes Docstruct over the
request, so this stand-in does the same: the pages come from a copy of its
assembly (``toolbox_canonical_pages.py``) and the expressions from a copy of its
listing below. Both sides are held to the published schemas, so a request the
Toolbox would refuse fails the test. The client's own checks still run.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, Literal

import jsonschema
import pytest
from toolbox_canonical_pages import AssemblyTexts, assemble_pages

from acessilia_core.manifest.models import ManifestElement, PageDescriptor
from acessilia_sdk.toolbox.clients import canonical_prepare as sdk
from acessilia_sdk.toolbox.clients.canonical_export import document_digest
from acessilia_sdk.toolbox.errors import ToolboxInvalidInput
from docstruct.canonical import (
    MathEnricher,
    build_canonical_document,
    payload_math_variables,
)
from docstruct.export.page_text import pages_text
from docstruct.text.implicit_products import mark_implicit_products
from docstruct.text.latex import bare_latex
from docstruct.text.math_spans import (
    block_prose,
    inline_math_entries,
    inline_math_sources,
)
from docstruct.text.paragraphs import merge_broken_paragraphs

ConversionKind = Literal["mathml", "speech"]
VERSIONS = {"composition": "canonical-prepare/1.1.0", "provider": "1.0.0", "docstruct": "0.6.6"}
_SCHEMAS = Path(__file__).parent / "fixtures" / "canonical_prepare"
_REQUEST, _RESULT = (
    jsonschema.Draft202012Validator(
        json.loads((_SCHEMAS / f"canonical-prepare-{side}@1.json").read_text(encoding="utf-8"))
    )
    for side in ("request", "result")
)


# -- Copied from the Toolbox's operations/canonical_prepare.py ----------------


class _Conversions(MathEnricher):
    """The conversions the caller obtained, handed to Docstruct's enrichment.

    A LaTeX without a conversion answers with nothing, as an unavailable
    provider does: the formula keeps its LaTeX.
    """

    handles_wire_preparation = True

    def __init__(self, conversions: Iterable[dict[str, Any]]) -> None:
        self._mathml: dict[str, str] = {}
        self._speech: dict[tuple[bool, str], str] = {}
        for item in conversions:
            if "mathml" in item:
                self._mathml[item["latex"]] = item["mathml"]
            if "speech" in item:
                self._speech[item["display"], item["latex"]] = item["speech"]

    def normalize(self, latex: str) -> str:
        return bare_latex(latex)

    def to_mathml(self, latex: str) -> str:
        return self._mathml.get(latex, "")

    def verbalize(self, latex: str) -> str:
        return self._speech.get((True, latex), "")

    def verbalize_inline(self, latex: str) -> str:
        return self._speech.get((False, latex), "")

    def missing(self, display: bool, latex: str) -> set[ConversionKind]:
        lacking: set[ConversionKind] = set()
        if latex not in self._mathml:
            lacking.add("mathml")
        if (display, latex) not in self._speech:
            lacking.add("speech")
        return lacking


def _document_blocks(sections: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """Every block in the order the enrichment visits them."""
    for section in sections:
        yield from section["blocks"]
        yield from _document_blocks(section["children"])


def _expressions(
    sections: list[dict[str, Any]], variables: frozenset[str]
) -> list[tuple[bool, str, str, set[ConversionKind]]]:
    """``(display, block id, LaTeX to send, what the block lacks)`` of each expression.

    ``sections`` come from a build without an enricher, so each formula still
    has the text the enrichment starts from. An inline span is one expression
    for the whole document, listed where it first appears; a block that already
    carries its conversion is not converted again, whatever it carries.
    """
    found: list[tuple[bool, str, str, set[ConversionKind]]] = []
    spans: dict[str, set[ConversionKind]] = {}
    both: set[ConversionKind] = {"mathml", "speech"}

    def to_send(latex: str) -> str:
        return mark_implicit_products(latex.strip(), variables) if bare_latex(latex) else ""

    for block in _document_blocks(sections):
        carried = inline_math_entries(block)
        for text in block_prose(block):
            for source in inline_math_sources(text):
                latex = to_send(source)
                if source not in spans:
                    spans[source] = set()
                    found.append((False, block["id"], latex, spans[source]))
                if source not in carried and latex:
                    spans[source] |= both
        if block["type"] == "math":
            latex = to_send(block["text"])
            metadata = block.get("metadata") or {}
            lacking: set[ConversionKind] = set()
            if latex and not metadata.get("mathml"):
                lacking.add("mathml")
            if latex and not metadata.get("verbalization"):
                lacking.add("speech")
            found.append((True, block["id"], latex, lacking))
    return found


# -- The answer ---------------------------------------------------------------


def prepared(request: dict[str, Any]) -> dict[str, Any]:
    """The result the capability gives ``request``."""
    _held(_REQUEST, request)
    structure, texts = request["structure"], request["texts"]
    assembled = None
    payload: dict[str, Any]
    if structure["representation"] == "text":
        payload = {"text": merge_broken_paragraphs(structure["text"])}
    elif structure["representation"] == "pages":
        payload = {"text": structure["text"], "pages": copy.deepcopy(structure["pages"])}
    else:
        assembled = assemble_pages(
            [PageDescriptor.model_validate(page) for page in structure["pages"]],
            [ManifestElement.model_validate(item) for item in structure["elements"]],
            AssemblyTexts(**{key: value for key, value in texts.items() if key != "no_text_in_document"}),
            lambda: None,
        )
        payload = {"text": pages_text(assembled.pages), "pages": assembled.pages}
    variables = payload_math_variables(payload)
    conversions = _Conversions(request["conversions"])
    expressions = _expressions(_built(request, payload, None)["sections"], variables)
    known = {(display, latex) for display, _, latex, _ in expressions}
    if any((item["display"], item["latex"]) not in known for item in request["conversions"]):
        raise ToolboxInvalidInput("a conversion matches no expression of the document")
    document = _built(request, payload, conversions)
    minimal = bool(document["technical_warnings"])
    if minimal:
        document["sections"][0]["blocks"][0]["text"] = texts["no_text_in_document"]
    block_count = document["audit"]["block_count"]
    for key in ("metadata", "technical_warnings", "audit"):
        del document[key]
    document["source"] = {"name": document["source"]["name"]}
    elements = {item["id"]: (item["text"] or "").strip() for item in structure.get("elements", ())}
    result = {
        "contract": sdk.CONTRACT,
        "source": request["source"],
        "document": document,
        "pages": assembled.pages if assembled else None,
        "math": {
            "variables": sorted(variables),
            "expressions": [
                {
                    "display": display,
                    "block_id": block_id,
                    "latex": latex or None,
                    "missing": sorted(lacking & conversions.missing(display, latex)),
                }
                for display, block_id, latex, lacking in expressions
            ],
        },
        "recorded_conversions": [
            {
                "element_id": item["element_id"],
                "kind": item["kind"],
                "affected": mark_implicit_products(
                    elements[item["element_id"]], frozenset(item["variables"])
                )
                != mark_implicit_products(elements[item["element_id"]], variables),
            }
            for item in request["recorded_conversions"]
        ],
        "omitted": [
            {"element_id": key, "reason": why} for key, why in (assembled.omitted if assembled else ())
        ],
        "merged_lists": [
            {"block_id": key, "element_ids": ids}
            for key, ids in (assembled.merged_lists if assembled else ())
        ],
        "minimal_section": minimal,
        "counts": {"page_count": len(payload.get("pages", [])), "block_count": block_count},
    }
    # The answer crosses the wire: nothing in it is shared with the request.
    return json.loads(json.dumps(result))


def _built(
    request: dict[str, Any], payload: dict[str, Any], enricher: MathEnricher | None
) -> dict[str, Any]:
    options = request["document"]
    return build_canonical_document(
        payload,
        title=options["default_title"],
        language=options["language"],
        verbosity=options["verbosity"],
        audience=list(options["audience"]),
        source_name=options["source_name"],
        math_enricher=enricher,
        id_factory=lambda: request["source"]["document_id"],
    )


def _held(validator: jsonschema.Draft202012Validator, value: Any) -> None:
    if errors := sorted(validator.iter_errors(value), key=lambda error: list(error.absolute_path)):
        places = ", ".join("/".join(map(str, error.absolute_path)) or "." for error in errors[:5])
        raise ToolboxInvalidInput(f"outside the published schema at {places}: {errors[0].message[:200]}")


def envelope(request: dict[str, Any]) -> dict[str, Any]:
    """The Toolbox's answer to ``request``, with its evidence."""
    result = prepared(request)
    result["binding"] = {
        "request_fingerprint": document_digest({"request": request, "versions": VERSIONS}),
        "input_digest": document_digest(
            {key: value for key, value in request.items() if key != "contract"}
        ),
        "result_digest": document_digest(result),
        "versions": dict(VERSIONS),
    }
    _held(_RESULT, result)
    return {
        "status": "succeeded",
        "capability": f"{sdk.CAPABILITY}@1",
        "provider": "docstruct-canonical",
        "document": result,
        "provenance": {"provider_version": "1.0.0", "cache_hit": False, "duration_ms": 1},
    }


class CanonicalPrepareRecorder:
    """Answers the assembly and keeps the requests the Core sent.

    ``change`` edits an envelope before the client reads it.
    """

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.change: Callable[[dict[str, Any]], None] = lambda _answer: None

    def install(self, monkeypatch: pytest.MonkeyPatch) -> CanonicalPrepareRecorder:
        recorder = self

        async def execute(_self: Any, capability_id: str, **kwargs: Any) -> dict[str, Any]:
            assert capability_id == sdk.CAPABILITY
            request = json.loads(kwargs["upload"][1])
            recorder.requests.append(request)
            answer = envelope(request)
            recorder.change(answer)
            return answer

        monkeypatch.setattr(sdk.ToolboxCanonicalPrepareClient, "_execute", execute)
        return self


@pytest.fixture
def canonical_prepare(monkeypatch: pytest.MonkeyPatch) -> CanonicalPrepareRecorder:
    """The ``document.canonical.prepare@1`` stand-in, recording what the Core sent."""
    return CanonicalPrepareRecorder().install(monkeypatch)
