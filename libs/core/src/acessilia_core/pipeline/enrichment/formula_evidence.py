"""The evidence the causal pilot's readers leave on a formula, and when it still holds (#1048).

The causal profile projects facts from the manifest alone (ADR-0037), and a
manifest may be restored from a checkpoint or edited outside the core. So
the evidence a crop or a refusal leaves records what it is about, and the
projection reads it as a fact only while that still holds. Reading it does
no I/O; the handlers that read the crop file check its bytes.

- **A crop** (``region_crop_ref``): the crop's path relative to the run's
  data directory, its SHA-256, and the source, content revision and region
  (page and box) it was cropped from. It is a crop of this formula only while
  the manifest's source, the formula's content and its region are the same,
  and only when its path stays inside the data directory (relative, without
  ``..``). The legacy ``region_crop`` (an absolute path) is kept beside it for
  the legacy step, but is no evidence here: a formula with only that is
  cropped again.
- **A refusal** (``formula_reading_refused``, reader -> record): the refused
  readings, and the content revision and the crop (for a reader) or the region
  (for the renderer) it refused. It is a refusal of this formula only while
  they are the same: a refusal of older content or of another crop is no
  reason not to ask again.

What the causal profile trusts from a manifest is what these checks and
``formula_conversions.conversion_is_current`` accept; the rest is re-derived.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

from acessilia_core.manifest.derived import content_revision
from acessilia_core.manifest.models import ManifestElement
from acessilia_core.pipeline.enrichment.common import (
    FORMULA_READING_REFUSED,
    element_crop_page,
)

#: Where a formula records its crop for the causal pilot.
CROP_REF = "region_crop_ref"
#: The reader that crops; its refusal is about a region, the others' about a crop.
RENDERER = "pdf.render"
_SHA256 = re.compile(r"[0-9a-f]{64}")


def region_identity(element: ManifestElement) -> dict[str, Any] | None:
    """The region a crop of ``element`` is cut from: its crop page and first box."""
    provenance = element.provenance[0] if element.provenance else None
    if provenance is None or provenance.bbox is None:
        return None
    return {
        "page": element_crop_page(element, element.page_number),
        "bbox": provenance.bbox.model_dump(mode="json"),
    }


def crop_reference(element: ManifestElement, *, path: str, sha256: str, source_sha256: str) -> dict[str, Any]:
    """The reference a saved crop of ``element`` records, as it is now."""
    return {
        "path": path,
        "sha256": sha256,
        "source_sha256": source_sha256,
        "revision": content_revision(element),
        "region": region_identity(element),
    }


def _confined(path: object) -> bool:
    if not isinstance(path, str) or not path or "\\" in path:
        return False
    pure = PurePosixPath(path)
    return not pure.is_absolute() and ".." not in pure.parts


def current_crop(element: ManifestElement, source_sha256: str) -> dict[str, Any] | None:
    """``element``'s crop reference while it is still a crop of it, else ``None``."""
    ref = element.metadata.get(CROP_REF)
    if not isinstance(ref, dict):
        return None
    sha = ref.get("sha256")
    valid = (
        _confined(ref.get("path"))
        and isinstance(sha, str) and _SHA256.fullmatch(sha) is not None
        and ref.get("source_sha256") == source_sha256
        and ref.get("revision") == content_revision(element)
        and ref.get("region") == region_identity(element)
    )
    return ref if valid else None


def forget_crop(element: ManifestElement) -> None:
    """Drop ``element``'s crop: the legacy path and the reference."""
    element.metadata.pop(CROP_REF, None)
    element.metadata.pop("region_crop", None)


def refusal_record(
    element: ManifestElement, reader: str, rejected: dict[str, Any], source_sha256: str
) -> dict[str, Any]:
    """What a refusal by ``reader`` is about: the content, and the crop or the region it refused."""
    record: dict[str, Any] = {"rejected": dict(rejected), "revision": content_revision(element)}
    if reader == RENDERER:
        record["region"] = region_identity(element)
    else:
        crop = current_crop(element, source_sha256)
        record["crop_sha256"] = crop["sha256"] if crop else None
    return record


def current_refusals(element: ManifestElement, source_sha256: str) -> dict[str, dict[str, Any]]:
    """The refusals that are still about ``element`` as it is now (reader -> record).

    A malformed record, or one about older content, another crop or another
    region, is none.
    """
    refused = element.metadata.get(FORMULA_READING_REFUSED)
    if not isinstance(refused, dict):
        return {}
    revision = content_revision(element)
    crop = current_crop(element, source_sha256)
    crop_sha = crop["sha256"] if crop else None
    current = {}
    for reader, record in refused.items():
        if not isinstance(record, dict) or record.get("revision") != revision:
            continue
        about = (record.get("region") == region_identity(element) if reader == RENDERER
                 else record.get("crop_sha256") == crop_sha)
        if about:
            current[reader] = record
    return current
