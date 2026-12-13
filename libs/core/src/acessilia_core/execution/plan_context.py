"""Whether a planned step's targets still match the context it was planned in
(#640, PL-01).

The binding (``execution.binding``) proves the plan was made for the manifest
the executor receives; it says nothing about what earlier steps of the same
execution do to it. ``_changed`` in the executor already invalidates a step
whose obligation changed under its id (kind, target types, target set,
admissible method). This module covers the remaining case the PL-01
acceptance names: a target whose *content or context* changed under the same
id and type.

The context of a target is the pair of revisions ``manifest.derived`` already
defines: :func:`content_revision` (text and table AST) and
:func:`visual_revision` (the source image). Each execution records which
obligation's step changed which element (:class:`ContextLog`). A later step
whose target changed:

- continues when every step that changed it is a predecessor of the step's
  obligation (a transitive dependency). An expected predecessor effect is why
  the dependency exists, so it does not invalidate the plan;
- is invalidated (skipped, the replan decides again) when a step that is not
  a predecessor changed it. Only that step is affected: independent steps
  whose targets did not change keep running.

Splits and joins (``remap_references``) are structural changes, judged by the
executor's retarget check (#843), not here. A change no recorded step explains
is accepted, as before: an execution checkpoint from before this record (no
``context_changes``), or the partial progress of an interrupted composite step
that its resumed step continues (``pipeline.checkpointing.resumed_manifest``).
Neither proves a foreign change, and invalidating them would replan every
legacy resume.

Geometry, page, language and document context are outside both revisions,
as they are for derived results; this is not a universal validity proof.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from acessilia_core.manifest.dependencies import dependency_closure
from acessilia_core.manifest.derived import content_revision, visual_revision
from acessilia_core.manifest.models import Obligation, ProcessingManifest

#: Element id -> (content revision, visual revision).
ContextRevisions = dict[str, tuple[str, str]]


def context_revisions(manifest: ProcessingManifest) -> ContextRevisions:
    """The context revisions of every element of ``manifest``."""
    return {
        element.id: (content_revision(element), visual_revision(element))
        for element in manifest.elements
    }


@dataclass
class ContextLog:
    """The context a plan was made in and who changed it in this execution."""

    #: The revisions of the plan's manifest (the binding).
    planned: ContextRevisions
    #: Element id -> the obligations whose steps changed its context.
    changed_by: dict[str, set[str]] = field(default_factory=dict)

    @classmethod
    def start(
        cls,
        manifest: ProcessingManifest,
        recorded: Mapping[str, list[str]] | None = None,
    ) -> ContextLog:
        """A new record for the plan's ``manifest``, or the one a resumed
        execution had persisted (``recorded``, from :meth:`to_snapshot`)."""
        return cls(
            planned=context_revisions(manifest),
            changed_by={key: set(value) for key, value in (recorded or {}).items()},
        )

    def record(
        self,
        obligation_id: str,
        before: ContextRevisions,
        after: ContextRevisions,
        remapped: Iterable[str] = (),
    ) -> None:
        """Attribute to ``obligation_id`` every existing element whose context
        its step changed. Elements the step added are new, not changed; the
        ones a split or join of the step names (``remapped``) are structural
        changes, which ``_retargeted`` already judges (#843)."""
        structural = set(remapped)
        for element_id, revision in after.items():
            if element_id in structural:
                continue
            if element_id in before and before[element_id] != revision:
                self.changed_by.setdefault(element_id, set()).add(obligation_id)

    def stale_targets(self, manifest: ProcessingManifest, obligation: Obligation) -> list[str]:
        """The targets of ``obligation`` a step that is not one of its
        predecessors changed since planning, sorted."""
        foreign = {
            element_id: changers
            for element_id, changers in self.changed_by.items()
            if element_id in obligation.target_ids
        }
        if not foreign:
            return []
        predecessors = set(
            dependency_closure(
                {item.id: item.dependencies for item in manifest.obligations},
                [obligation.id],
            )
        )
        current = {
            element.id: (content_revision(element), visual_revision(element))
            for element in manifest.elements
            if element.id in foreign
        }
        # A context changed back to the planned one is not stale.
        return sorted(
            element_id
            for element_id, changers in foreign.items()
            if changers - predecessors
            and element_id in self.planned
            and current.get(element_id, self.planned[element_id]) != self.planned[element_id]
        )

    def to_snapshot(self) -> dict[str, list[str]]:
        """A JSON-ready, deterministic form for the execution checkpoint."""
        return {key: sorted(value) for key, value in sorted(self.changed_by.items())}


__all__ = ["ContextLog", "ContextRevisions", "context_revisions"]
