"""Single-provider outcomes of the dual structure extraction.

The envelopes :class:`~acessilia_core.manifest.toolbox_extractor.ToolboxManifestExtractor`
returns when the dual extraction ends with one provider's document instead of a
fusion: both providers are the same one, or the primary failed as a provider
and the secondary answered. Kept apart from the extractor so that module stays
under the module-size limit (decision D4).
"""

from __future__ import annotations

from typing import Any

from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import LOG_DUAL_FUSION_SKIPPED_IDENTICAL_PROVIDERS
from acessilia_core.logger import logger
from acessilia_sdk.toolbox import ToolboxContractViolation, ToolboxError


def identical_providers_result(
    primary_result: dict[str, Any] | None, provider: str
) -> dict[str, Any]:
    """The primary alone, fusion skipped: both providers are the same one."""
    if primary_result is None:
        raise ToolboxContractViolation(
            "Identical providers reported no primary extraction"
        )
    logger.warning(
        t(LOG_DUAL_FUSION_SKIPPED_IDENTICAL_PROVIDERS).format(provider=provider)
    )
    return {
        **primary_result,
        "fusion": {
            "status": "skipped",
            "providers": [provider],
            "failed_providers": [],
            "reason": "identical-providers",
        },
    }


def degraded_to_secondary(
    secondary_result: dict[str, Any],
    *,
    primary_provider: str,
    primary_error: ToolboxError | None,
    secondary_provider: str,
) -> dict[str, Any]:
    """The secondary alone, fusion degraded: the primary failed as a provider."""
    return {
        **secondary_result,
        "fusion": {
            "status": "degraded",
            "providers": [secondary_provider],
            "failed_providers": [primary_provider],
            "reason": type(primary_error).__name__,
        },
    }
