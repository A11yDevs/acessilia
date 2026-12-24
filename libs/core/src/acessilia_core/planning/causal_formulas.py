"""The causal formula pilot: a PDDL problem projected from observed formulas (#934 PR 2).

ADR-0037: the domain decides the composition. This module projects each
formula's observed state into representation facts and states one goal per
formula, its delivery. It builds no intermediate obligation and imposes no
order: whether a formula is recognized, converted or verbalized, and in which
order, is the planner's decision over the composed fragments (ADR-0038).

It is a pure projection: no Toolbox call, no file read, no change to the
manifest. It is not wired into the runtime (#1012): domain 2.4 stays the
default, and only Fast Downward plans this problem.

Evidence per predicate (ADR-0037, "Semantics of facts"):

- ``has-latex``: non-empty text that a recorded recognition accepted
  (``formula_recognition`` by ``math.recognize`` or ``vision``; the pilot's
  readers bind it to the content revision the reading left, a legacy record
  is read as before), or with LaTeX markup or the ``latex_markup`` flag
  (``formula_has_latex``);
- ``has-crop``: no LaTeX, and a crop reference still about the formula: the
  same source, content and region, a confined content-addressed path
  (``formula_evidence``, #1048). What the readers read;
- ``has-region``: no LaTeX, no current crop, and a page and a usable box in a
  renderable source (``formula_region_evidence``) the renderer has not
  refused for this source and region. What ``pdf.render`` crops. A recorded
  recognition failure (``formula_recognition_failure``) is no refusal: the
  step retries;
- ``awaits-math-reading``: one of the two, and no current refusal by
  ``math.recognize`` (``formula_reading_refused``, bound to the source,
  content and crop) nor failure of its provider on that crop
  (``formula_reading_failed``). math.recognize is tried once per crop; its
  refusal or failure leaves the crop to the vision reader;
- ``has-mathml`` / ``has-speech``: a non-empty text result that is still
  current under the document's variables (``conversion_is_current``);
- ``degradation-allowed``: policy, stated by the caller
  (``allow_degraded_delivery``) and given only when the snapshot cannot offer
  the full route. It does not depend on the initial LaTeX: the degraded action
  requires ``has-latex``, which recognition can produce within the same plan.
  The closed loop withdraws a capability whose failure budget is spent
  (``execution.causal_loop``), so the full route stops being offered;
- ``review-allowed``: policy, stated by the caller (``review_allowed``): a
  goal formula may be routed to human review (``route-formula-to-review``,
  core fragment revision 3), at a cost above every other route. The closed
  loop reports such a formula ``needs-review`` (#1012).

``unresolved`` formulas, and formulas with no reading left (no LaTeX, and a
current refusal by the vision reader, or by the renderer with no current
crop), are outside the goals: the closed loop reports them as
``needs-review``. A legacy ``text-layer`` record alone is history, not a
refusal: such a formula is read again.
``observe_formulas`` is the same projection without the policy facts, which the executor confirms effects with; each call reads the
document's variables again, a cost to measure on long documents (#1010).

Not yet guaranteed here, and gates of the wiring (#1012): the variable context
is the manifest's, not the delivered payload's; the runtime must route
``needs-review`` formulas to human review. A result's validity is checked
against the content revision its provenance records (``conversion_is_current``).
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from types import MappingProxyType

from acessilia_core.hashing import json_sha256
from acessilia_core.manifest.builder import formula_has_latex
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.enrichment.common import formula_region_evidence
from acessilia_core.pipeline.enrichment.formula_evidence import (
    RENDERER,
    FormulaEvidence,
    accepted_reading_is_current,
)
from acessilia_core.pipeline.formula_conversions import (
    conversion_is_current,
    document_variables,
)
from acessilia_core.planning.fragments import ComposedDomain, DomainFragment, compose
from acessilia_core.planning.pddl_sexpr import SExpr
from acessilia_core.planning.pddl_symbols import symbol_table
from acessilia_sdk.toolbox.clients.pdf import RENDER_MEDIA_TYPES

FRAGMENTS_DIR = Path(__file__).with_name("domains") / "fragments"
BASE_FRAGMENT = "core-causal-formulas-1.json"
CAPABILITY_FRAGMENTS = (
    "pdf-render-3.json",
    "math-recognize-2.json",
    "vision-formula-1.json",
    "math-convert-2.json",
    "math-verbalize-2.json",
)
#: Capabilities the core serves itself, not the Toolbox: no SDK contract
#: version (``toolbox_gate.capability_ref`` does not know them), so their refs
#: come from the fragments (``core_capability_refs``) and the caller's
#: snapshot offers them when they are configured (the vision model, #934 PR 3c-2).
CORE_CAPABILITIES = frozenset({"vision.formula"})
DOMAIN_NAME = "acessilia-causal-formulas"
PROBLEM_NAME = "formula-pilot"
#: The representations a full delivery needs (``deliver-formula``).
FULL_DELIVERY = ("has-mathml", "has-speech")


@dataclass(frozen=True)
class CausalProblem:
    """A composed domain, its problem, and the identity of both.

    ``sha256`` identifies the problem text. ``snapshot_sha256`` identifies
    the whole set of capability refs the snapshot offered, not only those the
    family composed: a ref offered or withdrawn changes it. It is not a hash
    of the whole catalogue (providers, the availability decision), which the
    wiring adds (#1012). The manifest fields identify the manifest the
    problem was projected from: the projection is not injective, so two
    manifests can give the same problem text, and a plan is checked against
    both (``validate_causal_plan``).
    """

    domain: ComposedDomain
    text: str
    sha256: str
    snapshot_sha256: str
    manifest_id: str
    manifest_revision: int
    manifest_sha256: str
    #: PDDL object -> manifest element id.
    objects: Mapping[str, str]
    #: The initial facts, as rendered atoms, in canonical order.
    facts: tuple[str, ...]


@cache
def production_fragments() -> tuple[DomainFragment, tuple[DomainFragment, ...]]:
    """The core base and the capability fragments the pilot composes."""
    base = DomainFragment.load(FRAGMENTS_DIR / BASE_FRAGMENT)
    return base, tuple(DomainFragment.load(FRAGMENTS_DIR / name) for name in CAPABILITY_FRAGMENTS)


def _added(effect: SExpr) -> set[str]:
    """The predicates an action effect adds."""
    if not isinstance(effect, tuple) or not effect:
        return set()
    if effect[0] == "and":
        return set().union(*(_added(part) for part in effect[1:]))
    if effect[0] in {"not", "increase"} or not isinstance(effect[0], str):
        return set()
    return {effect[0]}


@cache
def full_route() -> frozenset[str]:
    """The ``capability@version`` refs whose actions produce a full delivery's
    representations, derived from the fragments rather than written by hand."""
    _, capabilities = production_fragments()
    refs = set()
    for fragment in capabilities:
        for action in fragment.actions:
            assert isinstance(action.expression, tuple)
            effect = action.expression[action.expression.index(":effect") + 1]
            if _added(effect) & set(FULL_DELIVERY):
                refs.add(fragment.owner.label)
    return frozenset(refs)


def pilot_formulas(manifest: ProcessingManifest) -> list[ManifestElement]:
    """The formulas the pilot plans for, in document order.

    Classification stays perception in Python, so a formula classified
    ``unresolved`` is left out, as the recognition step does. So is a formula
    with no reading left (``_unread``). Both are reported ``needs-review``.
    """

    def unresolved(element: ManifestElement) -> bool:
        classification = element.metadata.get("formula_classification")
        return isinstance(classification, dict) and classification.get("status") == "unresolved"

    strict = strict_evidence(manifest)
    return [
        element for element in manifest.elements
        if element.type == "formula" and not unresolved(element)
        and not _unread(element, manifest.source.sha256, strict=strict)
    ]


#: Where a manifest states the evidence mode it is projected under (#1053).
EVIDENCE_MODE = "causal_evidence"


def strict_evidence(manifest: ProcessingManifest) -> bool:
    """Whether ``manifest`` is projected under the strict evidence mode (#1053).

    The closed loop states it on the manifest it runs on
    (``extractor.configuration``), so every projection of that manifest, the
    planner's and the executor's, reads the same mode from the manifest alone
    (ADR-0037). Strict, only what this core produced for the current content
    is evidence: a conversion without provenance or revision, an accepted
    reading recorded without a revision, and the extraction's
    ``latex_markup`` flag are not, and are derived again. Markup in the
    formula's own text is still LaTeX: it is the content.
    """
    return manifest.extractor.configuration.get(EVIDENCE_MODE) == "strict"


def set_evidence_mode(manifest: ProcessingManifest, *, strict: bool) -> None:
    """State the evidence mode ``manifest`` is projected under."""
    if strict:
        manifest.extractor.configuration[EVIDENCE_MODE] = "strict"
    else:
        manifest.extractor.configuration.pop(EVIDENCE_MODE, None)


def _unread(element: ManifestElement, source_sha256: str, *, strict: bool = False) -> bool:
    """No LaTeX, and no reading left by current evidence (``formula_evidence``):
    the vision reader refused this content and crop, or the renderer refused
    this source and region and there is no current crop.

    The legacy ``text-layer`` record alone is history, not evidence: a formula
    whose refusals are no longer about it (another source, content, region or
    crop) is read again. A reading that was produced is never this, whatever
    its markup.
    """
    if _has_latex(element, strict=strict):
        return False
    evidence = FormulaEvidence.of(element, source_sha256)
    return "vision.formula" in evidence.refusals or (evidence.crop is None and RENDERER in evidence.refusals)


#: The readings a recorded recognition accepted (the legacy step's and the
#: pilot's readers'); ``text-layer`` is a refusal, not one of them.
_ACCEPTED_READINGS = frozenset({"math.recognize", "vision"})


def _has_latex(element: ManifestElement, *, strict: bool = False) -> bool:
    """Non-empty text that is LaTeX: because a recorded recognition accepted it
    as the formula's reading, or by its markup or flag (``formula_has_latex``).

    ``x = 1`` read and accepted is LaTeX whatever its markup. The pilot's
    readers record the revision the reading left, so an accepted reading
    stops being evidence once the content is edited (it is LaTeX again only
    by its markup); a legacy record without a revision is read as before
    (``formula_evidence.accepted_reading_is_current``). Under the strict
    evidence mode, neither that legacy record nor the ``latex_markup`` flag
    is evidence: only a current reading or the text's own markup is.
    """
    if not (isinstance(element.text, str) and element.text.strip()):
        return False
    recognition = element.metadata.get("formula_recognition")
    if (isinstance(recognition, dict) and recognition.get("method") in _ACCEPTED_READINGS
            and (recognition.get("revision") is not None or not strict)
            and accepted_reading_is_current(recognition, element)):
        return True
    return formula_has_latex(element, flag=not strict)


def formula_facts(
    element: ManifestElement,
    *,
    renderable: bool,
    variables: frozenset[str],
    degradation_allowed: bool,
    source_sha256: str,
    strict: bool = False,
) -> list[str]:
    """The representation predicates ``element``'s observed state supports, in a source of ``source_sha256``.

    ``strict`` is the manifest's evidence mode (:func:`strict_evidence`).
    """
    facts = []
    if _has_latex(element, strict=strict):
        facts.append("has-latex")
    else:
        facts.extend(_reading_facts(element, renderable=renderable, source_sha256=source_sha256))
    marked: dict[frozenset[str], str] = {}
    for key, predicate in (("mathml", "has-mathml"), ("verbalization", "has-speech")):
        if conversion_is_current(element, key, variables, marked, strict=strict):
            facts.append(predicate)
    if degradation_allowed:
        facts.append("degradation-allowed")
    return facts


def _reading_facts(element: ManifestElement, *, renderable: bool, source_sha256: str) -> list[str]:
    """What a formula with no LaTeX can still be read from, by current evidence only.

    A crop of another source, content or region, or a refusal of another
    source, older content or another crop, is none (``formula_evidence``,
    #1048). A recorded recognition failure is no refusal: the step retries.
    """
    evidence = FormulaEvidence.of(element, source_sha256)
    if "vision.formula" in evidence.refusals:
        return []  # every reader refused this crop: consumed, as the vision action's effect states
    if evidence.crop is not None:
        facts = ["has-crop"]
    elif RENDERER not in evidence.refusals and formula_region_evidence(element, renderable=renderable):
        facts = ["has-region"]
    else:
        return []
    if "math.recognize" not in evidence.refusals and "math.recognize" not in evidence.failures:
        facts.append("awaits-math-reading")
    return facts


#: Facts the caller's policy states, not the manifest: never observed.
POLICY_PREDICATES = frozenset({"degradation-allowed", "review-allowed"})
#: The predicates ``formula_facts`` observes in the manifest: the representations,
#: and the recognition facts (a region, a crop, a reader still to ask).
REPRESENTATION_PREDICATES = frozenset(
    {"has-latex", "has-region", "has-crop", "awaits-math-reading", "has-mathml", "has-speech"}
)


def manifest_digest(manifest: ProcessingManifest) -> str:
    """The manifest identity a problem and its plans carry (``CausalProblem.manifest_sha256``)."""
    payload = manifest.model_dump(mode="json", by_alias=True)
    return json_sha256(payload)


def observe_formulas(manifest: ProcessingManifest, element_ids: Iterable[str]) -> dict[str, frozenset[str]]:
    """The representation predicates the manifest supports now, per formula id.

    The same projection the compiler uses (``formula_facts``), without the
    policy facts: the closed loop confirms an action's effects with it (#934
    PR 3b). An id that is no formula of the manifest any more observes nothing.
    """
    renderable = manifest.source.media_type in RENDER_MEDIA_TYPES
    variables = document_variables(manifest)
    wanted = set(element_ids)
    strict = strict_evidence(manifest)
    observed = {element_id: frozenset[str]() for element_id in wanted}
    for element in manifest.elements:
        if element.id in wanted and element.type == "formula":
            observed[element.id] = frozenset(
                formula_facts(element, renderable=renderable, variables=variables, degradation_allowed=False,
                              source_sha256=manifest.source.sha256, strict=strict)
            )
    return observed


def refs_digest(refs: Iterable[str]) -> str:
    """The digest of a set of ``capability@version`` refs, whatever their order."""
    return hashlib.sha256("\n".join(sorted(set(refs))).encode("utf-8")).hexdigest()


def pilot_capability_bindings() -> tuple[tuple[str, int], ...]:
    """Every ``(capability, version)`` the pilot's fragments bind, once each.

    Read from the fragments themselves, so the versions the plan composes with
    and the versions the catalogue must offer come from one place (#1131).
    ``toolbox_gate`` resolves the provider setting of each of them.
    """
    _, capabilities = production_fragments()
    bindings: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    for fragment in capabilities:
        for action in fragment.actions:
            binding = action.binding
            if binding is None:
                continue
            key = (binding.capability, binding.version)
            if key not in seen:
                seen.add(key)
                bindings.append(key)
    return tuple(bindings)


def core_capability_refs() -> frozenset[str]:
    """The ``capability@version`` refs of the capabilities the core serves, from their fragments.

    The snapshot offers these when the core can serve them; a bare name (what
    ``capability_ref`` returns for a capability outside the SDK) offers nothing.
    """
    _, capabilities = production_fragments()
    return frozenset(f.owner.label for f in capabilities if f.owner.name in CORE_CAPABILITIES)


@cache
def pilot_domain_sha256() -> str:
    """The digest of the pilot domain composed with every production fragment.

    What the processing cache keys a causal job on (#934 PR 3c-3c-2): a new
    fragment revision changes it.
    """
    _, capabilities = production_fragments()
    return compose_pilot_domain(frozenset(fragment.owner.label for fragment in capabilities)).sha256


def compose_pilot_domain(snapshot: frozenset[str]) -> ComposedDomain:
    """The pilot's domain composed for ``snapshot``: the core base and the capability fragments it offers."""
    base, capabilities = production_fragments()
    return compose(
        base,
        [fragment for fragment in capabilities if fragment.owner.label in snapshot],
        offered=snapshot,
        name=DOMAIN_NAME,
    )


def compile_formula_problem(
    manifest: ProcessingManifest,
    *,
    offered: Iterable[str],
    allow_degraded_delivery: bool,
    delivered: Iterable[str] = (),
    review_allowed: bool = False,
) -> CausalProblem:
    """The pilot problem for ``manifest`` under the catalogue snapshot ``offered``.

    ``offered`` holds ``capability@version`` refs (``toolbox_gate.capability_ref``)
    and is required: a fragment the snapshot does not offer is left out, so its
    actions are not available to the planner (fail-closed, #1012).
    ``allow_degraded_delivery`` is the delivery policy, stated by the caller:
    the legacy ``delivery-policy`` allows a formula to be delivered as its
    LaTeX when the full route is unavailable. The high cost of the degraded
    action is a preference, not this authorization. ``delivered`` holds the
    formulas whose delivery of the current content the closed loop already
    confirmed: their goal holds in the initial state, so a resumed job does
    not deliver them again (#934 PR 3c-1). ``review_allowed`` is the review
    policy (#1012): every goal formula may be routed to human review
    (``route-formula-to-review``), at a cost above every other route, so a
    formula with no route left is reviewed instead of making the whole
    problem unsolvable.
    """
    if offered is None:
        raise ValueError("The catalogue snapshot is required (#1012)")
    snapshot = frozenset(offered)
    domain = compose_pilot_domain(snapshot)
    formulas = pilot_formulas(manifest)
    symbols = symbol_table([element.id for element in formulas], "formula", {})
    renderable = manifest.source.media_type in RENDER_MEDIA_TYPES
    variables = document_variables(manifest)
    degradation_allowed = allow_degraded_delivery and not full_route() <= snapshot
    strict = strict_evidence(manifest)
    done = set(delivered)
    facts = sorted(
        [f"({predicate} {symbols[element.id]})"
         for element in formulas
         for predicate in formula_facts(
             element, renderable=renderable, variables=variables, degradation_allowed=degradation_allowed,
             source_sha256=manifest.source.sha256, strict=strict,
         )]
        + [f"(formula-delivered {symbols[element.id]})" for element in formulas if element.id in done]
        + [f"(review-allowed {symbols[element.id]})" for element in formulas if review_allowed]
    )
    objects = sorted(symbols.values())
    text = _render_problem(objects, facts)
    return CausalProblem(
        domain=domain,
        text=text,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        snapshot_sha256=refs_digest(snapshot),
        manifest_id=manifest.manifest_id,
        manifest_revision=manifest.revision,
        manifest_sha256=manifest_digest(manifest),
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
