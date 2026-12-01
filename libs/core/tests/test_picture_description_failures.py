"""A picture left undescribed records why, for the operator, and stays retryable.

006.pdf delivered slides 11 and 14 with no description and nothing but the log
saying why. The reason now goes to the element's metadata and the
describe-image warning; the reader gets one neutral alt text.
"""

from __future__ import annotations

import pytest
from core_config_support import model_config, toolbox_config, vision_config
from pddl_support import (
    build_element as _element,
    build_manifest as _manifest,
    build_obligation as _obligation,
)

from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.i18n import t
from acessilia_core.pipeline.elements import (
    MSG_UNDESCRIBED_PICTURE_ALT,
    _element_to_block,
    _text_kept_by_picture,
)
from acessilia_core.pipeline.enrichment.pictures import _enrich_picture_descriptions
from acessilia_core.pipeline.handlers.content import _handle_vision_description_method

_DESCRIPTION = VisionOutput(
    kind="description",
    description="An illustrated periodic table.",
    language="pt-BR",
    confidence=0.9,
)


def _patch(monkeypatch, answer, *, image=b"image-bytes", error=None, raises=None):
    """Answer every call with ``answer`` (``error`` reported when it is None).

    ``raises`` makes the fake agent raise instead, for a defect that must not
    be degraded by the stage.
    """
    calls = []

    class FakeVision:
        def __init__(self, mode: str, *, region_cache, toolbox, models) -> None:
            self.mode = mode

        async def describe_region(self, *, errors=None, **kwargs):
            calls.append(kwargs)
            if raises is not None:
                raise raises
            if answer is None and error and errors is not None:
                errors.append(error)
            return answer

    monkeypatch.setattr("acessilia_core.pipeline.enrichment.pictures.VisionAgent", FakeVision)
    monkeypatch.setattr(
        "acessilia_core.pipeline.enrichment.pictures._extract_picture_bytes",
        lambda *_args, **_kwargs: (image, 1),
    )
    return calls


