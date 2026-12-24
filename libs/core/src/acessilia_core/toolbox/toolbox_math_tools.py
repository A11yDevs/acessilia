"""Toolbox-backed math: recognition, LaTeX/MathML conversion and speech.

``math.recognize@2`` replaces the local CodeFormula + RapidOCR cascade and the
core's own candidate ranking, text-layer comparison and equation splitting
(#1131, C-08): the capability answers an explicit outcome with ranked
candidates, each scored against the text-layer hint the caller sent, and an
``artifact/math-recognition-result@2`` provenance. The image travels by
artifact reference -- the render's own artifact -- and is uploaded only when
the caller holds nothing else (a saved crop read from disk). Callers that
batch many crops can ask for an explicit ``MathCapabilityUnavailable``
instead. ``math.convert`` and ``math.verbalize`` are the only source of MathML
and spoken text in the core (ADR-0007): an unavailable capability raises
``MathCapabilityUnavailable`` instead of falling back to a local converter.
"""

from __future__ import annotations

import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TypeVar

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox import (
    ToolboxError,
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxProviderExecutionFailed,
    ToolboxProviderOutputInvalid,
)
from acessilia_sdk.toolbox.clients import ToolboxMathClient
from acessilia_sdk.toolbox.clients.math import (
    CONVERT_CAPABILITY,
    RECOGNIZE_CAPABILITY,
    VERBALIZE_CAPABILITY,
    MathRecognition,
    conversion_text,
    verbalization_text,
)

T = TypeVar("T")


async def _with_math_client(
    toolbox: ToolboxConfig, call: Callable[[ToolboxMathClient], Awaitable[T]]
) -> T:
    client = make_toolbox_client(ToolboxMathClient, toolbox)
    try:
        return await call(client)
    finally:
        await client.close()


def toolbox_recognize_formula(
    image_bytes: bytes | None = None,
    *,
    artifact_id: str | None = None,
    text_layer_hint: str | None = None,
    toolbox: ToolboxConfig,
    raise_on_unavailable: bool = False,
) -> MathRecognition | None:
    """Recognize the formula of one region through ``math.recognize@2``.

    Args:
        image_bytes: PNG/JPEG bytes of the region, for a caller that holds no
            artifact reference (a saved crop read from disk).
        artifact_id: the stored region -- ordinarily the artifact the render
            returned -- which ``math.recognize@2`` takes by reference, so the
            image is never downloaded and re-uploaded.
        text_layer_hint: the formula's text-layer text, when it has one. The
            capability scores every candidate against it
            (``text_layer_agreement``) instead of the core comparing them
            locally (#1131).
        toolbox: The run's Toolbox configuration.
        raise_on_unavailable: Raise ``MathCapabilityUnavailable`` when the
            capability cannot serve the request, instead of returning
            ``None``. Callers processing many crops use it to stop after one
            outage instead of paying the timeout once per crop.

    Returns:
        The published ``math-recognition@2`` result: its outcome
        (``recognized`` with ranked candidates, or ``legitimate_absence`` with
        none), the equation number the provider separated, and the provenance.
        ``None`` when there was no answer to read -- the image was refused, or
        the capability could not serve it without ``raise_on_unavailable``.

    Raises:
        MathCapabilityUnavailable: the capability could not serve the request
            and ``raise_on_unavailable`` is true.
        ToolboxProviderExecutionFailed: the provider failed on this image and
            ``raise_on_unavailable`` is true. The other images may still be
            read, so it is not a ``MathCapabilityUnavailable``.
        ToolboxOperationCancelled: cancellation is terminal (ADR-0035) and
            never a fallback.
        ToolboxProviderOutputInvalid: the provider answered outside its own
            contract (ADR-0040), which is not "no formula".

    Only Toolbox errors are handled here. Anything else, such as an unusable
    endpoint configuration or a bug, propagates: turning it into "no formula"
    would hide it (P6).
    """
    try:
        return run_sync(
            _recognize_formula_async(
                image_bytes, artifact_id, text_layer_hint, toolbox
            )
        )
    except ToolboxInvalidInput as exc:
        logger.info("{} rejected the image ({})", RECOGNIZE_CAPABILITY, exc)
        return None
    except (ToolboxOperationCancelled, ToolboxProviderOutputInvalid):
        # Cancellation is a terminal outcome (ADR-0035), and a contract
        # violation on the provider's own output is not an outage or
        # "no formula found" (ADR-0040): returning None would read as a
        # decline and send the caller to the vision fallback, and wrapping
        # either as MathCapabilityUnavailable would mark the capability
        # unavailable -- both implicit recoveries both ADRs forbid. Propagates
        # unconditionally, whatever raise_on_unavailable asks for.
        raise
    except ToolboxError as exc:
        if raise_on_unavailable:
            if isinstance(exc, ToolboxProviderExecutionFailed):
                raise
            raise MathCapabilityUnavailable(RECOGNIZE_CAPABILITY, exc) from exc
        logger.warning("Toolbox Math recognize failed ({}), returning empty", exc)
        return None


async def _recognize_formula_async(
    image_bytes: bytes | None,
    artifact_id: str | None,
    text_layer_hint: str | None,
    toolbox: ToolboxConfig,
) -> MathRecognition:
    async def call(client: ToolboxMathClient) -> MathRecognition:
        if artifact_id is not None:
            return await client.recognize_v2_result(
                artifact_id=artifact_id, text_layer_hint=text_layer_hint
            )
        if image_bytes is None:
            raise ValueError("a formula recognition needs an artifact_id or an image")
        # The capability takes a stored reference or a file, never inline
        # bytes: a caller holding only the image uploads it from a temporary
        # file, as the judge does.
        with tempfile.TemporaryDirectory(prefix="acessilia-formula-") as directory:
            path = Path(directory) / "formula.png"
            path.write_bytes(image_bytes)
            return await client.recognize_v2_result(
                file_path=path, text_layer_hint=text_layer_hint
            )

    return await _with_math_client(toolbox, call)


