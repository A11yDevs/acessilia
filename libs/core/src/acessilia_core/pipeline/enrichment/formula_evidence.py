"""The evidence the causal pilot's readers leave on a formula, and when it still holds (#1048).

The causal profile projects facts from the manifest alone (ADR-0037), and a
manifest may be restored from a checkpoint or edited outside the core. So
the evidence a crop, a refusal or an accepted reading leaves records what it
is about, and the projection reads it as a fact only while that still holds.
Every identity field is required: a missing or null one is no evidence, so
``None == None`` never proves anything. Reading the evidence does no I/O; the
handlers that read the crop file check its bytes.

- **A crop** (``region_crop_ref``): the crop's artifact id, its path relative
  to the run's data directory, its SHA-256, and the source, content revision
  and region (page and box) it was cut from. It is a crop of this formula only
  while the manifest's source, the formula's content and its region are the
  same, and only when its path is a content-addressed crop artifact of the
  data directory: ``artifacts/regions/<scope>/<sha256>.png``, relative,
  without ``..`` or NUL, whose scope is this source's and this formula's
  (:func:`crop_scope`): a crop artifact of another formula or source is no
  crop of this one, even with the same bytes. The legacy ``region_crop`` (an absolute path) is kept
  beside it for the legacy step, but is no evidence here: a formula with only
  that is cropped again.
- **A refusal** (``formula_reading_refused``, reader -> record): the refused
  readings, the source and content revision it was about, and the crop (for a
  reader) or the region (for the renderer) it refused. It is a refusal of this
  formula only while all of them are the same: a refusal of another source,
  of older content or of another crop is no reason not to ask again. Records
  from before 0.3.57 (``{reader: rejected}``) carry none of this, so those
  readers are asked again.
- **A failure** (``formula_reading_failed``, reader -> record): the provider
  that was reached and failed on the crop, with the same source, content
  revision and crop as a refusal. It is no reading, so it is neither a refusal
  nor an absence of formula, but the same provider is not asked about the same
  crop again. A run on another provider forgets it (:func:`forget_failures`).
- **An accepted reading** (``formula_recognition`` by ``math.recognize`` or
  ``vision``): the pilot's readers record the content revision the reading
  left; it is LaTeX only while the content is that revision. A record without
  a revision (the legacy step's, the 2.4 profile's) is read as before.

The evidence is validated when it is read, not erased when the content
changes: a record that becomes current again (the same content, region and
crop) is reused, which is correct, since it is about exactly that.

What the causal profile trusts from a manifest is what these checks and
``formula_conversions.conversion_is_current`` accept; the rest is re-derived.

The data directory (#1053). The handlers resolve a crop inside the run's
data directory, check its confinement and its digest, then read it. A file
swapped between that check and the read (a concurrent writer, a symbolic
link) is outside the pilot's threat model: the job's data directory is
written only by the service that runs the job. It is not opened through a
directory handle (``openat``/``O_NOFOLLOW``); a deployment that shares it
with an untrusted writer must change that first.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from acessilia_core.manifest.builder import formula_has_latex
from acessilia_core.manifest.derived import FORMULA_READING_FAILED, content_revision
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.enrichment.common import (
    FORMULA_READING_REFUSED,
    element_crop_page,
)

#: Where a formula records its crop for the causal pilot.
CROP_REF = "region_crop_ref"
#: The reader that crops; its refusal is about a region, the others' about a crop.
RENDERER = "pdf.render"
#: The readers whose refusal is about a crop.
READERS = frozenset({"math.recognize", "vision.formula"})
#: Where crop artifacts live in the data directory (``write_atomic_artifact``).
CROP_DIRECTORY = ("artifacts", "regions")
_SHA256 = re.compile(r"[0-9a-f]{64}")


def _sha(value: object) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def region_identity(element: ManifestElement) -> dict[str, Any] | None:
    """The region a crop of ``element`` is cut from: its crop page and first box."""
    provenance = element.provenance[0] if element.provenance else None
    if provenance is None or provenance.bbox is None:
        return None
    return {
        "page": element_crop_page(element, element.page_number),
        "bbox": provenance.bbox.model_dump(mode="json"),
    }


def crop_scope(source_sha256: str, element_id: str) -> str:
    """The artifact scope of a crop of ``element_id`` cut from the source ``source_sha256``."""
    return hashlib.sha256(f"{source_sha256}\n{element_id}".encode()).hexdigest()


def crop_path_is_confined(path: object, sha256: object) -> bool:
    """Whether ``path`` is the content-addressed crop artifact of ``sha256``, relative to a data directory."""
    if not isinstance(path, str) or not _sha(sha256) or "\\" in path or "\x00" in path:
        return False
    parts = PurePosixPath(path).parts
    return (
        not PurePosixPath(path).is_absolute()
        and len(parts) == 4
        and parts[:2] == CROP_DIRECTORY
        and all(part not in {"", ".", ".."} for part in parts)
        and parts[3] == f"{sha256}.png"
    )


def crop_reference(
    element: ManifestElement, *, artifact_id: str, path: str, sha256: str, source_sha256: str
) -> dict[str, Any]:
    """The reference a saved crop of ``element`` records, as it is now."""
    return {
        "artifact_id": artifact_id,
        "path": path,
        "sha256": sha256,
        "source_sha256": source_sha256,
        "revision": content_revision(element),
        "region": region_identity(element),
    }


@dataclass(frozen=True)
class FormulaEvidence:
    """What is still evidence about one formula, computed once per projection."""

    revision: str
    region: dict[str, Any] | None
    crop: dict[str, Any] | None
    refusals: dict[str, dict[str, Any]] = field(default_factory=dict)
    failures: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def of(cls, element: ManifestElement, source_sha256: str) -> FormulaEvidence:
        revision, region = content_revision(element), region_identity(element)
        crop = _current_crop(element, source_sha256, revision, region)
        refused = element.metadata.get(FORMULA_READING_REFUSED)
        refusals = {
            reader: record
            for reader, record in (refused.items() if isinstance(refused, dict) else ())
            if _current_refusal(reader, record, source_sha256, revision, region, crop)
        }
        failed = element.metadata.get(FORMULA_READING_FAILED)
        failures = {
            reader: record
            for reader, record in (failed.items() if isinstance(failed, dict) else ())
            if _current_failure(reader, record, source_sha256, revision, crop)
        }
        return cls(revision, region, crop, refusals, failures)


def _current_crop(
    element: ManifestElement, source_sha256: str, revision: str, region: dict[str, Any] | None
) -> dict[str, Any] | None:
    ref = element.metadata.get(CROP_REF)
    if not isinstance(ref, dict) or region is None:
        return None
    valid = (
        isinstance(ref.get("artifact_id"), str) and bool(ref["artifact_id"])
        and crop_path_is_confined(ref.get("path"), ref.get("sha256"))
        and PurePosixPath(ref["path"]).parts[2] == crop_scope(source_sha256, element.id)
        and ref.get("source_sha256") == source_sha256
        and ref.get("revision") == revision
        and ref.get("region") == region
    )
    return ref if valid else None


def _current_refusal(
    reader: object,
    record: object,
    source_sha256: str,
    revision: str,
    region: dict[str, Any] | None,
    crop: dict[str, Any] | None,
) -> bool:
    if not (isinstance(record, dict) and isinstance(record.get("rejected"), dict)):
        return False
    if record.get("source_sha256") != source_sha256 or record.get("revision") != revision:
        return False
    if reader == RENDERER:
        return region is not None and record.get("region") == region
    return reader in READERS and crop is not None and record.get("crop_sha256") == crop["sha256"]


def _current_failure(
    reader: object, record: object, source_sha256: str, revision: str, crop: dict[str, Any] | None
) -> bool:
    return (
        isinstance(record, dict)
        and isinstance(record.get("provider"), str) and bool(record["provider"])
        and reader in READERS
        and record.get("source_sha256") == source_sha256
        and record.get("revision") == revision
        and crop is not None and record.get("crop_sha256") == crop["sha256"]
    )


def record_failure(element: ManifestElement, reader: str, provider: str, source_sha256: str) -> None:
    """Record that ``provider`` failed as ``reader`` on the current crop of ``element``.

    Failures no longer about the formula are dropped. Without a current crop
    there is nothing it could be about, and nothing is recorded.
    """
    evidence = FormulaEvidence.of(element, source_sha256)
    failures = dict(evidence.failures)
    if evidence.crop is not None:
        failures[reader] = {
            "provider": provider, "source_sha256": source_sha256, "revision": evidence.revision,
            "crop_sha256": evidence.crop["sha256"],
        }
    element.metadata[FORMULA_READING_FAILED] = failures


def forget_failures(manifest: ProcessingManifest, reader: str, provider: str) -> None:
    """Drop the failures of ``reader`` on a provider other than ``provider``, so it is asked again."""
    for element in manifest.elements:
        failed = element.metadata.get(FORMULA_READING_FAILED)
        if not isinstance(failed, dict) or reader not in failed:
            continue
        record = failed[reader]
        if not isinstance(record, dict) or record.get("provider") != provider:
            element.metadata[FORMULA_READING_FAILED] = {k: v for k, v in failed.items() if k != reader}


def forget_crop(element: ManifestElement) -> None:
    """Drop ``element``'s crop: the legacy path and the reference."""
    element.metadata.pop(CROP_REF, None)
    element.metadata.pop("region_crop", None)


