"""A provider that fails is tried again once, and one that stays down is not
called for every remaining object.

006.pdf v5 lost every picture after slide 10 to a provider that went down
partway through the job, and each of them still paid up to two call
deadlines before it degraded.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from core_config_support import (
    document_config,
    model_config,
    toolbox_config,
    vision_config,
)
from pddl_support import (
    build_element as _element,
    build_manifest as _manifest,
    install_formula_recognizer,
)

from acessilia_core.agents.model_calls import ModelCallClosed, ModelCallRejected
from acessilia_core.agents.output_schemas import DataOutput, VisionOutput
from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.agents.salvage import ANSWER_CUT_OFF
from acessilia_core.pipeline import payload as pipeline_payload
from acessilia_core.pipeline.enrichment import common as enrichment_common
from acessilia_core.pipeline.enrichment.formulas import _enrich_formula_latex
from acessilia_core.pipeline.enrichment.pictures import _enrich_picture_descriptions
from acessilia_core.pipeline.enrichment.tables import _enrich_table_structures

_DESCRIPTION = VisionOutput(
    kind="description",
    description="An illustrated periodic table.",
    language="pt-BR",
    confidence=0.9,
)

_TABLE = DataOutput(
    kind="table",
    rows=[
        {"cells": [{"text": "Element", "scope": "col"}, {"text": "Mass", "scope": "col"}]},
        {"cells": [{"text": "H"}, {"text": "1"}]},
    ],
    language="pt-BR",
    confidence=0.9,
)


def _serial(**fields):
    """Serial calls, so the order of failures and answers is the script's."""
    return vision_config(**({"concurrency": 1, "breaker_threshold": 2} | fields))


def _vision(monkeypatch, answers, failure="TimeoutError: no answer"):
    """Answer each vision call with the next of ``answers`` (None is a failure)."""
    calls = []

    class FakeVision:
        def __init__(self, mode: str, *, region_cache, toolbox, models) -> None:
            self.mode = mode

        async def describe_region(self, *, errors=None, **kwargs):
            calls.append(kwargs)
            answer = answers[len(calls) - 1]
            if answer is None and errors is not None:
                errors.append(failure() if callable(failure) else failure)
            return answer

    monkeypatch.setattr("acessilia_core.pipeline.enrichment.formulas.VisionAgent", FakeVision)
    monkeypatch.setattr("acessilia_core.pipeline.enrichment.pictures.VisionAgent", FakeVision)
    # Pictures and tables crop through two modules now; the tests that run both
    # stages, or the formula fallback, need the fakes in both.
    for crop_user in (
        "acessilia_core.pipeline.enrichment.tables._extract_picture_bytes",
        "acessilia_core.pipeline.enrichment.pictures._extract_picture_bytes",
    ):
        monkeypatch.setattr(crop_user, lambda *_args, **_kwargs: (b"image-bytes", 1))
    return calls


def _data(monkeypatch, answers):
    """Answer each table reading with the next of ``answers`` (None is a failure)."""
    calls = []

    class FakeDataAgent:
        def __init__(self, **_kwargs):
            pass

        async def process_region(self, **kwargs):
            calls.append(kwargs)
            return answers[len(calls) - 1]

    monkeypatch.setattr("acessilia_core.pipeline.enrichment.tables.DataAgent", FakeDataAgent)
    return calls


def _rejecting_vision(monkeypatch, error: type[Exception] = ModelCallRejected):
    """Every vision call is rejected/rejected-closed, never reaching a provider."""
    calls = []

    class RejectingVision:
        def __init__(self, mode: str, *, region_cache, toolbox, models) -> None:
            self.mode = mode

        async def describe_region(self, **kwargs):
            calls.append(kwargs)
            raise error("model-call execution capacity is full")

    monkeypatch.setattr("acessilia_core.pipeline.enrichment.formulas.VisionAgent", RejectingVision)
    monkeypatch.setattr("acessilia_core.pipeline.enrichment.pictures.VisionAgent", RejectingVision)
    for crop_user in (
        "acessilia_core.pipeline.enrichment.tables._extract_picture_bytes",
        "acessilia_core.pipeline.enrichment.pictures._extract_picture_bytes",
    ):
        monkeypatch.setattr(crop_user, lambda *_args, **_kwargs: (b"image-bytes", 1))
    return calls


