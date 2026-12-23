"""The formula handler on ``math.recognize@2`` (#1131, C-08).

The step reads the capability's published document instead of a bare list, so
the four cases the migration turns on are pinned here at the handler's own
level:

- a cancellation is terminal and reaches no fallback (ADR-0035);
- an answer outside the provider's contract is a defect and reaches none either
  (ADR-0040);
- ``legitimate_absence`` is a successful answer: the region holds no formula, so
  the vision model is not paid to guess again;
- the provenance the capability reported is kept on the formula.

Offline: the seam (``toolbox_math_tools.toolbox_recognize_formula``) is replaced
by a stand-in, and the vision model by one that records its calls.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

import pytest

from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.pipeline.enrichment import formulas as formula_stage
from acessilia_sdk.toolbox.clients.math import (
    MathRecognition,
    RecognitionCandidate,
    RecognitionProvenance,
)
from acessilia_sdk.toolbox.errors import (
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
)
from tests.core_config_support import (
    document_config,
    model_config,
    toolbox_config,
    vision_config,
)
from tests.pddl_support import build_element, build_manifest, build_obligation

#: What the capability reports for the reading every case below starts from.
PROVENANCE = RecognitionProvenance(
    capability="math.recognize",
    capability_version=2,
    provider="rapid-latex-ocr",
    provider_version="0.1",
    docstruct_version="0.6.2",
    cache_hit=False,
    recognition_mode="remote_ocr",
)


class RecordingVision:
    """Stands in for ``VisionAgent`` and records whether it was asked anything."""

    calls: ClassVar[list[dict]] = []
    output: ClassVar[VisionOutput | None] = None

    def __init__(self, mode: str, *, region_cache, toolbox, models) -> None:
        self.mode = mode

    async def describe_region(self, **kwargs):
        type(self).calls.append(kwargs)
        return type(self).output


@pytest.fixture(autouse=True)
def vision(monkeypatch):
    RecordingVision.calls = []
    RecordingVision.output = None
    monkeypatch.setattr(formula_stage, "VisionAgent", RecordingVision)
    yield
    RecordingVision.calls = []
    RecordingVision.output = None


@pytest.fixture(autouse=True)
def cropped(monkeypatch):
    """A rendered crop per formula: bytes for the fallback, an artifact to reference."""
    from acessilia_core.pipeline.formula_crop import FormulaCrop

    monkeypatch.setattr(
        formula_stage,
        "_formula_recognition_crop",
        lambda *args, **kwargs: (
            FormulaCrop(b"png", 1, (0.0, 0.0, 100.0, 40.0), artifact_id="sha256:" + "a" * 64),
            1,
        ),
    )


def _manifest(*texts: str | None):
    if not texts:
        texts = (None,)
    elements = [
        build_element(f"formula-{index}", "formula", text=text, reading_order=index + 1)
        for index, text in enumerate(texts)
    ]
    return build_manifest(
        elements,
        [
            build_obligation(
                "verbalize-formula",
                [element.id for element in elements],
                ["mathml", "latex-verbalizer", "human-review"],
            )
        ],
    )


def _recognized(latex: str = r"\frac{a}{b}", label: str = "") -> MathRecognition:
    return MathRecognition(
        outcome="recognized",
        candidates=(RecognitionCandidate(latex, 0.9, None),),
        equation_number={"label": label, "stripped_latex": latex if label else ""},
        provenance=PROVENANCE,
    )


def _install(monkeypatch, answer):
    calls: list[tuple[bytes | None, str | None, str | None]] = []

    def recognize(image_bytes=None, *, artifact_id=None, text_layer_hint=None, toolbox, **kwargs):
        calls.append((image_bytes, artifact_id, text_layer_hint))
        outcome = answer()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(formula_stage, "toolbox_recognize_formula", recognize)
    return calls


async def _run(manifest):
    return await formula_stage._enrich_formula_latex(
        manifest,
        Path("/tmp/doc.pdf"),
        mode="medio",
        document=document_config(),
        vision=vision_config(),
        toolbox=toolbox_config(),
        models=model_config(),
        region_cache=None,
    )


@pytest.mark.asyncio
async def test_the_region_travels_by_artifact_reference(monkeypatch) -> None:
    manifest = _manifest()
    calls = _install(monkeypatch, _recognized)

    await _run(manifest)

    [(image, artifact_id, hint)] = calls
    assert artifact_id == "sha256:" + "a" * 64
    assert image == b"png"  # the fallback's bytes, never re-uploaded
    assert hint is None  # a formula without text has nothing to compare with
    assert manifest.elements[0].text == r"\frac{a}{b}"


@pytest.mark.asyncio
async def test_the_reading_keeps_the_capability_provenance(monkeypatch) -> None:
    manifest = _manifest()
    _install(monkeypatch, _recognized)

    await _run(manifest)

    recognition = manifest.elements[0].metadata["formula_recognition"]
    assert recognition["method"] == "math.recognize"
    assert recognition["provenance"] == {
        "capability": "math.recognize",
        "capability_version": 2,
        "provider": "rapid-latex-ocr",
        "provider_version": "0.1",
        "docstruct_version": "0.6.2",
        "cache_hit": False,
        "recognition_mode": "remote_ocr",
    }


@pytest.mark.asyncio
async def test_the_equation_number_is_the_one_the_capability_separated(monkeypatch) -> None:
    manifest = _manifest()
    _install(monkeypatch, lambda: _recognized(r"\frac{a}{b}", label="7"))

    await _run(manifest)

    element = manifest.elements[0]
    assert element.text == r"\frac{a}{b}"
    assert element.metadata["equation_number"] == "7"


@pytest.mark.asyncio
async def test_a_source_label_is_not_overwritten_by_the_recognized_one(monkeypatch) -> None:
    """``preserve_equation_number``'s rule survives the migration."""
    manifest = _manifest()
    manifest.elements[0].metadata["equation_number"] = "3"
    _install(monkeypatch, lambda: _recognized(r"\frac{a}{b}", label="7"))

    await _run(manifest)

    assert manifest.elements[0].metadata["equation_number"] == "3"


