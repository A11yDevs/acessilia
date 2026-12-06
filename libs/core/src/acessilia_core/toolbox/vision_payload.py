"""Reduce a vision payload through the SDK's downscale helper and the run's ToolboxConfig."""

from __future__ import annotations

from acessilia_core.config import ToolboxConfig
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import LOG_VISION_CONTEXT_DOWNSCALE_FAILED
from acessilia_core.logger import logger
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.toolbox import ToolboxError
from acessilia_sdk.toolbox.clients import ToolboxPdfClient
from acessilia_sdk.toolbox.clients.pdf import (
    downscale_image as _sdk_downscale_image,
    plan_downscale,
)


async def downscale_image(
    payload: bytes, scale: float = 0.5, *, toolbox: ToolboxConfig
) -> bytes | None:
    """``payload`` rendered by the Toolbox with its longest side times ``scale``.

    Plans the render with :func:`acessilia_sdk.toolbox.clients.pdf.plan_downscale`,
    so an image the render would not shrink returns ``None`` before a client is
    built, and delegates dimension parsing and ``pdf.render@2`` invocation to
    :func:`acessilia_sdk.toolbox.clients.pdf.downscale_image`, keeping
    ``ToolboxConfig`` client lifecycle, localized logging, and best-effort
    ``None`` recovery in the core.
    """
    try:
        plan = plan_downscale(payload, scale)
    except ValueError:
        return None
    if plan is None:
        return None
    client = None
    try:
        client = make_toolbox_client(ToolboxPdfClient, toolbox)
        return await _sdk_downscale_image(client, payload, scale)
    except (ToolboxError, OSError, ValueError) as error:
        # Named by its exact type, not just its message: a contract
        # violation on the render's own output (ADR-0040) must read in the
        # log as distinct from an ordinary downscale outage, even though
        # both still resolve the same way here -- a best-effort None, never
        # a retry or failover for either (this helper is not on a
        # dual-provider path).
        logger.warning(
            t(LOG_VISION_CONTEXT_DOWNSCALE_FAILED).format(
                error=f"{type(error).__name__}: {error}"
            )
        )
        return None
    finally:
        if client is not None:
            await client.close()
