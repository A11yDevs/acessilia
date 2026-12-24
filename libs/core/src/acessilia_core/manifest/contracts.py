"""The two contracts of the Core's planning manifest, and how a reader picks one (#908).

- **Historical**: ``processing-manifest:1.1.0`` (:class:`ProcessingManifest`).
  The Toolbox publishes another schema under the same ``$id`` (the ADR-0031
  exception), so this identity alone does not say who owns a payload.
- **Current**: ``core-planning-manifest:1.0.0`` (:class:`CorePlanningManifest`),
  with the same shape and an identity only the Core publishes. A job starts
  with it when ``DocumentConfig.core_planning_manifest`` is on (the default is
  off), and every job keeps the contract it started with.

The contract is selected from the boundary a payload crosses
(:class:`ManifestOrigin`) and the identity it declares, before any validation.
Nothing here tries one validator and then the other, and nothing converts a
payload: ``$schema`` is part of the manifest's hash, and so of the plan's
binding.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from typing import Any, Literal

from pydantic import ConfigDict, Field

from acessilia_core.manifest.models import (
    SCHEMA_ID as HISTORICAL_SCHEMA_ID,
    SCHEMA_VERSION as HISTORICAL_SCHEMA_VERSION,
    ProcessingManifest,
)

CORE_PLANNING_SCHEMA_ID: Literal["urn:a11y-devs:schema:core-planning-manifest:1.0.0"] = (
    "urn:a11y-devs:schema:core-planning-manifest:1.0.0"
)
CORE_PLANNING_SCHEMA_VERSION: Literal["1.0.0"] = "1.0.0"
_CORE_PLANNING_FAMILY = "urn:a11y-devs:schema:core-planning-manifest:"
_ABSENT = object()


class CorePlanningManifest(ProcessingManifest):
    """The planning manifest under the Core's own identity.

    A subclass, so the pipeline handles both contracts alike and a copy keeps
    the contract of its original. Both identity fields are required: a reader
    that only knows 1.1.0 fills in a missing ``schema_version`` and ignores
    ``$schema``, so a record without the version would be misread there.
    """

    schema_ref: Literal["urn:a11y-devs:schema:core-planning-manifest:1.0.0"] = Field(alias="$schema")
    schema_version: Literal["1.0.0"]  # type: ignore[assignment]

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        json_schema_extra={
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": CORE_PLANNING_SCHEMA_ID,
            "title": "CorePlanningManifest",
            "description": (
                "The Core's planning manifest: the document, its goals, obligations, observations and "
                "attempts. Owned by the Core; not the Toolbox's artifact/structured-document@1."
            ),
        },
    )


class ManifestOrigin(Enum):
    """The boundary a manifest payload crosses."""

    #: A job checkpoint the Core wrote. Only here is a 1.1.0 record with an
    #: absent or arbitrary ``$schema`` still read, as it always was.
    CORE_CHECKPOINT = "core-checkpoint"
    #: A file handed to a Core tool: it must declare its contract.
    FILE = "file"
    #: A Toolbox result. It becomes a manifest only through the builder.
    TOOLBOX_RESULT = "toolbox-result"


class ManifestContractError(ValueError):
    """A payload whose contract this boundary does not accept."""


def manifest_contract(payload: Any, *, origin: ManifestOrigin) -> type[ProcessingManifest]:
    """The model that owns ``payload``, from ``origin`` and its declared identity.

    Raises:
        ManifestContractError: The identity or version is unknown, the two
            disagree, or ``origin`` does not admit the payload.
    """
    if origin is ManifestOrigin.TOOLBOX_RESULT:
        raise ManifestContractError(
            "a Toolbox result is not a Core planning manifest; it enters through the manifest builder"
        )
    if not isinstance(payload, Mapping):
        raise ManifestContractError("the manifest payload is not an object")
    declared = payload.get("$schema", _ABSENT)
    version = payload.get("schema_version", _ABSENT)
    if declared == CORE_PLANNING_SCHEMA_ID:
        if version != CORE_PLANNING_SCHEMA_VERSION:
            raise ManifestContractError(
                f"a {CORE_PLANNING_SCHEMA_ID} manifest with schema_version {_shown(version)}"
            )
        return CorePlanningManifest
    if _is_core_planning(declared):
        raise ManifestContractError(f"unknown planning manifest contract {declared!r}")
    if origin is ManifestOrigin.FILE and declared != HISTORICAL_SCHEMA_ID:
        raise ManifestContractError(f"unknown planning manifest contract {_shown(declared)}")
    if version is not _ABSENT and version != HISTORICAL_SCHEMA_VERSION:
        raise ManifestContractError(
            f"unknown planning manifest version {version!r} (contract {_shown(declared)})"
        )
    return ProcessingManifest


def read_planning_manifest(payload: Any, *, origin: ManifestOrigin) -> ProcessingManifest:
    """``payload`` validated under the one contract :func:`manifest_contract` selects."""
    return manifest_contract(payload, origin=origin).model_validate(payload)


def manifest_from_toolbox(payload: Mapping[str, Any]) -> ProcessingManifest:
    """The Core manifest the builder prepared from a Toolbox document.

    The document may omit ``$schema``, which the Toolbox's contract makes
    optional; any identity it does declare must be the one the Toolbox
    publishes. A Core planning manifest is not a Toolbox document.
    """
    declared = payload.get("$schema", HISTORICAL_SCHEMA_ID)
    if declared != HISTORICAL_SCHEMA_ID:
        raise ManifestContractError(f"not a Toolbox structured document: contract {declared!r}")
    return ProcessingManifest.model_validate(payload)


def start_in_contract(
    manifest: ProcessingManifest, contract: type[ProcessingManifest]
) -> ProcessingManifest:
    """A manifest just extracted, under the contract its job starts with.

    Only for a manifest nothing refers to yet: relabelling one a plan or a
    checkpoint holds would change its hash and break that binding (#908).
    """
    started = isinstance(manifest, CorePlanningManifest)
    if started is (contract is CorePlanningManifest):
        return manifest
    if started:
        raise ManifestContractError(f"cannot start a {_contract_id(manifest)} manifest as {contract.__name__}")
    payload = manifest.model_dump(mode="json", by_alias=True)
    payload.update({"$schema": CORE_PLANNING_SCHEMA_ID, "schema_version": CORE_PLANNING_SCHEMA_VERSION})
    return contract.model_validate(payload)


def require_same_contract(expected: ProcessingManifest, actual: ProcessingManifest) -> None:
    """Refuse to continue a job under a contract other than the one it started with."""
    if type(expected) is not type(actual):
        raise ManifestContractError(
            f"the job uses {_contract_id(expected)}, but the saved manifest is {_contract_id(actual)}"
        )


def _contract_id(manifest: ProcessingManifest) -> str:
    # Not ``schema_ref``: a historical record may carry an arbitrary one.
    return CORE_PLANNING_SCHEMA_ID if isinstance(manifest, CorePlanningManifest) else HISTORICAL_SCHEMA_ID


def _is_core_planning(declared: object) -> bool:
    return isinstance(declared, str) and declared.startswith(_CORE_PLANNING_FAMILY)


def _shown(value: object) -> str:
    return "absent" if value is _ABSENT else repr(value)


__all__ = [
    "CORE_PLANNING_SCHEMA_ID",
    "CORE_PLANNING_SCHEMA_VERSION",
    "HISTORICAL_SCHEMA_ID",
    "HISTORICAL_SCHEMA_VERSION",
    "CorePlanningManifest",
    "ManifestContractError",
    "ManifestOrigin",
    "manifest_contract",
    "manifest_from_toolbox",
    "read_planning_manifest",
    "require_same_contract",
    "start_in_contract",
]
