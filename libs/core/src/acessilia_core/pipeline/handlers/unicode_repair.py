"""Legacy Unicode and detached negation-overlay repair handler.

Extracted from ``acessilia_core.pipeline.handlers.text`` (#612) to keep each
handler module focused and well below the module size limit. This module is
the canonical owner of the Unicode repair handler and its internal helpers;
``handlers/text.py`` re-exports the entry points for import compatibility.

#1118 C-03 (F2/F3): the actual rewriting moved to the Toolbox capability
``document.text.repair_unicode@1`` (``manifest/toolbox_unicode_repair.py``).
This handler only sends the whole manifest once per call (negation-overlay
host-finding needs every element, not just the obligation's own targets),
applies the response back onto the manifest, and keeps the exception policy
``pipeline/handlers/text_normalization.py``'s ``_handle_norm_fix_method``
already established: a wait-timeout is recovery, not a soft decline;
authority and cancellation refusals abort the run unconverted; an ordinary
refusal declines this method without a local fallback.
"""

from __future__ import annotations

from typing import Any

from acessilia_core.config import CoreConfig
from acessilia_core.execution.models import MethodResult
from acessilia_core.i18n import n, t
from acessilia_core.logger import logger
from acessilia_core.manifest.derived import content_revision, invalidate_derived_results
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.manifest.toolbox_unicode_repair import (
    _block_type,
    call_unicode_repair,
)
from acessilia_core.pipeline.handlers.common import (
    _missing_obligation,
    _target_elements,
)
from acessilia_core.pipeline.handlers.messages import (
    MSG_UNICODE_REPAIR_APPLIED,
    MSG_UNICODE_REPAIR_FAILED,
    MSG_UNICODE_REPAIR_NO_TEXT,
)
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxError,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
)
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired

#: Block types the capability itself repairs by rule (mirrors the request's
#: own ``UnicodeRepairElement.block_type`` enum). An element outside this set
#: (``formula`` without recognized LaTeX, ``other``) can still be a negation
#: overlay's host -- its text or table changes then, but it keeps no
#: ``unicode_repair`` metadata, exactly as the retired local handler never
#: wrote one for a pure host.
_REPAIR_ELIGIBLE_BLOCK_TYPES = {"prose", "heading", "table"}


def _apply_overlay(element: ManifestElement, resolution: dict[str, Any]) -> None:
    if "negation_overlay" in element.metadata:
        return
    element.metadata["negation_overlay"] = {
        "outcome": resolution.get("outcome"),
        "host": resolution.get("host_id"),
    }


def _record_negation_overlays(element: ManifestElement, composed: int) -> None:
    if composed:
        element.metadata["negation_overlays"] = (
            element.metadata.get("negation_overlays", 0) + composed
        )


def _apply_content_edits(element: ManifestElement, result: dict[str, Any]) -> None:
    text = result.get("text")
    table_ast = result.get("table_ast")
    if text is not None:
        element.text = text
    if table_ast is not None:
        element.metadata["table_ast"] = table_ast


def _record_repair_metadata(
    element: ManifestElement, result: dict[str, Any], *, edited: bool
) -> None:
    element.metadata["unicode_repair"] = {
        "edited": edited,
        "rules": sorted(result.get("rules") or []),
        "edits": int(result.get("edits") or 0),
        "needs_review": bool(result.get("needs_review")),
        "confidence": result.get("confidence"),
    }


def _apply_result(
    element: ManifestElement, result: dict[str, Any], *, is_target: bool
) -> tuple[bool, bool]:
    """Write one ``UnicodeRepairObservation`` back onto ``element``.

    Returns ``(counted, edited)`` where ``counted`` is ``True`` only for
    eligible obligation targets.

    - Detached overlay elements (already recorded with ``negation_overlay`` by
      :func:`_apply_overlays` or an earlier run) are never rewritten and never
      receive ``unicode_repair`` metadata.
    - Non-target elements keep their original ``text``, ``table_ast`` and
      ``unicode_repair`` metadata untouched unless they hosted a composed
      negation overlay (``negation_overlays_composed > 0``); in that case the
      overlay-composed ``text``/``table_ast`` and ``negation_overlays`` counter
      are applied (and derived results invalidated) without writing
      ``unicode_repair`` metadata or counting the element as inspected.
    - Eligible obligation targets receive repaired ``text``/``table_ast``,
      ``negation_overlays`` (when composed) and ``unicode_repair`` metadata.
    - Non-eligible obligation targets (``formula``/``other``) never receive
      ``unicode_repair`` metadata and are not counted as inspected; if they
      hosted a composed overlay, their overlay-composed content and
      ``negation_overlays`` counter are applied.
    """
    if "negation_overlay" in element.metadata:
        return False, False

    composed = int(result.get("negation_overlays_composed") or 0)
    eligible_target = (
        is_target and _block_type(element) in _REPAIR_ELIGIBLE_BLOCK_TYPES
    )
    edited = bool(result.get("edited"))
    apply_content = (eligible_target and edited) or composed > 0

    if apply_content:
        before = content_revision(element)
        _apply_content_edits(element, result)
        _record_negation_overlays(element, composed)
        invalidate_derived_results(element, before=before)

    if not eligible_target:
        return False, False

    _record_repair_metadata(element, result, edited=edited)
    return True, edited


