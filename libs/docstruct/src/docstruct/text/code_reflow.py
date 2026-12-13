"""Code re-flow for OCR-flattened source code.

Ported from backend/tools/code_tools.py. Since #998 the normalization is
conservative: it repairs only OCR damage -- carriage returns and a block
flattened onto one line -- and delivers everything else as extracted, so
leading indentation, TABs, blank lines, alignment and the text of a string
literal or a comment all read as the source.
"""
from __future__ import annotations

import re

#: More passes than a block needs: the second one settles every case seen.
_MAX_PASSES = 4

#: Java-like tokens of a flattened block; the re-flow heuristic reads them.
_JAVAISH_TOKENS = (" class ", "public ", "private ", " if ", " else ")

_TABS = re.compile(r"\t+")
_COMMENT = re.compile(r"#|//")


def normalize_code_text(text: str) -> str:
    """Normalize a code block's text, idempotently and conservatively.

    Only OCR damage is repaired (#998): carriage returns become line feeds,
    and a block that looks flattened onto one line is re-flowed. Every other
    block keeps its own text -- leading indentation and TABs included, blank
    lines between content lines, the alignment of a matrix, a string
    literal's spacing, a Makefile recipe's TAB -- since the delivered code
    must read as the source.

    One pass decides whether the code looks flattened before the cleanup
    drops a leading or trailing line break, so a second pass could re-flow
    what the first left on one line (``"public class A { int x; }\\n"``).
    The pass is repeated until the text is stable, which is what the
    pipeline delivered when both the planned ``pandoc-code`` and the payload
    builder normalized a block (the Core's #993).
    """
    if not text:
        return ""
    current = text
    for _ in range(_MAX_PASSES):
        following = _normalize_once(current)
        if following == current:
            return following
        current = following
    return current


def _normalize_once(text: str) -> str:
    if not text:
        return ""

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    linearized = _tabs_as_spaces(normalized)
    if _looks_flattened(linearized):
        # A flattened block is linearized: its TABs separate tokens rather
        # than indent, so they become one space before the re-flow. Any other
        # block keeps them: in a Makefile, a TSV row or an indented Python
        # source they are the content (#998).
        normalized = _reflow_flat_code(linearized)

    return _cleanup_lines(normalized)


def _tabs_as_spaces(text: str) -> str:
    """The text with every run of TABs read as one space."""
    return _TABS.sub(" ", text)


def _looks_flattened(text: str) -> bool:
    """Whether a single-line, Java-like block is strong evidence of flattening.

    A block of several content lines is never re-flowed: a long line inside it
    is not evidence that the block lost its line breaks, and re-flowing would
    destroy the structure it still has (#998). Braces are required because
    they are what the re-flow itself splits on, so a one-line Python ``if`` or
    a statement list without braces keeps its text. A comment is left out of
    the evidence: its braces and words are prose, not code.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) > 1:
        return False
    code = _code_part(lines[0]) if lines else ""
    padded = f" {code} "
    return any(token in padded for token in _JAVAISH_TOKENS) and (
        "{" in code or "}" in code
    )


def _code_part(line: str) -> str:
    """The line up to its first comment marker.

    Read without a scanner on purpose: a marker inside a string literal cuts
    the line too early, which only makes the heuristic re-flow less -- a
    conservative miss, never a wrong re-flow.
    """
    return _COMMENT.split(line, maxsplit=1)[0]


def _reflow_flat_code(text: str) -> str:
    lines: list[str] = []
    buf: list[str] = []
    brace_depth = 0
    paren_depth = 0
    in_string = False
    quote_char = ""
    escape = False

    def emit_current() -> None:
        content = "".join(buf).strip()
        if content:
            lines.append((" " * (brace_depth * 4)) + content)
        buf.clear()

    for ch in text:
        if in_string:
            buf.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == quote_char:
                in_string = False
            continue

        if ch in {'"', "'"}:
            in_string = True
            quote_char = ch
            buf.append(ch)
            continue

        if ch == "(":
            paren_depth += 1
            buf.append(ch)
            continue
        if ch == ")":
            paren_depth = max(0, paren_depth - 1)
            buf.append(ch)
            continue

        if ch == "{":
            buf.append(ch)
            emit_current()
            brace_depth += 1
            continue

        if ch == "}":
            emit_current()
            brace_depth = max(0, brace_depth - 1)
            lines.append((" " * (brace_depth * 4)) + "}")
            continue

        if ch == ";" and paren_depth == 0:
            buf.append(ch)
            emit_current()
            continue

        if ch == "\n":
            emit_current()
            continue

        buf.append(ch)

    emit_current()

    reflowed = "\n".join(lines)
    # Frequent Java style: "} else {".
    reflowed = re.sub(r"\n(\s*)else\s*\{", r"\n\1else {", reflowed)
    return reflowed


def _cleanup_lines(text: str) -> str:
    """The block's lines, with the blank lines between them kept as they are.

    A blank line inside a block is structure -- a stanza break, a Python
    function boundary, a markdown block, a blank line of a multi-line literal
    -- so a run of them is no longer collapsed to one, nor is a line's
    indentation rewritten (#998). Only trailing spaces, which no code line
    means, are dropped; leading and trailing blank lines go too, the block's
    own boundary already delimiting them, which also makes a whitespace-only
    block empty.
    """
    cleaned_lines: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            if cleaned_lines:
                cleaned_lines.append("")
            continue
        cleaned_lines.append(line.rstrip())

    while cleaned_lines and cleaned_lines[-1] == "":
        cleaned_lines.pop()
    return "\n".join(cleaned_lines)
