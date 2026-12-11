"""The causal formula pilot's catalogue snapshot, fail-closed (#934 PR 3c-3c-1, #1012).

The availability decision of a run (``toolbox_gate.decide``) offers the
capabilities the 2.4 methods require, so it says nothing about the pilot's
own calls. The pilot evaluates them on the **same** catalogue snapshot, with
the same check (``missing_requirements``) and the providers the run calls
(``toolbox_gate.causal_pilot_requirements``):

- a capability the snapshot publishes at the version the client expects, on
  a provider that implements it, is offered as ``capability@version``;
- the others are withheld, with the reasons;
- ``vision.formula@1`` is served by the core (``causal_formulas.
  CORE_CAPABILITIES``): it is offered only when the run has a vision reader
  for formulas, since the bare ``capability_ref("vision.formula")`` would
  offer nothing.

Without a snapshot (the gate is ``off``, or the catalogue could not be read)
nothing remote can be confirmed, so the pilot does not run: it raises
:class:`CausalCatalogueUnavailable` and never falls back to an unchecked
catalogue (``offered=None`` is for fixtures and offline checks).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from acessilia_core.config import CoreConfig
from acessilia_core.planning.causal_formulas import core_capability_refs, refs_digest
from acessilia_core.planning.toolbox_gate import (
    capability_ref,
    causal_pilot_requirements,
)
from acessilia_sdk.toolbox import CatalogSnapshot, missing_requirements

#: Why the core's vision reader is withheld from a run without one.
NO_VISION_READER = "no vision reader for formulas is configured"


class CausalCatalogueUnavailable(RuntimeError):
    """The run has no catalogue snapshot, so the pilot cannot know what it may call."""


@dataclass(frozen=True)
class CausalCatalogue:
    """What the pilot may call in one run, and why the rest is withheld."""

    offered: frozenset[str]
    #: Capability ref -> why the snapshot does not offer it.
    withheld: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: The catalogue revision the snapshot was taken at.
    revision: str | None = None

    @property
    def sha256(self) -> str:
        """The digest of the offered refs (``CausalProblem.snapshot_sha256``)."""
        return refs_digest(self.offered)

    def to_metadata(self) -> dict[str, Any]:
        return {
            "offered": sorted(self.offered),
            "withheld": {ref: list(reasons) for ref, reasons in sorted(self.withheld.items())},
            "revision": self.revision,
            "sha256": self.sha256,
        }


def causal_catalogue(
    snapshot: CatalogSnapshot | None, config: CoreConfig, *, vision_reader: bool
) -> CausalCatalogue:
    """The pilot's catalogue under ``snapshot``; raises without one (fail-closed)."""
    if snapshot is None:
        raise CausalCatalogueUnavailable(
            "the causal profile needs the run's Toolbox catalogue snapshot, and there is none "
            "(the availability gate is off, or the catalogue could not be read)"
        )
    offered: set[str] = set()
    withheld: dict[str, tuple[str, ...]] = {}
    for requirement in causal_pilot_requirements(config):
        ref = capability_ref(requirement.capability_id)
        reasons = missing_requirements(snapshot, [requirement])
        if reasons:
            withheld[ref] = tuple(reasons)
        else:
            offered.add(ref)
    for ref in core_capability_refs():
        if vision_reader:
            offered.add(ref)
        else:
            withheld[ref] = (NO_VISION_READER,)
    return CausalCatalogue(frozenset(offered), withheld, snapshot.revision)