def _call_repair(
    manifest: ProcessingManifest, *, language: str, config: CoreConfig
) -> dict[str, Any] | MethodResult:
    """The capability's response, or a failed :class:`MethodResult`.

    Mirrors ``_handle_norm_fix_method``'s exception tiering: a wait-timeout
    is recovery, not a soft decline; authority and cancellation refusals
    abort the run unconverted; an ordinary refusal declines this method.
    """
    try:
        return call_unicode_repair(
            manifest.elements, mode="repair", language=language, toolbox=config.toolbox
        )
    except ToolboxOperationWaitTimeout as exc:
        raise ToolboxRecoveryRequired("operation_wait_timeout", http_status=504) from exc
    except (
        ToolboxAuthorityMismatch,
        ToolboxAuthoritySubstituted,
        ToolboxAuthorityUnconfirmed,
        ToolboxOperationCancelled,
        ToolboxProviderOutputInvalid,
    ):
        raise
    except (ToolboxError, ValueError) as exc:
        logger.warning("Unicode repair refused: {}", exc)
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_UNICODE_REPAIR_FAILED).format(reason=str(exc)),
        )


def _apply_overlays(
    response: dict[str, Any], by_id: dict[str, ManifestElement]
) -> None:
    outcomes: dict[str, int] = {}
    for resolution in response.get("overlays") or []:
        overlay = by_id.get(resolution.get("overlay_id"))
        if overlay is None:
            continue
        _apply_overlay(overlay, resolution)
        outcome = resolution.get("outcome", "no-host")
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
    if outcomes:
        logger.info("Detached negation slashes: {}", outcomes)


def _apply_results(
    response: dict[str, Any], by_id: dict[str, ManifestElement], target_ids: set[str]
) -> tuple[int, int, int]:
    """Apply target observations and composed overlay host updates; returns (inspected, repaired, review)."""
    inspected = repaired = review = 0
    for result in response.get("results") or []:
        element = by_id.get(result.get("id"))
        if element is None:
            continue
        counted, edited = _apply_result(
            element, result, is_target=element.id in target_ids
        )
        if not counted:
            continue
        inspected += 1
        if edited:
            repaired += 1
        if result.get("needs_review"):
            review += 1
    return inspected, repaired, review


def _handle_unicode_repair_method(
    manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig
) -> MethodResult:
    """Repair legacy Unicode: NFD, dotless i, spacing diacritics, the crase and split ligatures.

    Delegates to ``document.text.repair_unicode@1`` (mode ``"repair"``) over
    the whole manifest -- negation-overlay host-finding needs every element
    on the page, not only the obligation's own targets -- then writes each
    returned observation back and reports counts scoped to the obligation's
    own targets, matching what the retired local handler reported.
    """
    elements = _target_elements(manifest, obligation_id)
    if not elements:
        return _missing_obligation(obligation_id)
    target_ids = {element.id for element in elements}

    language = manifest.language or "pt-BR"
    response = _call_repair(manifest, language=language, config=config)
    if isinstance(response, MethodResult):
        return response

    by_id = {element.id: element for element in manifest.elements}
    _apply_overlays(response, by_id)
    inspected, repaired, review = _apply_results(response, by_id, target_ids)

    if inspected == 0:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_UNICODE_REPAIR_NO_TEXT),
        )

    return MethodResult(
        success=True,
        validated=True,
        message=n(*MSG_UNICODE_REPAIR_APPLIED, inspected).format(
            done=repaired, total=inspected, review=review
        ),
    )
