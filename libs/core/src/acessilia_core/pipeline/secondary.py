"""The secondary provider's extraction in ``FUSION_MODE=dual``, and its texts.

The structure extractor keeps the secondary provider's extraction as a manifest
artifact. The handlers that compare the providers (``table-smart-fusion``,
``skeleton-order``, ``rescue-omitted``) and the page judge read it through
``_secondary_or_failure``: a missing, replaced or unreadable artifact, or a
provider pair other than the calibrated one, fails the method explicitly
instead of applying a preference nobody measured. The extraction travels to the
Toolbox's ``document.fusion.compare@1`` as a strict projection of these blocks
(``pipeline/fusion_compare_wire.py``), which is why the local pairing
(``_pair_block``) is gone since #1130 (C-05, ``D-F2-3``); the recorded page
geometry (``sizes``) and the replaced primary pages are what the request and
the guard need.

``_page_markdown`` writes a page's text with the markers the prefilter compares
and the VLM judge reads; it is no comparison, and it stays because the judge's
two candidates are built with it. Moved verbatim from the PDDL orchestrator
(#402, phase 3, step 6).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from acessilia_core.execution.models import MethodResult
from acessilia_core.i18n import t
from acessilia_core.logger import logger
from acessilia_core.manifest.builder import SECONDARY_EXTRACTION_KIND
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.handlers.messages import (
    MSG_PROVIDER_PAIR_UNCALIBRATED,
    MSG_SECONDARY_CHANGED,
    MSG_SECONDARY_MISSING,
    MSG_SECONDARY_UNAVAILABLE,
    MSG_SECONDARY_UNREADABLE,
)

_CALIBRATED_PAIR = ("docling", "mineru")
_READING_ORDER_ADAPTER: TypeAdapter[int] = TypeAdapter(
    ManifestElement.model_fields["reading_order"].rebuild_annotation()
)


@dataclass(frozen=True)
class _SecondaryExtraction:
    provider: str
    #: page number -> raw elements of the secondary provider, in reading order.
    pages: dict[int, list[dict[str, Any]]]
    sizes: dict[int, tuple[float, float]]
    #: page number -> primary elements of a page the manifest took from the
    #: secondary provider (fusion.apply_page_routes), in reading order.
    replaced_primary: dict[int, list[Any]] = field(default_factory=dict)
    #: Unfiltered artifact rows for rescue-omitted's source-index diagnostics.
    raw_replaced_primary: dict[int, list[Any]] = field(default_factory=dict)


def _page_number(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _read_verified_secondary_bytes(
    manifest: ProcessingManifest,
) -> tuple[bytes | None, str, str]:
    artifact = next(
        (a for a in manifest.artifacts if a.kind == SECONDARY_EXTRACTION_KIND), None
    )
    if artifact is None:
        return None, "", t(MSG_SECONDARY_MISSING)
    try:
        raw = Path(artifact.path).read_bytes()
    except OSError:
        return None, "", t(MSG_SECONDARY_UNAVAILABLE).format(path=artifact.path)
    if artifact.sha256 and hashlib.sha256(raw).hexdigest() != artifact.sha256:
        logger.warning(
            "Secondary extraction {} does not match the recorded sha256",
            artifact.path,
        )
        return None, "", t(MSG_SECONDARY_CHANGED).format(path=artifact.path)
    return raw, artifact.path, ""


def _extract_page_sizes(document: dict[str, Any]) -> dict[int, tuple[float, float]]:
    sizes: dict[int, tuple[float, float]] = {}
    for page in document.get("pages") or []:
        try:
            sizes[int(page["page_number"])] = (
                float(page.get("width") or 0),
                float(page.get("height") or 0),
            )
        except (KeyError, TypeError, ValueError):
            continue
    return sizes


def _extract_page_elements(
    document: dict[str, Any],
) -> dict[int, list[dict[str, Any]]]:
    pages: dict[int, list[dict[str, Any]]] = {}
    for element in sorted(
        (e for e in document.get("elements") or [] if isinstance(e, dict)),
        key=lambda e: e.get("reading_order") or 0,
    ):
        page = _page_number(element.get("page_number"))
        if page is not None:
            pages.setdefault(page, []).append(element)
    return pages


def _extract_replaced_primary(
    data: dict[str, Any],
) -> dict[int, list[dict[str, Any]]]:
    replaced: dict[int, list[dict[str, Any]]] = {}
    for key, rows in (data.get("replaced_primary_pages") or {}).items():
        page = _page_number(key)
        if page is not None and isinstance(rows, list):
            ordered = sorted(
                (
                    (index, row)
                    for index, row in enumerate(rows)
                    if isinstance(row, dict)
                ),
                key=lambda item: _replaced_primary_sort_key(*item),
            )
            replaced[page] = [row for _, row in ordered]
    return replaced


def _replaced_primary_sort_key(index: int, row: dict[str, Any]) -> tuple[int, int]:
    """Sort accepted reading orders numerically; keep invalid values stable last.

    The reusable adapter is built from ``ManifestElement``'s field definition,
    so coercions and constraints match rescue validation. Raw rows are retained
    separately for diagnostics; rejected values sort by their source index.
    """
    try:
        order = _READING_ORDER_ADAPTER.validate_python(row.get("reading_order"))
    except ValidationError:
        pass
    else:
        return 0, order
    return 1, index


def _extract_raw_replaced_primary(data: dict[str, Any]) -> dict[int, list[Any]]:
    """Keep original row sequences for rescue-omitted preflight only."""
    raw: dict[int, list[Any]] = {}
    for key, rows in (data.get("replaced_primary_pages") or {}).items():
        page = _page_number(key)
        if page is not None and isinstance(rows, list):
            raw[page] = list(rows)
    return raw


def _load_secondary_extraction(
    manifest: ProcessingManifest,
) -> tuple[_SecondaryExtraction | None, str]:
    """The secondary provider's extraction, if recorded and unchanged.

    When it cannot be used, the second item says why (missing, replaced or
    unreadable), so the method result can tell those cases apart.
    """
    raw, path, problem = _read_verified_secondary_bytes(manifest)
    if raw is None:
        return None, problem
    unreadable = t(MSG_SECONDARY_UNREADABLE).format(path=path)
    try:
        data = json.loads(raw)
    except ValueError:
        return None, unreadable
    payload = data.get("document") if isinstance(data, dict) else None
    if not isinstance(payload, dict):
        return None, unreadable
    document = payload.get("document", payload)
    return (
        _SecondaryExtraction(
            str(data.get("provider") or ""),
            _extract_page_elements(document),
            _extract_page_sizes(document),
            _extract_replaced_primary(data),
            _extract_raw_replaced_primary(data),
        ),
        "",
    )


def _provider_pair_problem(
    manifest: ProcessingManifest, secondary: _SecondaryExtraction
) -> str | None:
    primary = str((manifest.extractor.configuration or {}).get("toolbox_provider") or "")
    if (primary, secondary.provider) == _CALIBRATED_PAIR:
        return None
    return t(MSG_PROVIDER_PAIR_UNCALIBRATED).format(
        expected="+".join(_CALIBRATED_PAIR),
        primary=primary or "?",
        secondary=secondary.provider or "?",
    )


def _secondary_or_failure(
    manifest: ProcessingManifest,
) -> tuple[_SecondaryExtraction | None, MethodResult | None]:
    secondary, load_problem = _load_secondary_extraction(manifest)
    if secondary is None:
        return None, MethodResult(success=False, validated=False, message=load_problem)
    problem = _provider_pair_problem(manifest, secondary)
    if problem:
        return None, MethodResult(success=False, validated=False, message=problem)
    return secondary, None


def _page_markdown(items: Iterable[tuple[str, str | None]]) -> str:
    """Page text with the markers the page router looks for."""
    parts = []
    for kind, text in items:
        text = (text or "").strip()
        if kind == "table":
            parts.append(f"<table>{text}</table>")
        elif kind == "formula":
            parts.append(f"$${text}$$")
        elif text:
            parts.append(text)
    return "\n\n".join(parts)