async def _enrich(manifest, tmp_path):
    await _enrich_picture_descriptions(manifest, tmp_path / "doc.pdf", mode="medio", vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    return manifest.elements[0]


@pytest.mark.asyncio
async def test_a_failed_call_records_the_reason_and_the_error(monkeypatch, tmp_path):
    calls = _patch(monkeypatch, None, error="TimeoutError: provider gave up")
    manifest = _manifest(
        [_element("pic-1", "picture")],
        [_obligation("describe-image", ["pic-1"], ["vision-description"])],
    )

    picture = await _enrich(manifest, tmp_path)

    # The call, and one more after the stage's wait: retrying within a call
    # is the vision agent's job, not this caller's.
    assert len(calls) == 2
    assert picture.metadata["vision_failure_reason"] == "model_failed"
    assert picture.metadata["vision_failure_detail"] == "TimeoutError: provider gave up"
    assert "vision_description_complete" not in picture.metadata
    assert _element_to_block(picture)["alt_text"] == t(MSG_UNDESCRIBED_PICTURE_ALT)
    result = _handle_vision_description_method(manifest, "o-1")
    assert not result.success
    assert "pic-1 (model_failed)" in result.message


@pytest.mark.asyncio
async def test_a_programming_error_aborts_the_stage_without_opening_the_breaker(
    monkeypatch, tmp_path
):
    """A defect is neither a successful fallback nor a provider failure (#1025)."""
    _patch(monkeypatch, None, raises=TypeError("agent defect"))
    manifest = _manifest([_element("pic-1", "picture")], [])
    breaker = ProviderBreaker(1)

    with pytest.raises(ExceptionGroup) as raised:
        await _enrich_picture_descriptions(
            manifest,
            tmp_path / "doc.pdf",
            mode="medio",
            vision=vision_config(breaker_threshold=1),
            toolbox=toolbox_config(),
            models=model_config(),
            region_cache=None,
            breaker=breaker,
        )

    assert [type(error) for error in raised.value.exceptions] == [TypeError]
    assert "agent defect" in str(raised.value.exceptions[0])
    assert not breaker.open
    assert "vision_failure_reason" not in manifest.elements[0].metadata


@pytest.mark.asyncio
async def test_a_picture_that_cannot_be_cropped_is_reported(monkeypatch, tmp_path):
    calls = _patch(monkeypatch, _DESCRIPTION, image=None)
    manifest = _manifest([_element("pic-1", "picture")], [])

    picture = await _enrich(manifest, tmp_path)

    assert calls == []
    assert picture.metadata["vision_failure_reason"] == "crop_unavailable"
    assert _element_to_block(picture)["alt_text"] == t(MSG_UNDESCRIBED_PICTURE_ALT)


@pytest.mark.asyncio
async def test_a_failed_picture_is_described_on_a_later_pass(monkeypatch, tmp_path):
    _patch(monkeypatch, None)
    manifest = _manifest([_element("pic-1", "picture")], [])
    await _enrich(manifest, tmp_path)

    _patch(monkeypatch, _DESCRIPTION)
    picture = await _enrich(manifest, tmp_path)

    assert picture.text == "An illustrated periodic table."
    assert picture.metadata["vision_description_complete"] is True
    assert "vision_failure_reason" not in picture.metadata
    assert "vision_failure_detail" not in picture.metadata


@pytest.mark.asyncio
async def test_a_failed_re_description_leaves_an_answered_picture_as_it_was(
    monkeypatch, tmp_path
):
    """A failed attempt on an answered picture changes nothing.

    The stage only re-asks a picture whose completion flag is gone, which a
    manifest written before the flag existed or a hand edit can leave. Its
    text and ``vision_*`` fields show the answer; a failure added nothing, so
    it must neither discard nor uncertify the answer, nor report the picture
    as described and failed at once (#681).
    """
    _patch(monkeypatch, _DESCRIPTION)
    manifest = _manifest(
        [_element("pic-1", "picture", metadata={"replaced_text": "Slide text"})], []
    )
    picture = await _enrich(manifest, tmp_path)
    folded = {
        key: picture.metadata[key]
        for key in (
            "vision_language",
            "vision_confidence",
            "vision_elements",
            "vision_warnings",
        )
    }
    assert picture.metadata["vision_description_complete"] is True
    assert _text_kept_by_picture(picture) == []

    # What an older manifest or a hand edit can leave: no completion flag.
    picture.metadata.pop("vision_description_complete")
    _patch(monkeypatch, None)
    picture = await _enrich(manifest, tmp_path)

    assert picture.text == "An illustrated periodic table."
    for key, value in folded.items():
        assert picture.metadata[key] == value
    assert picture.metadata["vision_description_complete"] is True
    assert "vision_failure_reason" not in picture.metadata
    assert "vision_failure_detail" not in picture.metadata
    assert _element_to_block(picture)["alt_text"] == "An illustrated periodic table."
    assert _text_kept_by_picture(picture) == []


@pytest.mark.asyncio
async def test_a_failed_call_keeps_the_text_the_extractor_had(monkeypatch, tmp_path):
    """A picture the extractor gave text to keeps it when the model fails.

    The text is the alt the reader gets; the failure only says no vision
    answer came back, and the element stays retryable (#681).
    """
    _patch(monkeypatch, None)
    manifest = _manifest(
        [_element("pic-1", "picture", text="Periodic table of the elements")], []
    )

    picture = await _enrich(manifest, tmp_path)

    assert picture.text == "Periodic table of the elements"
    assert _element_to_block(picture)["alt_text"] == "Periodic table of the elements"
    assert "vision_description_complete" not in picture.metadata
    assert picture.metadata["vision_failure_reason"] == "model_failed"


@pytest.mark.asyncio
async def test_a_described_picture_is_not_sent_again(monkeypatch, tmp_path):
    calls = _patch(monkeypatch, _DESCRIPTION)
    manifest = _manifest(
        [
            _element(
                "pic-1",
                "picture",
                text="Already described.",
                metadata={"vision_description_complete": True},
            )
        ],
        [],
    )

    picture = await _enrich(manifest, tmp_path)

    assert calls == []
    assert picture.text == "Already described."
