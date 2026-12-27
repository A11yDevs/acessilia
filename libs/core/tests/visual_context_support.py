"""Test-only stand-in for ``document.visual.context@1`` (#1135, C-10).

ADR-0032: a Toolbox operation runs a local library within its deployment
family, and the capability's ``docstruct-visual`` provider genuinely is
``docstruct.visual_text.{analyze_visual_text_ownership,collect_picture_context,
deduplicate_picture_description}`` run as a service. This module reruns those
same functions over the wire request's plain-dict payloads, so a test can
monkeypatch ``ToolboxVisualContextClient.analyze`` with a faithful stand-in
instead of hand-writing each expected answer -- the same role
``fusion_compare_support.py`` plays for ``document.fusion.compare@1``.

The request/answer shaping is the capability's own
(``operations/visual_context.py``): the element flags become docstruct
metadata, the box becomes page fractions, one ownership call runs per page, and
pictures get their context from the same page's decisions. A test asserting the
Core's projection compares against these payloads.

Only a salvaged answer asks for ``collapse_repetition`` (#1305). For any other
request, a ``true`` ``repetition_collapsed`` is a contract violation, which a
test writes with ``mutate``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

import pytest
from core_config_support import toolbox_config
from pddl_support import build_element, build_manifest

from acessilia_core.agents.salvage import RegionOwner
from acessilia_core.manifest.toolbox_docstruct_capabilities import PROPAGATING_ERRORS
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.clients import ToolboxVisualContextClient
from acessilia_sdk.toolbox.errors import ToolboxProviderUnavailable
from docstruct.fusion.repetition import collapse, token_norm
from docstruct.geometry.boxes import OrientedBox
from docstruct.text.equations import split_equation_number
from docstruct.text.latex import bare_latex, latex_text_agreement
from docstruct.visual_text import (
    analyze_visual_text_ownership,
    collect_picture_context,
    deduplicate_picture_description,
    is_confirmed_logo_description,
    scene_text_residue,
)


def propagated_errors() -> list[Any]:
    """One of each error that must reach the caller with its own type (ADR-0040)."""
    return [pytest.param(error("synthetic"), id=error.__name__) for error in PROPAGATING_ERRORS]



CONTRACT = "visual-context@1"
COMPOSITION = "visual-context/1.0.0"
PROVIDER_VERSION = "1.0.0"

#: The published bounds, enforced here as the capability's validators do.
MAX_PAGES = 2_000
MAX_ELEMENTS = 20_000
MAX_REQUEST_BYTES = 8 * 1024 * 1024
MAX_DESCRIPTION = 100_000
MAX_COLLAPSE_CHARS = 6_000


def canonical_json(value: Any) -> str:
    """The published canonical serialization the digest is taken over."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def binding(request: Mapping[str, Any]) -> dict[str, Any]:
    """The published ``binding``: fingerprint, echoed digest and versions."""
    versions = {
        "composition": COMPOSITION,
        "docstruct": "0.0.0-test",
        "provider": PROVIDER_VERSION,
    }
    content = {
        key: value
        for key, value in request.items()
        if key not in ("contract", "operation")
    }
    return {
        "request_fingerprint": digest({"request": request, "versions": versions}),
        "input_digest": digest(content),
        "versions": versions,
    }


@dataclass(frozen=True)
class _DocstructElement:
    """What the docstruct heuristics read of one request element."""

    id: str
    type: str
    raw_label: str
    text: str | None
    page_number: int | None
    metadata: Mapping[str, Any]


def _docstruct_element(element: Mapping[str, Any], media: Mapping[str, Any]) -> _DocstructElement:
    flags = element["metadata_flags"]
    nature = flags.get("artifact_nature")
    if (
        nature is None
        and element["type"] == "picture"
        and media.get("document_artifact")
        and media.get("artifact_nature")
    ):
        nature = media["artifact_nature"]
    metadata: dict[str, Any] = {
        "injected_picture": flags["injected_picture"],
        "slide_role": flags["has_slide_role"],
        "enumerated": flags["enumerated"],
    }
    if flags["furniture"]:
        metadata["content_layer"] = "furniture"
    if nature is not None:
        metadata["artifact_nature"] = nature
    inspection = flags.get("inspection_artifact_nature")
    if inspection is not None:
        metadata["media_inspection"] = {"artifact_nature": inspection}
    return _DocstructElement(
        id=element["id"],
        type=element["type"],
        raw_label=element["raw_label"],
        text=element["text"],
        page_number=element["page_number"],
        metadata=metadata,
    )


