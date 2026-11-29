"""Normalization cohort identity, coverage and observed text revisions.

Ids are immutable creation identities, not proofs of current target coverage.
Text revision hashes are coordination evidence, not normalization predictions
or RPC fingerprints. Legacy closed cohorts without revision evidence retain
conservative coverage so rediscovery cannot normalize accepted output again.
"""

from __future__ import annotations

import hashlib
import json

from acessilia_core.manifest.detectors.text import is_prose_target
from acessilia_core.manifest.detectors.types import obligation_suffix
from acessilia_core.manifest.models import (
    ManifestElement,
    Obligation,
    Observation,
    ProcessingManifest,
)


def _observation_id(obligation_id: str) -> str:
    return "observation-" + obligation_id.removeprefix("obligation-")


def _text_revision(text: str | None) -> str:
    # ASCII JSON also represents invalid surrogate input for refusal evidence.
    return hashlib.sha256(json.dumps(text, ensure_ascii=True).encode("ascii")).hexdigest()


def record_normalization_revisions(
    manifest: ProcessingManifest, obligation_id: str, elements: tuple[ManifestElement, ...],
    *, accepted: bool = False,
) -> None:
    """Record attempted input or accepted output on an existing paired observation."""
    observation = next((item for item in manifest.observations
                        if item.id == _observation_id(obligation_id) and item.kind == "normalize-text-detected"), None)
    if observation is not None:
        key = "assessed_text_revisions" if accepted else "attempted_text_revisions"
        observation.evidence[key] = {item.id: _text_revision(item.text) for item in elements if item.text}


def _covered_targets(manifest: ProcessingManifest) -> set[str]:
    elements = {item.id: item for item in manifest.elements}
    observations = {item.id: item for item in manifest.observations}
    covered: set[str] = set()
    for item in manifest.obligations:
        if item.kind != "normalize-text":
            continue
        observation = observations.get(_observation_id(item.id))
        key = "assessed_text_revisions" if item.status == "satisfied" else "attempted_text_revisions"
        revisions = observation.evidence.get(key) if observation is not None else None
        for target in item.target_ids:
            element = elements.get(target)
            if element is not None and (
                item.status not in {"satisfied", "failed"} or not isinstance(revisions, dict)
                or revisions.get(target) == _text_revision(element.text)
            ):
                covered.add(target)
    return covered


def uncovered_normalization_needs(
    manifest: ProcessingManifest, observations: list[Observation], obligations: list[Obligation],
) -> tuple[list[Observation], list[Obligation]]:
    """Create fresh cohorts only for uncovered versions, preserving existing goals."""
    covered = _covered_targets(manifest)
    used_ids = {item.id for item in manifest.obligations}
    used_observations = {item.id for item in manifest.observations}
    incoming = {item.id: item for item in observations}
    replacements: dict[str, Observation | None] = {}
    kept: list[Obligation] = []
    for item in obligations:
        if item.kind != "normalize-text":
            kept.append(item)
            continue
        observation_id = _observation_id(item.id)
        targets = [target for target in item.target_ids if target not in covered]
        if not targets:
            replacements[observation_id] = None
            continue
        stem = "obligation-normalize-text-" + obligation_suffix(targets)
        identifier, index = stem, 1
        while identifier in used_ids or _observation_id(identifier) in used_observations:
            index += 1
            identifier = f"{stem}-{index}"
        kept.append(item.model_copy(deep=True, update={"id": identifier, "target_ids": targets}))
        observation = incoming.get(observation_id)
        if observation is not None:
            evidence = {**observation.evidence, "elements": len(targets)}
            replacements[observation_id] = observation.model_copy(deep=True, update={
                "id": _observation_id(identifier), "target_ids": list(targets), "evidence": evidence,
            })
        used_ids.add(identifier)
        used_observations.add(_observation_id(identifier))
        covered.update(targets)
    return [replacement for item in observations
            if (replacement := replacements.get(item.id, item)) is not None], kept


def reconcile_normalization_targets(manifest: ProcessingManifest) -> None:
    """Narrow active coverage and paired evidence; closed history keeps existing refs."""
    elements = {item.id: item for item in manifest.elements}
    observations = {item.id: item for item in manifest.observations}
    removed: set[str] = set()
    removed_observations: set[str] = set()
    for item in manifest.obligations:
        if item.kind != "normalize-text":
            continue
        closed = item.status in {"satisfied", "failed"}
        item.target_ids = [target for target in item.target_ids if target in elements
                           and (closed or is_prose_target(elements[target]))]
        observation = observations.get(_observation_id(item.id))
        if not item.target_ids:
            removed.add(item.id)
            removed_observations.add(_observation_id(item.id))
        elif observation is not None:
            observation.target_ids = list(item.target_ids)
            if "elements" in observation.evidence:
                observation.evidence["elements"] = len(item.target_ids)
    manifest.obligations = [item for item in manifest.obligations if item.id not in removed]
    manifest.observations = [item for item in manifest.observations if item.id not in removed_observations]
    for item in manifest.obligations:
        item.dependencies = [dependency for dependency in item.dependencies if dependency not in removed]
    manifest.summary.obligation_count = len(manifest.obligations)
    manifest.summary.observation_count = len(manifest.observations)
