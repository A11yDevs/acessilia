"""One durable record per capability decision, and the retryable-failure marker.

The maintainer ratified **option B** for the C-05 and C-10 observability
(2026-12-10; spec §13 of #1130, D1/D9 of #1135): the operational journal in
``history.db`` carries the call in flight, and a compact, durable record of what
the Core did with the answer is written through this helper. It is shared on
purpose -- C-05 (#1130) records ``document.fusion.compare@1``, C-10 (#1135) its
seams and C-09 (#1132) its tables -- so no delivery creates a second mechanism
and no delivery assumes another's request shape.

The record is the logical one both specifications name: ``operation_id``,
``capability``, ``operation``, ``scope``, ``input_digest``,
``response_fingerprint``, ``versions``, ``target_ids`` and ``applied``. It never
carries a description, a text, a line, an AST or OCR: the observability records
describe the decision, not the document.

Key requirements (spec §6 of #1130, §9 of #1135):

- **H1, key computed before the call.** Every record -- the in-flight one and the
  failed one included -- is identified by ``capability``, ``operation``,
  ``scope`` and ``input_digest``. The consumer computes the digest over the
  input as it sends it; nothing from the response takes part.
- **H2, the response fingerprint is additional.** ``binding.request_fingerprint``
  carries server-side versions and only exists on success, so it is nullable and
  never part of the key.
- **H3, the scope carries the ids.** This helper appends the ids the decision
  covers to the scope the consumer labels, so a capability whose request names
  no id (``deduplicate_description``) still tells two identical inputs apart.
- **H4, ``versions`` is opaque.** It is stored and returned as it came: fusion
  compare adds ``strategy``, another capability has no binding at all, and the
  helper interprets neither.

The state field uses only the canonical vocabulary below, and this helper
refuses any other value, so no consumer can introduce a parallel one. A detail
belongs in the reason code, never in the state.

Retryability is not a state (spec §5.8, RC-1): it is the marker this module also
owns, an ``Observation`` on the manifest with no content, so a transient
capability failure keeps the final payload out of the cache even when another
method satisfies the obligation.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from acessilia_core.logger import logger
from acessilia_core.manifest.models import Observation, ProcessingManifest
from acessilia_core.ports import CapabilityRecords

#: The only states a record may carry (spec §6 of #1130, §9 of #1135). The order
#: is the specification's; the set is closed.
CAPABILITY_DECISION_STATES: tuple[str, ...] = (
    "adopted",
    "rejected",
    "not_applied",
    "degraded",
    "failed",
    "cancelled",
)

_STATES = frozenset(CAPABILITY_DECISION_STATES)

#: The Observation kind that marks a capability failure worth retrying (RC-1).
#: It carries the capability, the operation, the typed reason and ``retryable``;
#: it never carries document content.
CAPABILITY_FAILURE_KIND = "capability-failure"

#: The marker's message: an internal technical label, never rendered to a reader
#: (the payload surfaces the ``capability`` category of ``pddl_visual_failures``,
#: not this text).
CAPABILITY_FAILURE_MESSAGE = "A capability could not finish; a rerun may succeed."


def _require_text(value: Any, what: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"a capability decision needs a nonblank {what}")


@dataclass(frozen=True)
class CapabilityDecision:
    """What the Core decided about one capability answer (spec §6, §9).

    ``label`` is the consumer's own scope wording (``"obligation-1|pages:2,3"``);
    the ids the decision covers are appended by :attr:`scope`, which is H3.
    """

    capability: str
    operation: str
    input_digest: str
    target_ids: tuple[str, ...]
    applied: str
    label: str = ""
    reason: str | None = None
    #: H2: the server-side binding fingerprint, known only on success.
    response_fingerprint: str | None = None
    #: H4: the binding's versions as the capability published them, opaque here.
    versions: Mapping[str, Any] | None = None
    #: The existing journal's row for this call, when there is one.
    operation_id: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.capability, "capability")
        _require_text(self.operation, "operation")
        _require_text(self.input_digest, "input_digest")
        if self.applied not in _STATES:
            raise ValueError(
                f"unknown capability state {self.applied!r}; the canonical vocabulary is "
                + ", ".join(CAPABILITY_DECISION_STATES)
            )
        if not self.target_ids:
            raise ValueError("a capability decision needs the ids it covers (H3)")
        for identifier in self.target_ids:
            _require_text(identifier, "target id")
        if self.reason is not None:
            _require_text(self.reason, "reason")

    @property
    def scope(self) -> str:
        """The decision's scope: the consumer's label plus the ids (H3)."""
        identifiers = ",".join(self.target_ids)
        return f"{self.label}|{identifiers}" if self.label else identifiers

    def to_record(self) -> dict[str, Any]:
        """The JSON-ready record the port stores, with every field of the shape."""
        return {
            "capability": self.capability,
            "operation": self.operation,
            "scope": self.scope,
            "input_digest": self.input_digest,
            "target_ids": list(self.target_ids),
            "applied": self.applied,
            "reason": self.reason,
            "response_fingerprint": self.response_fingerprint,
            "versions": None if self.versions is None else dict(self.versions),
            "operation_id": self.operation_id,
        }


def record_decisions(
    records: CapabilityRecords | None, decisions: Iterable[CapabilityDecision]
) -> None:
    """Store each decision through the run's port; a failed write never fails the run.

    Outside a job there is no record to attach the decision to (``records`` is
    ``None``), so nothing is written; the method's own evidence artifact still
    describes it.
    """
    if records is None:
        return
    for decision in decisions:
        try:
            records.record(decision.to_record())
        except Exception as exc:  # noqa: BLE001 - observability never fails a document
            logger.warning(
                "Capability record for {}/{} not stored: {}",
                decision.capability,
                decision.operation,
                exc,
            )


# ── The retryable-failure marker (RC-1) ──────────────────────────────────────


def _marker_id(capability: str, operation: str, target_ids: Iterable[str]) -> str:
    """A stable id: the same failing call for the same targets keeps one marker."""
    digest = hashlib.sha256(
        "\n".join([capability, operation, *target_ids]).encode("utf-8")
    ).hexdigest()
    return f"observation-{CAPABILITY_FAILURE_KIND}-{digest[:16]}"


def mark_capability_failure(
    manifest: ProcessingManifest,
    *,
    capability: str,
    operation: str,
    target_ids: Iterable[str],
    reason: str,
    retryable: bool,
) -> bool:
    """Record that ``capability`` failed for these targets.

    The marker is content-free and carries ``retryable``: a transient or
    capability-side failure keeps the run out of the cache (RC-1), while a
    deterministic rejection of the input is recorded without blocking it, since
    a rerun would answer the same. It never tells the reader that a picture or a
    table failed: a comparison outage is not a visual failure. Returns whether
    the manifest changed.
    """
    identifiers = tuple(dict.fromkeys(target_ids))
    if not identifiers:
        return False
    marker = Observation(
        id=_marker_id(capability, operation, identifiers),
        kind=CAPABILITY_FAILURE_KIND,
        severity="warning",
        message=CAPABILITY_FAILURE_MESSAGE,
        target_ids=list(identifiers),
        evidence={
            "capability": capability,
            "operation": operation,
            "reason": reason,
            "retryable": retryable,
        },
    )
    for index, existing in enumerate(manifest.observations):
        if existing.id == marker.id:
            if existing.evidence == marker.evidence:
                return False
            manifest.observations[index] = marker
            return True
    manifest.observations.append(marker)
    manifest.summary.observation_count = len(manifest.observations)
    return True


def clear_capability_failure(
    manifest: ProcessingManifest,
    *,
    capability: str,
    operation: str,
    target_ids: Iterable[str],
) -> bool:
    """Drop the marker once the same call for the same targets succeeded.

    A reason and a marker are removed only then: a rerun that fails again keeps
    them. Returns whether the manifest changed.
    """
    identifiers = tuple(dict.fromkeys(target_ids))
    if not identifiers:
        return False
    marker_id = _marker_id(capability, operation, identifiers)
    kept = [item for item in manifest.observations if item.id != marker_id]
    if len(kept) == len(manifest.observations):
        return False
    manifest.observations = kept
    manifest.summary.observation_count = len(manifest.observations)
    return True


def capability_failure_counts(manifest: ProcessingManifest) -> dict[str, int]:
    """The retryable capability failures the manifest records, by reason.

    Counted per marker, not per element: one failed comparison is one failure,
    whatever the number of elements it was about.
    """
    counts: dict[str, int] = {}
    for observation in getattr(manifest, "observations", []):
        if observation.kind != CAPABILITY_FAILURE_KIND:
            continue
        if not (observation.evidence or {}).get("retryable"):
            continue
        reason = str((observation.evidence or {}).get("reason") or "capability_failed")
        counts[reason] = counts.get(reason, 0) + 1
    return counts


__all__ = [
    "CAPABILITY_DECISION_STATES",
    "CAPABILITY_FAILURE_KIND",
    "CAPABILITY_FAILURE_MESSAGE",
    "CapabilityDecision",
    "capability_failure_counts",
    "clear_capability_failure",
    "mark_capability_failure",
    "record_decisions",
]
