"""Code re-flow for OCR-flattened source code.

Ported from backend/tools/code_tools.py (behavior-preserving).
"""
from __future__ import annotations

import re

#: More passes than a block needs: the second one settles every case seen.
_MAX_PASSES = 4


def normalize_code_text(text: str) -> str:
    """Normalize a code block's text, idempotently.

    One pass decides whether the code looks flattened before the cleanup
    drops a leading or trailing line break, so a second pass could re-flow
    what the first left on one line (``"public class A { int x; }\n"``).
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
    # Docling usually returns linearized code with TABs between tokens.
    normalized = re.sub(r"\t+", " ", normalized)

    if _looks_flattened(normalized):
        normalized = _reflow_flat_code(normalized)

    return _cleanup_lines(normalized)


def _looks_flattened(text: str) -> bool:
    single_line = "\n" not in text
    long_line = max((len(line) for line in text.splitlines() or [text]), default=0) > 140
    javaish = any(token in text for token in (" class ", "public ", "private ", " if ", " else "))
    has_code_marks = any(token in text for token in ("{", "}", ";", "("))
    return (single_line or long_line) and javaish and has_code_marks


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
    cleaned_lines: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            if cleaned_lines and cleaned_lines[-1] != "":
                cleaned_lines.append("")
            continue
        # Preserves the leading indentation but normalizes the internal spacing.
        match = re.match(r"^\s*", line)
        leading = match.group(0) if match else ""
        body = line[len(leading):]
        body = re.sub(r"\s+", " ", body).strip()
        cleaned_lines.append(f"{leading}{body}".rstrip())

    while cleaned_lines and cleaned_lines[-1] == "":
        cleaned_lines.pop()
    return "\n".join(cleaned_lines)
