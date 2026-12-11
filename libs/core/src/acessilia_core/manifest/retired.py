"""Obligation kinds the Core no longer plans, removed from older manifests (#804, #986, #993).

A kind is retired when its methods add nothing a delivered document needs: the
result has no consumer, or another step already did the work. Its detector
then records the observation only.

- ``normalize-formula`` (#804, Core 0.3.37) stored a formula's LaTeX without
  delimiters (``metadata.latex_normalized``) through the local
  ``latex-normalizer`` method. It only passed through to the canonical block
  metadata, no renderer, SDK or Toolbox code read it, and the formula
  conversions (``verbalize-formula``) strip the delimiters from their own
  input.
- ``guard-repetition`` (#986, Core 0.3.39) came from the tokens the fusion
  cut in its intermediate merge, guarded against the providers' own texts.
  ``rep-guard`` then guarded the delivered text again, without references: a
  loop only the merge had was not there, so it failed and, being critical,
  failed the job; a repetition a reference justifies was cut to one copy. The
  observation keeps the fusion's ``tokens_cut`` as evidence about the merge.
- ``preserve-code-semantics`` (#993, Core 0.3.42), an element-type kind, was
  served by ``pandoc-code``, which normalized code text that the payload
  builder normalizes again with the same function, idempotent since Docstruct
  0.6.1. On an empty or
  whitespace-only block it failed and, the kind being critical, failed the
  job. The ``code-requires-processing`` observation stays.

A manifest saved before a retirement (a manifest, enrichment, plan or
execution checkpoint from an older Core) can still hold such obligations, open
or closed. They are removed before planning or resuming, closed ones included:
their method is no longer registered or in the catalogue, so the planner would
reject them. Dependency edges on them are dropped. Their observations stay as
evidence, and so does any metadata they wrote (``latex_normalized``,
``repetition_guard``). How a plan or execution checkpoint is migrated is in
:mod:`acessilia_core.pipeline.retired_checkpoints`.

A method can also leave the catalogue while its kind stays active
(``table-specialist`` of ``select-table-source``, #1138; ``agreement-rule`` of
``adjudicate-page``, #1130). Nothing is removed from an older manifest then:
:data:`LEGACY_V23_METHODS` keeps it valid.

The PDDL domain and its description stay byte for byte as pinned
(``test_domain_identity``); kinds and methods are problem symbols, not domain
structure.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from acessilia_core.logger import logger
from acessilia_core.manifest.models import ProcessingManifest

#: Version identifier of the active obligation-retirement policy (#979).
#: Bumped when the retirement semantics or audit record shape change.
RETIREMENT_POLICY_VERSION: str = "retired-obligations@1"

#: Retired obligation kind -> the issue that retired it.
RETIRED_OBLIGATION_KINDS: dict[str, str] = {
    "normalize-formula": "#804",
    "guard-repetition": "#986",
    "preserve-code-semantics": "#993",
}

#: Legacy compatibility only, NOT plannable (#1138, #1130): methods that left
#: the catalogue and that manifests saved earlier still declare, by obligation
#: kind. They only keep those manifests valid. No new manifest lists them, they
#: have no cost in ``DEFAULT_METHOD_COSTS`` and no handler, and the PDDL compiler
#: never makes them available to a planner.
#:
#: ``agreement-rule`` re-ran the page router whose answer the evidence already
#: carries, and ``D-F2-3`` retired it (#1130): its kind ``adjudicate-page`` stays
#: active -- the VLM judge and human review still serve it -- so the obligation,
#: an old checkpoint's or a new one's, is never removed. The old method simply
#: stops being available; no ``agreement_route`` replaces it.
LEGACY_V23_METHODS: dict[str, frozenset[str]] = {
    "select-table-source": frozenset({"table-specialist"}),
    "adjudicate-page": frozenset({"agreement-rule"}),
}


@dataclass(frozen=True)
class RetiredAttemptRecord:
    """Minimised summary of one attempt removed with a retired obligation (#979).

    Free-text ``message`` values are deliberately omitted so no user or
    provider text leaks into the audit boundary.
    """

    method: str
    status: str

    def to_dict(self) -> dict[str, str]:
        return {"method": self.method, "status": self.status}


@dataclass(frozen=True)
class RetiredObligationRecord:
    """Summary of one obligation removed by :func:`retire_obligations` (#979)."""

    obligation_id: str
    kind: str
    status: str
    attempts: tuple[RetiredAttemptRecord, ...] = ()
    phase: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.obligation_id,
            "kind": self.kind,
            "status": self.status,
            "attempts": [attempt.to_dict() for attempt in self.attempts],
            "phase": self.phase,
        }


@dataclass(frozen=True)
class RetiredObligationsAudit:
    """Policy version and removed obligations emitted at the audit boundary (#979)."""

    policy_version: str
    removed_ids: tuple[str, ...]
    obligations: tuple[RetiredObligationRecord, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_version": self.policy_version,
            "removed_ids": list(self.removed_ids),
            "obligations": [entry.to_dict() for entry in self.obligations],
        }


RetiredAuditCallback = Callable[[RetiredObligationsAudit], None]


def retired_kinds(manifest: ProcessingManifest) -> list[str]:
    """The retired kinds ``manifest`` still holds, sorted."""
    return sorted({item.kind for item in manifest.obligations} & RETIRED_OBLIGATION_KINDS.keys())


def retire_obligations(
    manifest: ProcessingManifest,
    *,
    on_retired: RetiredAuditCallback | None = None,
    phase: str | None = None,
) -> list[str]:
    """Remove the obligations of retired kinds; return the removed ids, in order.

    When ``on_retired`` is provided and at least one obligation is removed,
    it receives a :class:`RetiredObligationsAudit` carrying
    :data:`RETIREMENT_POLICY_VERSION`, the removed ids, and each removed
    obligation's status and recorded attempt summaries (#979).
    """
    retired_items = [item for item in manifest.obligations if item.kind in RETIRED_OBLIGATION_KINDS]
    if not retired_items:
        return []
    removed = [item.id for item in retired_items]
    records = tuple(
        RetiredObligationRecord(
            obligation_id=item.id,
            kind=item.kind,
            status=item.status,
            attempts=tuple(
                RetiredAttemptRecord(method=attempt.method, status=attempt.status)
                for attempt in item.attempts
            ),
            phase=phase,
        )
        for item in retired_items
    )
    gone = set(removed)
    manifest.obligations = [item for item in manifest.obligations if item.id not in gone]
    for item in manifest.obligations:
        item.dependencies = [dependency for dependency in item.dependencies if dependency not in gone]
    manifest.summary.obligation_count = len(manifest.obligations)
    if on_retired is not None:
        on_retired(
            RetiredObligationsAudit(
                policy_version=RETIREMENT_POLICY_VERSION,
                removed_ids=tuple(removed),
                obligations=records,
            )
        )
    logger.info(
        "Removed {} obligation(s) of retired kinds under {}: {}",
        len(removed),
        RETIREMENT_POLICY_VERSION,
        ", ".join(removed),
    )
    return removed
