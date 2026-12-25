"""What a Toolbox that assembles the document, exports it and stores the files answers to the Core's ``/ready``."""

from __future__ import annotations

import httpx

PROVIDED = {
    "docstruct-canonical": "document.canonical.prepare",
    "docstruct-export": "document.export.canonical",
}


def export_readiness(path: str, *, storage: bool = True) -> httpx.Response | None:
    """The catalogue or the readiness at ``path``; ``None`` for any other path."""
    if path == "/v1/capabilities":
        return httpx.Response(200, json=[{"id": item, "version": 1} for item in PROVIDED.values()])
    if path == "/v1/providers":
        return httpx.Response(200, json=[{"id": provider, "capabilities": [item]} for provider, item in PROVIDED.items()])
    if path == "/v1/ready":
        return httpx.Response(200 if storage else 503, json={"checks": {"storage": storage}})
    return None
