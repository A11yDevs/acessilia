"""Cut the degenerate repetition of a model's answer, on the Toolbox (#1305)."""

from __future__ import annotations

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.toolbox_docstruct_capabilities import (
    PROPAGATING_ERRORS,
    invalid_answer,
    open_client,
    verified_binding,
    verified_document,
)
from acessilia_core.manifest.visual_context_wire import (
    COMPOSITION,
    CONTRACT,
    MAX_COLLAPSE_CHARS,
    collapse_request,
)
from acessilia_sdk.toolbox import ToolboxError
from acessilia_sdk.toolbox.clients import ToolboxVisualContextClient

_LABEL = "repetition collapse"


#: How much of the text already cut goes again with the next part, so a loop
#: that crosses the parts is seen whole.
_OVERLAP_CHARS = 1_000


async def collapse_repetition(text: str, *, toolbox: ToolboxConfig) -> str | None:
    """``text`` with each degenerate loop cut to one copy, or ``None`` without an answer.

    ``document.visual.context@1`` cuts it. A text over the capability's bound
    goes in parts, each after the end of what was already cut. An unavailable
    or refused call is logged and gives ``None``; an authority, cancellation or
    contract error propagates (ADR-0040).
    """
    done, rest = "", text
    try:
        async with open_client(ToolboxVisualContextClient, toolbox) as client:
            while rest:
                kept, overlap = _overlap(done)
                part, separator, rest = _next_part(rest, MAX_COLLAPSE_CHARS - len(overlap))
                done = kept + await _collapsed(client, overlap + part, toolbox) + separator
    except PROPAGATING_ERRORS:
        raise
    except (ToolboxError, OSError, ValueError) as error:
        logger.warning("repetition collapse refused: {}: {}", type(error).__name__, error)
        return None
    return done


def _overlap(done: str) -> tuple[str, str]:
    """``done`` split before its last words: what stays, and what goes again."""
    if len(done) <= _OVERLAP_CHARS:
        return "", done
    start = len(done) - _OVERLAP_CHARS
    start = done.find(" ", start) + 1 or start
    return done[:start], done[start:]


def _next_part(text: str, limit: int) -> tuple[str, str, str]:
    """The next piece within ``limit``, the white space that followed it, and the rest."""
    if len(text) <= limit:
        return text, "", ""
    cut = max(text.rfind(mark, 1, limit) for mark in (" ", "\n"))
    if cut < 0:
        return text[:limit], "", text[limit:]
    return text[:cut], text[cut], text[cut + 1:]


async def _collapsed(client: ToolboxVisualContextClient, text: str, toolbox: ToolboxConfig) -> str:
    request = collapse_request(text)
    envelope = await client.execute_document(request, use_remote_cache=toolbox.use_remote_cache)
    document = verified_document(
        envelope, contract=CONTRACT, operation=request["operation"], capability=_LABEL
    )
    verified_binding(document, request, composition=COMPOSITION, capability=_LABEL)
    answer = document.get("text")
    if not isinstance(answer, str) or type(document.get("repetition_collapsed")) is not bool:
        raise invalid_answer(_LABEL, "answered without a text and whether it was cut")
    return answer
