"""Curated, versioned domain fragments and their composition (#640, ADR-0038).

A capability fragment holds the PDDL actions of one Toolbox capability at one
exact contract version; the core fragment holds the core's workflow actions.
Composition checks names and types and renders one deterministic domain. It
never translates tool schemas into PDDL (ADR-0029, #632), and it is not wired
into the runtime: domain 2.4 stays the default (ADR-0037).

A fragment is built from its canonical JSON alone: everything else, the
digest included, is derived from it and immutable, so the identity a
composition reports always describes the content it rendered.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from types import MappingProxyType
from typing import Any

import jsonschema

from acessilia_core.hashing import canonical_json
from acessilia_core.planning.pddl_sexpr import (
    PddlSyntaxError,
    SExpr,
    parse_one,
    render,
    typed_list,
)

SCHEMA_ID = "planning/domain-fragment@1"
SCHEMA_PATH = Path(__file__).with_name("schemas") / "domain-fragment-1.schema.json"
ROOT_TYPE = "object"
TOTAL_COST = "total-cost"
_NAME = re.compile(r"[a-z][a-z0-9-]*")
_VARIABLE = re.compile(r"\?[a-z][a-z0-9_-]*")
_COST = re.compile(r"[0-9]+")
_SECTIONS = (":parameters", ":precondition", ":effect")


class FragmentCompositionError(ValueError):
    """A fragment is invalid, or fragments cannot be composed."""


@dataclass(frozen=True, order=True)
class FragmentOwner:
    """Who a fragment belongs to: a capability at an exact version, or the core."""

    kind: str  # "capability" or "core"
    name: str
    version: int

    @property
    def label(self) -> str:
        """``name@version``, the form of ``toolbox_gate.capability_ref``."""
        return f"{self.name}@{self.version}"


@dataclass(frozen=True)
class ActionBinding:
    """The capability, at its exact contract version, an action calls."""

    capability: str
    version: int

    @property
    def ref(self) -> str:
        return f"{self.capability}@{self.version}"


@dataclass(frozen=True)
class FragmentAction:
    name: str
    binding: ActionBinding | None  # None: symbolic
    expression: SExpr


@dataclass(frozen=True)
class FragmentRef:
    """One fragment in a composed domain's identity (ADR-0037, ADR-0038)."""

    kind: str
    owner: str
    version: int
    revision: int
    sha256: str


