"""Whether one Toolbox endpoint can serve what a caller needs, without inference."""

from __future__ import annotations

from collections.abc import Iterable

import httpx

from acessilia_sdk.toolbox.catalog import (
    Requirement,
    fetch_catalog,
    missing_requirements,
)
from acessilia_sdk.toolbox.endpoints import ToolboxEndpoint
from acessilia_sdk.toolbox.errors import ToolboxError
from acessilia_sdk.toolbox.transport import auth_headers


async def endpoint_serves(
    endpoint: ToolboxEndpoint,
    requirements: Iterable[Requirement],
    *,
    api_key: str | None = None,
    timeout_seconds: float,
) -> bool:
    """Whether ``endpoint`` publishes ``requirements`` and can store artifacts.

    A capability that answers by reference fails without the artifact store,
    which no provider's health reports; ``checks.storage`` of ``/v1/ready`` does.
    That route's status is not used: it also covers a structural provider the
    caller may not need. Any failure reads as not served. ``api_key`` applies
    when the endpoint has none of its own.
    """
    try:
        async with httpx.AsyncClient(
            base_url=endpoint.base_url,
            timeout=timeout_seconds,
            headers=auth_headers(endpoint.api_key or api_key),
        ) as http:
            if missing_requirements(await fetch_catalog(http), requirements):
                return False
            body = (await http.get("/v1/ready")).json()
    except (httpx.HTTPError, ToolboxError, ValueError):
        return False
    checks = body.get("checks") if isinstance(body, dict) else None
    return isinstance(checks, dict) and checks.get("storage") is True


__all__ = ["endpoint_serves"]
