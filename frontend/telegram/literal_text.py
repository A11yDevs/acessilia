"""Text from the API or the user, made safe for a message that Telegram reads as HTML."""

import html

#: Telegram refuses a longer message: 4,096 UTF-16 units, where an emoji takes two.
MESSAGE_LIMIT = 4000


def utf16_length(text: str) -> int:
    """The length of a text as Telegram counts it."""
    return len(text.encode("utf-16-le", "replace")) // 2


def literal(value: object, limit: int = 1000) -> str:
    """A value as literal text for an HTML message, cut to ``limit`` UTF-16 units.

    Telegram refuses the whole message for one stray ``<``. The cut comes before
    the escape, so it never splits an entity; Telegram counts each one as the
    character it stands for.

    Args:
        value (object): Text or exception to show; no default (required).
        limit (int): Longest text to show, the ellipsis of a cut included; none for zero or less (default: 1000).
    """
    if limit <= 0:
        return ""
    text = str(value)
    if utf16_length(text) > limit:
        units = text.encode("utf-16-le", "replace")[: 2 * (limit - 1)]
        text = units.decode("utf-16-le", "ignore") + "…"
    return html.escape(text, quote=False)
