"""The causal formula pilot's catalogue snapshot, fail-closed (#934 PR 3c-3c-1, #1012).

The availability decision of a run (``toolbox_gate.decide``) offers the
capabilities the 2.4 methods require, so it says nothing about the pilot's
own calls. The pilot evaluates them on the **same** catalogue snapshot, with
the same check (:func:`toolbox_gate.requirement_reasons`) and the providers the
run calls (:func:`causal_pilot_requirements` below):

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
from acessilia_core.planning.toolbox_gate import _provider, capability_ref
from acessilia_sdk.toolbox import CatalogSnapshot, requirement_reasons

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


#: The setting each causal-pilot capability is called on. A capability whose
#: version selects the provider resolves it in :func:`_pilot_provider_key`.
_PILOT_PROVIDER_KEYS = {
    "pdf.render": "toolbox_pdf_provider",
    "math.convert": "toolbox_math_provider",
    "math.verbalize": "toolbox_math_provider",
}


def _pilot_provider_key(capability_id: str, version: int) -> str | None:
    """The provider setting of one pilot call, ``None`` for a core-served one."""
    if capability_id == "math.recognize":
        # ``@2`` binds a single provider on its own key; ``@1`` keeps the
        # setting it always had (#1131).
        return (
            "toolbox_math_recognize_v2_provider"
            if version >= 2
            else "toolbox_math_recognize_provider"
        )
    return _PILOT_PROVIDER_KEYS.get(capability_id)


def causal_pilot_requirements(config: CoreConfig) -> list[tuple[str, int, str]]:
    """The causal formula pilot's Toolbox calls: capability, version and provider (#934, #1012).

    The version of each call is the one the pilot's own fragments bind
    (``causal_formulas.pilot_capability_bindings``), so the plan and the
    catalogue the plan is composed against cannot disagree about it (#1131).
    The providers are the ones the 2.4 methods that make the same calls use.
    ``causal_catalogue`` evaluates them on the run's catalogue snapshot.
    """
    from acessilia_core.planning.causal_formulas import pilot_capability_bindings

    requirements = []
    for capability, version in pilot_capability_bindings():
        key = _pilot_provider_key(capability, version)
        if key is not None:
            requirements.append((capability, version, _provider(config, key)))
    return requirements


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
    for capability_id, version, provider in causal_pilot_requirements(config):
        # Each call is checked at the exact version its fragment binds, so a
        # Toolbox publishing a different one withholds that ref (#1131).
        ref = capability_ref(capability_id, version)
        reasons = requirement_reasons(
            snapshot, capability_id, provider, version=version
        )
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
