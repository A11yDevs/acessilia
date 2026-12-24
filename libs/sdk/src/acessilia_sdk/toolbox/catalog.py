"""The Toolbox catalogue as seen by a client, and the checks made against it.

A client decides which operations it may plan with from two sources: the local
allowlist (``TOOLBOX_CAPABILITIES``, with the exact contract versions it was
written against) and the catalogue the Toolbox currently publishes. The
catalogue only ever **restricts** that set: a capability the Toolbox advertises
but the allowlist does not name is never made available.

``CatalogCache`` keeps the last good snapshot so a brief Toolbox outage does not
take every remote operation away at once; past its staleness limit it returns
``None`` and the caller is expected to fail closed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
from babel.support import NullTranslations, Translations

from acessilia_sdk.i18n.context import request_locale as _request_locale
from acessilia_sdk.i18n.translation import (
    catalog_for as _sdk_catalog_for,
    gettext as _sdk_gettext,
)
from acessilia_sdk.toolbox.capabilities import selected_capability
from acessilia_sdk.toolbox.endpoints import ToolboxEndpoint
from acessilia_sdk.toolbox.errors import (
    ToolboxContractViolation,
    ToolboxError,
    ToolboxProviderUnavailable,
    ToolboxTimeout,
)
from acessilia_sdk.toolbox.transport import auth_headers, raise_for_error

#: Caller-facing message catalogs for this module, ``client`` and ``cli``
#: (issue #1120): a ``.po`` source per locale, compiled in memory by the
#: SDK's generic i18n infrastructure (``acessilia_sdk.i18n``). ``client`` and
#: ``cli`` import a translator from here rather than duplicating this wiring,
#: since the policy restricts this change to these three modules.
_LOCALE_CATALOGS_DIR = Path(__file__).resolve().parent / "locales"

#: Fallback when a request locale (:func:`acessilia_sdk.i18n.context.set_request_locale`)
#: names neither ``en_US`` nor ``pt_BR``: both catalogs always exist here, but
#: an unsupported locale (``es_ES``, for example) has no catalog of its own,
#: so :func:`acessilia_sdk.i18n.translation.catalog_for` falls through to
#: this one -- English, regardless of which translator (:data:`t` or
#: :data:`t_client`) is resolving, so ``catalog``'s own messages fall back to
#: English rather than to their ``pt_BR`` default in that case.
_FALLBACK_LOCALE = "en_US"


@lru_cache(maxsize=None)
def _catalog_for(locale: str) -> Translations | NullTranslations:
    return _sdk_catalog_for(_LOCALE_CATALOGS_DIR, locale, _FALLBACK_LOCALE)


def _translator(default_locale: str) -> Callable[[str], str]:
    """Build a translator resolving against the per-task locale override
    (:func:`acessilia_sdk.i18n.context.set_request_locale`) when the caller
    set one, else ``default_locale``. Placeholders use ``str.format``
    ``{name}`` syntax; the caller substitutes them after this lookup, as
    :func:`acessilia_sdk.i18n.translation.resolve_findings` does.
    """

    def translate(message_id: str) -> str:
        locale = _request_locale() or default_locale
        return _sdk_gettext(_catalog_for(locale), message_id)

    return translate


#: ``catalog``'s own default locale (#1120). Its messages were hardcoded
#: Portuguese before this change, including ``capability_unavailable_reason``
#: (shared with ``client``'s ``_require_published`` by #1115); Core's
#: ``test_toolbox_availability_gate.py`` asserts on that exact text passed
#: through unchanged from ``missing_requirements``. ``pt_BR`` keeps that
#: observed default; the (now also available) English wording is the
#: ``en_US`` translation.
DEFAULT_LOCALE = "pt_BR"
t = _translator(DEFAULT_LOCALE)

#: ``client``'s and ``cli``'s own default locale (#1120): their messages
#: were already English before this change (``client``'s two Portuguese
#: stragglers, ``_health`` and the ``_request_on``/``_health`` connection
#: error, had no caller depending on that inconsistency). ``en_US`` keeps
#: their default; the module-level :data:`DEFAULT_LOCALE` above is
#: ``catalog``'s own and does not apply to them.
CLIENT_CLI_DEFAULT_LOCALE = "en_US"
t_client = _translator(CLIENT_CLI_DEFAULT_LOCALE)


@dataclass(frozen=True)
class CatalogSnapshot:
    """What one Toolbox deployment publishes, reduced to what clients check."""

    #: Content hash of ``capabilities`` and ``bindings``; equal revisions mean
    #: the same catalogue, whichever replica answered.
    revision: str
    #: Capability id -> published manifest versions.
    capabilities: Mapping[str, frozenset[int]]
    #: Registered provider id -> capability ids it implements. Read from
    #: ``/v1/providers``, which lists registered providers, rather than from the
    #: provider names a capability manifest declares.
    bindings: Mapping[str, frozenset[str]]
    #: ``time.monotonic()`` when the snapshot was taken.
    fetched_at: float = field(compare=False)


@dataclass(frozen=True)
class Requirement:
    """A capability an operation calls, with the provider it calls it on.

    ``version`` is the contract version the call names; ``None`` asks for the
    capability id's default one, which is what a version-agnostic call gets.
    """

    capability_id: str
    provider: str
    version: int | None = None


def snapshot_from_payloads(
    capabilities: Any, providers: Any, *, fetched_at: float
) -> CatalogSnapshot:
    """Build a snapshot from ``/v1/capabilities`` and ``/v1/providers`` bodies."""
    if not isinstance(capabilities, list) or not isinstance(providers, list):
        raise ToolboxContractViolation(
            t("Toolbox catalog must be a list of capabilities and of providers")
        )
    raw_versions: dict[str, set[int]] = {}
    for entry in capabilities:
        if not isinstance(entry, dict) or not entry.get("id"):
            raise ToolboxContractViolation(
                t("Capability without id in the Toolbox catalog")
            )
        capability_id = str(entry["id"])
        version = _manifest_version(capability_id, entry.get("version"))
        raw_versions.setdefault(capability_id, set()).add(version)
    versions: dict[str, frozenset[int]] = {
        capability_id: frozenset(published)
        for capability_id, published in raw_versions.items()
    }
    bindings: dict[str, frozenset[str]] = {}
    for entry in providers:
        if not isinstance(entry, dict) or not entry.get("id"):
            raise ToolboxContractViolation(t("Provider without id in the Toolbox catalog"))
        bindings[str(entry["id"])] = frozenset(
            str(item) for item in entry.get("capabilities") or []
        )
    canonical = json.dumps(
        {
            "capabilities": sorted((k, sorted(v)) for k, v in versions.items()),
            "bindings": sorted((k, sorted(v)) for k, v in bindings.items()),
        },
        separators=(",", ":"),
    )
    return CatalogSnapshot(
        revision=hashlib.sha256(canonical.encode()).hexdigest()[:16],
        capabilities=versions,
        bindings=bindings,
        fetched_at=fetched_at,
    )


async def fetch_catalog(
    http: httpx.AsyncClient, *, clock: Callable[[], float] = time.monotonic
) -> CatalogSnapshot:
    """Read the catalogue a Toolbox publishes.

    The two routes are separate requests, so a redeploy (or another replica)
    between them could produce a pair from two catalogues. Capabilities change
    with a Toolbox release, provider registrations far more often, so
    ``/v1/capabilities`` is read once and ``/v1/providers`` is re-read until two
    consecutive reads agree on the revision, at most three times. A release
    landing between the two routes is picked up by the next refresh.
    """
    capabilities = await _get_json(http, "/v1/capabilities")

    async def read() -> CatalogSnapshot:
        return snapshot_from_payloads(
            capabilities, await _get_json(http, "/v1/providers"), fetched_at=clock()
        )

    previous = await read()
    for _ in range(2):
        current = await read()
        if current.revision == previous.revision:
            return current
        previous = current
    raise ToolboxContractViolation(
        t("Toolbox catalog changed during the read; try again")
    )


async def published_providers(
    http: httpx.AsyncClient, capability_id: str, version: int
) -> frozenset[str]:
    """Providers that serve exactly ``capability_id@version`` on this Toolbox.

    ``/v1/providers`` names capability ids without a version, so a snapshot
    cannot tell which version a provider serves. The manifest entry can: a
    provider serves it when the manifest binds it (``declared_providers``) and
    this deployment registered it (``providers``). An unpublished version, or
    an entry without those lists, has none.
    """
    entries = await _get_json(http, "/v1/capabilities")
    if not isinstance(entries, list):
        raise ToolboxContractViolation(
            t("Toolbox catalog must be a list of capabilities and of providers")
        )
    for entry in entries:
        if (
            isinstance(entry, dict)
            and entry.get("id") == capability_id
            and _manifest_version(capability_id, entry.get("version")) == version
        ):
            bound = entry.get("declared_providers") or []
            registered = entry.get("providers") or []
            return frozenset(bound).intersection(registered)
    return frozenset()


async def read_catalog(
    endpoint: ToolboxEndpoint,
    *,
    timeout_seconds: float,
    api_key: str | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> CatalogSnapshot:
    """Read one endpoint's catalogue on a short-lived HTTP client.

    The client is opened for this read and closed after it. ``timeout_seconds``
    applies to each request, so a caller that plans can keep the catalogue on
    a budget of its own instead of the extraction timeout. There are no
    retries here: a caller that caches the catalogue (:class:`CatalogCache`)
    retries on its next refresh. ``api_key`` is used when the endpoint has no
    key of its own, as the capability clients do. Errors are the ones
    :func:`fetch_catalog` raises.
    """
    key = endpoint.api_key if endpoint.api_key is not None else api_key
    async with httpx.AsyncClient(
        base_url=endpoint.base_url,
        timeout=httpx.Timeout(timeout_seconds),
        headers=auth_headers(key),
    ) as http:
        return await fetch_catalog(http, clock=clock)


def _format_versions(versions: Iterable[int]) -> str:
    return ", ".join(f"v{version}" for version in sorted(versions))


def capability_unavailable_reason(
    snapshot: CatalogSnapshot | None, capability_id: str, *, version: int | None = None
) -> str | None:
    """Why ``capability_id`` cannot be called on ``snapshot``, ignoring providers.

    ``version`` is the contract version the call names; ``None`` asks for the
    id's default version, the one the single-version view of the registry
    holds.
    """
    spec = selected_capability(capability_id, version)
    if spec is None:
        name = capability_id if version is None else f"{capability_id}@{version}"
        return t("{capability_id}: outside the SDK's allowlist").format(
            capability_id=name
        )
    if snapshot is None:
        return t("{capability_id}: Toolbox catalog unavailable").format(
            capability_id=capability_id
        )
    published = snapshot.capabilities.get(capability_id)
    if not published:
        return t("{capability_id}: not published by the Toolbox").format(
            capability_id=capability_id
        )
    if spec.contract_version not in published:
        return t(
            "{capability_id}: Toolbox publishes {published_versions}, client "
            "expects v{contract_version}"
        ).format(
            capability_id=capability_id,
            published_versions=_format_versions(published),
            contract_version=spec.contract_version,
        )
    return None


def requirement_reasons(
    snapshot: CatalogSnapshot | None,
    capability_id: str,
    provider: str,
    *,
    version: int | None = None,
) -> list[str]:
    """Why one ``(capability, provider)`` call cannot be met on ``snapshot``.

    The single-call form of :func:`missing_requirements`, extended with the
    contract version the call names: a client that calls a published revision
    must find that revision serving its provider, not the id's default one.
    """
    reason = capability_unavailable_reason(snapshot, capability_id, version=version)
    if reason is not None:
        return [reason]
    assert snapshot is not None
    implemented = snapshot.bindings.get(provider)
    if implemented is None:
        return [
            t("{capability_id}: provider {provider} not registered").format(
                capability_id=capability_id, provider=provider
            )
        ]
    if capability_id not in implemented:
        return [
            t(
                "{capability_id}: provider {provider} does not implement the "
                "capability"
            ).format(capability_id=capability_id, provider=provider)
        ]
    return []


def missing_requirements(
    snapshot: CatalogSnapshot | None, requirements: Iterable[Requirement]
) -> list[str]:
    """Why ``requirements`` cannot be met; an empty list means they all can.

    Without a snapshot nothing remote can be confirmed, so every requirement is
    reported (fail closed). A requirement that names no version is checked at
    the capability id's default one; one that names a version is checked at
    that published revision, as a client that calls it must find it serving its
    provider.
    """
    reasons: list[str] = []
    for requirement in requirements:
        reasons.extend(
            requirement_reasons(
                snapshot,
                requirement.capability_id,
                requirement.provider,
                version=requirement.version,
            )
        )
    return reasons


class CatalogCache:
    """Last good catalogue, refreshed at most every ``refresh_seconds``.

    When a refresh fails the previous snapshot keeps being served until it is
    ``stale_seconds`` old; after that :meth:`get` returns ``None``. Refreshes
    are single-flight: callers that find one in progress wait for its outcome
    instead of reading the catalogue themselves.
    """

    def __init__(
        self,
        fetch: Callable[[], Awaitable[CatalogSnapshot]],
        *,
        refresh_seconds: float = 60.0,
        stale_seconds: float = 900.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch = fetch
        self.refresh_seconds = refresh_seconds
        self.stale_seconds = max(stale_seconds, refresh_seconds)
        self._clock = clock
        self._snapshot: CatalogSnapshot | None = None
        self._attempts = 0  # completed refreshes, successful or not
        self._lock = asyncio.Lock()
        self.last_error: str | None = None

    async def get(self) -> CatalogSnapshot | None:
        if self._age() < self.refresh_seconds:
            return self._snapshot
        attempts_seen = self._attempts
        async with self._lock:
            # A caller that waited on another's refresh takes its outcome,
            # failure included, rather than reading the catalogue again.
            if self._attempts == attempts_seen:
                try:
                    self._snapshot = await self._fetch()
                    self.last_error = None
                except ToolboxError as exc:
                    self.last_error = f"{type(exc).__name__}: {exc}"
                finally:
                    self._attempts += 1
        return self._snapshot if self._age() < self.stale_seconds else None

    def _age(self) -> float:
        if self._snapshot is None:
            return float("inf")
        return self._clock() - self._snapshot.fetched_at


def _manifest_version(capability_id: str, raw: Any) -> int:
    """A capability's manifest version; an absent version means v1."""
    if raw is None:
        return 1
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ToolboxContractViolation(
            t("Invalid version for {capability_id} in the Toolbox catalog: {raw!r}").format(
                capability_id=capability_id, raw=raw
            )
        )
    return raw


async def _get_json(http: httpx.AsyncClient, path: str) -> Any:
    try:
        response = await http.get(path)
    except httpx.TimeoutException as e:
        raise ToolboxTimeout(t("Timeout on GET {path}: {e}").format(path=path, e=e)) from e
    except httpx.RequestError as e:
        raise ToolboxProviderUnavailable(
            t("Toolbox unavailable at {base_url}: {e}").format(
                base_url=http.base_url, e=e
            )
        ) from e
    raise_for_error(response, path)
    try:
        return response.json()
    except ValueError as e:
        raise ToolboxContractViolation(
            t("Response from {path} does not contain valid JSON").format(path=path)
        ) from e


__all__ = [
    "CatalogCache",
    "CatalogSnapshot",
    "Requirement",
    "capability_unavailable_reason",
    "fetch_catalog",
    "missing_requirements",
    "published_providers",
    "read_catalog",
    "requirement_reasons",
    "snapshot_from_payloads",
]
