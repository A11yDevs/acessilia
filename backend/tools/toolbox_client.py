"""Temporary settings-based bridge for the pinned benchmark adapter.

New Core code uses acessilia_core.toolbox.toolbox_client with an explicit
ToolboxConfig. This module preserves the adapter's settings-based factory
until acessilia-benchmark migrates to the Core package API.
"""

from __future__ import annotations

from typing import Any, TypeVar

from acessilia_core.toolbox.toolbox_client import (
    make_toolbox_client as _make_toolbox_client,
)
from acessilia_sdk.toolbox import ToolboxCapabilityClient
from backend.config.core_config import core_config_from_settings

ClientT = TypeVar("ClientT", bound=ToolboxCapabilityClient)


def make_toolbox_client(client_cls: type[ClientT], **overrides: Any) -> ClientT:
    """Build an SDK capability client from current service settings."""
    return _make_toolbox_client(
        client_cls,
        core_config_from_settings().toolbox,
        **overrides,
    )


__all__ = ["make_toolbox_client"]
