"""The planning profiles and the backends each supports (ADR-0037, #934).

A profile is part of the identity of plans and checkpoints, and a backend
plans only the profiles it supports: the engine refuses any other pair, with
no silent fallback. The 2.4 profile plans pre-decomposed obligations
(``domain_v2.4.pddl``); the causal profile plans a composed domain
(ADR-0038), which the internal planner, a topological search over
obligations, cannot read.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class PlanningProfile:
    name: str
    version: str
    backends: frozenset[str]

    @property
    def key(self) -> str:
        """``name@version``, as plans, checkpoints and errors name the profile."""
        return "@".join((self.name, self.version))


#: The obligations profile: domain 2.4, today's default.
OBLIGATIONS_PROFILE = PlanningProfile("obligations", "2.4", frozenset({"internal", "fast-downward", "both"}))
#: The causal profile (ADR-0037): composed domains, Fast Downward only.
CAUSAL_PROFILE = PlanningProfile("causal", "1", frozenset({"fast-downward"}))
PROFILES: Mapping[str, PlanningProfile] = MappingProxyType(
    {profile.key: profile for profile in (OBLIGATIONS_PROFILE, CAUSAL_PROFILE)}
)


class UnsupportedPlanningProfile(ValueError):
    """A backend asked to plan a profile it does not support, or an unknown profile."""


def require_backend(profile: str, backend: str) -> PlanningProfile:
    """The profile keyed ``profile``, once ``backend`` is one it supports."""
    known = PROFILES.get(profile)
    if known is None:
        raise UnsupportedPlanningProfile(f"unknown planning profile {profile!r}; known: {sorted(PROFILES)}")
    if backend not in known.backends:
        raise UnsupportedPlanningProfile(
            f"the {backend!r} backend does not support the {profile} profile; "
            f"use one of {sorted(known.backends)} (no fallback, ADR-0037)"
        )
    return known
