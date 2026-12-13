"""Code re-flow for OCR-flattened source code.

Ported from backend/tools/code_tools.py, then made conservative (#998): a
block that already carries line structure is delivered as it came, because
its whitespace may be significant. Only a block flattened beyond doubt is
re-flowed, and the re-flow keeps string literals and comments verbatim.
"""
from __future__ import annotations

import re

#: More passes than a block needs: the second one settles every case seen.
_MAX_PASSES = 4

#: Inline whitespace the re-flow collapses to one separator outside literals
#: and comments.
_INLINE_SPACE = " \t"


def normalize_code_text(text: str) -> str:
    """Normalize a code block's text, idempotently and conservatively.

    Line endings are always canonicalized. Nothing else is touched unless the
    text is flattened beyond doubt (``_looks_flattened``): OCR output that lost
    its line breaks. A block that already carries line structure is returned as
    it came, so leading indentation, TABs, the spacing inside string literals
    and comments, blank lines and a whitespace-only block survive (#998).

    The pass repeats until the text is stable: one pass decides whether the
    code looks flattened before the re-flow changes the line breaks, so a
    second pass could re-flow what the first left on one line. That is what
    keeps the function idempotent (the Core's #993).
    """
    if not text:
        return ""
    current = _normalize_line_endings(text)
    for _ in range(_MAX_PASSES):
        following = _normalize_once(current)
        if following == current:
            return following
        current = following
    return current


def _normalize_line_endings(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _normalize_once(text: str) -> str:
    """One pass: re-flow only a block flattened beyond doubt."""
    if not text:
        return ""
    normalized = _normalize_line_endings(text)
    if not _looks_flattened(normalized):
        return normalized
    # The re-flow rebuilds each line from its tokens, so the TABs Docling
    # leaves between them are expanded here; indentation is recomputed anyway.
    return _reflow_flat_code(normalized.replace("\t", " "))


def _looks_flattened(text: str) -> bool:
    """Whether the text is a wall of Java-like code, not structured source.

    The evidence has to be strong (#998). The text must look like one line, or
    like a wall whose lines average more than 120 characters; it must carry
    Java-like tokens; and it must have paired braces and a semicolon, the marks
    the re-flow actually uses. One long line in otherwise structured source --
    a Python ``if`` with a long condition, say -- is not a flattened block, and
    re-flowing it would drop every indentation.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return False
    javaish = any(
        token in text for token in (" class ", "public ", "private ", " if ", " else ")
    )
    has_code_marks = "{" in text and "}" in text and ";" in text
    wall = len(lines) == 1 or sum(len(line) for line in lines) / len(lines) > 120
    return wall and javaish and has_code_marks


class _ReflowState:
    """One pass over flattened code, rebuilt line by line.

    The state tracks the brace and parenthesis depth that drive the
    indentation, and the lexical context -- string, line comment, block
    comment -- whose characters are appended verbatim: the spacing inside a
    literal or a comment is content, and the marks inside them (``{``,
    ``;``) are not structure (#998).
    """

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.buffer: list[str] = []
        self.brace_depth = 0
        self.paren_depth = 0
        self.in_string = False
        self.quote = ""
        self.escape = False
        self.in_line_comment = False
        self.in_block_comment = False
        self.pending_slash = False
        self.comment_prev = ""

    def emit(self) -> None:
        content = "".join(self.buffer).strip()
        if content:
            self.lines.append((" " * (self.brace_depth * 4)) + content)
        self.buffer.clear()

    def feed(self, ch: str) -> None:
        if self.in_line_comment:
            self._line_comment(ch)
        elif self.in_block_comment:
            self._block_comment(ch)
        elif self.in_string:
            self._string(ch)
        else:
            self._code(ch)

    def _line_comment(self, ch: str) -> None:
        if ch == "\n":
            self.in_line_comment = False
            self.emit()
        else:
            self.buffer.append(ch)

    def _block_comment(self, ch: str) -> None:
        self.buffer.append(ch)
        if self.comment_prev == "*" and ch == "/":
            self.in_block_comment = False
        self.comment_prev = ch

    def _string(self, ch: str) -> None:
        self.buffer.append(ch)
        if self.escape:
            self.escape = False
        elif ch == "\\":
            self.escape = True
        elif ch == self.quote:
            self.in_string = False

    def _code(self, ch: str) -> None:
        if self.pending_slash:
            self.pending_slash = False
            if self._comment_start(ch):
                return
            # A division: the slash is already in the buffer, and ``ch`` is
            # handled below like any other character.
        if ch == "/":
            self.buffer.append(ch)
            self.pending_slash = True
        elif ch in {'"', "'"}:
            self.in_string = True
            self.quote = ch
            self.buffer.append(ch)
        elif ch in _INLINE_SPACE:
            self._space()
        elif ch == "(":
            self.paren_depth += 1
            self.buffer.append(ch)
        elif ch == ")":
            self.paren_depth = max(0, self.paren_depth - 1)
            self.buffer.append(ch)
        elif ch == "{":
            self.buffer.append(ch)
            self.emit()
            self.brace_depth += 1
        elif ch == "}":
            self.emit()
            self.brace_depth = max(0, self.brace_depth - 1)
            self.lines.append((" " * (self.brace_depth * 4)) + "}")
        elif ch == ";" and self.paren_depth == 0:
            self.buffer.append(ch)
            self.emit()
        elif ch == "\n":
            self.emit()
        else:
            self.buffer.append(ch)

    def _comment_start(self, ch: str) -> bool:
        if ch == "/":
            self.in_line_comment = True
            self.buffer.append(ch)
            return True
        if ch == "*":
            self.in_block_comment = True
            self.comment_prev = ""
            self.buffer.append(ch)
            return True
        return False

    def _space(self) -> None:
        if self.buffer and self.buffer[-1] != " ":
            self.buffer.append(" ")


def _reflow_flat_code(text: str) -> str:
    state = _ReflowState()
    for ch in text:
        state.feed(ch)
    state.emit()

    reflowed = "\n".join(state.lines)
    # Frequent Java style: "} else {".
    return re.sub(r"\n(\s*)else\s*\{", r"\n\1else {", reflowed)
