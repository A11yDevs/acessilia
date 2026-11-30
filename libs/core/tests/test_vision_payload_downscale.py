"""A downscale the SDK cannot plan is declined before a client is built (#864)."""

from __future__ import annotations

import asyncio
import struct
import sys
import zlib

import pytest
from core_config_support import toolbox_config

from acessilia_core.toolbox import vision_payload


def _chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def _png(width: int = 400, height: int = 240) -> bytes:
    """A valid RGB PNG, so the plan reaches the multiplication it must not overflow."""
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )


def _declined(monkeypatch, scale: object) -> bytes | None:
    def fail(*_args, **_kwargs):
        raise AssertionError("the core must not build a client for a declined plan")

    monkeypatch.setattr(vision_payload, "make_toolbox_client", fail)
    return asyncio.run(
        vision_payload.downscale_image(_png(), scale, toolbox=toolbox_config())
    )


@pytest.mark.parametrize(
    "scale",
    [10**400, 1e306, 1e308, sys.float_info.max, 10**5000],
    ids=["int-overflow", "e306", "e308", "float-max", "huge-int"],
)
def test_a_scale_that_cannot_shrink_returns_none_without_a_client(
    monkeypatch, scale
) -> None:
    assert _declined(monkeypatch, scale) is None


def test_a_negative_unrepresentable_scale_returns_none_without_a_client(
    monkeypatch,
) -> None:
    assert _declined(monkeypatch, -(10**5000)) is None
