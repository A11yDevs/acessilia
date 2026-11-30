"""The causal formula pilot: a PDDL problem projected from observed formulas (#934 PR 2).

ADR-0037: the domain decides the composition. This module projects each
formula's observed state into representation facts and states one goal per
formula, its delivery. It builds no intermediate obligation and imposes no
order: whether a formula is recognized, converted or verbalized, and in which
order, is the planner's decision over the composed fragments (ADR-0038).

It is a pure projection: no Toolbox call, no change to the manifest. It is not
wired into the runtime (#1012): domain 2.4 stays the default, and only Fast
Downward plans this problem.

Evidence per predicate (ADR-0037, "Semantics of facts"):

- ``has-latex``: LaTeX markup in the text, or ``metadata.latex_markup``;
- ``has-region``: the formula's page can be rendered and cropped, and no
  recognition has been recorded for it yet;
- ``has-mathml`` / ``has-speech``: a result that is still current under the
  document's variables (``conversion_is_current``): produced by this core and
  unaffected, or of unknown origin, or corrected outside the core;
- ``degradation-allowed``: policy. Only when the snapshot cannot offer the full
  route (``math.convert`` and ``math.verbalize``) and the formula keeps its
  LaTeX; exhausted attempts join with the closed loop (#934 PR 3).
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from types import MappingProxyType

from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.planning.fragments import ComposedDomain, DomainFragment, compose
from acessilia_core.planning.pddl_processor import _symbol_table

FRAGMENTS_DIR = Path(__file__).with_name("domains") / "fragments"
BASE_FRAGMENT = "core-causal-formulas-1.json"
CAPABILITY_FRAGMENTS = ("math-recognize-1.json", "math-convert-1.json", "math-verbalize-1.json")
DOMAIN_NAME = "acessilia-causal-formulas"
PROBLEM_NAME = "formula-pilot"
#: The capabilities whose results make a formula fully accessible.
FULL_ROUTE = ("math.convert@1", "math.verbalize@1")


@dataclass(frozen=True)
class CausalProblem:
    """A composed domain, its problem, and the identity of both."""

    domain: ComposedDomain
    text: str
    sha256: str
    #: SHA-256 of the sorted ``capability@version`` refs the problem was built for.
    snapshot_sha256: str
    #: PDDL object -> manifest element id.
    objects: Mapping[str, str]
    #: The initial facts, as rendered atoms, in canonical order.
    facts: tuple[str, ...]


@cache
def production_fragments() -> tuple[DomainFragment, tuple[DomainFragment, ...]]:
    """The core base and the capability fragments the pilot composes."""
    base = DomainFragment.load(FRAGMENTS_DIR / BASE_FRAGMENT)
    return base, tuple(DomainFragment.load(FRAGMENTS_DIR / name) for name in CAPABILITY_FRAGMENTS)


def pilot_formulas(manifest: ProcessingManifest) -> list[ManifestElement]:
    """The formulas the pilot plans for: classification stays perception in Python,
    so a formula classified ``unresolved`` is left out, as the recognition step does."""
    def unresolved(element: ManifestElement) -> bool:
        classification = element.metadata.get("formula_classification")
        return isinstance(classification, dict) and classification.get("status") == "unresolved"

    return [element for element in manifest.elements if element.type == "formula" and not unresolved(element)]


def formula_facts(
    element: ManifestElement,
    *,
    renderable: bool,
    variables: frozenset[str],
    full_route: bool,
) -> list[str]:
    """The representation predicates ``element``'s observed state supports."""
    from acessilia_core.pipeline.formula_conversions import conversion_is_current
    from docstruct.text.latex import has_latex_markup

    facts = []
    has_latex = has_latex_markup(element.text) or bool(element.metadata.get("latex_markup"))
    if has_latex:
        facts.append("has-latex")
    if renderable and element.page_number is not None and "formula_recognition" not in element.metadata:
        facts.append("has-region")
    marked: dict[frozenset[str], str] = {}
    for key, predicate in (("mathml", "has-mathml"), ("verbalization", "has-speech")):
        if conversion_is_current(element, key, variables, marked):
            facts.append(predicate)
    if has_latex and not full_route:
        facts.append("degradation-allowed")
    return facts


def compile_formula_problem(manifest: ProcessingManifest, *, offered: Iterable[str]) -> CausalProblem:
    """The pilot problem for ``manifest`` under the catalogue snapshot ``offered``.

    ``offered`` holds ``capability@version`` refs (``toolbox_gate.capability_ref``)
    and is required: a fragment the snapshot does not offer is left out, so its
    actions are not available to the planner (fail-closed, #1012).
    """
    from acessilia_core.pipeline.formula_conversions import document_variables
    from acessilia_sdk.toolbox.clients.pdf import RENDER_MEDIA_TYPES

    if offered is None:
        raise ValueError("The catalogue snapshot is required (#1012)")
    snapshot = frozenset(offered)
    base, capabilities = production_fragments()
    domain = compose(
        base,
        [fragment for fragment in capabilities if fragment.owner.label in snapshot],
        offered=snapshot,
        name=DOMAIN_NAME,
    )
    formulas = pilot_formulas(manifest)
    symbols = _symbol_table([element.id for element in formulas], "formula", {})
    renderable = manifest.source.media_type in RENDER_MEDIA_TYPES
    variables = document_variables(manifest)
    full_route = all(ref in snapshot for ref in FULL_ROUTE)
    facts = sorted(
        f"({predicate} {symbols[element.id]})"
        for element in formulas
        for predicate in formula_facts(element, renderable=renderable, variables=variables, full_route=full_route)
    )
    objects = sorted(symbols.values())
    text = _render_problem(objects, facts)
    return CausalProblem(
        domain=domain,
        text=text,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        snapshot_sha256=hashlib.sha256("\n".join(sorted(snapshot)).encode("utf-8")).hexdigest(),
        objects=MappingProxyType({symbol: element_id for element_id, symbol in symbols.items()}),
        facts=tuple(facts),
    )


def _render_problem(objects: list[str], facts: list[str]) -> str:
    goals = " ".join(f"(formula-delivered {symbol})" for symbol in objects)
    lines = [
        f"(define (problem {PROBLEM_NAME})",
        f"  (:domain {DOMAIN_NAME})",
        f"  (:objects{''.join(f' {symbol}' for symbol in objects)}{' - formula' if objects else ''})",
        "  (:init",
        *[f"    {fact}" for fact in facts],
        "    (= (total-cost) 0)",
        "  )",
        f"  (:goal (and {goals}))" if goals else "  (:goal (and))",
        "  (:metric minimize (total-cost))",
        ")",
    ]
    return "\n".join(lines) + "\n"
