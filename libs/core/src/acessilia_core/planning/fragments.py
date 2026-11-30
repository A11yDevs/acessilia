"""Curated, versioned domain fragments and their composition (#640, ADR-0038).

A capability fragment holds the PDDL actions of one Toolbox capability at one
exact contract version; the core fragment holds the core's workflow actions.
Composition checks names and types and renders one deterministic domain. It
never translates tool schemas into PDDL (ADR-0029, #632), and it is not wired
into the runtime: domain 2.4 stays the default (ADR-0037).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import jsonschema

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
        return f"{self.name}@{self.version}"


@dataclass(frozen=True)
class FragmentAction:
    name: str
    binding: tuple[str, int] | None  # None: symbolic
    expression: SExpr


@dataclass(frozen=True)
class DomainFragment:
    owner: FragmentOwner
    revision: int
    requirements: frozenset[str]
    types: Mapping[str, str]
    predicates: Mapping[str, tuple[str, ...]]
    uses_total_cost: bool
    actions: tuple[FragmentAction, ...]
    sha256: str

    @property
    def label(self) -> str:
        return f"{self.owner.label} r{self.revision}"

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> DomainFragment:
        """Validate ``document`` against the schema and read its actions."""
        errors = sorted(_validator().iter_errors(document), key=lambda error: list(error.path))
        if errors:
            where = "/".join(str(part) for part in errors[0].absolute_path) or "(root)"
            raise FragmentCompositionError(f"Invalid {SCHEMA_ID} at {where}: {errors[0].message}")
        owner_data = document["owner"]
        kind = "capability" if "capability" in owner_data else "core"
        owner = FragmentOwner(kind, owner_data[kind], owner_data["version"])
        actions = []
        for action in document["actions"]:
            try:
                expression = parse_one(action["pddl"])
            except PddlSyntaxError as error:
                raise FragmentCompositionError(f"{owner.label}: action {action['name']}: {error}") from error
            binding = action["binding"]
            actions.append(FragmentAction(
                action["name"],
                None if binding == "symbolic" else (binding["capability"], binding["version"]),
                expression,
            ))
        return cls(
            owner=owner, revision=document["revision"],
            requirements=frozenset(document["requirements"]),
            types=dict(document["types"]),
            predicates={name: tuple(types) for name, types in document["predicates"].items()},
            uses_total_cost=TOTAL_COST in document.get("functions", {}),
            actions=tuple(actions), sha256=fragment_digest(document),
        )

    @classmethod
    def load(cls, path: Path) -> DomainFragment:
        return cls.from_document(json.loads(Path(path).read_text(encoding="utf-8")))


@dataclass(frozen=True)
class ComposedDomain:
    """The effective domain and the identity of what composed it."""

    name: str
    text: str
    sha256: str
    fragments: tuple[tuple[str, int, int, str], ...]  # (owner, version, revision, sha256)


def fragment_digest(document: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON of a fragment document."""
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@cache
def _validator() -> jsonschema.Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def compose(
    base: DomainFragment,
    fragments: Iterable[DomainFragment],
    *,
    offered: Iterable[tuple[str, int]] | None = None,
    name: str = "acessilia-composed",
) -> ComposedDomain:
    """Compose the core ``base`` with capability ``fragments``.

    ``offered`` is the catalogue snapshot's capabilities at their exact
    versions; when given, a fragment it does not offer is refused. The result
    does not depend on the order of ``fragments``.
    """
    if base.owner.kind != "core":
        raise FragmentCompositionError(f"{base.label}: the base must be the core fragment")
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
        missing = [f.owner.label for f in capability_fragments if (f.owner.name, f.owner.version) not in snapshot]
        if missing:
            raise FragmentCompositionError("Not offered by the catalogue snapshot: " + ", ".join(missing))

    ordered = [base, *capability_fragments]
    types = _merge_types(ordered)
    predicates = _merge_predicates(ordered, types)
    actions: dict[str, DomainFragment] = {}
    for fragment in ordered:
        for action in fragment.actions:
            if action.name in actions:
                raise FragmentCompositionError(
                    f"{fragment.label}: action {action.name} is already defined by {actions[action.name].label}"
                )
            actions[action.name] = fragment
            _check_action(fragment, action, types, predicates)

    requirements = sorted(set().union(*(fragment.requirements for fragment in ordered)))
    uses_total_cost = any(fragment.uses_total_cost for fragment in ordered)
    text = _render_domain(name, ordered, requirements, types, predicates, uses_total_cost)
    return ComposedDomain(
        name=name, text=text, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        fragments=tuple((f.owner.name, f.owner.version, f.revision, f.sha256) for f in ordered),
    )


def _merge_types(fragments: list[DomainFragment]) -> dict[str, str]:
    types: dict[str, str] = {}
    origin: dict[str, str] = {}
    for fragment in fragments:
        for child, parent in fragment.types.items():
            if child == ROOT_TYPE:
                raise FragmentCompositionError(f"{fragment.label}: type {ROOT_TYPE} is implicit")
            if child in types and types[child] != parent:
                raise FragmentCompositionError(
                    f"{fragment.label}: type {child} has parent {parent}, "
                    f"but {origin[child]} declares {types[child]}"
                )
            types.setdefault(child, parent)
            origin.setdefault(child, fragment.label)
    for child, parent in types.items():
        if parent != ROOT_TYPE and parent not in types:
            raise FragmentCompositionError(f"{origin[child]}: type {child} has undeclared parent {parent}")
        chain, current = [child], parent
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
        for name, signature in fragment.predicates.items():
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


