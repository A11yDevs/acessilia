"""Reads and simulates the causal profile's PDDL, apart from the search (#934 PR 3a).

The independent validator of a causal plan (ADR-0037) reads the composed
domain and the problem from their text, not from the objects that composed
or compiled them, and applies each action as PDDL defines it.

Trust boundary: the reader accepts the subset of ``planning/domain-fragment@1``
(ADR-0038) that a validated composition emits, and the problem form that
``compile_formula_problem`` emits, and checks their invariants again:

- domain: one ``:requirements`` within ``:strips :typing
  :negative-preconditions :equality :action-costs``; at most one ``:types``,
  ``:predicates`` and ``:functions`` (``total-cost`` only); a type hierarchy
  rooted at ``object`` with declared parents and no cycle; typed predicate
  signatures; actions with unique typed parameters and an ``:effect``. Their
  conditions hold ``and``, atoms over parameters, ``not`` of an atom (with
  ``:negative-preconditions``) and ``=`` / ``not =`` between parameters (with
  ``:equality``); their effects ``and``, atoms, ``not`` of an atom and
  ``(increase (total-cost) <integer>)`` (with ``:action-costs``);
- problem: exactly one ``:domain``, ``:objects``, ``:init``, ``:goal`` and
  ``:metric minimize (total-cost)``; typed objects; ground initial atoms over
  declared objects, plus ``(= (total-cost) 0)``; a goal that is a conjunction
  of ground positive atoms over declared objects.

Any other construction, and any malformed text, raises :class:`CausalPddlError`.
It is not a general PDDL validator, and the internal planner gains no PDDL
semantics.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TypeVar

from acessilia_core.planning.pddl_sexpr import SExpr, parse_one, render, typed_list

SUPPORTED_REQUIREMENTS = frozenset(
    {":strips", ":typing", ":negative-preconditions", ":equality", ":action-costs"}
)
TOTAL_COST = "total-cost"
ROOT_TYPE = "object"
_ACTION_SECTIONS = frozenset({":parameters", ":precondition", ":effect"})
_PROBLEM_SECTIONS = (":domain", ":objects", ":init", ":goal", ":metric")

#: A ground atom: the predicate and its object symbols.
Atom = tuple[str, ...]
_T = TypeVar("_T")


class CausalPddlError(ValueError):
    """Text outside the supported subset, or malformed text."""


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
    requirements: frozenset[str]
    #: Type -> parent type; ``object`` is the root.
    types: Mapping[str, str]
    #: Predicate -> the types of its arguments.
    predicates: Mapping[str, tuple[str, ...]]
    uses_total_cost: bool
    actions: Mapping[str, CausalAction]

    def is_a(self, kind: str, expected: str) -> bool:
        seen: set[str] = set()
        while kind != expected:
            if kind == ROOT_TYPE or kind not in self.types or kind in seen:
                return False
            seen.add(kind)
            kind = self.types[kind]
        return True


@dataclass(frozen=True)
class CausalTask:
    name: str
    #: Object symbol -> type.
    objects: Mapping[str, str]
    init: frozenset[Atom]
    #: The ground atoms the goal requires.
    goal: frozenset[Atom]


def _guarded(read: Callable[[], _T]) -> _T:
    """``read()``, with malformed text (syntax, typed lists) as :class:`CausalPddlError`."""
    try:
        return read()
    except CausalPddlError:
        raise
    except ValueError as exc:
        raise CausalPddlError(str(exc)) from exc


def _head(item: SExpr) -> str | None:
    """The first name of a non-empty list, or ``None``."""
    return item[0] if isinstance(item, tuple) and item and isinstance(item[0], str) else None


def _define(text: str, head: str) -> tuple[str, list[tuple[SExpr, ...]]]:
    expression = parse_one(text)
    if _head(expression) != "define" or not isinstance(expression, tuple) or len(expression) < 2:
        raise CausalPddlError(f"expected (define ({head} ...) ...)")
    named = expression[1]
    if not (isinstance(named, tuple) and len(named) == 2 and named[0] == head and isinstance(named[1], str)):
        raise CausalPddlError(f"expected ({head} <name>), got {render(named)}")
    sections: list[tuple[SExpr, ...]] = []
    for section in expression[2:]:
        if _head(section) is None:
            raise CausalPddlError(f"malformed section {render(section)}")
        assert isinstance(section, tuple)
        sections.append(section)
    return named[1], sections


def _names(items: Sequence[SExpr]) -> list[str]:
    if not all(isinstance(item, str) for item in items):
        raise CausalPddlError(f"expected names, got {render(tuple(items))}")
    return [str(item) for item in items]


def _unique(pairs: Sequence[tuple[str, str]], what: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for name, kind in pairs:
        if name in result:
            raise CausalPddlError(f"{what} {name} is declared twice")
        result[name] = kind
    return result


# --- the domain -------------------------------------------------------------------


def read_domain(text: str) -> CausalDomain:
    """The domain ``text`` defines, if it stays inside the supported subset."""
    return _guarded(lambda: _read_domain(text))


def _read_domain(text: str) -> CausalDomain:
    name, sections = _define(text, "domain")
    single: dict[str, tuple[SExpr, ...]] = {}
    raw_actions: list[tuple[SExpr, ...]] = []
    for section in sections:
        keyword = str(section[0])
        if keyword == ":action":
            raw_actions.append(section[1:])
        elif keyword not in {":requirements", ":types", ":predicates", ":functions"} or keyword in single:
            raise CausalPddlError(f"unsupported or repeated domain section {keyword}")
        else:
            single[keyword] = section[1:]
    if ":requirements" not in single:
        raise CausalPddlError("the domain declares no :requirements")
    requirements = frozenset(_names(single[":requirements"]))
    if requirements - SUPPORTED_REQUIREMENTS:
        raise CausalPddlError(f"unsupported requirements {sorted(requirements - SUPPORTED_REQUIREMENTS)}")
    types = _read_types(single.get(":types", ()))
    domain = CausalDomain(
        name, requirements, types, _read_predicates(single.get(":predicates", ()), types),
        _read_functions(single.get(":functions"), requirements), {},
    )
    actions: dict[str, CausalAction] = {}
    for raw in raw_actions:
        action = _read_action(domain, raw)
        if action.name in actions:
            raise CausalPddlError(f"action {action.name} is declared twice")
        actions[action.name] = action
    return CausalDomain(name, requirements, types, domain.predicates, domain.uses_total_cost, actions)


def _read_types(body: Sequence[SExpr]) -> dict[str, str]:
    types = _unique(typed_list(body), "type")
    types.pop(ROOT_TYPE, None)
    for child, parent in types.items():
        if parent != ROOT_TYPE and parent not in types:
            raise CausalPddlError(f"type {child} has undeclared parent {parent}")
        seen = {child}
        while parent != ROOT_TYPE:
            if parent in seen:
                raise CausalPddlError(f"the type hierarchy has a cycle through {child}")
            seen.add(parent)
            parent = types[parent]
    return types


def _declared(kind: str, types: Mapping[str, str]) -> bool:
    return kind == ROOT_TYPE or kind in types


def _read_predicates(body: Sequence[SExpr], types: Mapping[str, str]) -> dict[str, tuple[str, ...]]:
    predicates: dict[str, tuple[str, ...]] = {}
    for predicate in body:
        name = _head(predicate)
        if name is None or name in predicates:
            raise CausalPddlError(f"malformed or repeated predicate {render(predicate)}")
        assert isinstance(predicate, tuple)
        signature = tuple(kind for _, kind in typed_list(predicate[1:]))
        if not all(_declared(kind, types) for kind in signature):
            raise CausalPddlError(f"predicate {name} has an undeclared type")
        predicates[name] = signature
    return predicates


def _read_functions(body: Sequence[SExpr] | None, requirements: frozenset[str]) -> bool:
    if body is None:
        return False
    if tuple(body) != ((TOTAL_COST,), "-", "number") or ":action-costs" not in requirements:
        raise CausalPddlError(f"only (:functions ({TOTAL_COST}) - number) with :action-costs is supported")
    return True


def _read_action(domain: CausalDomain, raw: tuple[SExpr, ...]) -> CausalAction:
    if not raw or not isinstance(raw[0], str) or len(raw[1:]) % 2:
        raise CausalPddlError(f"malformed action {render(raw)[:120]}")
    name, body = raw[0], raw[1:]
    sections: dict[str, SExpr] = {}
    for keyword, value in zip(body[::2], body[1::2], strict=True):
        if keyword not in _ACTION_SECTIONS or keyword in sections:
            raise CausalPddlError(f"action {name}: unexpected or repeated section {render(keyword)}")
        sections[str(keyword)] = value
    if ":effect" not in sections:
        raise CausalPddlError(f"action {name}: missing :effect")
    parameters = sections.get(":parameters", ())
    if not isinstance(parameters, tuple):
        raise CausalPddlError(f"action {name}: :parameters must be a list")
    declared = _unique(typed_list(parameters), f"action {name}: parameter")
    for variable, kind in declared.items():
        if not variable.startswith("?") or len(variable) < 2 or not _declared(kind, domain.types):
            raise CausalPddlError(f"action {name}: bad parameter {variable} - {kind}")
    checker = _Checker(domain, declared, f"action {name}")
    precondition = sections.get(":precondition", ("and",))
    checker.condition(precondition)
    cost = checker.effect(sections[":effect"])
    return CausalAction(name, tuple(declared.items()), precondition, sections[":effect"], cost)


class _Checker:
    """Atoms, conditions and effects against the domain, with ``kinds`` as the names in scope."""

    def __init__(self, domain: CausalDomain, kinds: Mapping[str, str], where: str) -> None:
        self.domain, self.kinds, self.where = domain, kinds, where

    def fail(self, message: str) -> CausalPddlError:
        return CausalPddlError(f"{self.where}: {message}")

    def atom(self, item: SExpr) -> None:
        name = _head(item)
        signature = self.domain.predicates.get(name or "")
        if signature is None or not isinstance(item, tuple):
            raise self.fail(f"unknown predicate in {render(item)}")
        if len(item) - 1 != len(signature):
            raise self.fail(f"{name} takes {len(signature)} arguments, got {render(item)}")
        for argument, expected in zip(item[1:], signature, strict=True):
            kind = self.kinds.get(argument) if isinstance(argument, str) else None
            if kind is None:
                raise self.fail(f"{render(argument)} in {render(item)} is not declared")
            if not self.domain.is_a(kind, expected):
                raise self.fail(f"{argument} is {kind}, but {name} expects {expected}")

    def _require(self, requirement: str, construct: str) -> None:
        if requirement not in self.domain.requirements:
            raise self.fail(f"{construct} needs {requirement}")

    def _equality(self, item: SExpr) -> None:
        self._require(":equality", "=")
        assert isinstance(item, tuple)
        if len(item) != 3 or not all(
            isinstance(arg, str) and arg.startswith("?") and arg in self.kinds for arg in item[1:]
        ):
            raise self.fail(f"= compares two declared parameters, got {render(item)}")

    def condition(self, item: SExpr) -> None:
        head = _head(item)
        assert isinstance(item, tuple) or head is None
        if head == "and":
            for part in item[1:]:
                self.condition(part)
        elif head == "=":
            self._equality(item)
        elif head == "not" and len(item) == 2:
            if _head(item[1]) == "=":
                self._equality(item[1])
            else:
                self._require(":negative-preconditions", "a negative precondition")
                self.atom(item[1])
        else:
            self.atom(item)

    def effect(self, item: SExpr) -> int:
        """The cost the effect adds, after checking its form."""
        head = _head(item)
        assert isinstance(item, tuple) or head is None
        if head == "and":
            return sum(self.effect(part) for part in item[1:])
        if head == "not" and len(item) == 2:
            self.atom(item[1])
            return 0
        if head == "increase":
            cost = item[2] if len(item) == 3 else None
            if (not self.domain.uses_total_cost or item[1:2] != ((TOTAL_COST,),)
                    or not isinstance(cost, str) or not cost.isdigit()):
                raise self.fail(f"only (increase ({TOTAL_COST}) <integer>) is supported, got {render(item)}")
            return int(cost)
        self.atom(item)
        return 0


# --- the problem --------------------------------------------------------------------


def read_problem(text: str, domain: CausalDomain) -> CausalTask:
    """The task ``text`` states for ``domain``, if it has the form the compiler emits."""
    return _guarded(lambda: _read_problem(text, domain))


def _read_problem(text: str, domain: CausalDomain) -> CausalTask:
    name, sections = _define(text, "problem")
    found: dict[str, tuple[SExpr, ...]] = {}
    for section in sections:
        keyword = str(section[0])
        if keyword not in _PROBLEM_SECTIONS or keyword in found:
            raise CausalPddlError(f"unsupported or repeated problem section {keyword}")
        found[keyword] = section[1:]
    missing = [keyword for keyword in _PROBLEM_SECTIONS if keyword not in found]
    if missing:
        raise CausalPddlError(f"the problem has no {', '.join(missing)}")
    if found[":domain"] != (domain.name,):
        raise CausalPddlError(f"the problem is for domain {render(found[':domain'])}, not {domain.name}")
    if found[":metric"] != ("minimize", (TOTAL_COST,)):
        raise CausalPddlError(f"only (:metric minimize ({TOTAL_COST})) is supported")
    objects = _unique(typed_list(found[":objects"]), "object")
    for symbol, kind in objects.items():
        if symbol.startswith("?") or not _declared(kind, domain.types):
            raise CausalPddlError(f"bad object {symbol} - {kind}")
    checker = _Checker(domain, objects, "problem")
    init = _ground_atoms(checker, (fact for fact in found[":init"] if fact != ("=", (TOTAL_COST,), "0")))
    goal = found[":goal"]
    if len(goal) != 1:
        raise CausalPddlError("the problem states one goal")
    parts = goal[0][1:] if _head(goal[0]) == "and" else (goal[0],)
    assert isinstance(parts, tuple)
    return CausalTask(name, objects, frozenset(init), frozenset(_ground_atoms(checker, parts)))


def _ground_atoms(checker: _Checker, facts: Iterable[SExpr]) -> set[Atom]:
    """Positive atoms over declared objects (``checker``'s scope); anything else is refused."""
    atoms: set[Atom] = set()
    for fact in facts:
        if _head(fact) in {"and", "not", "=", "increase"}:
            raise checker.fail(f"only ground positive atoms are supported, got {render(fact)}")
        checker.atom(fact)
        assert isinstance(fact, tuple)
        atoms.add(tuple(str(part) for part in fact))
    return atoms


# --- semantics ----------------------------------------------------------------------


def _ground(atom: SExpr, binding: Mapping[str, str]) -> Atom:
    assert isinstance(atom, tuple)
    return tuple(binding.get(str(part), str(part)) for part in atom)


def holds(condition: SExpr, binding: Mapping[str, str], state: frozenset[Atom] | set[Atom]) -> bool:
    """Whether an action's ``condition``, with ``binding``'s variables, holds in ``state``."""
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


def effects(effect: SExpr, binding: Mapping[str, str]) -> tuple[frozenset[Atom], frozenset[Atom]]:
    """The atoms ``effect`` adds and deletes, with ``binding``'s variables."""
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
    return frozenset(added), frozenset(deleted)


def apply(effect: SExpr, binding: Mapping[str, str], state: frozenset[Atom]) -> frozenset[Atom]:
    """``state`` after ``effect``: deletions first, then additions (PDDL semantics)."""
    added, deleted = effects(effect, binding)
    return (state - deleted) | added
