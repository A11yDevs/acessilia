"""Obligation kinds the Core no longer plans, removed from older manifests (#804).

A kind is retired when the result its methods produced has no reader and the
need is already met by another obligation. ``normalize-formula`` stored a
formula's LaTeX without delimiters (``metadata.latex_normalized``) through the
local ``latex-normalizer`` method; nothing read it, and the formula conversions
(``verbalize-formula``) strip the delimiters from their own input. Its detector
now records the observation only.

A manifest saved before the retirement (a manifest or enrichment checkpoint
from Core 0.3.36 or older) can still hold such obligations, open or closed. They
are removed before planning, closed ones included: their method is no longer
registered or in the catalogue, so the planner would reject them, and their
only output was never read. Dependency edges on them are dropped. Their
observations stay as evidence, and so does any ``latex_normalized`` they wrote.

A plan checkpoint whose manifest still holds a retired kind is not reused
(:func:`plans_retired_kinds`): its steps would call the removed method. The job
plans again from the reconciled manifest, and the execution checkpoint, bound
to the old plan id, is not resumed. The PDDL domain and its description stay
byte for byte as pinned (``test_domain_identity``); kinds and methods are
problem symbols, not domain structure.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from acessilia_core.logger import logger
from acessilia_core.manifest.models import ProcessingManifest

#: Retired obligation kind -> the issue that retired it.
RETIRED_OBLIGATION_KINDS: dict[str, str] = {
    "normalize-formula": "#804",
}


def retire_obligations(manifest: ProcessingManifest) -> list[str]:
    """Remove the obligations of retired kinds; return the removed ids, in order."""
    removed = [item.id for item in manifest.obligations if item.kind in RETIRED_OBLIGATION_KINDS]
    if not removed:
        return []
    gone = set(removed)
    manifest.obligations = [item for item in manifest.obligations if item.id not in gone]
    for item in manifest.obligations:
        item.dependencies = [dependency for dependency in item.dependencies if dependency not in gone]
    manifest.summary.obligation_count = len(manifest.obligations)
    logger.info("Removed {} obligation(s) of retired kinds: {}", len(removed), ", ".join(removed))
    return removed


def plans_retired_kinds(plan_state: Mapping[str, Any]) -> bool:
    """Whether a saved plan checkpoint's manifest still holds a retired kind."""
    obligations = (plan_state.get("manifest") or {}).get("obligations") or []
    retired = sorted({item.get("kind") for item in obligations} & RETIRED_OBLIGATION_KINDS.keys())
    if retired:
        logger.warning("Plan checkpoint plans retired kinds {}; planning again", retired)
    return bool(retired)
