"""Live ``document.text.repair_unicode@1`` calls (#804 F2/F3, C-03, issue #1118).

Replaces the local ``docstruct.text.unicode_repair``/``docstruct.text.negation_overlay``
algorithms with one bounded, page-aware batch call per invocation. Request and
response stay plain JSON dicts: this module only moves bytes and builds the
request from :class:`ManifestElement`, the same division
``toolbox_fusion_candidate_provider`` uses for ``document.fusion.candidate@1``.

Two shapes of caller:

- :func:`detect_document_evidence` -- a pure read (``mode="detect"``), called
  from :meth:`acessilia_core.agents.informational_structural.InformationalStructuralAgent.process`
  and from ``pipeline/handlers/rescue.py``'s restored-blocks re-derivation,
  both of which already hold ``config``/``toolbox`` and bridge with
  ``run_sync`` (the ``text_normalization.py`` pattern). It degrades to
  ``None`` -- no legacy-Unicode need emitted, never a local docstruct
  fallback -- for a capability/provider refusal, but propagates cancellation
  and authority-class errors unconverted, the same split
  ``pipeline/handlers/text_normalization.py`` already applies to ``norm-fix``.
- :func:`call_unicode_repair` -- one live call (``mode="detect"`` or
  ``"repair"``) returning the unwrapped ``unicode-repair@1`` document object
  from the Toolbox response envelope, used directly by
  ``pipeline/handlers/unicode_repair.py``'s handler, which applies its own
  established exception policy (mirroring ``_handle_norm_fix_method``) since a
  repair-mode failure must not be silently treated as "no edits".
"""

from __future__ import annotations

from typing import Any, Literal

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.detectors.text import normalize_unicode_mode
from acessilia_core.manifest.models import ManifestElement
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox.clients import ToolboxUnicodeRepairClient
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxError,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
)

CONTRACT = "unicode-repair@1"
RepairMode = Literal["detect", "repair"]

#: Slack, in PDF points, when finding the element a negation slash lies in
#: (mirrors the retired ``pipeline.elements._OVERLAY_HOST_TOLERANCE``).
OVERLAY_HOST_TOLERANCE = 1.5

#: Word-internal spaced accents needed before standalone ones are treated as
#: the same extraction defect (mirrors the retired
#: ``pipeline.handlers.unicode_repair._UNICODE_STANDALONE_SPACING_MIN``).
STANDALONE_SPACING_MIN = 5

#: Manifest element type -> capability ``block_type``. Absent keys (formula,
#: picture, code, ...) are "formula" when the type is literally ``formula``
#: (the capability's own ``host-is-latex`` exception needs it), else "other":
#: never a repair target, but still a possible overlay host.
_BLOCK_TYPES: dict[str, str] = {
    "paragraph": "prose",
    "list_item": "prose",
    "caption": "prose",
    "footnote": "prose",
    "page_header": "prose",
    "page_footer": "prose",
    "heading": "heading",
    "title": "heading",
    "table": "table",
}

#: Soft refusals the capability's own taxonomy raises (InvalidInputError,
#: UnsupportedMediaTypeError, ProviderExecutionError, ProviderTimeoutError,
#: provider/catalogue unavailability, ...): degrade to "no evidence", the
#: same tier ``_handle_norm_fix_method`` soft-declines. Authority/cancellation
#: errors are listed separately below and are never in this tuple: they must
#: propagate instead.
_SOFT_REFUSALS: tuple[type[Exception], ...] = (ToolboxError, ValueError)
#: Must propagate unconverted: an uncertain or cancelled operation, never
#: treated as "the capability declined" (existing policy, mirrors
#: ``_handle_norm_fix_method``'s own tiering in text_normalization.py).
_PROPAGATING_ERRORS: tuple[type[Exception], ...] = (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
)


def _block_type(element: ManifestElement) -> str:
    if element.type in _BLOCK_TYPES:
        return _BLOCK_TYPES[element.type]
    return "formula" if element.type == "formula" else "other"


def _page_and_bbox(element: ManifestElement) -> tuple[int, dict[str, Any] | None]:
    """The element's representative ``(page_number, bbox)`` for this batch.

    The first provenance entry, matching the convention already used
    elsewhere in the core to expose a single page/box externally
    (``detectors/types.py``, ``manifest/slides.py``). The published
    ``unicode-repair-request@1`` schema accepts a single ``(page_number, bbox)``
    per element id, so a multi-page element (such as a table spanning a page
    break) is represented only by ``provenance[0]``: a detached slash on a
    later page of that table intentionally resolves to ``"no-host"`` rather
    than matching across pages (covered by
    ``TestNegationOverlays.test_detached_slash_on_later_page_of_multipage_table_is_no_host``).
    """
    page_number = element.page_number or 1
    if not element.provenance:
        return page_number, None
    provenance = element.provenance[0]
    page_number = provenance.page_number or page_number
    if provenance.bbox is None:
        return page_number, None
    box = provenance.bbox
    return page_number, {
        "left": box.left,
        "top": box.top,
        "right": box.right,
        "bottom": box.bottom,
        "coord_origin": box.coord_origin,
    }


