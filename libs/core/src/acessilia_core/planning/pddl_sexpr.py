"""A minimal S-expression reader for curated PDDL text (#640, ADR-0038).

It reads just enough PDDL to check the names and types of a domain fragment's
actions. Full PDDL semantics are checked by the Fast Downward translator in
CI; this module never translates tool schemas into PDDL.

Expressions are immutable: an atom is a lower-cased ``str`` and a list is a
``tuple``, so a parsed action cannot change after it was checked.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

SExpr = str | tuple["SExpr", ...]


class PddlSyntaxError(ValueError):
    """Unbalanced or malformed PDDL text, with the offending position."""

    def __init__(self, message: str, line: int, column: int) -> None:
        super().__init__(f"{message} (line {line}, column {column})")
        self.line = line
        self.column = column


def _tokens(text: str) -> Iterator[tuple[str, int, int]]:
    line, column, index = 1, 1, 0
    while index < len(text):
        char = text[index]
        if char == ";":
            while index < len(text) and text[index] != "\n":
                index += 1
            continue
        if char == "\n":
            line, column, index = line + 1, 1, index + 1
            continue
        if char.isspace():
            column, index = column + 1, index + 1
            continue
        if char in "()":
            yield char, line, column
            column, index = column + 1, index + 1
            continue
        start, start_column = index, column
        while index < len(text) and not text[index].isspace() and text[index] not in "();":
            index += 1
        column += index - start
        # PDDL names are case-insensitive; the reader keeps one spelling.
        yield text[start:index].lower(), line, start_column


def parse(text: str) -> tuple[SExpr, ...]:
    """The top-level expressions of ``text``; atoms are lower-cased."""
    stack: list[list[SExpr]] = [[]]
    opened: list[tuple[int, int]] = []
    for token, line, column in _tokens(text):
        if token == "(":
            stack.append([])
            opened.append((line, column))
        elif token == ")":
            if len(stack) == 1:
                raise PddlSyntaxError("unexpected ')'", line, column)
            closed = tuple(stack.pop())
            opened.pop()
            stack[-1].append(closed)
        else:
            stack[-1].append(token)
    if opened:
        line, column = opened[-1]
        raise PddlSyntaxError("unclosed '('", line, column)
    return tuple(stack[0])


def parse_one(text: str) -> SExpr:
    """The single expression ``text`` holds."""
    expressions = parse(text)
    if len(expressions) != 1:
        raise PddlSyntaxError(f"expected one expression, found {len(expressions)}", 1, 1)
    return expressions[0]


def typed_list(items: Sequence[SExpr], default: str = "object") -> list[tuple[str, str]]:
    """``?a ?b - t ?c - u`` as ``[(?a, t), (?b, t), (?c, u)]``, duplicates kept."""
    result: list[tuple[str, str]] = []
    pending: list[str] = []
    index = 0
    while index < len(items):
        item = items[index]
        if not isinstance(item, str):
            raise ValueError(f"expected a name in a typed list, found {render(item)}")
        if item == "-":
            kind = items[index + 1] if index + 1 < len(items) else None
            if not isinstance(kind, str) or kind == "-" or not pending:
                raise ValueError("a '-' in a typed list needs names before it and one type after it")
            result.extend((name, kind) for name in pending)
            pending = []
            index += 2
            continue
        pending.append(item)
        index += 1
    result.extend((name, default) for name in pending)
    return result


def render(expression: SExpr) -> str:
    """``expression`` as compact PDDL text."""
    if isinstance(expression, str):
        return expression
    return "(" + " ".join(render(item) for item in expression) + ")"