def _rejecting_data(monkeypatch, error: type[Exception] = ModelCallRejected):
    calls = []

    class RejectingDataAgent:
        def __init__(self, **_kwargs):
            pass

        async def process_region(self, **kwargs):
            calls.append(kwargs)
            raise error("model-call execution capacity is full")

    monkeypatch.setattr("acessilia_core.pipeline.enrichment.tables.DataAgent", RejectingDataAgent)
    monkeypatch.setattr(
        "acessilia_core.pipeline.enrichment.tables._extract_picture_bytes",
        lambda *_args, **_kwargs: (b"image-bytes", 1),
    )
    return calls


def _pictures(count):
    return _manifest([_element(f"pic-{n}", "picture") for n in range(1, count + 1)], [])


def test_the_breaker_opens_after_failures_in_a_row_and_an_answer_closes_it():
    breaker = ProviderBreaker(2)
    breaker.record(False)
    breaker.record(True)
    breaker.record(False)
    assert not breaker.open
    breaker.record(False)
    assert breaker.open
    assert breaker.skip_detail() == "skipped: 2 vision calls in a row got no usable answer"

    breaker.probe()
    assert not breaker.open
    breaker.record(False)
    assert breaker.open

    breaker.probe()
    breaker.record(True)
    assert not breaker.open


def test_a_threshold_of_zero_never_opens_the_breaker():
    breaker = ProviderBreaker(0)
    for _ in range(10):
        breaker.record(False)
    assert not breaker.open


def _crop(image: bytes = b"crop", artifact_id: str = "sha256:" + "a" * 64):
    """The crop the stage reads: bytes for the vision model and an artifact."""
    from acessilia_core.pipeline.formula_crop import FormulaCrop

    return FormulaCrop(image, 1, (0.0, 0.0, 100.0, 40.0), artifact_id=artifact_id)