def _element_payload(element: ManifestElement) -> dict[str, Any]:
    page_number, bbox = _page_and_bbox(element)
    is_table = element.type == "table"
    return {
        "id": element.id,
        "block_type": _block_type(element),
        "page_number": page_number,
        "bbox": bbox,
        "text": None if is_table else element.text,
        "table_ast": element.metadata.get("table_ast") if is_table else None,
        "overlay_already_resolved": "negation_overlay" in element.metadata,
    }


def build_request(
    elements: list[ManifestElement],
    *,
    mode: RepairMode,
    language: str,
    allow_standalone_override: bool | None = None,
) -> dict[str, Any]:
    """The wire request for one batch call over ``elements``."""
    return {
        "contract": CONTRACT,
        "mode": mode,
        "language": language or "pt-BR",
        "policy": {
            "standalone_spacing_min": STANDALONE_SPACING_MIN,
            "allow_standalone_override": allow_standalone_override,
            "overlay_host_tolerance": OVERLAY_HOST_TOLERANCE,
        },
        "elements": [_element_payload(element) for element in elements],
    }


async def _call(toolbox: ToolboxConfig, request: dict[str, Any]) -> dict[str, Any]:
    client = make_toolbox_client(ToolboxUnicodeRepairClient, toolbox)
    try:
        return await client.repair(request, use_remote_cache=toolbox.use_remote_cache)
    finally:
        await client.close()


def _unwrap_document(envelope: Any) -> dict[str, Any]:
    """Extract the ``unicode-repair@1`` payload from the Toolbox response envelope."""
    document = envelope.get("document") if isinstance(envelope, dict) else None
    if not isinstance(document, dict):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox unicode repair capability answered without a document object"
        )
    return document


def call_unicode_repair(
    elements: list[ManifestElement],
    *,
    mode: RepairMode,
    language: str,
    toolbox: ToolboxConfig,
    allow_standalone_override: bool | None = None,
) -> dict[str, Any]:
    """Run ``document.text.repair_unicode@1`` once, synchronously.

    Unwraps ``envelope["document"]`` once so both detection and repair read
    the ``unicode-repair@1`` result payload rather than the Toolbox transport
    envelope. Raises the SDK's typed errors unconverted (including
    :class:`ToolboxProviderOutputInvalid` if the envelope has no ``document``
    object): this seam never falls back to a local computation (module
    docstring). The caller decides which kinds degrade gracefully and which
    must propagate; :func:`detect_document_evidence` and
    ``pipeline/handlers/unicode_repair.py`` each apply their own policy.
    """
    request = build_request(
        elements,
        mode=mode,
        language=language,
        allow_standalone_override=allow_standalone_override,
    )
    envelope = run_sync(_call(toolbox, request))
    return _unwrap_document(envelope)


def detect_document_evidence(
    elements: list[ManifestElement],
    *,
    language: str,
    toolbox: ToolboxConfig,
) -> dict[str, Any] | None:
    """One ``mode="detect"`` call's ``document_evidence``, or ``None``.

    ``None`` means: nothing to inspect (``elements`` is empty), the
    capability/provider refused (an ordinary :class:`ToolboxError` or
    :class:`ValueError`), or any other non-propagating condition -- the
    detector then emits no legacy-Unicode need, never a local docstruct
    fallback (Coordinator decision, #1118). Cancellation and authority-class
    errors propagate unconverted instead of being treated as a refusal.
    """
    if not elements:
        return None
    try:
        result = call_unicode_repair(elements, mode="detect", language=language, toolbox=toolbox)
    except _PROPAGATING_ERRORS:
        raise
    except _SOFT_REFUSALS as exc:
        logger.warning("Legacy-Unicode detection refused: {}", exc)
        return None
    evidence = result.get("document_evidence")
    return evidence if isinstance(evidence, dict) else None


def detect_evidence_if_enabled(
    elements: list[ManifestElement],
    *,
    legacy_unicode_repair: str,
    language: str,
    toolbox: ToolboxConfig | None,
) -> dict[str, Any] | None:
    """:func:`detect_document_evidence`, skipped when there is nothing to call.

    No ``toolbox`` (the caller has none to call with) or ``"off"`` (the
    feature is disabled) each mean: do not call, evidence is ``None``. One
    line for ``build_processing_manifest``/``_handle_rescue_omitted_method``,
    the two callers that gate their own live call on both conditions (#1118).
    """
    if toolbox is None or normalize_unicode_mode(legacy_unicode_repair) == "off":
        return None
    return detect_document_evidence(elements, language=language, toolbox=toolbox)


__all__ = [
    "CONTRACT",
    "OVERLAY_HOST_TOLERANCE",
    "STANDALONE_SPACING_MIN",
    "build_request",
    "call_unicode_repair",
    "detect_document_evidence",
    "detect_evidence_if_enabled",
]
