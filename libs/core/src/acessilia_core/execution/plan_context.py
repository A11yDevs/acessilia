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
retarget check (:func:`retargeted`, #843), not here. A change no recorded step explains
is accepted, as before: an execution checkpoint from before this record (no
``context_changes``), or the partial progress of an interrupted composite step
that its resumed step continues (``pipeline.checkpointing.resumed_manifest``).
Neither proves a foreign change, and invalidating them would replan every
legacy resume.

Geometry, page, language and document context are outside both revisions,
as they are for derived results; this is not a universal validity proof.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import NamedTuple

from acessilia_core.logger import logger
from acessilia_core.manifest.dependencies import dependency_closure
from acessilia_core.manifest.derived import content_revision, visual_revision
from acessilia_core.manifest.models import (
    Obligation,
    ProcessingManifest,
    remap_ids,
    structural_remaps,
)


def takes_step(handler: Callable[..., object]) -> bool:
    """Whether ``handler`` declares the keyword-only ``step`` (``StepContext``)."""
    try:
        parameter = inspect.signature(handler).parameters.get("step")
    except (TypeError, ValueError):
        return False
    return parameter is not None and parameter.kind is inspect.Parameter.KEYWORD_ONLY


def goals_left(manifest: ProcessingManifest) -> bool:
    """Whether a selected obligation, in the plan or not, can still be planned."""
    return any(item.selected and item.status not in {"satisfied", "failed"} for item in manifest.obligations)


class Applicability(NamedTuple):
    """What made a step's method applicable to its obligation in the plan's
    manifest (#832, #843)."""

    kind: str
    #: The types of the obligation's targets.
    types: frozenset[str]
    #: The obligation's target ids.
    targets: tuple[str, ...]


def by_kind(obligations: list[Obligation]) -> str:
    """The ids grouped by kind, e.g.
    ``verbalize-formula (o-1, o-2); describe-image (o-3)``."""
    kinds: dict[str, list[str]] = {}
    for item in obligations:
        kinds.setdefault(item.kind, []).append(item.id)
    return "; ".join(
        f"{kind} ({', '.join(sorted(ids))})" for kind, ids in sorted(kinds.items())
    )


def applicability(manifest: ProcessingManifest, obligation: Obligation) -> Applicability:
    targets = set(obligation.target_ids)
    types = frozenset(element.type for element in manifest.elements if element.id in targets)
    return Applicability(obligation.kind, types, tuple(obligation.target_ids))


def planned_applicability(manifest: ProcessingManifest) -> dict[str, Applicability]:
    return {item.id: applicability(manifest, item) for item in manifest.obligations}


def changed(
    planned: Applicability, manifest: ProcessingManifest, obligation: Obligation, method: str
) -> bool:
    """Whether a planned obligation changed under its id: another kind,
    targets of other types, another target set (:func:`retargeted`), or the
    step's method no longer admissible."""
    now = applicability(manifest, obligation)
    return (
        (now.kind, now.types) != (planned.kind, planned.types)
        or retargeted(planned.targets, obligation.target_ids, structural_remaps(manifest))
        or method not in obligation.admissible_methods
    )


def retargeted(
    planned: tuple[str, ...] | list[str], current: list[str], remaps: list[dict[str, list[str]]]
) -> bool:
    """Whether an obligation's targets are other than its planned ones after
    this execution's splits and joins (#843).

    ``remap_references`` records each split's and join's mapping; composed
    in order over the planned targets, they give the targets the plan's step
    still stands for. Any other change is a retarget, whatever it looks
    like: another element swapped in or added, new or pre-existing, or an
    element dropped without a join. A split then a join composes, and an id
    freed and reused within the execution is not taken for a pre-existing
    element.
    """
    expected = list(planned)
    for mapping in remaps:
        expected = remap_ids(expected, mapping)
    return set(expected) != set(current)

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
        changes, which :func:`retargeted` already judges (#843)."""
        structural = set(remapped)
        for element_id, revision in after.items():
            if element_id in structural:
                continue
            if element_id in before and before[element_id] != revision:
                self.changed_by.setdefault(element_id, set()).add(obligation_id)

    @staticmethod
    @contextmanager
    def watch(
        log: ContextLog | None, manifest: ProcessingManifest, obligation_id: str
    ) -> Iterator[None]:
        """Record what the step of ``obligation_id`` changes, whatever its
        outcome; splits and joins it records are left to :func:`retargeted`."""
        if log is None:
            yield
            return
        before = context_revisions(manifest)
        remaps_before = len(structural_remaps(manifest))
        try:
            yield
        finally:
            remapped = {
                element_id
                for mapping in structural_remaps(manifest)[remaps_before:]
                for source, parts in mapping.items()
                for element_id in (source, *parts)
            }
            log.record(obligation_id, before, context_revisions(manifest), remapped)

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
        stale = sorted(
            element_id
            for element_id, changers in foreign.items()
            if changers - predecessors
            and element_id in self.planned
            and current.get(element_id, self.planned[element_id]) != self.planned[element_id]
        )
        if stale:
            logger.info("PDDL: obligation {} targets changed by another step: {}", obligation.id, stale)
        return stale

    def to_snapshot(self) -> dict[str, list[str]]:
        """A JSON-ready, deterministic form for the execution checkpoint."""
        return {key: sorted(value) for key, value in sorted(self.changed_by.items())}


__all__ = [
    "Applicability",
    "ContextLog",
    "ContextRevisions",
    "applicability",
    "by_kind",
    "changed",
    "context_revisions",
    "goals_left",
    "planned_applicability",
    "retargeted",
    "takes_step",
]
