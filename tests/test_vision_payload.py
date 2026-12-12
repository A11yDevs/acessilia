"""Image recovery uses the rendering contract, including raster inputs."""

from io import BytesIO

import pytest
from PIL import Image

from acessilia_core.toolbox.vision_payload import downscale_image
from tests.core_config_support import toolbox_config


@pytest.mark.asyncio
@pytest.mark.parametrize("format_name", ["PNG", "JPEG"])
async def test_context_recovery_resizes_raster_images_on_the_toolbox(format_name, fake_toolbox_render):
    source = BytesIO()
    Image.new("RGB", (400, 240), "white").save(source, format=format_name)

    result = await downscale_image(source.getvalue(), toolbox=toolbox_config())

    with Image.open(BytesIO(result)) as image:
        # ``shrink_to`` is a bound in pixels per page unit, not a pixel count:
        # the Toolbox derives the page of a raster from its own resolution
        # (400 px at the default 96 dpi is 300 pt), so half of it is 150 px
        # (#1131, addendum §4.3). The bound is what the core asks for now.
        assert image.size == (150, 90)
    assert fake_toolbox_render.parameters == [
        {"page_number": 1, "dpi": 150, "shrink_to": 0.5}
    ]


@pytest.mark.asyncio
async def test_bytes_the_render_would_not_open_do_not_build_a_client(
    fake_toolbox_render, monkeypatch
):
    """A payload that is not a PNG or JPEG is declined before any client (#1131)."""
    from acessilia_core.toolbox import vision_payload

    built = []
    monkeypatch.setattr(
        vision_payload, "make_toolbox_client", lambda *_a, **_kw: built.append(True)
    )
    source = BytesIO()
    Image.new("RGB", (1, 1), "white").save(source, format="GIF")

    assert await downscale_image(b"not an image", toolbox=toolbox_config()) is None
    assert await downscale_image(source.getvalue(), toolbox=toolbox_config()) is None
    assert built == []
    assert fake_toolbox_render.requests == []



@pytest.mark.asyncio
@pytest.mark.parametrize("bad_scale", [0, -0.5, float("nan"), float("inf"), True])
async def test_non_positive_or_invalid_scale_returns_none_without_building_client(
    monkeypatch, bad_scale
):
    from acessilia_core.toolbox import vision_payload

    built = []
    monkeypatch.setattr(
        vision_payload, "make_toolbox_client", lambda *_a, **_kw: built.append(True)
    )
    source = BytesIO()
    Image.new("RGB", (400, 240), "white").save(source, format="PNG")

    assert await downscale_image(source.getvalue(), scale=bad_scale, toolbox=toolbox_config()) is None
    assert built == []


@pytest.mark.asyncio
async def test_a_toolbox_failure_returns_none_and_closes_the_client(monkeypatch):
    from acessilia_core.toolbox import vision_payload
    from acessilia_sdk.toolbox import ToolboxProviderUnavailable

    closed = []

    class FailingClient:
        async def render(self, **_kwargs):
            raise ToolboxProviderUnavailable("pdf.render is down")

        async def close(self):
            closed.append(True)

    monkeypatch.setattr(vision_payload, "make_toolbox_client", lambda _cls, _toolbox: FailingClient())
    source = BytesIO()
    Image.new("RGB", (400, 240), "white").save(source, format="PNG")

    assert await downscale_image(source.getvalue(), toolbox=toolbox_config()) is None
    assert closed == [True]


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
async def test_a_provider_output_invalid_failure_is_named_in_the_log(monkeypatch):
    from acessilia_core.logger import logger
    from acessilia_core.toolbox import vision_payload
    from acessilia_sdk.toolbox import ToolboxProviderOutputInvalid

    closed = []

    class FailingClient:
        async def render(self, **_kwargs):
            raise ToolboxProviderOutputInvalid("bad schema")

        async def close(self):
            closed.append(True)

    monkeypatch.setattr(vision_payload, "make_toolbox_client", lambda _cls, _toolbox: FailingClient())
    source = BytesIO()
    Image.new("RGB", (400, 240), "white").save(source, format="PNG")

    records, sink = _capture_logs("WARNING")
    try:
        # Behavior is unchanged (still a best-effort None, not a retry or
        # failover): only the diagnostic log must name the exact type, so
        # it reads as distinct from an ordinary downscale outage (ADR-0040).
        assert await downscale_image(source.getvalue(), toolbox=toolbox_config()) is None
    finally:
        logger.remove(sink)
    assert closed == [True]
    assert any("ToolboxProviderOutputInvalid" in message for _level, message in records)


@pytest.mark.asyncio
async def test_a_client_that_cannot_be_built_returns_none(monkeypatch):
    from acessilia_core.toolbox import vision_payload

    def invalid_configuration(_cls, _toolbox):
        raise ValueError("Toolbox base_url must be an absolute http(s) URL")

    monkeypatch.setattr(vision_payload, "make_toolbox_client", invalid_configuration)
    source = BytesIO()
    Image.new("RGB", (400, 240), "white").save(source, format="PNG")

    assert await downscale_image(source.getvalue(), toolbox=toolbox_config()) is None
