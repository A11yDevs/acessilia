"""Reads and simulates the causal profile's PDDL, apart from the search (#934 PR 3a).

The independent validator of a causal plan (ADR-0037) reads the composed
domain and the problem from their text, not from the objects that composed
or compiled them, and applies each action as PDDL defines it. It covers
exactly what ``planning/domain-fragment@1`` admits (ADR-0038): typed STRIPS
with negative preconditions, equality of parameters and ``total-cost``
increases. Any other construction is rejected, never guessed: this is not a
general PDDL validator, and the internal planner gains no PDDL semantics.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from acessilia_core.planning.pddl_sexpr import SExpr, parse_one, render, typed_list

SUPPORTED_REQUIREMENTS = frozenset(
    {":strips", ":typing", ":negative-preconditions", ":equality", ":action-costs"}
)
TOTAL_COST = "total-cost"

#: A ground atom: the predicate and its object symbols.
Atom = tuple[str, ...]


class CausalPddlError(ValueError):
    """Text outside the supported subset, or a plan the semantics reject."""


@dataclass(frozen=True)
class CausalAction:
    name: str
    #: ``(?variable, type)`` in declaration order.
    parameters: tuple[tuple[str, str], ...]
    precondition: SExpr
    effect: SExpr
    cost: int


@dataclass(frozen=True)
class CausalDomain:
    name: str
    #: Type -> parent type; ``object`` is the root.
    types: Mapping[str, str]
    predicates: Mapping[str, int]
    actions: Mapping[str, CausalAction]

    def is_a(self, kind: str, expected: str) -> bool:
        while kind != expected:
            if kind == "object" or kind not in self.types:
                return False
            kind = self.types[kind]
        return True


@dataclass(frozen=True)
class CausalTask:
    name: str
    #: Object symbol -> type.
    objects: Mapping[str, str]
    init: frozenset[Atom]
    goal: SExpr


def _sections(expression: SExpr, head: str) -> tuple[str, list[tuple[SExpr, ...]]]:
    if not (isinstance(expression, tuple) and len(expression) >= 2 and expression[0] == "define"):
        raise CausalPddlError(f"expected (define ({head} ...) ...)")
    named = expression[1]
    if not (isinstance(named, tuple) and len(named) == 2 and named[0] == head and isinstance(named[1], str)):
        raise CausalPddlError(f"expected ({head} <name>), got {render(named)}")
    sections = []
    for section in expression[2:]:
        if not (isinstance(section, tuple) and section and isinstance(section[0], str)):
            raise CausalPddlError(f"malformed section {render(section)}")
        sections.append(section)
    return named[1], sections


def _names(items: Sequence[SExpr]) -> list[str]:
    if not all(isinstance(item, str) for item in items):
        raise CausalPddlError(f"expected names, got {render(tuple(items))}")
    return [str(item) for item in items]


def read_domain(text: str) -> CausalDomain:
    """The domain ``text`` defines, if it stays inside the supported subset."""
    name, sections = _sections(parse_one(text), "domain")
    types: dict[str, str] = {}
    predicates: dict[str, int] = {}
    raw_actions: list[tuple[SExpr, ...]] = []
    for section in sections:
        keyword, body = section[0], section[1:]
        if keyword == ":action":
            raw_actions.append(section)
        elif keyword == ":types":
            types.update(typed_list(body))
        elif keyword == ":predicates":
            predicates.update(_read_predicates(body))
        else:
            _check_domain_section(section)
    types.pop("object", None)
    domain = CausalDomain(name, types, predicates, {})
    actions = {action.name: action for action in (_read_action(domain, raw) for raw in raw_actions)}
    if len(actions) != len(raw_actions):
        raise CausalPddlError("an action is declared twice")
    return CausalDomain(name, types, predicates, actions)


def _read_predicates(body: Sequence[SExpr]) -> dict[str, int]:
    predicates: dict[str, int] = {}
    for predicate in body:
        if _head(predicate) is None:
            raise CausalPddlError(f"malformed predicate {render(predicate)}")
        assert isinstance(predicate, tuple)
        predicates[str(predicate[0])] = len(typed_list(predicate[1:]))
    return predicates


def _check_domain_section(section: tuple[SExpr, ...]) -> None:
    keyword, body = section[0], section[1:]
    if keyword == ":requirements":
        unsupported = set(_names(body)) - SUPPORTED_REQUIREMENTS
        if unsupported:
            raise CausalPddlError(f"unsupported requirements {sorted(unsupported)}")
    elif keyword == ":functions":
        if body != ((TOTAL_COST,), "-", "number"):
            raise CausalPddlError(f"only (:functions ({TOTAL_COST}) - number) is supported, got {render(section)}")
    else:
        raise CausalPddlError(f"unsupported domain section {keyword}")


def _head(item: SExpr) -> str | None:
    """The first name of a non-empty list, or ``None``."""
    return item[0] if isinstance(item, tuple) and item and isinstance(item[0], str) else None


def _read_action(domain: CausalDomain, raw: tuple[SExpr, ...]) -> CausalAction:
    if len(raw) < 2 or not isinstance(raw[1], str) or len(raw[2:]) % 2:
        raise CausalPddlError(f"malformed action {render(raw)[:120]}")
    name, body = raw[1], dict(zip(raw[2::2], raw[3::2], strict=True))
    if set(body) - {":parameters", ":precondition", ":effect"}:
        raise CausalPddlError(f"unsupported part of action {name}: {sorted(set(body))}")
    parameters = body.get(":parameters", ())
    if not isinstance(parameters, tuple):
        raise CausalPddlError(f"malformed parameters of {name}")
    declared = tuple(typed_list(parameters))
    for variable, kind in declared:
        if not variable.startswith("?") or not (kind == "object" or kind in domain.types):
            raise CausalPddlError(f"bad parameter {variable} - {kind} in {name}")
    precondition, effect = body.get(":precondition", ("and",)), body.get(":effect", ("and",))
    variables = {variable for variable, _ in declared}
    _check_condition(domain, precondition, variables)
    cost = _check_effect(domain, effect, variables)
    return CausalAction(name, declared, precondition, effect, cost)


def _check_atom(domain: CausalDomain, item: SExpr, variables: set[str]) -> None:
    if not (isinstance(item, tuple) and item and isinstance(item[0], str)):
        raise CausalPddlError(f"malformed atom {render(item)}")
    if domain.predicates.get(item[0]) != len(item) - 1:
        raise CausalPddlError(f"undeclared predicate or wrong arity: {render(item)}")
    for argument in item[1:]:
        if not isinstance(argument, str) or (argument.startswith("?") and argument not in variables):
            raise CausalPddlError(f"unknown argument in {render(item)}")


def _check_condition(domain: CausalDomain, item: SExpr, variables: set[str]) -> None:
    head = _head(item)
    assert isinstance(item, tuple) or head is None
    if head == "and":
        for part in item[1:]:
            _check_condition(domain, part, variables)
    elif head == "not" and len(item) == 2:
        _check_condition(domain, item[1], variables)
    elif head == "=":
        if len(item) != 3 or not all(isinstance(arg, str) for arg in item[1:]):
            raise CausalPddlError(f"malformed equality {render(item)}")
    else:
        _check_atom(domain, item, variables)


def _check_effect(domain: CausalDomain, item: SExpr, variables: set[str]) -> int:
    """The cost the effect adds, after checking its form."""
    head = _head(item)
    assert isinstance(item, tuple) or head is None
    if head == "and":
        return sum(_check_effect(domain, part, variables) for part in item[1:])
    if head == "not" and len(item) == 2:
        _check_atom(domain, item[1], variables)
        return 0
    if head == "increase":
        cost = item[2] if len(item) == 3 else None
        if item[1:2] != ((TOTAL_COST,),) or not isinstance(cost, str) or not cost.isdigit():
            raise CausalPddlError(f"only (increase ({TOTAL_COST}) <integer>) is supported, got {render(item)}")
        return int(cost)
    _check_atom(domain, item, variables)
    return 0


def read_problem(text: str, domain: CausalDomain) -> CausalTask:
    """The task ``text`` states for ``domain``, if it stays inside the supported subset."""
    name, sections = _sections(parse_one(text), "problem")
    objects: dict[str, str] = {}
    init: set[Atom] = set()
    goal: SExpr = ("and",)
    for section in sections:
        keyword, body = section[0], section[1:]
        if keyword == ":objects":
            objects.update(_read_objects(domain, body))
        elif keyword == ":init":
            init |= _read_init(domain, body)
        elif keyword == ":goal" and len(body) == 1:
            goal = body[0]
            _check_condition(domain, goal, set())
        else:
            _check_problem_section(domain, section)
    for atom in init:
        if any(symbol not in objects for symbol in atom[1:]):
            raise CausalPddlError(f"initial fact on an undeclared object: {render(atom)}")
    return CausalTask(name, objects, frozenset(init), goal)


def _read_objects(domain: CausalDomain, body: Sequence[SExpr]) -> dict[str, str]:
    objects = dict(typed_list(body))
    for symbol, kind in objects.items():
        if kind != "object" and kind not in domain.types:
            raise CausalPddlError(f"object {symbol} of unknown type {kind}")
    return objects


def _check_problem_section(domain: CausalDomain, section: tuple[SExpr, ...]) -> None:
    keyword, body = section[0], section[1:]
    if keyword == ":domain":
        if body != (domain.name,):
            raise CausalPddlError(f"the problem is for domain {render(body)}, not {domain.name}")
    elif keyword == ":metric":
        if body != ("minimize", (TOTAL_COST,)):
            raise CausalPddlError(f"only (:metric minimize ({TOTAL_COST})) is supported, got {render(section)}")
    else:
        raise CausalPddlError(f"unsupported problem section {keyword}")


def _read_init(domain: CausalDomain, body: Sequence[SExpr]) -> set[Atom]:
    atoms: set[Atom] = set()
    for fact in body:
        if fact == ("=", (TOTAL_COST,), "0"):
            continue
        _check_atom(domain, fact, set())
        assert isinstance(fact, tuple)
        if any(isinstance(argument, str) and argument.startswith("?") for argument in fact):
            raise CausalPddlError(f"an initial fact must be ground: {render(fact)}")
        atoms.add(tuple(str(part) for part in fact))
    return atoms


def _ground(atom: SExpr, binding: Mapping[str, str]) -> Atom:
    assert isinstance(atom, tuple)
    return tuple(binding.get(str(part), str(part)) for part in atom)


def holds(condition: SExpr, binding: Mapping[str, str], state: frozenset[Atom] | set[Atom]) -> bool:
    """Whether ``condition``, with ``binding``'s variables, holds in ``state``."""
    assert isinstance(condition, tuple) and condition
    head = condition[0]
    if head == "and":
        return all(holds(part, binding, state) for part in condition[1:])
    if head == "not":
        return not holds(condition[1], binding, state)
    if head == "=":
        left, right = (binding.get(str(arg), str(arg)) for arg in condition[1:])
        return left == right
    return _ground(condition, binding) in state


def apply(effect: SExpr, binding: Mapping[str, str], state: frozenset[Atom]) -> frozenset[Atom]:
    """``state`` after ``effect``: deletions first, then additions (PDDL semantics)."""
    deleted: set[Atom] = set()
    added: set[Atom] = set()

    def collect(item: SExpr) -> None:
        assert isinstance(item, tuple) and item
        if item[0] == "and":
            for part in item[1:]:
                collect(part)
        elif item[0] == "not":
            deleted.add(_ground(item[1], binding))
        elif item[0] != "increase":
            added.add(_ground(item, binding))

    collect(effect)
    return frozenset((state - deleted) | added)