@pytest.mark.asyncio
async def test_pictures_the_provider_failed_are_described_on_the_second_pass(
    monkeypatch, tmp_path
):
    # The provider fails on pic-2 and pic-3 and is back for the second pass.
    calls = _vision(monkeypatch, [_DESCRIPTION, None, None, _DESCRIPTION, _DESCRIPTION])
    manifest = _pictures(3)

    await _enrich_picture_descriptions(manifest, tmp_path / "doc.pdf", mode="medio", vision=_serial(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    assert len(calls) == 5
    assert all(p.metadata.get("vision_description_complete") for p in manifest.elements)
    assert not any("vision_failure_reason" in p.metadata for p in manifest.elements)


@pytest.mark.asyncio
async def test_a_provider_that_stays_down_costs_the_threshold_and_one_probe(
    monkeypatch, tmp_path
):
    calls = _vision(monkeypatch, [None] * 10)
    manifest = _pictures(5)

    await _enrich_picture_descriptions(manifest, tmp_path / "doc.pdf", mode="medio", vision=_serial(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    # Two failures open the breaker; the second pass probes once and stops.
    assert len(calls) == 3
    reasons = [p.metadata["vision_failure_reason"] for p in manifest.elements]
    assert reasons == ["model_failed"] * 5
    details = [p.metadata["vision_failure_detail"] for p in manifest.elements]
    assert details[0] == "TimeoutError: no answer"
    assert details[-1] == "skipped: 2 vision calls in a row got no usable answer"


@pytest.mark.asyncio
async def test_a_breaker_opened_by_the_pictures_skips_the_tables(monkeypatch, tmp_path):
    _vision(monkeypatch, [None] * 10)
    data_calls = _data(monkeypatch, [_TABLE] * 3)
    pictures = _pictures(2)
    tables = _manifest([_element("t-1", "table", text="")], [])
    breaker = ProviderBreaker(_serial().breaker_threshold)

    await _enrich_picture_descriptions(
        pictures, tmp_path / "doc.pdf", mode="medio", breaker=breaker,
        vision=_serial(),
        toolbox=toolbox_config(),
        models=model_config(), region_cache=None
    )
    await _enrich_table_structures(tables, Path(tmp_path / "doc.pdf"), breaker=breaker, vision=_serial(), toolbox=toolbox_config(), models=model_config())

    # The table's second pass is the probe, and the provider answers it.
    assert len(data_calls) == 1
    table = tables.elements[0]
    assert "table_read_failure" not in table.metadata
    assert table.metadata["table_row_count"] == 2


@pytest.mark.asyncio
async def test_a_table_the_provider_failed_is_read_on_the_second_pass(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "acessilia_core.pipeline.enrichment.tables._extract_picture_bytes",
        lambda *_args, **_kwargs: (b"image-bytes", 1),
    )
    data_calls = _data(monkeypatch, [None, _TABLE])
    tables = _manifest([_element("t-1", "table", text="")], [])

    await _enrich_table_structures(tables, Path(tmp_path / "doc.pdf"), vision=_serial(), toolbox=toolbox_config(), models=model_config())

    assert len(data_calls) == 2
    assert "table_read_failure" not in tables.elements[0].metadata
    assert tables.elements[0].metadata["table_row_count"] == 2


# A table whose ast the extractor read collapsed: flagged garbled, so both
# passes read it again from its image rather than accept the misread once.
_COLLAPSED_AST = {
    "header": [{"cells": [{"text": "Prefix", "scope": "col"}, {"text": "symbol", "scope": "col"}, {"text": "power", "scope": "col"}]}],
    "body": [
        {
            "cells": [
                {"text": "yota zeta exa peta tera giga mega kilo hecto deca"},
                {"text": "Y Z E P T G M k h da"},
                {"text": "10^24 10^21 10^18 10^15 10^12 10^9 10^6 10^3 10^2 10^1"},
            ]
        }
    ],
}


def _reading(rows: list[list[str]]) -> DataOutput:
    return DataOutput(
        kind="table",
        rows=[
            {"cells": [{"text": text, "scope": "col" if index == 0 else "none"} for text in row]}
            for index, row in enumerate(rows)
        ],
        language="pt-BR",
        confidence=0.9,
    )


@pytest.mark.asyncio
async def test_an_unused_answer_on_the_second_pass_is_not_left_as_a_failure(
    monkeypatch, tmp_path
):
    # The model answered; the job cannot use the answer (`kind` is not a
    # table), but that says the provider is up, so the failure the first pass
    # recorded must not stay on the element to keep the run out of the cache.
    unusable = DataOutput(kind="formula", latex="E=mc^2", language="pt-BR", confidence=0.9)
    data_calls = _data(monkeypatch, [None, unusable])
    monkeypatch.setattr(
        "acessilia_core.pipeline.enrichment.tables._extract_picture_bytes",
        lambda *_args, **_kwargs: (b"image-bytes", 1),
    )
    tables = _manifest([_element("t-1", "table", text="")], [])

    await _enrich_table_structures(tables, Path(tmp_path / "doc.pdf"), vision=_serial(), toolbox=toolbox_config(), models=model_config())

    assert len(data_calls) == 2
    assert "table_read_failure" not in tables.elements[0].metadata
    assert pipeline_payload._visual_failures(tables) is None


@pytest.mark.asyncio
async def test_a_refused_reading_on_the_second_pass_clears_the_failure_and_sums_the_attempts(
    monkeypatch, tmp_path
):
    # The first pass pays three readings and gets none; the second pass gets
    # three refused ones (a different table read better than collapse, worse
    # than the words it would replace). The metadata then says the model
    # works, and the attempts add up to six, not to the second pass's three.
    not_the_table = _reading(
        [["Country", "Capital", "Currency"], ["Japan", "Tokyo", "Yen"]]
    )
    # A threshold this test does not reach, so the reads are all made.
    data_calls = _data(
        monkeypatch, [None, None, None, not_the_table, not_the_table, not_the_table]
    )
    monkeypatch.setattr(
        "acessilia_core.pipeline.enrichment.tables._extract_picture_bytes",
        lambda *_args, **_kwargs: (b"image-bytes", 1),
    )
    tables = _manifest(
        [_element("t-1", "table", metadata={"table_ast": _COLLAPSED_AST})], []
    )

    await _enrich_table_structures(tables, Path(tmp_path / "doc.pdf"), vision=_serial(breaker_threshold=10), toolbox=toolbox_config(), models=model_config())

    assert len(data_calls) == 6
    table = tables.elements[0]
    assert "table_read_failure" not in table.metadata
    assert table.metadata["table_review"] == {
        "reason": "collapsed_rows", "outcome": "kept", "attempts": 6,
        "why": "only 0% of its words are in the table it would replace",
    }
    assert pipeline_payload._visual_failures(tables) is None


@pytest.mark.asyncio
async def test_a_table_skipped_by_the_breaker_is_not_cropped(monkeypatch, tmp_path):
    # The breaker is consulted before the crop: a render no call would use.
    crops = []

    def fake_crop(*_args, **_kwargs):
        crops.append(True)
        return (b"image-bytes", 1)

    monkeypatch.setattr("acessilia_core.pipeline.enrichment.tables._extract_picture_bytes", fake_crop)
    _data(monkeypatch, [None] * 10)
    tables = _manifest(
        [_element(f"t-{n}", "table", text="") for n in range(1, 4)], []
    )
    breaker = ProviderBreaker(_serial().breaker_threshold)
    breaker.record(False)
    breaker.record(False)

    await _enrich_table_structures(tables, Path(tmp_path / "doc.pdf"), breaker=breaker, vision=_serial(), toolbox=toolbox_config(), models=model_config())

    # First pass: skipped before the crop. Second pass: the probe is the
    # only call made, and its failure reopens the breaker for the rest.
    assert len(crops) == 1
    failures = [t.metadata.get("table_read_failure") for t in tables.elements]
    assert failures == ["model_failed"] * 3


@pytest.mark.asyncio
async def test_a_breaker_opened_by_the_pictures_skips_the_formula_fallback(
    monkeypatch, tmp_path
):
    # Only the ``math.recognize`` outage flag decides the vision fallback
    # does not fire; the shared breaker is consulted around it, so a provider
    # the pictures declared down is not paid another deadline per formula.
    vision_calls = _vision(monkeypatch, [None] * 10)
    recognize_calls = []

    def recognize(image, **kwargs):
        recognize_calls.append(image)
        return None

    install_formula_recognizer(monkeypatch, recognize)
    monkeypatch.setattr(
        "acessilia_core.pipeline.enrichment.formulas._formula_recognition_crop",
        lambda *_args, **_kwargs: (_crop(b"png"), 1),
    )
    pictures = _manifest([_element("pic-1", "picture"), _element("pic-2", "picture")], [])
    formulas = _manifest([_element("formula-1", "formula")], [])
    breaker = ProviderBreaker(_serial().breaker_threshold)

    await _enrich_picture_descriptions(pictures, tmp_path / "doc.pdf", mode="medio", breaker=breaker, vision=_serial(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    await _enrich_formula_latex(
        formulas, tmp_path / "doc.pdf", mode="medio", document=document_config(), breaker=breaker,
        vision=_serial(),
        toolbox=toolbox_config(),
        models=model_config(), region_cache=None
    )

    # Pictures: two failures to open the breaker, one probe through it. The
    # formulas: none, the breaker was open before the fallback ever ran.
    assert len(vision_calls) == 3
    assert all(call["classification"] != "formula" for call in vision_calls)
    # The open breaker left the formula unread: the run is not cached (#544 review).
    assert formulas.elements[0].metadata["formula_recognition_failure"] == "provider_blocked"
    assert len(recognize_calls) == 1
    assert formulas.elements[0].text is None


INVALID = "ValidationError: description: Field required"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "pictures, answers, failures, wait",
    [
        (2, [None, _DESCRIPTION, _DESCRIPTION], ["TimeoutError: no answer"], 5),
        # The model is up: it answered, only badly.
        (2, [None, _DESCRIPTION, _DESCRIPTION], [INVALID], 0),
        (2, [None, _DESCRIPTION, _DESCRIPTION], [f"{ANSWER_CUT_OFF}: {INVALID}"], 0),
        # One picture may have met an outage, so all of them wait.
        (2, [None, None, _DESCRIPTION, _DESCRIPTION], [INVALID, "TimeoutError: no answer"], 5),
        # Two bad answers in a row open the breaker, which skips the last picture.
        (3, [None, None, None], [INVALID, INVALID, INVALID], 5),
        # The same with no picture skipped: only the open breaker asks for the wait.
        (2, [None, None, None], [INVALID, INVALID, INVALID], 5),
    ],
)
async def test_the_second_pass_waits_only_for_a_possible_outage(
    monkeypatch, tmp_path, pictures, answers, failures, wait
):
    waits = []
    left = iter(failures)

    async def record_sleep(seconds):
        waits.append(seconds)

    # Keep other tasks' sleeps intact while recording the retry's delay.
    monkeypatch.setattr(
        enrichment_common, "asyncio", SimpleNamespace(**(vars(asyncio) | {"sleep": record_sleep}))
    )
    calls = _vision(monkeypatch, answers, failure=lambda: next(left))
    threshold = 2 if answers[-1] is None else 3
    manifest = _pictures(pictures)

    unrelated_sleep = asyncio.create_task(asyncio.sleep(0))
    try:
        await _enrich_picture_descriptions(manifest, tmp_path / "doc.pdf", mode="medio", vision=_serial(retry_pass_delay_seconds=5, breaker_threshold=threshold), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    finally:
        await unrelated_sleep

    assert waits == [wait]
    assert len(calls) == len(answers)


@pytest.mark.asyncio
async def test_validation_failures_open_the_breaker_too(monkeypatch, tmp_path):
    """A limitation the breaker accepts: ``describe_region`` returns None both
    when a provider is down and when its answers keep failing validation, so
    a model that misreads systematically opens the breaker here as well. The
    probing first call of a retry pass bounds a wrong verdict to one call.
    """
    calls = _vision(monkeypatch, [None] * 10, failure="ValidationError after 2 tries")
    manifest = _pictures(2)

    await _enrich_picture_descriptions(manifest, tmp_path / "doc.pdf", mode="medio", vision=_serial(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    assert len(calls) == 3  # two failures open the breaker, the second pass probes once
    details = [(p.metadata.get("vision_failure_detail") or "") for p in manifest.elements]
    assert details[0] == "ValidationError after 2 tries"
    assert details[-1].startswith("skipped:")


@pytest.mark.asyncio
async def test_a_local_admission_rejection_does_not_open_the_breaker(monkeypatch, tmp_path):
    """The runner being busy says nothing about the provider (#590)."""
    calls = _rejecting_vision(monkeypatch)
    manifest = _pictures(2)

    await _enrich_picture_descriptions(
        manifest, tmp_path / "doc.pdf", mode="medio",
        breaker=ProviderBreaker(1), vision=_serial(breaker_threshold=1),
        toolbox=toolbox_config(), models=model_config(), region_cache=None,
    )

    # Both pictures were asked on the first pass, and both again on the retry
    # pass. Had the rejection counted, the first would have opened the breaker
    # and the second would have been skipped (one probe, not four calls).
    assert len(calls) == 4
    assert [
        pic.metadata["vision_failure_reason"] for pic in manifest.elements
    ] == ["admission_rejected", "admission_rejected"]
    assert all(
        "capacity is full" in pic.metadata["vision_failure_detail"]
        for pic in manifest.elements
    )


@pytest.mark.asyncio
async def test_a_closed_runner_aborts_the_stage_instead_of_degrading(monkeypatch, tmp_path):
    """Shutdown is lifecycle, not an object failure that a retry pass can fix."""
    _rejecting_vision(monkeypatch, ModelCallClosed)
    manifest = _pictures(1)

    with pytest.raises(BaseExceptionGroup) as raised:
        await _enrich_picture_descriptions(
            manifest, tmp_path / "doc.pdf", mode="medio",
            breaker=ProviderBreaker(1), vision=_serial(breaker_threshold=1),
            toolbox=toolbox_config(), models=model_config(), region_cache=None,
        )

    assert any(isinstance(error, ModelCallClosed) for error in raised.value.exceptions)
    assert "vision_failure_reason" not in manifest.elements[0].metadata


@pytest.mark.asyncio
async def test_a_closed_runner_aborts_the_table_stage(monkeypatch, tmp_path):
    _rejecting_data(monkeypatch, ModelCallClosed)
    tables = _manifest([_element("t-1", "table", text="")], [])

    with pytest.raises(ModelCallClosed):
        await _enrich_table_structures(
            tables, Path(tmp_path / "doc.pdf"), breaker=ProviderBreaker(1),
            vision=_serial(breaker_threshold=1), toolbox=toolbox_config(), models=model_config(),
        )

    assert "table_read_failure" not in tables.elements[0].metadata


@pytest.mark.asyncio
async def test_a_local_admission_rejection_does_not_open_the_table_breaker(monkeypatch, tmp_path):
    calls = _rejecting_data(monkeypatch)
    tables = _manifest([_element("t-1", "table", text=""), _element("t-2", "table", text="")], [])

    await _enrich_table_structures(
        tables, Path(tmp_path / "doc.pdf"), breaker=ProviderBreaker(1),
        vision=_serial(breaker_threshold=1), toolbox=toolbox_config(), models=model_config(),
    )

    assert len(calls) == 4
    assert [
        table.metadata["table_read_failure"] for table in tables.elements
    ] == ["admission_rejected", "admission_rejected"]
