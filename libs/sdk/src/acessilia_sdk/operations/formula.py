"""Deprecated alias of the formula chain: crop, recognize, convert and verbalize.

The six functions here (:func:`crop_formula_region`, :func:`recognize_formula`,
:func:`convert_formula`, :func:`verbalize_formula`, :func:`speak_formula` and
:func:`formula_chain`) are deprecated (#1136, decision D-F3-5 Option A) and
emit :class:`DeprecationWarning` when awaited. Call the atomic clients instead:
``ToolboxPdfClient.render`` (``pdf.render@3``, the box as ``raw_clip``),
``ToolboxMathClient.recognize_v2_result`` (``math.recognize@2``),
``ToolboxMathClient.convert`` (``math.convert``), read with
``conversion_text``, and ``ToolboxMathClient.verbalize`` (``math.verbalize``),
read with ``verbalization_text``. No composite capability replaces them.

Exit criterion: the alias is removed when no first-party caller remains and at
least one SDK minor release has shipped carrying the deprecation, or at the
next SDK major, whichever comes first. The first-party callers are the
``formula`` command (``python -m acessilia_sdk formula``), which still runs the
composition, and the benchmark harness (``scripts/bench/toolbox.py``). The
removal is announced in the SDK changelog.

ADR-0017's first operation. Each step is a function of its own, so a caller can
stop after any of them, and each reports a :class:`Step` with the capability,
the provider and the effective parameters:

1. :func:`crop_formula_region` renders the region of a page that holds a
   formula (``pdf.render@3``). The box travels as ``raw_clip`` and the
   Toolbox -- never this SDK -- applies the best-effort crop (with
   ``clip_min_side``): it normalizes the corners, converts the origin,
   intersects the page and expands the region to the minimum side. A box that
   cannot be used is no crop, never the whole page, since a recognizer would
   invent a formula from a page of prose; a region the Toolbox cannot use is
   refused by it as one ``invalid_input``;
2. :func:`recognize_formula` sends the region to ``math.recognize@2`` by
   artifact reference and reads its ranked candidates, their text-layer
   agreement, the outcome and the provenance. The Toolbox ranks and scores
   them (``docstruct``), so this SDK ranks nothing locally;
3. :func:`convert_formula` turns LaTeX into MathML (``math.convert``), and
   :func:`verbalize_formula` into spoken text (``math.verbalize``);
   :func:`speak_formula` runs both.

:func:`formula_chain` runs the three in order for one formula, speaking the
candidate the caller chooses (the first by default).

The steps raise the SDK's typed errors unchanged (``ToolboxInvalidInput`` for
an input the Toolbox refused, ``ToolboxUnavailable`` and the like for an
outage, ``ToolboxProviderOutputInvalid`` for an answer outside the contract):
an operation does not decide that a failure is "no formula". Which formulas to
read, whether a saved crop is reused, whether a candidate's agreement with the
text layer is high enough, falling back to a vision model and skipping a
capability after an outage are the caller's decisions (the core's, for its
formula enrichment).
"""

from __future__ import annotations

import math
import tempfile
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from acessilia_sdk.toolbox.clients.math import (
    CONVERT_CAPABILITY,
    DIRECTION_KEYS,
    RECOGNIZE_CAPABILITY,
    VERBALIZE_CAPABILITY,
    MathRecognition,
    ToolboxMathClient,
    conversion_text,
    verbalization_text,
)
from acessilia_sdk.toolbox.clients.pdf import (
    RENDER_CAPABILITY,
    RENDER_CLIP_POLICY,
    ClipOrigin,
    ToolboxPdfClient,
)

#: A box in page units: ``(left, top, right, bottom)``.
BBox = tuple[float, float, float, float]


class PageBox(Protocol):
    """A box on a page, with its four edges and origin (read-only).

    Structural on purpose: the core passes its own ``BoundingBox``, and the
    SDK keeps no dependency on docstruct's geometry for it.
    """

    @property
    def left(self) -> float: ...

    @property
    def top(self) -> float: ...

    @property
    def right(self) -> float: ...

    @property
    def bottom(self) -> float: ...

    @property
    def coord_origin(self) -> str | None: ...

#: Resolution of a formula crop: chips read small subscripts better at 200 dpi.
FORMULA_CROP_DPI = 200
#: Smallest side, in the units of the clip the Toolbox applied, of a usable
#: crop; a thinner one is a rule or a dot, not a formula. Sent as the crop's
#: ``clip_min_side``, so the Toolbox expands the region to it rather than this
#: SDK discarding a crop that came back too thin.
FORMULA_CROP_MIN_SIDE = 4.0


