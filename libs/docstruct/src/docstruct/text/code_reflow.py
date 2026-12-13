"""Code re-flow for OCR-flattened source code.

Ported from backend/tools/code_tools.py, then made conservative (#998): a
block that already carries line structure is delivered as it came, because
its whitespace may be significant. Only a block flattened beyond doubt is
re-flowed, and the re-flow keeps string literals and comments verbatim.
"""
from __future__ import annotations

import re
from collections.abc import Iterator

#: More passes than a block needs: the second one settles every case seen.
_MAX_PASSES = 4

#: Inline whitespace the re-flow collapses to one separator outside literals
#: and comments.
_INLINE_SPACE = " \t"

# Match protected spans before looking for structure. Unclosed literals and
# comments consume the remaining text rather than exposing their punctuation.
_PROTECTED = re.compile(
    r'"""(?:\\[\s\S]|(?!""")[^\\])*(?:"""|\Z)'
    r"|'''(?:\\[\s\S]|(?!''')[^\\])*(?:'''|\Z)"
    r'|"(?:\\[\s\S]|[^"\\])*(?:"|\Z)'
    r"|'(?:\\[\s\S]|[^'\\])*(?:'|\Z)"
    r"|/\*[\s\S]*?(?:\*/|\Z)|//[^\n]*|\#[^\n]*"
)
_JAVA_DECLARATION = re.compile(
    r"\b(?:class|interface|enum)\s+[\w$]+\s*(?:\{|(?:extends|implements)\b)"
    r"|\b(?:public|private|protected)\s+(?:(?:static|final|abstract|synchronized)\s+)*"
    r"[\w$<>\[\]]+\s+[\w$]+\s*\([^{};]*\)\s*\{"
)


def _lexical_parts(text: str) -> Iterator[tuple[str, bool]]:
    """Code separators may change; literals and comments are opaque spans."""
    end = 0
    for match in _PROTECTED.finditer(text):
        yield text[end:match.start()], True
        yield match.group(), False
        end = match.end()
    yield text[end:], True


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
    return _reflow_flat_code(normalized)


def _looks_flattened(text: str) -> bool:
    """Whether the text is a wall of Java-like code, not structured source.

    The evidence has to be strong (#998). The text must look like one line, or
    like a wall whose lines average more than 120 characters; it must carry
    a Java-like declaration; and it must have braces and a semicolon in code
    context, not inside literals or comments. One long line in structured source --
    a Python ``if`` with a long condition, say -- is not a flattened block, and
    re-flowing it would drop every indentation.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return False
    code = "".join(part if is_code else " " for part, is_code in _lexical_parts(text))
    javaish = _JAVA_DECLARATION.search(code) is not None
    has_code_marks = "{" in code and "}" in code and ";" in code
    wall = len(lines) == 1 or sum(len(line) for line in lines) / len(lines) > 120
    return wall and javaish and has_code_marks


class _ReflowState:
    """One pass over flattened code, rebuilt line by line.

    The state tracks the brace and parenthesis depth that drive the
    indentation. The lexer passes protected spans verbatim: the spacing inside a
    literal or a comment is content, and the marks inside them (``{``,
    ``;``) are not structure (#998).
    """

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.buffer: list[str] = []
        self.brace_depth = 0
        self.paren_depth = 0
        self.pending_space = False

    def emit(self) -> None:
        content = "".join(self.buffer)
        if content:
            self.lines.append((" " * (self.brace_depth * 4)) + content)
        self.buffer.clear()
        self.pending_space = False

    def append(self, text: str) -> None:
        if self.pending_space:
            self.buffer.append(" ")
            self.pending_space = False
        self.buffer.append(text)

    def _code(self, ch: str) -> None:
        if ch in _INLINE_SPACE:
            self.pending_space = bool(self.buffer)
        elif ch == "(":
            self.paren_depth += 1
            self.append(ch)
        elif ch == ")":
            self.paren_depth = max(0, self.paren_depth - 1)
            self.append(ch)
        elif ch == "{":
            self.append(ch)
            self.emit()
            self.brace_depth += 1
        elif ch == "}":
            self.emit()
            self.brace_depth = max(0, self.brace_depth - 1)
            self.lines.append((" " * (self.brace_depth * 4)) + "}")
        elif ch == ";" and self.paren_depth == 0:
            self.append(ch)
            self.emit()
        elif ch == "\n":
            self.emit()
        else:
            self.append(ch)


def _reflow_flat_code(text: str) -> str:
    state = _ReflowState()
    for part, is_code in _lexical_parts(text):
        if is_code:
            for ch in part:
                state._code(ch)
        else:
            state.append(part)
    state.emit()

    return "\n".join(state.lines)
