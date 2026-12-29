"""The description kept from a vision answer that every try left cut off."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from pydantic import ValidationError

from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.capability_records import clear_capability_failure
from acessilia_core.config import ToolboxConfig
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.manifest.toolbox_visual_context import (
    CAPABILITY,
    collapse_description,
)
from acessilia_core.ports import RunPorts

#: Shortest salvaged description kept; a shorter prefix is a fragment, not an
#: accessible description.
SALVAGE_MIN_CHARS = 40

#: Recorded in the salvaged answer's warnings, so the evidence says the
#: description is a recovered prefix and not what the model meant to send.
SALVAGE_WARNING = "description recovered from an answer cut off before its end"

#: Starts the error of a region whose last try was cut off before its end, so
#: a stage can tell it from a provider that gave nothing.
ANSWER_CUT_OFF = "answer cut off before its end"

#: How many times in a row the last sentences are said before they are a loop:
#: the count from which the Toolbox cuts a repeated run of words.
_LOOP_REPEATS = 5

_SENTENCE = re.compile(r"\S.*?(?:[.!?](?=\s|$)|$)", re.DOTALL)


@dataclass(frozen=True)
class RegionOwner:
    """Whose region the model reads: what a call made for it is recorded under.

    The Toolbox call of a salvage is journaled and its decision recorded for
    ``target_id`` of ``manifest``, like every other call about that element.
    ``ports`` is ``None`` outside a job: the call then has an ephemeral
    identity. ``is_element`` is false for a region named by its crop, which no
    marker on the manifest can point to.
    """

    manifest: ProcessingManifest
    target_id: str
    ports: RunPorts | None = None
    is_element: bool = True

    def clear_failure(self) -> None:
        """Drop the marker of an earlier failed salvage: the region has its answer."""
        if self.is_element:
            clear_capability_failure(
                self.manifest,
                capability=CAPABILITY,
                operation="deduplicate_description",
                target_ids=(self.target_id,),
            )


class SalvageRefused(Exception):
    """The Toolbox did not cut the repetition, so the description is not kept."""


async def salvage_truncated_description(
    error: ValidationError,
    *,
    owner: RegionOwner,
    toolbox: ToolboxConfig,
    needs_certainty: bool = False,
) -> VisionOutput | None:
    """The description of an answer that every try left cut off.

    A degenerate answer loops until max_tokens cuts the JSON off, and a retry
    with the same image usually loops again. The loop is often in a later
    field: in 006.pdf, page 23 (a periodic table), the description was whole
    and ``mentioned_elements`` listed element names until the cut. The
    description is kept with its repetition collapsed, its confidence set to 0
    and a warning. Only a cut answer is salvaged: JSON that is malformed
    elsewhere (an invalid escape, a stray character) was not cut, and nothing
    says which part of it to trust. Only a ``description`` is salvaged: a cut
    formula is wrong LaTeX, not a shorter one. The Toolbox cuts the repetition:
    without its answer nothing is salvaged and ``SalvageRefused`` says why, so
    the region fails with both causes. With ``needs_certainty``, the answer is
    salvaged only when it stated ``classification_uncertain`` before the cut:
    the field missing from a cut answer does not say the model was sure. An authority, cancellation, timeout,
    recovery or contract error propagates (ADR-0040).
    """
    raw = _cut_answer(error, needs_certainty=needs_certainty)
    if raw is None:
        return None
    start = re.search(r'"description"\s*:\s*"', raw)
    if start is None:
        return None
    try:
        text, closed = _json_string_prefix(raw[start.end():])
    except ValueError:
        return None
    if len(text.strip()) < SALVAGE_MIN_CHARS:
        return None  # cutting the repetition only shortens it
    outcome = await collapse_description(
        owner.manifest, element_id=owner.target_id, text=text, toolbox=toolbox, ports=owner.ports
    )
    if outcome.answer is None:
        outcome.settle(owner.manifest, applied="degraded", ports=owner.ports, mark=owner.is_element)
        raise SalvageRefused(outcome.failure.error_type if outcome.failure else "no answer")
    # The Toolbox strips the ends; the space after the last sentence says it ended.
    text = outcome.answer.text + text[len(text.rstrip()):]
    if not closed:
        # Cut mid-sentence: keep the sentences that ended.
        end = max(text.rfind(mark) for mark in (". ", ".\n", "! ", "? "))
        text = text[: end + 1] if end > 0 else text
    text = _without_final_loop(text.strip())
    kept = len(text) >= SALVAGE_MIN_CHARS
    outcome.settle(
        owner.manifest,
        applied="adopted" if kept else "not_applied",
        reason=None if kept else "description_too_short",
        ports=owner.ports,
        mark=owner.is_element,
    )
    if not kept:
        return None
    language = re.search(r'"language"\s*:\s*"([A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8})*)"', raw)
    return VisionOutput(
        kind="description",
        # The cut answer's own doubt goes with it: dropping it would turn a
        # region the model could not classify into a confirmed drawing.
        classification_uncertain=bool(_stated_uncertainty(raw)),
        description=text,
        language=language.group(1) if language else "und",
        confidence=0.0,
        warnings=[SALVAGE_WARNING],
    )


def is_cut_off(error: BaseException) -> bool:
    """Whether ``error`` is an answer whose JSON ended before it was complete."""
    return isinstance(error, ValidationError) and _cut_json(error) is not None


def is_unusable_answer(failure: str | None) -> bool:
    """Whether ``failure``, a recorded region error, is about an answer the model gave.

    The model was up and its answer was cut off or failed validation, so a wait
    fixes nothing. Any other error may be an outage.
    """
    return failure is not None and failure.startswith(
        (ANSWER_CUT_OFF, f"{ValidationError.__name__}:")
    )


def _without_final_loop(text: str) -> str:
    """``text`` up to the point where it only repeats its last sentences.

    The Toolbox collapses a repeated run of up to 12 words, and a loop of longer
    sentences passes it whole: in 006.pdf, slide 37, one of 14 words was
    delivered 80 times. An answer that ends in a loop ran out of tokens there,
    so it is cut where the loop first repeats, as it is cut at its last whole
    sentence. A repetition with other text after it is not touched.
    """
    spans = [found.span() for found in _SENTENCE.finditer(text)]
    said = [" ".join(text[start:end].split()) for start, end in spans]
    for period in range(1, len(said) // _LOOP_REPEATS + 1):
        repeated = 0
        while repeated < len(said) - period and said[-1 - repeated] == said[-1 - repeated - period]:
            repeated += 1
        if repeated >= (_LOOP_REPEATS - 1) * period:
            return text[: spans[-1 - repeated][1]]
    return text


def _stated_uncertainty(raw: str) -> bool | None:
    """The ``classification_uncertain`` of a cut answer; ``None`` when it is not there.

    Quoted inside a string of the answer, the name has its quotes escaped and
    does not match.
    """
    stated = re.search(r'"classification_uncertain"\s*:\s*(true|false)\b', raw)
    return stated.group(1) == "true" if stated else None


def _cut_answer(error: ValidationError, *, needs_certainty: bool) -> str | None:
    """The raw answer, when it is a description whose JSON was cut off.

    With ``needs_certainty``, only one that stated ``classification_uncertain``.
    """
    raw = _cut_json(error)
    if raw is None or not re.search(r'"kind"\s*:\s*"description"', raw):
        return None
    if needs_certainty and _stated_uncertainty(raw) is None:
        return None
    return raw


def _cut_json(error: ValidationError) -> str | None:
    """The raw answer, of any kind, when its JSON was cut off."""
    for item in error.errors():
        cause = str((item.get("ctx") or {}).get("error", ""))
        raw = item.get("input")
        if item["type"] == "json_invalid" and cause.startswith("EOF while parsing") and isinstance(raw, str):
            return raw
    return None


def _json_string_prefix(rest: str) -> tuple[str, bool]:
    """Decode the JSON string that ``rest`` starts inside of, up to its end or the cut.

    Returns the text and whether the string was closed. An escape the cut left
    incomplete is dropped. Raises ``ValueError`` for an invalid escape. The
    first unescaped quote closes the string: one inside the description would
    have failed parsing there, not at the end, so the answer is not salvaged.
    """
    index = 0
    while index < len(rest):
        char = rest[index]
        if char == '"':
            return json.loads(f'"{rest[:index]}"', strict=False), True
        if char == "\\":
            width = 6 if rest[index + 1 : index + 2] == "u" else 2
            if index + width > len(rest):
                break
            index += width
            continue
        index += 1
    return json.loads(f'"{rest[:index]}"', strict=False), False