def _page_boxes(request: Mapping[str, Any]) -> dict[str, tuple[float, float, float, float]]:
    pages = {page["page_number"]: page for page in request["pages"]}
    boxes: dict[str, tuple[float, float, float, float]] = {}
    for element in request["elements"]:
        box = element.get("bbox")
        if box is None:
            continue
        page = pages.get(box["page_number"])
        if page is None:
            continue
        fractions = OrientedBox(
            box["left"], box["top"], box["right"], box["bottom"], box["coord_origin"]
        ).page_fractions(page["width"], page["height"])
        if fractions is not None:
            boxes[element["id"]] = fractions
    return boxes


def _analyze_ownership(request: Mapping[str, Any]) -> dict[str, Any]:
    media = request["media_facts"]
    by_page: dict[int, list[_DocstructElement]] = {}
    elements: list[_DocstructElement] = []
    for raw in request["elements"]:
        item = _docstruct_element(raw, media)
        elements.append(item)
        by_page.setdefault(item.page_number or 1, []).append(item)
    boxes = _page_boxes(request)
    decisions: dict[str, Any] = {}
    for page_elements in by_page.values():
        decisions.update(
            analyze_visual_text_ownership(
                page_elements,
                page_boxes=boxes,
                standalone_image=media["scene_artifact"],
            )
        )
    ownership: list[dict[str, Any]] = []
    contexts: list[dict[str, Any]] = []
    for item in elements:
        if item.type != "picture":
            decision = decisions[item.id]
            ownership.append(
                {
                    "element_id": item.id,
                    "role": decision.role,
                    "owner_picture_id": decision.owner_id,
                    "confidence": decision.confidence,
                    "reason": decision.reason,
                }
            )
            continue
        context = collect_picture_context(item.id, by_page[item.page_number or 1], decisions)
        contexts.append(
            {
                "picture_id": item.id,
                "scene_text": list(context.scene_text),
                "surrounding_text": list(context.surrounding_text),
            }
        )
    return {"ownership": ownership, "picture_contexts": contexts}


def _squash(text: str) -> str:
    return " ".join(text.split())


def _deduplicate_description(request: Mapping[str, Any]) -> dict[str, Any]:
    base, cut = request["description"], 0
    if request["collapse_repetition"]:
        sources = [request["scene_text"], request["surrounding_text"]]
        in_sources = sum(len(text) for texts in sources for text in texts)
        if in_sources and len(base) + in_sources > MAX_COLLAPSE_CHARS:
            raise ValueError("input is too large to collapse repetition")
        base, cut = collapse(base, [token_norm(" ".join(texts)).split() for texts in sources], 5, 12)
    base = base.strip()
    text = deduplicate_picture_description(base, request["surrounding_text"])
    return {
        "text": text,
        "deduplicated": _squash(text) != _squash(base),
        "is_confirmed_logo": is_confirmed_logo_description(
            text,
            request["mentioned_elements"],
            described=request["described"],
            classified_as_logo=request["classified_as_logo"],
        ),
        "scene_text_residue": list(
            scene_text_residue(
                request["scene_text"],
                text,
                request["mentioned_elements"],
                described=request["described"],
            )
        ),
        "repetition_collapsed": cut > 0,
    }


def _check_formula_reading(request: Mapping[str, Any]) -> dict[str, Any]:
    latex, number = split_equation_number(bare_latex(request["latex"]))
    text_layer = (request["text_layer"] or "").strip()
    return {
        "latex": latex,
        "equation_number": number,
        "text_layer_agreement": latex_text_agreement(latex, text_layer) if latex and text_layer else None,
    }


#: One answer per operation, without the envelope fields.
OPERATIONS = {
    "analyze_ownership": _analyze_ownership,
    "deduplicate_description": _deduplicate_description,
    "check_formula_reading": _check_formula_reading,
}