@dataclass(frozen=True)
class DomainFragment:
    """A validated fragment, built from its canonical JSON only.

    Use :meth:`from_document` or :meth:`load`. Every other attribute is
    derived from ``canonical`` when the fragment is built; equality and
    hashing use ``canonical`` alone.
    """

    canonical: str
    owner: FragmentOwner = field(init=False, compare=False)
    revision: int = field(init=False, compare=False)
    requirements: frozenset[str] = field(init=False, compare=False)
    types: Mapping[str, str] = field(init=False, compare=False, repr=False)
    predicates: Mapping[str, tuple[str, ...]] = field(init=False, compare=False, repr=False)
    uses_total_cost: bool = field(init=False, compare=False, repr=False)
    actions: tuple[FragmentAction, ...] = field(init=False, compare=False, repr=False)
    sha256: str = field(init=False, compare=False)

    def __post_init__(self) -> None:
        try:
            document = json.loads(self.canonical)
        except json.JSONDecodeError as error:
            raise FragmentCompositionError(f"Invalid {SCHEMA_ID}: not JSON ({error})") from error
        if canonical_json(document) != self.canonical:
            raise FragmentCompositionError(f"Invalid {SCHEMA_ID}: not canonical JSON; build it with from_document")
        _validate(document)
        owner_data = document["owner"]
        kind = "capability" if "capability" in owner_data else "core"
        owner = FragmentOwner(kind, owner_data[kind], owner_data["version"])
        derived: dict[str, Any] = {
            "owner": owner,
            "revision": document["revision"],
            "requirements": frozenset(document["requirements"]),
            "types": MappingProxyType(dict(document["types"])),
            "predicates": MappingProxyType({name: tuple(kinds) for name, kinds in document["predicates"].items()}),
            "uses_total_cost": TOTAL_COST in document.get("functions", {}),
            "actions": tuple(_read_action(owner, action) for action in document["actions"]),
            "sha256": hashlib.sha256(self.canonical.encode("utf-8")).hexdigest(),
        }
        for name, value in derived.items():
            object.__setattr__(self, name, value)
        _check_declared_requirements(self)

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> DomainFragment:
        """Validate ``document`` against the schema and read its actions.

        Any mapping is accepted, a read-only one included; JSON serializes dicts.
        """
        return cls(canonical_json(dict(document)))

    @classmethod
    def load(cls, path: Path) -> DomainFragment:
        try:
            document = json.loads(Path(path).read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise FragmentCompositionError(f"{path}: not JSON ({error})") from error
        return cls.from_document(document)

    @property
    def label(self) -> str:
        return f"{self.owner.label} r{self.revision}"

    @property
    def ref(self) -> FragmentRef:
        return FragmentRef(self.owner.kind, self.owner.name, self.owner.version, self.revision, self.sha256)


@dataclass(frozen=True)
class ComposedDomain:
    """The effective domain and the identity of what composed it."""

    name: str
    text: str
    sha256: str
    fragments: tuple[FragmentRef, ...]
    #: Action name -> the capability it calls, or ``None`` for a symbolic
    #: action. Resolve actions from here, never from the PDDL comments.
    bindings: Mapping[str, ActionBinding | None]


@cache
def _validator() -> jsonschema.Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def _validate(document: Any) -> None:
    errors = sorted(_validator().iter_errors(document), key=lambda error: list(error.absolute_path))
    if errors:
        where = "/".join(str(part) for part in errors[0].absolute_path) or "(root)"
        raise FragmentCompositionError(f"Invalid {SCHEMA_ID} at {where}: {errors[0].message}")
    # JSON Schema's "integer" admits 1.0; versions and revisions are JSON
    # integers only, so every producer writes, and hashes, the same bytes.
    integers = [("owner/version", document["owner"]["version"]), ("revision", document["revision"])]
    integers += [
        (f"actions/{index}/binding/version", action["binding"]["version"])
        for index, action in enumerate(document["actions"])
        if isinstance(action["binding"], dict)
    ]
    for where, value in integers:
        if not isinstance(value, int):
            raise FragmentCompositionError(f"Invalid {SCHEMA_ID} at {where}: {value!r} is not a JSON integer")


def _read_action(owner: FragmentOwner, action: Mapping[str, Any]) -> FragmentAction:
    try:
        expression = parse_one(action["pddl"])
    except PddlSyntaxError as error:
        raise FragmentCompositionError(f"{owner.label}: action {action['name']}: {error}") from error
    binding = action["binding"]
    return FragmentAction(
        action["name"],
        None if binding == "symbolic" else ActionBinding(binding["capability"], binding["version"]),
        expression,
    )


def _check_declared_requirements(fragment: DomainFragment) -> None:
    """Requirements a fragment's own declarations need (one per invariant)."""
    needed = {":strips"}
    if fragment.types or any(kind != ROOT_TYPE for kinds in fragment.predicates.values() for kind in kinds):
        needed.add(":typing")
    if fragment.uses_total_cost:
        needed.add(":action-costs")
    missing = sorted(needed - fragment.requirements)
    if missing:
        raise FragmentCompositionError(f"{fragment.label}: its declarations need {' '.join(missing)}")


def compose(
    base: DomainFragment,
    fragments: Iterable[DomainFragment],
    *,
    offered: Iterable[str] | None,
    name: str = "acessilia-composed",
) -> ComposedDomain:
    """Compose the core ``base`` with capability ``fragments``.

    ``offered`` is the catalogue snapshot as ``capability@version`` refs
    (``toolbox_gate.capability_ref``; from an availability decision,
    ``{ref for ref, _provider in decision.offered}``). Every caller states it:
    a fragment it does not offer is refused, and ``None`` composes without a
    catalogue, which only fixtures and offline checks may do. The result does
    not depend on the order of ``fragments``.
    """
    if not _NAME.fullmatch(name):
        raise FragmentCompositionError(f"Invalid domain name {name!r}")
    if base.owner.kind != "core":
        raise FragmentCompositionError(f"{base.label}: the base must be the core fragment")
    capability_fragments = _capability_fragments(fragments, offered)
    ordered = [base, *capability_fragments]
    types = _merge_types(ordered)
    predicates = _merge_predicates(ordered, types)
    owners: dict[str, DomainFragment] = {}
    for fragment in ordered:
        for action in fragment.actions:
            if action.name in owners:
                raise FragmentCompositionError(
                    f"{fragment.label}: action {action.name} is already defined by {owners[action.name].label}"
                )
            owners[action.name] = fragment
            _ActionChecker(fragment, action, types, predicates).check()

    requirements = sorted(set().union(*(fragment.requirements for fragment in ordered)))
    uses_total_cost = any(fragment.uses_total_cost for fragment in ordered)
    text = _render_domain(name, ordered, requirements, types, predicates, uses_total_cost)
    return ComposedDomain(
        name=name, text=text, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        fragments=tuple(fragment.ref for fragment in ordered),
        bindings=MappingProxyType({action.name: action.binding for f in ordered for action in f.actions}),
    )


def _capability_fragments(
    fragments: Iterable[DomainFragment], offered: Iterable[str] | None
) -> list[DomainFragment]:
    """The capability fragments in canonical order: each capability once, offered by the snapshot."""
    capability_fragments = sorted(fragments, key=lambda fragment: fragment.owner)
    seen: dict[str, DomainFragment] = {}
    for fragment in capability_fragments:
        if fragment.owner.kind != "capability":
            raise FragmentCompositionError(f"{fragment.label}: only one core fragment is composed, as the base")
        if fragment.owner.name in seen:
            raise FragmentCompositionError(
                f"{fragment.owner.name}: composed twice ({seen[fragment.owner.name].label} and {fragment.label})"
            )
        seen[fragment.owner.name] = fragment
    if offered is not None:
        snapshot = set(offered)
        missing = [f.owner.label for f in capability_fragments if f.owner.label not in snapshot]
        if missing:
            raise FragmentCompositionError("Not offered by the catalogue snapshot: " + ", ".join(missing))
    return capability_fragments


def _merge_types(fragments: list[DomainFragment]) -> dict[str, str]:
    types: dict[str, str] = {}
    origin: dict[str, str] = {}
    for fragment in fragments:
        for child, parent in sorted(fragment.types.items()):
            if child == ROOT_TYPE:
                raise FragmentCompositionError(f"{fragment.label}: type {ROOT_TYPE} is implicit")
            if child in types and types[child] != parent:
                raise FragmentCompositionError(
                    f"{fragment.label}: type {child} has parent {parent}, "
                    f"but {origin[child]} declares {types[child]}"
                )
            types.setdefault(child, parent)
            origin.setdefault(child, fragment.label)
    # Every parent first, so the chain walk below never meets an unknown type.
    for child, parent in sorted(types.items()):
        if parent != ROOT_TYPE and parent not in types:
            raise FragmentCompositionError(f"{origin[child]}: type {child} has undeclared parent {parent}")
    for child in sorted(types):
        chain, current = [child], types[child]
        while current != ROOT_TYPE:
            if current in chain:
                raise FragmentCompositionError(f"{origin[child]}: type cycle {' -> '.join([*chain, current])}")
            chain.append(current)
            current = types[current]
    return types


def _merge_predicates(fragments: list[DomainFragment], types: Mapping[str, str]) -> dict[str, tuple[str, ...]]:
    predicates: dict[str, tuple[str, ...]] = {}
    origin: dict[str, str] = {}
    for fragment in fragments:
        for name, signature in sorted(fragment.predicates.items()):
            unknown = [kind for kind in signature if kind != ROOT_TYPE and kind not in types]
            if unknown:
                raise FragmentCompositionError(f"{fragment.label}: predicate {name} uses undeclared types {unknown}")
            if name in predicates and predicates[name] != signature:
                raise FragmentCompositionError(
                    f"{fragment.label}: predicate {name}{list(signature)} conflicts with "
                    f"{name}{list(predicates[name])} from {origin[name]}"
                )
            predicates.setdefault(name, signature)
            origin.setdefault(name, fragment.label)
    return predicates


def _is_subtype(kind: str, expected: str, types: Mapping[str, str]) -> bool:
    current = kind
    while True:
        if current == expected:
            return True
        if current == ROOT_TYPE:
            return False
        current = types[current]


class _ActionChecker:
    """Names and types of one curated action against the composed signature.

    The admitted subset: ``and``, atoms, ``not`` of an atom (with
    ``:negative-preconditions``), ``=`` and ``not =`` between parameters
    (with ``:equality``) in preconditions; ``and``, atoms, ``not`` of an atom
    and ``(increase (total-cost) <decimal integer>)`` (with
    ``:action-costs``) in effects.
    """

    def __init__(
        self,
        fragment: DomainFragment,
        action: FragmentAction,
        types: Mapping[str, str],
        predicates: Mapping[str, tuple[str, ...]],
    ) -> None:
        self.fragment, self.action = fragment, action
        self.types, self.predicates = types, predicates
        self.parameters: dict[str, str] = {}

    def fail(self, message: str) -> FragmentCompositionError:
        return FragmentCompositionError(f"{self.fragment.label}: action {self.action.name}: {message}")

    def check(self) -> None:
        self._binding()
        sections = self._sections()
        self._read_parameters(sections.get(":parameters", ()))
        if ":precondition" in sections:
            self._condition(sections[":precondition"])
        self._effect(sections[":effect"])

    def _binding(self) -> None:
        owner, binding = self.fragment.owner, self.action.binding
        if owner.kind == "capability":
            if binding is None or binding.ref != owner.label:
                raise self.fail(f"bound to {binding.ref if binding else 'symbolic'}, not to its owner {owner.label}")
        elif binding is not None:
            raise self.fail("a core action is symbolic; capability actions belong to their capability's fragment")

    def _sections(self) -> dict[str, SExpr]:
        expression = self.action.expression
        if not isinstance(expression, tuple) or expression[:1] != (":action",) or len(expression) < 2:
            raise self.fail("expected (:action name ...)")
        if expression[1] != self.action.name:
            raise self.fail(f"PDDL names it {render(expression[1])}")
        body = expression[2:]
        if len(body) % 2:
            raise self.fail("sections must be keyword/value pairs")
        sections: dict[str, SExpr] = {}
        for keyword, value in zip(body[::2], body[1::2], strict=True):
            if not isinstance(keyword, str) or keyword not in _SECTIONS or keyword in sections:
                raise self.fail(f"unexpected or repeated section {render(keyword)}")
            sections[keyword] = value
        if ":effect" not in sections:
            raise self.fail("missing :effect")
        return sections

    def _read_parameters(self, raw: SExpr) -> None:
        if not isinstance(raw, tuple):
            raise self.fail(":parameters must be a list")
        try:
            declared = typed_list(raw)
        except ValueError as error:
            raise self.fail(str(error)) from error
        for variable, kind in declared:
            if not _VARIABLE.fullmatch(variable):
                raise self.fail(f"parameter {variable} is not a variable (?name)")
            if variable in self.parameters:
                raise self.fail(f"parameter {variable} is declared twice")
            if kind != ROOT_TYPE and kind not in self.types:
                raise self.fail(f"parameter {variable} has undeclared type {kind}")
            self.parameters[variable] = kind

    def _atom(self, item: SExpr) -> None:
        if not isinstance(item, tuple) or not item:
            raise self.fail(f"malformed atom {render(item)}")
        predicate, arguments = item[0], item[1:]
        if not isinstance(predicate, str) or predicate not in self.predicates:
            raise self.fail(f"unknown predicate {render(predicate)}")
        signature = self.predicates[predicate]
        if len(arguments) != len(signature):
            raise self.fail(f"{predicate} takes {len(signature)} arguments, got {len(arguments)}")
        for argument, expected in zip(arguments, signature, strict=True):
            if not isinstance(argument, str) or argument not in self.parameters:
                raise self.fail(f"{render(argument)} in {render(item)} is not a declared parameter")
            if not _is_subtype(self.parameters[argument], expected, self.types):
                raise self.fail(f"{argument} is {self.parameters[argument]}, but {predicate} expects {expected}")

    def _equality(self, item: tuple[SExpr, ...]) -> None:
        if ":equality" not in self.fragment.requirements:
            raise self.fail("= needs :equality")
        operands = item[1:]
        if len(operands) != 2 or not all(isinstance(arg, str) and arg in self.parameters for arg in operands):
            raise self.fail(f"= compares two declared parameters, got {render(item)}")

    def _condition(self, item: SExpr) -> None:
        if not isinstance(item, tuple) or not item:
            raise self.fail(f"malformed condition {render(item)}")
        head = item[0]
        if head == "and":
            for part in item[1:]:
                self._condition(part)
        elif head == "=":
            self._equality(item)
        elif head == "not":
            inner = item[1] if len(item) == 2 else None
            if isinstance(inner, tuple) and inner[:1] == ("=",):
                self._equality(inner)
                return
            if ":negative-preconditions" not in self.fragment.requirements:
                raise self.fail("a negative precondition needs :negative-preconditions")
            if not isinstance(inner, tuple):
                raise self.fail(f"malformed {render(item)}")
            self._atom(inner)
        else:
            self._atom(item)

    def _effect(self, item: SExpr) -> None:
        if not isinstance(item, tuple) or not item:
            raise self.fail(f"malformed effect {render(item)}")
        head = item[0]
        if head == "and":
            for part in item[1:]:
                self._effect(part)
        elif head == "not":
            if len(item) != 2 or not isinstance(item[1], tuple):
                raise self.fail(f"malformed {render(item)}")
            self._atom(item[1])
        elif head == "increase":
            if not self.fragment.uses_total_cost:
                raise self.fail("increase needs the total-cost function and :action-costs")
            cost = item[2] if len(item) == 3 else None
            if item[1:2] != ((TOTAL_COST,),) or not isinstance(cost, str) or not _COST.fullmatch(cost):
                raise self.fail(f"only (increase (total-cost) <decimal integer>) is allowed, got {render(item)}")
        else:
            self._atom(item)


def _render_domain(
    name: str,
    fragments: list[DomainFragment],
    requirements: list[str],
    types: Mapping[str, str],
    predicates: Mapping[str, tuple[str, ...]],
    uses_total_cost: bool,
) -> str:
    lines = [f";; Composed domain {name} ({SCHEMA_ID}, ADR-0038). Do not edit: compose it again."]
    lines += [f";; fragment {f.owner.label} r{f.revision} sha256={f.sha256}" for f in fragments]
    lines += [f"(define (domain {name})", f"  (:requirements {' '.join(requirements)})"]
    if types:
        lines.append("  (:types")
        lines += [f"    {child} - {parent}" for child, parent in sorted(types.items())]
        lines.append("  )")
    if predicates:
        lines.append("  (:predicates")
        for predicate, signature in sorted(predicates.items()):
            arguments = " ".join(f"?a{index} - {kind}" for index, kind in enumerate(signature))
            lines.append(f"    ({predicate}{' ' + arguments if arguments else ''})")
        lines.append("  )")
    if uses_total_cost:
        lines.append(f"  (:functions ({TOTAL_COST}) - number)")
    for fragment in fragments:
        for action in fragment.actions:
            assert isinstance(action.expression, tuple)
            head, body = action.expression[:2], action.expression[2:]
            lines.append(f"  ;; {action.name}: {fragment.owner.label}" + ("" if action.binding else " (symbolic)"))
            lines.append(f"  {render(head)[:-1]}")
            lines += [f"    {render(keyword)} {render(value)}" for keyword, value in zip(body[::2], body[1::2], strict=True)]
            lines.append("  )")
    lines.append(")")
    return "\n".join(lines) + "\n"
