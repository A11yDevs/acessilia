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
    raster_suffix,
    validate_shrink_to,
)


async def downscale_image(
    payload: bytes, scale: float = 0.5, *, toolbox: ToolboxConfig
) -> bytes | None:
    """``payload`` rendered by the Toolbox bounded by the ``scale`` shrink.

    Checks the bound with :func:`acessilia_sdk.toolbox.clients.pdf.validate_shrink_to`
    and the payload with :func:`acessilia_sdk.toolbox.clients.pdf.raster_suffix`,
    so a scale that asks for no reduction and bytes the render would not open
    return ``None`` before a client is built, and delegates the decision to ``pdf.render@3``'s ``shrink_to``
    through :func:`acessilia_sdk.toolbox.clients.pdf.downscale_image`: the
    Toolbox, which has the page's dimensions, answers ``applied=false`` for a
    payload already within the bound, and this returns ``None`` then. Client
    lifecycle for ``ToolboxConfig``, localized logging and best-effort
    ``None`` recovery stay in the core.
    """
    if not validate_shrink_to(scale):
        return None
    if raster_suffix(payload) is None:
        # Not a PNG or JPEG: the render would refuse it, and a client is not
        # built to learn that (issue #636).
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