def _checked(request: Any) -> dict[str, Any]:
    """The published request validators, as HTTP 400 would refuse them."""
    if not isinstance(request, dict):
        raise ValueError("visual-context request must be an object")
    if request.get("contract") != CONTRACT:
        raise ValueError(f"unsupported visual-context contract: {request.get('contract')!r}")
    operation = request.get("operation")
    if operation not in OPERATIONS:
        raise ValueError(f"unsupported visual-context operation: {operation!r}")
    if len(canonical_json(request).encode("utf-8")) > MAX_REQUEST_BYTES:
        raise ValueError("visual-context request exceeds the published byte bound")
    if operation == "analyze_ownership":
        pages = request.get("pages")
        elements = request.get("elements")
        if not isinstance(pages, list) or len(pages) > MAX_PAGES:
            raise ValueError("visual-context request carries too many pages")
        if not isinstance(elements, list) or len(elements) > MAX_ELEMENTS:
            raise ValueError("visual-context request carries too many elements")
        identifiers = [element["id"] for element in elements]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("element ids must be unique")
        numbers = [page["page_number"] for page in pages]
        if len(set(numbers)) != len(numbers):
            raise ValueError("page_number values must be unique")
    elif len(request.get("description") or "") > MAX_DESCRIPTION:
        raise ValueError("visual-context description exceeds the published bound")
    return request


def fake_visual_context(request: Any) -> dict[str, Any]:
    """One ``visual-context@1`` payload, computed by the stand-in."""
    checked = _checked(request)
    operation = checked["operation"]
    return {
        "contract": CONTRACT,
        "operation": operation,
        "binding": binding(checked),
        **OPERATIONS[operation](checked),
    }


def fake_visual_context_envelope(request: Any) -> dict[str, Any]:
    """The HTTP answer the SDK client returns: the payload under ``document``."""
    return {"document": fake_visual_context(request)}


class VisualContextRecorder:
    """The capability's stand-in, recording what the Core sent.

    ``fail_with`` makes every call raise that exception, so a test can prove
    the degradation policy without a local fallback; ``fail_operations``
    restricts that to the operations it names; ``mutate`` rewrites each answer
    before it is returned, for the contract-violation cases. ``requests`` keeps
    every wire request in order, decoded.
    """

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.fail_with: BaseException | None = None
        self.fail_operations: frozenset[str] = frozenset()
        self.mutate: Any = None

    def install(self, monkeypatch: pytest.MonkeyPatch) -> "VisualContextRecorder":
        recorder = self

        async def execute_document(
            self: Any, request: dict[str, Any], *, use_remote_cache: bool = True
        ) -> dict[str, Any]:
            recorder.requests.append(request)
            if recorder.fail_with is not None and (
                not recorder.fail_operations
                or request.get("operation") in recorder.fail_operations
            ):
                raise recorder.fail_with
            envelope = fake_visual_context_envelope(request)
            if recorder.mutate is not None:
                recorder.mutate(envelope["document"])
            return envelope

        monkeypatch.setattr(ToolboxVisualContextClient, "execute_document", execute_document)
        return recorder

    def operations(self, operation: str) -> list[dict[str, Any]]:
        return [item for item in self.requests if item["operation"] == operation]


@pytest.fixture
def visual_context(monkeypatch: pytest.MonkeyPatch) -> VisualContextRecorder:
    """The capability's recorded stand-in, for tests that call it."""
    return VisualContextRecorder().install(monkeypatch)


def unavailable() -> ToolboxProviderUnavailable:
    """The error a Toolbox that cannot reach the provider raises."""
    return ToolboxProviderUnavailable("visual context provider unavailable on purpose")


__all__ = [
    "COMPOSITION",
    "CONTRACT",
    "MAX_DESCRIPTION",
    "OPERATIONS",
    "PROVIDER_VERSION",
    "VisualContextRecorder",
    "binding",
    "canonical_json",
    "digest",
    "fake_visual_context",
    "fake_visual_context_envelope",
    "toolbox_config",
    "unavailable",
]


class Records(list):
    """The run's ``CapabilityRecords`` port, kept in memory."""

    record = list.append


def region_owner(operations=None, target: str = "pic-1", **fields) -> RegionOwner:
    ports = replace(RunPorts.none(), operations=operations, capability_records=Records())
    return RegionOwner(build_manifest([build_element("pic-1", "picture")], []), target, ports, **fields)
