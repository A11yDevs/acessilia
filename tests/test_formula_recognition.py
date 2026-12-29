"""Formula crops the extractor left without LaTeX are recognized before planning.

"Without LaTeX" includes text-layer text (``s(t) = s0 + v0t + 1 2 at2``): a
recognition replaces it only when it agrees with it.

``math.recognize`` (PP-FormulaNet) runs first and the vision model is the
fallback, so a Toolbox outage degrades to the previous behavior instead of
leaving the formula without content.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

import pytest
from visual_context_support import unavailable

from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.capability_records import capability_failure_counts
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    LOG_PDDL_FORMULA_RECOGNIZE_EMPTY,
    LOG_PDDL_FORMULA_RECOGNIZE_UNAVAILABLE,
    LOG_PDDL_FORMULAS_FELL_BACK_TO_VISION,
)
from acessilia_core.i18n.stage_messages import (
    STAGE_ENRICHING_FORMULAS,
    STAGE_PAGE,
    STAGE_RECOGNIZING_FORMULA,
)
from acessilia_core.pipeline.enrichment import formulas as formula_stage
from acessilia_core.toolbox.toolbox_math_tools import MathCapabilityUnavailable
from acessilia_sdk.toolbox import (
    ToolboxInvalidInput,
    ToolboxProviderExecutionFailed,
    ToolboxProviderUnavailable,
)
from tests.core_config_support import (
    document_config,
    model_config,
    toolbox_config,
    vision_config,
)
from tests.pddl_support import (
    build_element,
    build_manifest,
    build_obligation,
    install_formula_recognizer,
)

#: The provenance the shared stand-in reports for ``math.recognize@2``.
PROVENANCE = {
    "capability": "math.recognize",
    "capability_version": 2,
    "provider": "rapid-latex-ocr",
    "provider_version": "1.0.4",
    "docstruct_version": "0.6.2",
    "cache_hit": False,
    "recognition_mode": "remote_ocr",
}


def _formula_manifest(*texts: str | None, metadata: dict | None = None):
    if not texts:
        texts = (None,)
    elements = [
        build_element(
            f"formula-{index}",
            "formula",
            text=text,
            metadata=dict(metadata or {}),
            reading_order=index + 1,
        )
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


class FakeVision:
    """Stands in for ``VisionAgent``; records the calls the enrichment makes."""

    calls: ClassVar[list[dict]] = []
    output: ClassVar[VisionOutput | None] = None

    def __init__(self, mode: str, *, region_cache, toolbox, models) -> None:
        self.mode = mode

    async def describe_region(self, **kwargs):
        type(self).calls.append(kwargs)
        return type(self).output


@pytest.fixture(autouse=True)
def reset_vision():
    FakeVision.calls = []
    FakeVision.output = None
    yield
    FakeVision.calls = []
    FakeVision.output = None


@pytest.fixture(autouse=True)
def fake_vision(monkeypatch):
    monkeypatch.setattr(formula_stage, "VisionAgent", FakeVision)


def _crop(image: bytes | None = b"png", artifact_id: str | None = "sha256:" + "a" * 64):
    """A crop for the fake renderer: bytes for the vision fallback and an artifact."""
    from acessilia_core.pipeline.formula_crop import FormulaCrop

    if image is None:
        return None
    return FormulaCrop(image, 1, (0.0, 0.0, 100.0, 40.0), artifact_id=artifact_id)


@pytest.fixture
def cropped(monkeypatch):
    """A crop for every formula, so no test needs a real PDF render."""
    monkeypatch.setattr(
        formula_stage, "_formula_recognition_crop", lambda *args, **kwargs: (_crop(), 1)
    )


@pytest.mark.asyncio
async def test_formula_crop_is_recognized_by_math_recognize(monkeypatch, cropped):
    manifest = _formula_manifest()
    calls = []

    def recognize(image, **kwargs):
        calls.append((image, kwargs.get("raise_on_unavailable")))
        return [{"latex": "$E=mc^2$", "confidence": 0.97}]

    install_formula_recognizer(monkeypatch, recognize)

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    assert element.text == "E=mc^2"
    assert element.metadata["formula_recognition"] == {
        "method": "math.recognize",
        "confidence": 0.97,
        "provenance": PROVENANCE,
    }
    assert calls == [(b"png", True)]
    assert FakeVision.calls == []


@pytest.mark.asyncio
async def test_unavailable_recognizer_falls_back_to_vision(monkeypatch, cropped):
    manifest = _formula_manifest()
    FakeVision.output = VisionOutput(
        kind="formula", formula_latex=r"\frac{a}{b}", language="und", confidence=0.8
    )

    def recognize(image, **kwargs):
        raise MathCapabilityUnavailable(
            "math.recognize", ToolboxProviderUnavailable("offline")
        )

    install_formula_recognizer(monkeypatch, recognize)

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    assert element.text == r"\frac{a}{b}"
    assert element.metadata["formula_recognition"]["method"] == "vision"
    assert len(FakeVision.calls) == 1
    assert FakeVision.calls[0]["classification"] == "formula"
    # The agent gives a formula its own budget, whatever the caller asks (#1274).
    assert "full_budget" not in FakeVision.calls[0]
    # Read by the fallback because math.recognize was down: not cached.
    assert element.metadata["formula_recognition_failure"] == "recognizer_unavailable"


def _capture_logs(level: str) -> tuple[list[tuple[str, str]], int]:
    from acessilia_core.logger import logger

    records: list[tuple[str, str]] = []
    sink = logger.add(
        lambda message: records.append(
            (message.record["level"].name, message.record["message"])
        ),
        level=level,
    )
    return records, sink


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", [r"\tag{1}", r"\quad(1)", " (1)"])
async def test_recognition_separates_equation_number(monkeypatch, cropped, suffix):
    manifest = _formula_manifest()
    install_formula_recognizer(
        monkeypatch,
        lambda image, **kwargs: [{"latex": r"x=\frac{a}{b}" + suffix}],
    )
    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    element = manifest.elements[0]
    assert element.text == r"x=\frac{a}{b}"
    assert element.metadata["equation_number"] == "1"


@pytest.mark.asyncio
async def test_source_equation_number_survives_unlabelled_recognition(monkeypatch, cropped):
    manifest = _formula_manifest("x = a / b")
    manifest.elements[0].metadata["equation_number"] = "7"
    install_formula_recognizer(
        monkeypatch,
        lambda image, **kwargs: [{"latex": r"x=\frac{a}{b}"}],
    )
    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    element = manifest.elements[0]
    assert element.text == r"x=\frac{a}{b}"
    assert element.metadata["equation_number"] == "7"
    assert element.metadata["formula_recognition"]["method"] == "math.recognize"


@pytest.mark.asyncio
async def test_vision_equation_number_is_preserved(monkeypatch, cropped):
    manifest = _formula_manifest()
    install_formula_recognizer(monkeypatch, lambda image, **kwargs: [])
    FakeVision.output = VisionOutput(
        kind="formula", formula_latex=r"x=\frac{a}{b}\tag{2}",
        language="und", confidence=0.8,
    )
    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    element = manifest.elements[0]
    assert element.text == r"x=\frac{a}{b}"
    assert element.metadata["equation_number"] == "2"
    assert element.metadata["formula_recognition"]["method"] == "vision"


@pytest.mark.asyncio
@pytest.mark.parametrize("metadata", [{}, {"latex_markup": True}])
async def test_existing_latex_is_not_recognized(monkeypatch, metadata):
    """The extraction separated the label (``document.structure.arrange@1``);
    ``latex_markup`` keeps that ``x=y\\tag{1}`` came as LaTeX."""
    text = "x=y" if metadata else r"x=\frac{a}{b}"
    manifest = _formula_manifest(text)
    manifest.elements[0].metadata.update(metadata, equation_number="1")

    def unexpected(*args, **kwargs):
        pytest.fail("Existing LaTeX must not invoke recognition")

    install_formula_recognizer(monkeypatch, unexpected)
    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    assert manifest.elements[0].text == text
    assert manifest.elements[0].metadata["equation_number"] == "1"


@pytest.mark.asyncio
async def test_a_refused_image_is_logged_without_reading_as_an_outage(monkeypatch, cropped):
    """The Toolbox refusing the image is not an outage: each formula that hits
    it logs a DEBUG line and the document gets one INFO line naming the
    version-2 provider (#1131).

    ``math.recognize@2`` publishes an explicit outcome, so an answer without a
    reading is no longer "the provider found nothing": that case is either the
    provider's own ``legitimate_absence`` (no fallback) or invalid output (502).
    What remains is the refusal, which the seam reports as no answer.
    """
    from acessilia_core.logger import logger
    from backend.config.settings import settings

    manifest = _formula_manifest(None, None)
    FakeVision.output = VisionOutput(
        kind="formula", formula_latex="x^2", language="und", confidence=0.7
    )
    calls = _refusing_recognizer(monkeypatch)
    monkeypatch.setattr(
        settings, "toolbox_math_recognize_v2_provider", "rapid-latex-ocr"
    )
    records, sink = _capture_logs("DEBUG")
    try:
        await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    finally:
        logger.remove(sink)

    assert calls == [b"png", b"png"]
    assert len(FakeVision.calls) == 2
    assert [
        element.metadata["formula_recognition"]["method"] for element in manifest.elements
    ] == ["vision", "vision"]
    per_formula = [
        t(LOG_PDDL_FORMULA_RECOGNIZE_EMPTY).format(
            element_id=element.id, page=1, provider="rapid-latex-ocr"
        )
        for element in manifest.elements
    ]
    assert sorted(message for level, message in records if level == "DEBUG") == sorted(
        per_formula
    )
    summary = t(LOG_PDDL_FORMULAS_FELL_BACK_TO_VISION).format(
        count=2, total=2, provider="rapid-latex-ocr"
    )
    assert [message for level, message in records if level == "INFO"].count(summary) == 1


@pytest.mark.asyncio
async def test_an_empty_provider_setting_logs_the_registry_default(monkeypatch, cropped):
    from acessilia_core.logger import logger
    from acessilia_sdk.toolbox.capabilities import provider_default
    from backend.config.settings import settings

    manifest = _formula_manifest()
    _refusing_recognizer(monkeypatch)
    monkeypatch.setattr(settings, "toolbox_math_recognize_v2_provider", "")
    records, sink = _capture_logs("INFO")
    try:
        await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    finally:
        logger.remove(sink)

    default = provider_default("toolbox_math_recognize_v2_provider")
    assert default
    assert (
        "INFO",
        t(LOG_PDDL_FORMULAS_FELL_BACK_TO_VISION).format(count=1, total=1, provider=default),
    ) in records


@pytest.mark.asyncio
async def test_an_outage_logs_no_empty_answer_line(monkeypatch, cropped):
    from acessilia_core.logger import logger

    manifest = _formula_manifest(None, None)

    def recognize(image, **kwargs):
        raise MathCapabilityUnavailable(
            "math.recognize", ToolboxProviderUnavailable("offline")
        )

    install_formula_recognizer(monkeypatch, recognize)
    records, sink = _capture_logs("DEBUG")
    try:
        await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    finally:
        logger.remove(sink)

    messages = [message for _, message in records]
    unavailable = t(LOG_PDDL_FORMULA_RECOGNIZE_UNAVAILABLE).split("({error})")[0]
    assert sum(message.startswith(unavailable) for message in messages) == 1
    empty = t(LOG_PDDL_FORMULA_RECOGNIZE_EMPTY).split("({provider})")[1]
    fell_back = t(LOG_PDDL_FORMULAS_FELL_BACK_TO_VISION).split("({provider})")[1]
    assert not any(message.endswith((empty, fell_back)) for message in messages)


@pytest.mark.asyncio
async def test_an_outage_is_paid_once_per_document(monkeypatch, cropped):
    manifest = _formula_manifest(None, None)
    calls = []
    FakeVision.output = VisionOutput(
        kind="formula", formula_latex="x^2", language="und", confidence=0.7
    )

    def recognize(image, **kwargs):
        calls.append(image)
        raise MathCapabilityUnavailable(
            "math.recognize", ToolboxProviderUnavailable("offline")
        )

    install_formula_recognizer(monkeypatch, recognize)

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    assert calls == [b"png"]
    assert [element.text for element in manifest.elements] == ["x^2", "x^2"]
    assert len(FakeVision.calls) == 2


@pytest.fixture
def crop_per_formula(monkeypatch):
    """Each formula's crop holds its own id, so a stand-in can fail on one of them."""
    monkeypatch.setattr(
        formula_stage, "_formula_recognition_crop",
        lambda _source, element, **kwargs: (_crop(element.id.encode()), 1),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("failing", [0, 1, 2])
@pytest.mark.parametrize("vision_reads", [True, False])
async def test_a_provider_that_fails_on_one_crop_still_reads_the_others(
    monkeypatch, crop_per_formula, failing, vision_reads
):
    """The first call, which the others wait for, included."""
    from acessilia_core.logger import logger
    from acessilia_core.pipeline.visual_failures import _visual_failures

    manifest = _formula_manifest(None, None, None)
    if vision_reads:
        FakeVision.output = VisionOutput(kind="formula", formula_latex="v", language="und", confidence=0.7)
    calls = []

    def recognize(image, **kwargs):
        calls.append(image)
        if image == f"formula-{failing}".encode():
            raise ToolboxProviderExecutionFailed("no_formula_recognized")
        return [{"latex": "x", "confidence": 0.9}]

    install_formula_recognizer(monkeypatch, recognize)
    records, sink = _capture_logs("INFO")
    try:
        await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    finally:
        logger.remove(sink)

    assert sorted(calls) == [b"formula-0", b"formula-1", b"formula-2"]
    assert len(FakeVision.calls) == 1
    failed = manifest.elements.pop(failing)
    assert [element.text for element in manifest.elements] == ["x", "x"]
    assert all("formula_recognition_failure" not in element.metadata for element in manifest.elements)
    # Neither an absence nor an answer without LaTeX, and the run is not cached.
    if vision_reads:
        assert failed.text == "v" and failed.metadata["formula_recognition_failure"] == "recognizer_failed"
    else:
        assert not failed.text and failed.metadata["formula_recognition_failure"] == "model_failed"
    manifest.elements = [failed]
    assert _visual_failures(manifest)["formulas"]
    warnings = [message for level, message in records if level == "WARNING"]
    assert sum(failed.id in message and "no_formula_recognized" in message for message in warnings) == 1
    fell_back = t(LOG_PDDL_FORMULAS_FELL_BACK_TO_VISION).split("({provider})")[1]
    assert not any(message.endswith(fell_back) for _, message in records)


@pytest.mark.asyncio
async def test_every_crop_failing_still_asks_for_each_one(monkeypatch, crop_per_formula):
    manifest = _formula_manifest(None, None, None)
    calls = []

    def recognize(image, **kwargs):
        calls.append(image)
        raise ToolboxProviderExecutionFailed("failed")

    install_formula_recognizer(monkeypatch, recognize)
    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_an_outage_after_the_first_formula_falls_back_to_vision(monkeypatch, cropped):
    manifest = _formula_manifest(None, None)
    FakeVision.output = VisionOutput(
        kind="formula", formula_latex="y", language="und", confidence=0.7
    )
    calls = []

    def recognize(image, **kwargs):
        calls.append(image)
        if len(calls) == 1:
            return [{"latex": "x", "confidence": 0.9}]
        raise MathCapabilityUnavailable(
            "math.recognize", ToolboxProviderUnavailable("offline")
        )

    install_formula_recognizer(monkeypatch, recognize)

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(concurrency=1), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    assert len(calls) == 2
    assert [
        element.metadata["formula_recognition"]["method"]
        for element in manifest.elements
    ] == ["math.recognize", "vision"]
    assert [element.text for element in manifest.elements] == ["x", "y"]


@pytest.mark.asyncio
async def test_formulas_that_already_have_latex_are_left_alone(monkeypatch, cropped):
    manifest = _formula_manifest("$x=1$")
    calls = []

    def recognize(image, **kwargs):
        calls.append(image)
        return []

    install_formula_recognizer(monkeypatch, recognize)

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    assert calls == []
    assert FakeVision.calls == []
    assert manifest.elements[0].text == "$x=1$"
    assert "formula_recognition" not in manifest.elements[0].metadata


@pytest.mark.asyncio
async def test_a_formula_without_a_crop_is_skipped(monkeypatch):
    manifest = _formula_manifest()
    monkeypatch.setattr(
        formula_stage, "_formula_recognition_crop", lambda *args, **kwargs: (None, 1)
    )

    def unexpected(*args, **kwargs):
        pytest.fail("recognition must not run without a crop")

    install_formula_recognizer(monkeypatch, unexpected)

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    assert manifest.elements[0].text is None
    assert FakeVision.calls == []


@pytest.mark.asyncio
async def test_a_vision_description_reclassifies_the_formula(monkeypatch, cropped):
    manifest = _formula_manifest()
    FakeVision.output = VisionOutput(
        kind="description", description="A chart", language="en", confidence=0.9
    )

    install_formula_recognizer(
        monkeypatch,
        lambda image, **kwargs: [{"latex": "", "confidence": 0.1}],
    )

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    assert manifest.elements[0].text == "A chart"
    assert manifest.elements[0].type == "picture"
    assert manifest.elements[0].metadata["vision_description_complete"] is True
    assert manifest.obligations[0].kind == "describe-image"
    assert "formula_recognition" not in manifest.elements[0].metadata


@pytest.mark.asyncio
async def test_formula_progress_reports_each_formula(monkeypatch, cropped):
    manifest = _formula_manifest(None, None)
    install_formula_recognizer(
        monkeypatch,
        lambda image, **kwargs: [{"latex": "x", "confidence": 1.0}],
    )
    messages: list[str] = []

    async def status_callback(message: str) -> None:
        messages.append(message)

    await formula_stage._enrich_formula_latex(
        manifest,
        Path("/tmp/doc.pdf"),
        mode="medio", document=document_config(),
        status_callback=status_callback,
        vision=vision_config(),
        toolbox=toolbox_config(),
        models=model_config(), region_cache=None
    )

    expected = [
        t(STAGE_RECOGNIZING_FORMULA).format(
            current=current,
            total=2,
            pages=t(STAGE_PAGE).format(page=1),
        )
        for current in (1, 2)
    ]
    # Concurrency leaves the per-formula order free. The step itself is
    # announced by its method, ``formula-recognizer``, once (#851 review), so
    # the stage reports only each formula.
    assert t(STAGE_ENRICHING_FORMULAS) not in messages
    assert sorted(messages) == sorted(expected)


TEXT_LAYER = "s(t) = s0 + v0t + 1\n2\nat2, t > 0,"
FAITHFUL = r"s(t) = s_0 + v_0 t + \frac{1}{2} a t^2, \quad t > 0,"
MISREAD = r"x^2 + y^2 = 1"


def _recognizer(monkeypatch, latex):
    calls = []

    def recognize(image, **kwargs):
        calls.append(image)
        return [{"latex": latex}]

    install_formula_recognizer(monkeypatch, recognize)
    return calls


@pytest.mark.asyncio
async def test_a_text_layer_formula_is_replaced_by_its_recognition(monkeypatch, cropped):
    manifest = _formula_manifest(TEXT_LAYER)
    calls = _recognizer(monkeypatch, FAITHFUL)

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    assert calls == [b"png"]
    assert element.text == FAITHFUL
    # The replaced text exactly as the extractor delivered it, newlines included.
    assert element.metadata["formula_text_layer"] == TEXT_LAYER
    assert element.metadata["formula_recognition"] == {
        "method": "math.recognize",
        "confidence": None,
        "text_agreement": 1.0,
        "provenance": PROVENANCE,
    }
    assert FakeVision.calls == []


@pytest.mark.asyncio
async def test_a_misread_falls_back_to_vision(monkeypatch, cropped):
    manifest = _formula_manifest(TEXT_LAYER)
    _recognizer(monkeypatch, MISREAD)
    FakeVision.output = VisionOutput(
        kind="formula", formula_latex=FAITHFUL, language="und", confidence=0.8
    )

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    recognition = element.metadata["formula_recognition"]
    assert element.text == FAITHFUL
    assert recognition["method"] == "vision"
    assert recognition["text_agreement"] == 1.0
    assert recognition["rejected"]["math.recognize"] < 0.5


@pytest.mark.asyncio
async def test_without_an_agreeing_recognition_the_text_layer_stays(monkeypatch, cropped):
    manifest = _formula_manifest(TEXT_LAYER)
    _recognizer(monkeypatch, MISREAD)
    FakeVision.output = VisionOutput(
        kind="formula", formula_latex=r"\int_0^1 f", language="und", confidence=0.8
    )

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    assert element.text == TEXT_LAYER
    assert "formula_text_layer" not in element.metadata
    recognition = element.metadata["formula_recognition"]
    assert recognition["method"] == "text-layer"
    assert set(recognition["rejected"]) == {"math.recognize", "vision"}


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [TEXT_LAYER, ""])
async def test_a_vision_reading_the_toolbox_could_not_compare(monkeypatch, cropped, text):
    """Without the comparison the text layer stays, and nothing is recorded as
    refused; without a text layer there is nothing to compare (#1305)."""
    async def no_answer(*_args, **_kwargs):
        return None

    monkeypatch.setattr(formula_stage, "check_formula_reading", no_answer)
    manifest = _formula_manifest(text)
    _recognizer(monkeypatch, MISREAD) if text else install_formula_recognizer(monkeypatch, lambda image, **kwargs: [])
    FakeVision.output = VisionOutput(kind="formula", formula_latex=FAITHFUL, language="und", confidence=0.8)

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    assert element.text == (text or FAITHFUL)
    if text:
        assert element.metadata["formula_recognition_failure"] == "recognizer_unavailable"
        assert "formula_recognition" not in element.metadata
        assert set(element.metadata["formula_recognition_pending"]["rejected"]) == {"math.recognize"}
        assert formula_stage.formulas_needing_recognition(manifest) == [element]


@pytest.mark.asyncio
@pytest.mark.parametrize(("latex", "method"), [(FAITHFUL, "vision"), (r"\int_0^1 f", "text-layer")])
async def test_a_resumed_run_compares_the_reading_an_outage_left(monkeypatch, cropped, visual_context, latex, method):
    """RV-02 (#1320): the refusal of the first reader closed the formula for good."""
    async def enrich():
        await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    manifest = _formula_manifest(TEXT_LAYER)
    _recognizer(monkeypatch, MISREAD)
    FakeVision.output = VisionOutput(kind="formula", formula_latex=latex, language="und", confidence=0.8)
    visual_context.fail_with = unavailable()
    await enrich()
    assert capability_failure_counts(manifest) == {"ToolboxProviderUnavailable": 1}

    visual_context.fail_with = None
    await enrich()
    [element] = manifest.elements
    assert element.metadata["formula_recognition"]["method"] == method
    assert "math.recognize" in element.metadata["formula_recognition"]["rejected"]
    assert not {"formula_recognition_failure", "formula_recognition_pending"} & set(element.metadata)
    assert capability_failure_counts(manifest) == {}
    assert formula_stage.formulas_needing_recognition(manifest) == []


@pytest.mark.asyncio
async def test_a_reading_the_toolbox_refuses_is_not_tried_for_ever(monkeypatch, cropped, visual_context):
    manifest = _formula_manifest(TEXT_LAYER)
    _recognizer(monkeypatch, MISREAD)
    FakeVision.output = VisionOutput(kind="formula", formula_latex=FAITHFUL, language="und", confidence=0.8)
    visual_context.fail_with = ToolboxInvalidInput("refused")

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    [element] = manifest.elements
    assert element.text == TEXT_LAYER
    assert element.metadata["formula_recognition"]["rejected"]["vision"] is None
    assert "formula_recognition_failure" not in element.metadata


@pytest.mark.asyncio
async def test_the_agreement_floor_is_configurable(monkeypatch, cropped):
    manifest = _formula_manifest(TEXT_LAYER)
    _recognizer(monkeypatch, MISREAD)

    await formula_stage._enrich_formula_latex(
        manifest,
        Path("/tmp/doc.pdf"),
        mode="medio",
        document=document_config(formula_text_agreement_min=0.0),
        vision=vision_config(),
        toolbox=toolbox_config(),
        models=model_config(), region_cache=None
    )

    assert manifest.elements[0].text == MISREAD
    assert FakeVision.calls == []


@pytest.mark.asyncio
async def test_a_formula_without_text_has_nothing_to_agree_with(monkeypatch, cropped):
    manifest = _formula_manifest()
    _recognizer(monkeypatch, MISREAD)

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    assert element.text == MISREAD
    assert "formula_text_layer" not in element.metadata
    assert "text_agreement" not in element.metadata["formula_recognition"]


@pytest.mark.asyncio
async def test_unicode_scripts_in_the_text_layer_agree(monkeypatch, cropped):
    """Word-exported text layers carry x² and v₀ for x^2 and v_0."""
    manifest = _formula_manifest("s(t) = s₀ + v₀t + ½at², t > 0")
    _recognizer(monkeypatch, r"s(t) = s_0 + v_0 t + \frac{1}{2} a t^2, \quad t > 0")

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    recognition = manifest.elements[0].metadata["formula_recognition"]
    assert recognition["method"] == "math.recognize"
    assert recognition["text_agreement"] >= 0.9


@pytest.mark.asyncio
async def test_a_recognition_without_evidence_is_refused(monkeypatch, cropped):
    """Text-layer text with no visible symbol gives no evidence either way."""
    manifest = _formula_manifest("( )")
    _recognizer(monkeypatch, "()")

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    assert element.text == "( )"
    assert element.metadata["formula_recognition"] == {
        "method": "text-layer",
        "rejected": {"math.recognize": None},
    }


def _refusing_recognizer(monkeypatch):
    """The seam's answer for an image the Toolbox refused: no recognition."""
    calls = []

    def recognize(image, **kwargs):
        calls.append(image)
        return None

    monkeypatch.setattr(formula_stage, "toolbox_recognize_formula", recognize)
    return calls


def _recognizer_answers(monkeypatch, candidates):
    calls = []

    def recognize(image, **kwargs):
        calls.append(image)
        return candidates

    install_formula_recognizer(monkeypatch, recognize)
    return calls


@pytest.mark.asyncio
async def test_a_lower_ranked_candidate_that_agrees_is_used(monkeypatch, cropped):
    """The gate tries every candidate before paying for vision (#269)."""
    manifest = _formula_manifest(TEXT_LAYER)
    _recognizer_answers(monkeypatch, [
        {"latex": MISREAD, "confidence": 0.9},
        {"latex": FAITHFUL, "confidence": 0.6},
    ])

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    recognition = element.metadata["formula_recognition"]
    assert element.text == FAITHFUL
    assert recognition["method"] == "math.recognize"
    assert recognition["rank"] == 2
    assert recognition["confidence"] == 0.6
    assert set(recognition["rejected"]) == {"math.recognize"}
    assert FakeVision.calls == []


@pytest.mark.asyncio
async def test_vision_runs_only_when_no_candidate_agrees(monkeypatch, cropped):
    manifest = _formula_manifest(TEXT_LAYER)
    _recognizer_answers(monkeypatch, [
        {"latex": MISREAD, "confidence": 0.9},
        {"latex": r"\int_0^1 f", "confidence": 0.5},
    ])
    FakeVision.output = VisionOutput(
        kind="formula", formula_latex=FAITHFUL, language="und", confidence=0.8
    )

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    recognition = manifest.elements[0].metadata["formula_recognition"]
    assert recognition["method"] == "vision"
    assert set(recognition["rejected"]) == {"math.recognize", "math.recognize#2"}
    assert len(FakeVision.calls) == 1


@pytest.mark.asyncio
async def test_bare_scripts_in_the_text_layer_are_recognized(monkeypatch, cropped):
    """A caret in the text layer is not LaTeX: the formula is recognized and gated (#268)."""
    text_layer = "vm2(h) = (s(2 + h) − s(2)) / ((2 + h) − 2) = ((2 + h)^3 − 2^8) / h"
    recognized = r"vm_{2}(h)=\frac{s(2+h)-s(2)}{(2+h)-2}=\frac{(2+h)^{3}-2^{8}}{h}"
    manifest = _formula_manifest(text_layer)
    calls = _recognizer(monkeypatch, recognized)

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    assert calls == [b"png"]
    assert element.text == recognized
    assert element.metadata["formula_text_layer"] == text_layer
    assert element.metadata["formula_recognition"]["text_agreement"] >= 0.9


@pytest.mark.asyncio
async def test_latex_with_grouped_scripts_is_left_alone(monkeypatch, cropped):
    """Grouped scripts are markup: the formula keeps its LaTeX without a call (#268)."""
    manifest = _formula_manifest("x^{2} + y_{1}")
    calls = _recognizer(monkeypatch, "anything")

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    assert calls == []
    assert manifest.elements[0].text == "x^{2} + y_{1}"


@pytest.mark.asyncio
async def test_a_misconfigured_recognizer_fails_the_enrichment_visibly(monkeypatch, cropped):
    """Not "no formula" (#402 step 7, P6).

    With an unusable endpoint configuration, the real ``toolbox_recognize_formula``
    raises instead of answering ``[]``. On develop the crop fell through to the
    vision fallback as if nothing had been recognized, and the cause was only a
    warning. Here the enrichment's TaskGroup re-raises it, like any other
    failure of the formula, picture and table enrichments.
    """
    from backend.config.settings import settings

    monkeypatch.setattr(settings, "toolbox_base_urls", "not-a-url")
    manifest = _formula_manifest()

    with pytest.raises(ExceptionGroup) as raised:
        await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    assert [type(error) for error in raised.value.exceptions] == [ValueError]
    assert FakeVision.calls == []
    assert "formula_recognition" not in manifest.elements[0].metadata


# Characterization of the vision fallback's other outcomes (#402), written on
# develop before _enrich_formula_latex was split.


@pytest.mark.asyncio
async def test_a_failed_vision_fallback_leaves_the_formula_and_records_nothing(monkeypatch, cropped):
    manifest = _formula_manifest()
    FakeVision.output = None
    install_formula_recognizer(monkeypatch, lambda image, **kwargs: [])

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    assert element.type == "formula" and element.text is None
    assert "formula_recognition" not in element.metadata
    assert len(FakeVision.calls) == 1
    # No answer from the model: the run is not cached (#544 review).
    assert element.metadata["formula_recognition_failure"] == "model_failed"


@pytest.mark.asyncio
async def test_an_uncertain_description_does_not_reclassify(monkeypatch, cropped):
    manifest = _formula_manifest()
    FakeVision.output = VisionOutput(kind="description", description="A chart", language="en",
                                     confidence=0.4, classification_uncertain=True)
    install_formula_recognizer(monkeypatch, lambda image, **kwargs: [])

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    assert element.type == "formula" and element.text is None
    assert "formula_recognition" not in element.metadata
    assert [o.kind for o in manifest.obligations] == ["verbalize-formula"]
    # An answer, even an uncertain one, is not an outage.
    assert "formula_recognition_failure" not in element.metadata


@pytest.mark.asyncio
async def test_a_vision_reading_records_its_method_and_confidence(monkeypatch, cropped):
    manifest = _formula_manifest()
    FakeVision.output = VisionOutput(kind="formula", formula_latex="$$x+1$$", language="en", confidence=0.6)
    install_formula_recognizer(monkeypatch, lambda image, **kwargs: [])

    await formula_stage._enrich_formula_latex(manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(), vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    assert element.text == "x+1"
    assert element.metadata["formula_recognition"] == {"method": "vision", "confidence": 0.6}
    assert "formula_text_layer" not in element.metadata



@pytest.mark.asyncio
async def test_a_reading_after_the_outage_clears_its_failure(monkeypatch, cropped):
    """A resumed run whose recognition succeeds no longer counts the old outage."""
    manifest = _formula_manifest(metadata={"formula_recognition_failure": "model_failed"})
    install_formula_recognizer(monkeypatch, lambda image, **kwargs: [{"latex": "x", "confidence": 0.9}])

    await formula_stage._enrich_formula_latex(
        manifest, Path("/tmp/doc.pdf"), mode="medio", document=document_config(),
        vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None
    )

    assert "formula_recognition_failure" not in manifest.elements[0].metadata