def _check_action(
    fragment: DomainFragment,
    action: FragmentAction,
    types: Mapping[str, str],
    predicates: Mapping[str, tuple[str, ...]],
) -> None:
    _ActionChecker(fragment, action, types, predicates).check()


class _ActionChecker:
    """Names and types of one curated action against the composed signature."""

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
        self._read_parameters(sections.get(":parameters", []))
        if ":precondition" in sections:
            self._condition(sections[":precondition"])
        self._effect(sections[":effect"])

    def _binding(self) -> None:
        owner, binding = self.fragment.owner, self.action.binding
        if owner.kind == "capability":
            if binding != (owner.name, owner.version):
                raise self.fail(f"bound to {binding or 'symbolic'}, not to its owner {owner.label}")
        elif binding is not None:
            raise self.fail("a core action is symbolic; capability actions belong to their capability's fragment")

    def _sections(self) -> dict[str, SExpr]:
        expression = self.action.expression
        if not isinstance(expression, list) or expression[:1] != [":action"] or len(expression) < 2:
            raise self.fail("expected (:action name ...)")
        if expression[1] != self.action.name:
            raise self.fail(f"PDDL names it {render(expression[1])}")
        body = expression[2:]
        if len(body) % 2:
            raise self.fail("sections must be keyword/value pairs")
        sections: dict[str, SExpr] = {}
        for keyword, value in zip(body[::2], body[1::2], strict=True):
            if keyword not in {":parameters", ":precondition", ":effect"} or keyword in sections:
                raise self.fail(f"unexpected or repeated section {render(keyword)}")
            sections[keyword] = value
        if ":effect" not in sections:
            raise self.fail("missing :effect")
        return sections

    def _read_parameters(self, raw: SExpr) -> None:
        if not isinstance(raw, list):
            raise self.fail(":parameters must be a list")
        try:
            self.parameters = dict(typed_list(raw))
        except ValueError as error:
            raise self.fail(str(error)) from error
        for variable, kind in self.parameters.items():
            if not variable.startswith("?"):
                raise self.fail(f"parameter {variable} is not a variable")
            if kind != ROOT_TYPE and kind not in self.types:
                raise self.fail(f"parameter {variable} has undeclared type {kind}")

    def _atom(self, item: SExpr) -> None:
        if not isinstance(item, list) or not item:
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

    def _negated(self, item: list[SExpr]) -> None:
        if len(item) != 2 or not isinstance(item[1], list):
            raise self.fail(f"malformed {render(item)}")
        self._atom(item[1])

    def _condition(self, item: SExpr) -> None:
        if not isinstance(item, list) or not item:
            raise self.fail(f"malformed condition {render(item)}")
        head, requirements = item[0], self.fragment.requirements
        if head == "and":
            for part in item[1:]:
                self._condition(part)
        elif head == "not":
            if ":negative-preconditions" not in requirements:
                raise self.fail("a negative precondition needs :negative-preconditions")
            self._negated(item)
        elif head == "=":
            if ":equality" not in requirements:
                raise self.fail("= needs :equality")
            if len(item) != 3 or any(argument not in self.parameters for argument in item[1:]):
                raise self.fail(f"malformed {render(item)}")
        else:
            self._atom(item)

    def _effect(self, item: SExpr) -> None:
        if not isinstance(item, list) or not item:
            raise self.fail(f"malformed effect {render(item)}")
        head = item[0]
        if head == "and":
            for part in item[1:]:
                self._effect(part)
        elif head == "not":
            self._negated(item)
        elif head == "increase":
            if not self.fragment.uses_total_cost or ":action-costs" not in self.fragment.requirements:
                raise self.fail("increase needs :action-costs and the total-cost function")
            if len(item) != 3 or item[1] != [TOTAL_COST] or not _is_cost(item[2]):
                raise self.fail(f"only (increase (total-cost) <non-negative integer>) is allowed, got {render(item)}")
        else:
            self._atom(item)


def _is_cost(value: SExpr) -> bool:
    return isinstance(value, str) and value.isdigit()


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
    lines.append("  (:predicates")
    for predicate, signature in sorted(predicates.items()):
        arguments = " ".join(f"?a{index} - {kind}" for index, kind in enumerate(signature))
        lines.append(f"    ({predicate}{' ' + arguments if arguments else ''})")
    lines.append("  )")
    if uses_total_cost:
        lines.append(f"  (:functions ({TOTAL_COST}) - number)")
    for fragment in fragments:
        for action in fragment.actions:
            assert isinstance(action.expression, list)
            head, body = action.expression[:2], action.expression[2:]
            lines.append(f"  ;; {action.name}: {fragment.owner.label}" + ("" if action.binding else " (symbolic)"))
            lines.append(f"  {render(head)[:-1]}")
            lines += [f"    {render(keyword)} {render(value)}" for keyword, value in zip(body[::2], body[1::2], strict=True)]
            lines.append("  )")
    lines.append(")")
    return "\n".join(lines) + "\n"