def refusal_record(
    element: ManifestElement, reader: str, rejected: dict[str, Any], source_sha256: str
) -> dict[str, Any] | None:
    """What a refusal by ``reader`` is about: the source, the content, and the crop or the region.

    ``None`` when there is nothing it could be about (a reader with no current
    crop, the renderer with no region): such a refusal is not recorded.
    """
    evidence = FormulaEvidence.of(element, source_sha256)
    record: dict[str, Any] = {
        "rejected": dict(rejected), "source_sha256": source_sha256, "revision": evidence.revision,
    }
    if reader == RENDERER:
        if evidence.region is None:
            return None
        record["region"] = evidence.region
    else:
        if evidence.crop is None:
            return None
        record["crop_sha256"] = evidence.crop["sha256"]
    return record


def accepted_reading_is_current(recognition: dict[str, Any], element: ManifestElement) -> bool:
    """Whether an accepted reading's record is still about ``element``'s content.

    The pilot's readers record the revision the reading left; a record without
    one (the legacy step, the 2.4 profile) is read as before.
    """
    revision = recognition.get("revision")
    return revision is None or revision == content_revision(element)


#: The readings a recorded recognition accepted (the legacy step's and the
#: pilot's readers'); ``text-layer`` is a refusal, not one of them.
_ACCEPTED_READINGS = frozenset({"math.recognize", "vision"})


def has_read_latex(element: ManifestElement, *, strict: bool = False) -> bool:
    """Non-empty text that is LaTeX: because a recorded recognition accepted it
    as the formula's reading, or by its markup or flag (``formula_has_latex``).

    ``x = 1`` read and accepted is LaTeX whatever its markup. The pilot's
    readers record the revision the reading left, so an accepted reading
    stops being evidence once the content is edited (it is LaTeX again only
    by its markup); a legacy record without a revision is read as before
    (:func:`accepted_reading_is_current`). Under the strict
    evidence mode, neither that legacy record nor the ``latex_markup`` flag
    is evidence: only a current reading or the text's own markup is.
    """
    if not (isinstance(element.text, str) and element.text.strip()):
        return False
    recognition = element.metadata.get("formula_recognition")
    if (isinstance(recognition, dict) and recognition.get("method") in _ACCEPTED_READINGS
            and (recognition.get("revision") is not None or not strict)
            and accepted_reading_is_current(recognition, element)):
        return True
    return formula_has_latex(element, flag=not strict)