@dataclass(frozen=True)
class Step:
    """What one step did: its capability, the provider asked and its parameters."""

    capability: str
    provider: str | None
    parameters: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FormulaCrop:
    """A formula's crop, or why there is none (``reason``).

    ``clip`` is the region the Toolbox applied, in its units. ``artifact_id``
    is the stored PNG, which is what ``math.recognize@2`` takes by reference;
    ``image`` holds the bytes as well, for a caller that feeds something else
    with them (the vision fallback). ``step`` is ``None`` when nothing was
    rendered.
    """

    image: bytes | None
    page_number: int
    clip: tuple[float, float, float, float] | None = None
    reason: str | None = None
    step: Step | None = None
    artifact_id: str | None = None


@dataclass(frozen=True)
class FormulaRecognition:
    """``math.recognize@2``'s answer for one region, with the step that made it.

    ``recognition`` is the published result document: the explicit outcome
    (``recognized`` or ``legitimate_absence``), the ranked candidates with
    their confidence and text-layer agreement, the separated equation number
    and the provenance. Nothing here is inferred by the SDK.
    """

    recognition: MathRecognition
    step: Step


@dataclass(frozen=True)
class FormulaText:
    """What ``math.convert`` or ``math.verbalize`` answered for one expression.

    ``text`` is ``""`` when the answer's document has no such key.
    ``ToolboxInvalidInput`` is raised instead when the Toolbox refused the
    input, and ``ToolboxContractViolation`` when the answer is outside the
    contract (a document that is not an object, a value that is not a string).
    """

    text: str
    step: Step


@dataclass(frozen=True)
class FormulaSpeech:
    """A formula as MathML and as spoken text.

    An empty string is an answer without that text (see :class:`FormulaText`
    for the refusals and the answers outside the contract, which raise).
    """

    mathml: str
    verbalization: str
    steps: tuple[Step, ...]


@dataclass(frozen=True)
class FormulaChain:
    """Every step of :func:`formula_chain` for one formula.

    ``latex`` is the chosen candidate, ``""`` when there was no crop or no
    candidate of that rank; ``speech`` is ``None`` then.
    """

    crop: FormulaCrop
    recognition: FormulaRecognition | None
    latex: str
    speech: FormulaSpeech | None

    @property
    def steps(self) -> tuple[Step, ...]:
        """The steps that ran, in order."""
        steps: list[Step] = []
        if self.crop.step is not None:
            steps.append(self.crop.step)
        if self.recognition is not None:
            steps.append(self.recognition.step)
        if self.speech is not None:
            steps.extend(self.speech.steps)
        return tuple(steps)


def raw_clip(box: PageBox | None) -> tuple[BBox | None, ClipOrigin]:
    """The region of ``box`` to send as ``raw_clip``, and its coordinate origin.

    A box that cannot be used -- absent, or with a non-finite coordinate -- is
    no region at all, which the caller reads as "no usable box": the Toolbox
    would refuse it as one ``invalid_input``, and sending it anyway would pay a
    request to learn what is already known. An explicit origin wins; an
    unknown one is decided by the geometry, as the shared comparison does.

    This is the whole decision: normalizing the corners, converting the
    origin, intersecting the page, expanding to ``clip_min_side`` and clamping
    stay in the Toolbox, which owns the page (``pdf.render@3``).
    """
    if box is None:
        return None, "TOPLEFT"
    left, top, right, bottom = (
        float(box.left),
        float(box.top),
        float(box.right),
        float(box.bottom),
    )
    if not all(_finite(value) for value in (left, top, right, bottom)):
        return None, "TOPLEFT"
    origin: ClipOrigin = (
        "BOTTOMLEFT"
        if _is_bottom_left(box.coord_origin, top, bottom)
        else "TOPLEFT"
    )
    return (left, top, right, bottom), origin


def _is_bottom_left(coord_origin: str | None, top: float, bottom: float) -> bool:
    """Whether a box's y axis grows upwards (the PDF/Docling default).

    An explicit origin wins. An unknown or missing one is decided by the
    geometry: with y growing upwards the top edge has the larger value. This
    is docstruct's shared comparison (``docstruct.geometry.boxes``), kept
    here so the alias imports no docstruct; ``test_operations_formula`` pins
    the two against each other.
    """
    origin = str(coord_origin or "UNKNOWN").upper()
    if origin == "BOTTOMLEFT":
        return True
    if origin == "TOPLEFT":
        return False
    return top > bottom


def _finite(value: float) -> bool:
    """Whether ``value`` is a finite coordinate."""
    return math.isfinite(value)