class MathCapabilityUnavailable(RuntimeError):
    """``math.convert`` or ``math.verbalize`` could not serve a request.

    Raised for an unreachable, failing or misconfigured Toolbox, or for an
    answer outside the contract (``reason`` ``ToolboxContractViolation``: a
    broken provider, not a formula without that text), never for an
    expression the Toolbox rejected. ADR-0007 forbids a silent local fallback:
    the caller decides between failing, replanning and a documented
    degradation. ``reason`` is the SDK error class, safe to show; the message
    may carry Toolbox details and is meant for logs.
    """

    def __init__(self, capability: str, error: ToolboxError) -> None:
        super().__init__(f"{capability}: {type(error).__name__}: {error}")
        self.capability = capability
        self.reason = type(error).__name__


#: Technical warning and method message when math.convert is unavailable.
MSG_MATHML_UNAVAILABLE: str = "math.convert unavailable ({reason}): formulas kept without MathML"
#: Technical warning and method message when math.verbalize is unavailable.
MSG_SPEECH_UNAVAILABLE: str = (
    "math.verbalize unavailable ({reason}): formulas kept without spoken text"
)
#: Technical warning when math.convert rejected the LaTeX of some formulas.
MSG_MATHML_REJECTED: str = (
    "math.convert rejected the LaTeX of {count} formula(s): kept without MathML"
)
#: Technical warning when math.verbalize rejected the LaTeX of some formulas.
MSG_SPEECH_REJECTED: str = (
    "math.verbalize rejected the LaTeX of {count} formula(s): kept without spoken text"
)


def toolbox_convert_latex(
    latex: str, direction: str = "latex-to-mathml", *, toolbox: ToolboxConfig
) -> str:
    """Convert LaTeX to MathML (or MathML to LaTeX) through ``math.convert``.

    Args:
        latex: LaTeX expression, or MathML for ``mathml-to-latex``.
        direction: ``latex-to-mathml`` or ``mathml-to-latex``.
        toolbox: The run's Toolbox configuration.

    Returns:
        The converted expression, or ``""`` when the Toolbox rejected the
        input as invalid (a formula without MathML, not a failure).

    Raises:
        MathCapabilityUnavailable: the capability could not serve the request.
    """
    try:
        return run_sync(_convert_latex_async(latex, direction, toolbox))
    except ToolboxInvalidInput as exc:
        logger.info("{} rejected the input ({}): {!r}", CONVERT_CAPABILITY, exc, latex)
        return ""
    except (ToolboxOperationCancelled, ToolboxProviderOutputInvalid):
        # Cancellation is terminal (ADR-0035), and a contract violation on
        # the provider's own output is not an outage (ADR-0040): wrapping
        # either as MathCapabilityUnavailable would mark math.convert
        # unavailable and withdraw it, an implicit recovery both ADRs forbid.
        raise
    except ToolboxError as exc:
        raise MathCapabilityUnavailable(CONVERT_CAPABILITY, exc) from exc


async def _convert_latex_async(latex: str, direction: str, toolbox: ToolboxConfig) -> str:
    async def call(client: ToolboxMathClient) -> str:
        envelope = await client.convert(latex, direction=direction)
        return conversion_text(envelope, direction)

    return await _with_math_client(toolbox, call)


def toolbox_verbalize_latex(
    latex: str, language: str = "pt-BR", *, toolbox: ToolboxConfig
) -> str:
    """Speak a LaTeX expression (pt-BR) through ``math.verbalize``.

    Args:
        latex: LaTeX expression.
        language: Target language; ``math.verbalize@2`` speaks pt-BR only.
        toolbox: The run's Toolbox configuration.

    Returns:
        The spoken text, or ``""`` when the Toolbox rejected the input.

    Raises:
        MathCapabilityUnavailable: the capability could not serve the request.
    """
    try:
        return run_sync(_verbalize_latex_async(latex, language, toolbox))
    except ToolboxInvalidInput as exc:
        logger.info("{} rejected the input ({}): {!r}", VERBALIZE_CAPABILITY, exc, latex)
        return ""
    except (ToolboxOperationCancelled, ToolboxProviderOutputInvalid):
        # Same as toolbox_convert_latex: cancellation is terminal (ADR-0035)
        # and a contract violation on the answer is not an outage; neither
        # must withdraw math.verbalize (ADR-0040).
        raise
    except ToolboxError as exc:
        raise MathCapabilityUnavailable(VERBALIZE_CAPABILITY, exc) from exc


async def _verbalize_latex_async(latex: str, language: str, toolbox: ToolboxConfig) -> str:
    async def call(client: ToolboxMathClient) -> str:
        envelope = await client.verbalize(latex, language=language)
        return verbalization_text(envelope)

    return await _with_math_client(toolbox, call)


__all__ = [
    "MSG_MATHML_REJECTED",
    "MSG_MATHML_UNAVAILABLE",
    "MSG_SPEECH_REJECTED",
    "MSG_SPEECH_UNAVAILABLE",
    "MathCapabilityUnavailable",
    "toolbox_recognize_formula",
    "toolbox_convert_latex",
    "toolbox_verbalize_latex",
]