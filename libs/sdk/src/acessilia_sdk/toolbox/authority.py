"""Verified operational-authority identity for a Toolbox endpoint (#632 AR-02).

The ADR candidate for recoverable identified operations across Core, SDK and
Toolbox (ref c5f75142) requires Core to obtain and verify the opaque identity
of the authority answering an endpoint *before* submitting an identified
operation, rather than inferring it from the configured reachability address
(the URL). Toolbox does not yet publish a dedicated identity field for this
(Toolbox #255 owns that contract); this module uses the already-published
``GET /v1/health`` fields (``version``, ``git_commit``, ``image_tag``) as a
best-effort opaque fingerprint pending that contract, introducing no new
Toolbox wire requirement. A deployment that discloses none of them (legacy,
or unreachable at probe time) resolves to :data:`UNKNOWN_AUTHORITY`: an
explicit "could not verify" value, never silently equated with the URL or
with any other endpoint's identity.

:class:`AuthorityBinding` is a process-local, first-admission-wins registry:
the first identity observed for a URL is bound. A later admission to the
SAME URL that discloses a DIFFERENT identity -- including a transition to or
from :data:`UNKNOWN_AUTHORITY` -- is refused: the operational authority
behind that address was replaced, and continuing would silently resume (or
start) an operation under an authority that never admitted it.
"""

from __future__ import annotations

import threading

import httpx

from acessilia_sdk.toolbox.errors import ToolboxAuthoritySubstituted
from acessilia_sdk.toolbox.operation import normalize_authority_id

#: Sentinel for a deployment that discloses no identifying field: an explicit
#: non-identity, never inferred from, or compared equal to, a reachability URL.
UNKNOWN_AUTHORITY = "unknown-authority"


async def probe_authority(http: httpx.AsyncClient) -> str:
    """The opaque identity ``http``'s Toolbox instance discloses right now.

    Calls the already-published ``GET /v1/health``. Any transport failure or
    a response with no identifying field resolves to :data:`UNKNOWN_AUTHORITY`
    rather than raising, so a probe failure never itself becomes the reason
    admission is refused -- only a *mismatch* between two successfully
    observed identities is (see :meth:`AuthorityBinding.bind`).
    """
    try:
        response = await http.get("/v1/health")
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        return UNKNOWN_AUTHORITY
    if not isinstance(payload, dict):
        return UNKNOWN_AUTHORITY
    fields = tuple(
        str(payload.get(key) or "") for key in ("version", "git_commit", "image_tag")
    )
    if not any(fields):
        return UNKNOWN_AUTHORITY
    return normalize_authority_id("|".join(fields)) or UNKNOWN_AUTHORITY


class AuthorityBinding:
    """Thread-safe, process-local, first-admission-wins authority per URL."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._bound: dict[str, str] = {}

    def bind(self, base_url: str, observed: str) -> str:
        """Bind ``observed`` to ``base_url`` on first use; verify it afterwards.

        Returns the bound identity. Raises :class:`ToolboxAuthoritySubstituted`
        when a previously bound identity for this URL does not match
        ``observed`` -- including a transition to or from
        :data:`UNKNOWN_AUTHORITY`, which can never confirm continuity.
        """
        with self._lock:
            bound = self._bound.get(base_url)
            if bound is None:
                self._bound[base_url] = observed
                return observed
        if bound != observed:
            raise ToolboxAuthoritySubstituted(
                f"{base_url} was admitted under authority {bound!r}; it now "
                f"answers as {observed!r}, refusing to continue under it"
            )
        return bound

    def bound(self, base_url: str) -> str | None:
        """The authority currently bound to ``base_url``, or ``None``."""
        with self._lock:
            return self._bound.get(base_url)

    def reset(self) -> None:
        """Test-only: drop every binding."""
        with self._lock:
            self._bound.clear()


#: Process-wide registry. Endpoints are long-lived for the process, so the
#: first admission's identity binds for its lifetime (ref c5f75142).
authority_binding = AuthorityBinding()


__all__ = [
    "UNKNOWN_AUTHORITY",
    "AuthorityBinding",
    "authority_binding",
    "probe_authority",
]