def _warn_deprecated(name: str, replacement: str) -> None:
    """Warn the caller of a public function of this alias (``stacklevel=3``)."""
    warnings.warn(
        f"{__name__}.{name} is deprecated; call {replacement}",
        DeprecationWarning,
        stacklevel=3,
    )


async def crop_formula_region(
    pdf: ToolboxPdfClient,
    source: Path | None,
    *,
    page_number: int,
    box: PageBox | None,
    artifact_id: str | None = None,
    dpi: int = FORMULA_CROP_DPI,
    min_side: float = FORMULA_CROP_MIN_SIDE,
    use_remote_cache: bool | None = None,
) -> FormulaCrop:
    """Deprecated: call ``ToolboxPdfClient.render`` with the box as ``raw_clip``."""
    _warn_deprecated("crop_formula_region", "ToolboxPdfClient.render")
    return await _crop_formula_region(
        pdf,
        source,
        page_number=page_number,
        box=box,
        artifact_id=artifact_id,
        dpi=dpi,
        min_side=min_side,
        use_remote_cache=use_remote_cache,
    )


async def _crop_formula_region(
    pdf: ToolboxPdfClient,
    source: Path | None,
    *,
    page_number: int,
    box: PageBox | None,
    artifact_id: str | None = None,
    dpi: int = FORMULA_CROP_DPI,
    min_side: float = FORMULA_CROP_MIN_SIDE,
    use_remote_cache: bool | None = None,
) -> FormulaCrop:
    """Render the region of ``page_number`` that ``box`` delimits.

    No crop, without a request, for a page below 1 or a box that cannot be
    used (absent, or with a non-finite coordinate). The box is sent as
    ``raw_clip`` with ``clip_min_side`` and ``clip_policy`` ``best_effort``, so
    the Toolbox applies the crop and refuses an unusable one as one
    ``ToolboxInvalidInput``. A region that comes back thinner than ``min_side``
    -- which happens only when the page itself is smaller in that dimension --
    is no crop either. Errors of the render are raised as they are. With
    ``artifact_id``, whether a source the Toolbox no longer stores is sent
    again is the client's setting (``resend_file_on_missing_artifact``), not
    the operation's.
    """
    if page_number < 1:
        return FormulaCrop(None, page_number, reason="no page")
    clip, origin = raw_clip(box)
    if clip is None:
        return FormulaCrop(None, page_number, reason="no usable box")
    left, top, right, bottom = clip
    parameters: dict[str, Any] = {
        "page_number": page_number,
        "dpi": dpi,
        "raw_clip": {
            "left": left,
            "top": top,
            "right": right,
            "bottom": bottom,
            "coord_origin": origin,
        },
        "clip_min_side": min_side,
        "clip_policy": RENDER_CLIP_POLICY,
    }
    page = await pdf.render(
        source,
        artifact_id,
        page_number=page_number,
        dpi=dpi,
        raw_clip=clip,
        raw_clip_origin=origin,
        clip_min_side=min_side,
        clip_policy=RENDER_CLIP_POLICY,
        use_remote_cache=use_remote_cache,
    )
    step = Step(RENDER_CAPABILITY, pdf.provider, parameters)
    if page.clip is None or page.image is None:
        # Only ``shrink_to`` answers without a render, and this call sends
        # none: an answer without an image is outside what the crop can use.
        return FormulaCrop(None, page_number, reason="no render", step=step)
    left, top, right, bottom = page.clip
    if right - left < min_side or bottom - top < min_side:
        return FormulaCrop(None, page_number, page.clip, reason="crop too small", step=step)
    return FormulaCrop(
        page.image,
        page_number,
        page.clip,
        step=step,
        artifact_id=page.artifact_id,
    )


async def recognize_formula(
    math: ToolboxMathClient,
    *,
    artifact_id: str | None = None,
    image: bytes | None = None,
    text_layer_hint: str | None = None,
    region_target: dict[str, Any] | None = None,
    separate_equation_number: bool = True,
    use_remote_cache: bool | None = None,
) -> FormulaRecognition:
    """Deprecated: call ``ToolboxMathClient.recognize_v2_result``."""
    _warn_deprecated("recognize_formula", "ToolboxMathClient.recognize_v2_result")
    return await _recognize_formula(
        math,
        artifact_id=artifact_id,
        image=image,
        text_layer_hint=text_layer_hint,
        region_target=region_target,
        separate_equation_number=separate_equation_number,
        use_remote_cache=use_remote_cache,
    )