@pytest.mark.asyncio
async def test_legitimate_absence_is_a_success_and_pays_no_fallback(monkeypatch) -> None:
    manifest = _manifest("s(t) = s0 + v0t")
    _install(
        monkeypatch,
        lambda: MathRecognition(
            outcome="legitimate_absence",
            candidates=(),
            equation_number={"label": "", "stripped_latex": ""},
            provenance=PROVENANCE,
        ),
    )

    await _run(manifest)

    element = manifest.elements[0]
    # The provider stated that the region holds no formula: the formula keeps
    # its text, records why, and the vision model is not asked.
    assert element.text == "s(t) = s0 + v0t"
    assert element.metadata["formula_recognition_failure"] == "no_formula_in_region"
    assert "formula_recognition" not in element.metadata
    assert RecordingVision.calls == []


@pytest.mark.asyncio
async def test_a_cancellation_is_terminal_and_reaches_no_fallback(monkeypatch) -> None:
    manifest = _manifest()
    _install(
        monkeypatch,
        lambda: ToolboxOperationCancelled("operation_cancelled"),
    )

    with pytest.raises(BaseExceptionGroup) as raised:
        await _run(manifest)

    [cancelled] = raised.value.exceptions
    assert isinstance(cancelled, ToolboxOperationCancelled)
    assert RecordingVision.calls == []
    assert "formula_recognition_failure" not in manifest.elements[0].metadata


@pytest.mark.asyncio
async def test_output_outside_the_contract_is_a_defect_and_reaches_no_fallback(
    monkeypatch,
) -> None:
    manifest = _manifest()
    _install(
        monkeypatch,
        lambda: ToolboxProviderOutputInvalid("math.recognize@2 reported no candidate"),
    )

    with pytest.raises(BaseExceptionGroup) as raised:
        await _run(manifest)

    [invalid] = raised.value.exceptions
    assert isinstance(invalid, ToolboxProviderOutputInvalid)
    assert RecordingVision.calls == []
