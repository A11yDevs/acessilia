"""The harness's formula sequence over the SDK's atomic clients (#639, #804).

:func:`run_steps` crops one formula region (``pdf.render@3``), recognizes it
(``math.recognize@2``), then converts and verbalizes the chosen candidate
(``math.convert``, ``math.verbalize``). It replaces the deprecated SDK alias
the harness used before (#1136); ``tests/test_bench_formula_chain.py`` holds
both to the same requests and the same result while the alias exists.

The clients' typed errors are raised unchanged. The Toolbox applies the crop
and ranks the candidates; nothing here computes on the document.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from acessilia_sdk.toolbox.clients import ToolboxMathClient, ToolboxPdfClient
from acessilia_sdk.toolbox.clients.math import (
    CONVERT_CAPABILITY,
    DIRECTION_KEYS,
    RECOGNIZE_CAPABILITY,
    VERBALIZE_CAPABILITY,
    MathRecognition,
    conversion_text,
    verbalization_text,
)
from acessilia_sdk.toolbox.clients.pdf import RENDER_CAPABILITY, RENDER_CLIP_POLICY
from docstruct.geometry.boxes import PageBox, best_effort_clip

#: Resolution of a formula crop.
CROP_DPI = 200
#: Smallest side of a usable crop, in the units of the clip the Toolbox applied.
CROP_MIN_SIDE = 4.0


@dataclass(frozen=True)
class Step:
    """What one step did: its capability, the provider asked and its parameters."""

    capability: str
    provider: str | None
    parameters: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Crop:
    """A formula's crop, or why there is none (``reason``).

    ``step`` is ``None`` when nothing was requested.
    """

    image: bytes | None
    page_number: int
    clip: tuple[float, float, float, float] | None = None
    reason: str | None = None
    step: Step | None = None
    artifact_id: str | None = None


@dataclass(frozen=True)
class Recognition:
    """The answer of ``math.recognize@2``, with the step that made it."""

    recognition: MathRecognition
    step: Step


@dataclass(frozen=True)
class Speech:
    """A formula as MathML and as spoken text."""

    mathml: str
    verbalization: str
    steps: tuple[Step, ...]


@dataclass(frozen=True)
class FormulaChain:
    """Every step for one formula.

    ``latex`` is the chosen candidate, ``""`` when there was no crop or no
    candidate of that rank; ``speech`` is ``None`` then.
    """

    crop: Crop
    recognition: Recognition | None
    latex: str
    speech: Speech | None

    @property
    def steps(self) -> tuple[Step, ...]:
        """The steps that ran, in order."""
        ran = [self.crop.step, self.recognition.step if self.recognition else None]
        ran.extend(self.speech.steps if self.speech else ())
        return tuple(step for step in ran if step is not None)


async def convert(
    math: ToolboxMathClient,
    expression: str,
    *,
    direction: str = "latex-to-mathml",
    use_remote_cache: bool | None = None,
) -> str:
    """``expression`` by ``math.convert``; an unknown direction sends no request."""
    if direction not in DIRECTION_KEYS:
        raise ValueError(
            f"direction must be one of {sorted(DIRECTION_KEYS)}, not {direction!r}"
        )
    envelope = await math.convert(
        expression, direction=direction, use_remote_cache=use_remote_cache
    )
    return conversion_text(envelope, direction)


async def verbalize(
    math: ToolboxMathClient,
    latex: str,
    *,
    language: str = "pt-BR",
    use_remote_cache: bool | None = None,
) -> str:
    """``latex`` as spoken text, by ``math.verbalize``."""
    return verbalization_text(
        await math.verbalize(latex, language=language, use_remote_cache=use_remote_cache)
    )


async def _crop(
    pdf: ToolboxPdfClient,
    source: Path | None,
    *,
    page_number: int,
    box: PageBox | None,
    artifact_id: str | None,
    dpi: int,
    use_remote_cache: bool | None,
) -> Crop:
    if page_number < 1:
        return Crop(None, page_number, reason="no page")
    clip, origin = best_effort_clip(box)
    if clip is None:
        # Never the whole page: a recognizer would invent a formula from prose.
        return Crop(None, page_number, reason="no usable box")
    page = await pdf.render(
        source,
        artifact_id,
        page_number=page_number,
        dpi=dpi,
        raw_clip=clip,
        raw_clip_origin=origin,
        clip_min_side=CROP_MIN_SIDE,
        clip_policy=RENDER_CLIP_POLICY,
        use_remote_cache=use_remote_cache,
    )
    edges = dict(zip(("left", "top", "right", "bottom"), clip))
    step = Step(
        RENDER_CAPABILITY,
        pdf.provider,
        {
            "page_number": page_number,
            "dpi": dpi,
            "raw_clip": {**edges, "coord_origin": origin},
            "clip_min_side": CROP_MIN_SIDE,
            "clip_policy": RENDER_CLIP_POLICY,
        },
    )
    if page.clip is None or page.image is None:
        return Crop(None, page_number, reason="no render", step=step)
    left, top, right, bottom = page.clip
    if min(right - left, bottom - top) < CROP_MIN_SIDE:
        return Crop(None, page_number, page.clip, reason="crop too small", step=step)
    return Crop(page.image, page_number, page.clip, step=step, artifact_id=page.artifact_id)


async def _recognize(
    math: ToolboxMathClient, crop: Crop, *, use_remote_cache: bool | None
) -> Recognition:
    """Recognize the stored crop by reference, or upload its bytes without one."""
    if crop.artifact_id is not None:
        found = await math.recognize_v2_result(
            artifact_id=crop.artifact_id, use_remote_cache=use_remote_cache
        )
    else:
        assert crop.image is not None
        with tempfile.TemporaryDirectory(prefix="acessilia-formula-") as directory:
            path = Path(directory) / "formula.png"
            path.write_bytes(crop.image)
            found = await math.recognize_v2_result(
                file_path=path, use_remote_cache=use_remote_cache
            )
    return Recognition(
        found,
        Step(
            RECOGNIZE_CAPABILITY,
            math.recognize_v2_provider,
            {"separate_equation_number": True},
        ),
    )


async def run_steps(
    pdf: ToolboxPdfClient,
    math: ToolboxMathClient,
    source: Path | None,
    *,
    page_number: int,
    box: PageBox | None,
    artifact_id: str | None = None,
    candidate: int = 1,
    dpi: int = CROP_DPI,
    language: str = "pt-BR",
    use_remote_cache: bool | None = None,
) -> FormulaChain:
    """Crop, recognize, then convert and verbalize the ``candidate``-th candidate (1-based).

    Stops after the crop when there is none, and after recognition when there
    is no candidate of that rank.
    """
    if candidate < 1:
        raise ValueError("candidate is 1-based")
    crop = await _crop(
        pdf,
        source,
        page_number=page_number,
        box=box,
        artifact_id=artifact_id,
        dpi=dpi,
        use_remote_cache=use_remote_cache,
    )
    if crop.image is None:
        return FormulaChain(crop, None, "", None)
    found = await _recognize(math, crop, use_remote_cache=use_remote_cache)
    candidates = found.recognition.candidates
    if len(candidates) < candidate:
        return FormulaChain(crop, found, "", None)
    latex = candidates[candidate - 1].latex
    mathml = await convert(math, latex, use_remote_cache=use_remote_cache)
    spoken = await verbalize(
        math, latex, language=language, use_remote_cache=use_remote_cache
    )
    provider = math.transform_provider
    return FormulaChain(
        crop,
        found,
        latex,
        Speech(
            mathml,
            spoken,
            (
                Step(CONVERT_CAPABILITY, provider, {"direction": "latex-to-mathml"}),
                Step(VERBALIZE_CAPABILITY, provider, {"language": language}),
            ),
        ),
    )