async def _recognize_formula(
    math: ToolboxMathClient,
    *,
    artifact_id: str | None = None,
    image: bytes | None = None,
    text_layer_hint: str | None = None,
    region_target: dict[str, Any] | None = None,
    separate_equation_number: bool = True,
    use_remote_cache: bool | None = None,
) -> FormulaRecognition:
    """``math.recognize@2`` on a region, by artifact reference or by upload.

    ``artifact_id`` is the reference the render returned, which is what the
    capability takes: the image is never downloaded and re-uploaded. ``image``
    is the fallback for a caller that only holds bytes (a saved crop read from
    disk), which the execution envelope resolves for the provider.

    An image the Toolbox refused raises ``ToolboxInvalidInput``; an answer
    outside the published contract -- an unknown outcome, a ``recognized``
    result without a candidate, a ``legitimate_absence`` carrying one --
    raises ``ToolboxProviderOutputInvalid``. Neither is "no formula": only the
    explicit ``legitimate_absence`` outcome is, and it is a successful answer
    with no candidate.
    """
    parameters: dict[str, Any] = {
        "text_layer_hint": text_layer_hint,
        "region_target": region_target,
        "separate_equation_number": separate_equation_number,
    }
    if artifact_id is not None:
        recognition = await math.recognize_v2_result(
            artifact_id=artifact_id,
            text_layer_hint=text_layer_hint,
            region_target=region_target,
            separate_equation_number=separate_equation_number,
            use_remote_cache=use_remote_cache,
        )
    elif image is not None:
        with tempfile.TemporaryDirectory(prefix="acessilia-formula-") as directory:
            path = Path(directory) / "formula.png"
            path.write_bytes(image)
            recognition = await math.recognize_v2_result(
                file_path=path,
                text_layer_hint=text_layer_hint,
                region_target=region_target,
                separate_equation_number=separate_equation_number,
                use_remote_cache=use_remote_cache,
            )
    else:
        raise ValueError("recognize_formula needs an artifact_id or an image")
    return FormulaRecognition(
        recognition,
        Step(
            RECOGNIZE_CAPABILITY,
            math.recognize_v2_provider,
            {key: value for key, value in parameters.items() if value is not None},
        ),
    )


async def convert_formula(
    math: ToolboxMathClient,
    expression: str,
    *,
    direction: str = "latex-to-mathml",
    use_remote_cache: bool | None = None,
) -> FormulaText:
    """Deprecated: call ``ToolboxMathClient.convert``, read with ``conversion_text``."""
    _warn_deprecated(
        "convert_formula", "ToolboxMathClient.convert, read with conversion_text"
    )
    return await _convert_formula(
        math, expression, direction=direction, use_remote_cache=use_remote_cache
    )


async def _convert_formula(
    math: ToolboxMathClient,
    expression: str,
    *,
    direction: str = "latex-to-mathml",
    use_remote_cache: bool | None = None,
) -> FormulaText:
    """``expression`` converted by ``math.convert``: LaTeX to MathML, or back.

    ``direction`` is ``latex-to-mathml`` (the answer's ``mathml``) or
    ``mathml-to-latex`` (its ``latex``); any other value is a ``ValueError``,
    before any request. See :class:`FormulaText` for what an answer without
    that key, a refusal and an answer outside the contract give.
    """
    if direction not in DIRECTION_KEYS:
        raise ValueError(
            f"direction must be one of {sorted(DIRECTION_KEYS)}, not {direction!r}"
        )
    envelope = await math.convert(
        expression, direction=direction, use_remote_cache=use_remote_cache
    )
    return FormulaText(
        conversion_text(envelope, direction),
        Step(CONVERT_CAPABILITY, math.transform_provider, {"direction": direction}),
    )


async def verbalize_formula(
    math: ToolboxMathClient,
    latex: str,
    *,
    language: str = "pt-BR",
    use_remote_cache: bool | None = None,
) -> FormulaText:
    """Deprecated: call ``ToolboxMathClient.verbalize``, read with ``verbalization_text``."""
    _warn_deprecated(
        "verbalize_formula", "ToolboxMathClient.verbalize, read with verbalization_text"
    )
    return await _verbalize_formula(
        math, latex, language=language, use_remote_cache=use_remote_cache
    )


async def _verbalize_formula(
    math: ToolboxMathClient,
    latex: str,
    *,
    language: str = "pt-BR",
    use_remote_cache: bool | None = None,
) -> FormulaText:
    """``latex`` as spoken text, by ``math.verbalize``."""
    envelope = await math.verbalize(latex, language=language, use_remote_cache=use_remote_cache)
    return FormulaText(
        verbalization_text(envelope),
        Step(VERBALIZE_CAPABILITY, math.transform_provider, {"language": language}),
    )


