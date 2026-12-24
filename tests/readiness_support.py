"""What a Toolbox that can export and store TXT and HTML answers to the Core's ``/ready``."""

from __future__ import annotations

import httpx


def export_readiness(path: str, *, storage: bool = True) -> httpx.Response | None:
    """The catalogue or the readiness at ``path``; ``None`` for any other path."""
    capability = "document.export.canonical"
    if path == "/v1/capabilities":
        return httpx.Response(200, json=[{"id": capability, "version": 1}])
    if path == "/v1/providers":
        return httpx.Response(200, json=[{"id": "docstruct-export", "capabilities": [capability]}])
    if path == "/v1/ready":
        return httpx.Response(200 if storage else 503, json={"checks": {"storage": storage}})
    return None