async def speak_formula(
    math: ToolboxMathClient,
    latex: str,
    *,
    language: str = "pt-BR",
    use_remote_cache: bool | None = None,
) -> FormulaSpeech:
    """Deprecated: call ``ToolboxMathClient.convert``, then ``ToolboxMathClient.verbalize``."""
    _warn_deprecated(
        "speak_formula",
        "ToolboxMathClient.convert (read with conversion_text), "
        "then ToolboxMathClient.verbalize (read with verbalization_text)",
    )
    return await _speak_formula(
        math, latex, language=language, use_remote_cache=use_remote_cache
    )


async def _speak_formula(
    math: ToolboxMathClient,
    latex: str,
    *,
    language: str = "pt-BR",
    use_remote_cache: bool | None = None,
) -> FormulaSpeech:
    """``latex`` as MathML and as spoken text: :func:`convert_formula`, then :func:`verbalize_formula`.

    Either step's ``ToolboxInvalidInput`` (a refusal) or
    ``ToolboxContractViolation`` (an answer outside the contract) is raised,
    and the other step does not run; a caller that wants the other one anyway
    calls the two steps itself.
    """
    mathml = await _convert_formula(math, latex, use_remote_cache=use_remote_cache)
    spoken = await _verbalize_formula(
        math, latex, language=language, use_remote_cache=use_remote_cache
    )
    return FormulaSpeech(mathml.text, spoken.text, (mathml.step, spoken.step))


async def formula_chain(
    pdf: ToolboxPdfClient,
    math: ToolboxMathClient,
    source: Path | None,
    *,
    page_number: int,
    box: PageBox | None,
    artifact_id: str | None = None,
    candidate: int = 1,
    dpi: int = FORMULA_CROP_DPI,
    min_side: float = FORMULA_CROP_MIN_SIDE,
    language: str = "pt-BR",
    text_layer_hint: str | None = None,
    use_remote_cache: bool | None = None,
) -> FormulaChain:
    """Deprecated: call the atomic clients of each step instead."""
    _warn_deprecated(
        "formula_chain",
        "ToolboxPdfClient.render, then ToolboxMathClient.recognize_v2_result, "
        "convert (read with conversion_text) and verbalize (read with verbalization_text)",
    )
    return await _formula_chain(
        pdf,
        math,
        source,
        page_number=page_number,
        box=box,
        artifact_id=artifact_id,
        candidate=candidate,
        dpi=dpi,
        min_side=min_side,
        language=language,
        text_layer_hint=text_layer_hint,
        use_remote_cache=use_remote_cache,
    )


async def _formula_chain(
    pdf: ToolboxPdfClient,
    math: ToolboxMathClient,
    source: Path | None,
    *,
    page_number: int,
    box: PageBox | None,
    artifact_id: str | None = None,
    candidate: int = 1,
    dpi: int = FORMULA_CROP_DPI,
    min_side: float = FORMULA_CROP_MIN_SIDE,
    language: str = "pt-BR",
    text_layer_hint: str | None = None,
    use_remote_cache: bool | None = None,
) -> FormulaChain:
    """Crop, recognize, then convert and verbalize the ``candidate``-th candidate (1-based).

    Stops after the crop when there is none, and after recognition when there
    is no candidate of that rank (``legitimate_absence`` included). Errors are
    raised as the steps raise them.
    """
    if candidate < 1:
        raise ValueError("candidate is 1-based")
    crop = await _crop_formula_region(
        pdf,
        source,
        page_number=page_number,
        box=box,
        artifact_id=artifact_id,
        dpi=dpi,
        min_side=min_side,
        use_remote_cache=use_remote_cache,
    )
    if crop.image is None:
        return FormulaChain(crop, None, "", None)
    found = await _recognize_formula(
        math,
        artifact_id=crop.artifact_id,
        image=crop.image,
        text_layer_hint=text_layer_hint,
        use_remote_cache=use_remote_cache,
    )
    candidates = found.recognition.candidates
    if len(candidates) < candidate:
        return FormulaChain(crop, found, "", None)
    latex = candidates[candidate - 1].latex
    speech = await _speak_formula(
        math, latex, language=language, use_remote_cache=use_remote_cache
    )
    return FormulaChain(crop, found, latex, speech)


__all__ = [
    "FORMULA_CROP_DPI",
    "FORMULA_CROP_MIN_SIDE",
    "FormulaChain",
    "FormulaCrop",
    "FormulaRecognition",
    "FormulaSpeech",
    "FormulaText",
    "Step",
    "convert_formula",
    "crop_formula_region",
    "formula_chain",
    "raw_clip",
    "recognize_formula",
    "speak_formula",
    "verbalize_formula",
]
