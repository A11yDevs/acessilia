"""Base class for the per-capability Toolbox clients."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from functools import partial
from typing import Any, ClassVar, TypeVar

import httpx

from acessilia_sdk.toolbox.authority import authority_binding, probe_authority
from acessilia_sdk.toolbox.capabilities import TOOLBOX_CAPABILITIES, provider_default
from acessilia_sdk.toolbox.catalog import (
    CatalogCache,
    Requirement,
    fetch_catalog,
    missing_requirements,
)
from acessilia_sdk.toolbox.endpoints import (
    FAILOVER_ERRORS,
    ToolboxEndpoint,
    parse_endpoints,
)
from acessilia_sdk.toolbox.errors import (
    ToolboxArtifactNotFound,
    ToolboxCapabilityError,
    ToolboxCapabilityNotFound,
    ToolboxError,
    ToolboxIncompatibleEndpoint,
    ToolboxProviderNotFound,
    ToolboxProviderUnavailable,
    ToolboxResourceNotFound,
    ToolboxTimeout,
    ToolboxUnavailable,
)
from acessilia_sdk.toolbox.operation import (
    OperationAttemptInfo,
    OperationContext,
    current_operation,
    operation_attempt,
    operation_headers,
)
from acessilia_sdk.toolbox.transport import (
    auth_headers,
    execute_capability,
    raise_for_error,
)

#: SDK-side fallback used only when the caller passes no ``timeout_seconds``.
#: The core always injects ``settings.toolbox_timeout_seconds``, so this value
#: does not need to track the core default.
DEFAULT_TIMEOUT_SECONDS = 3600

#: Called with the endpoint that failed and its error before the next one is
#: tried. The SDK has no logger; the caller decides what to record.
FailoverHook = Callable[[ToolboxEndpoint, ToolboxError], None]

#: Indirection so tests can observe the backoff without waiting.
_sleep = asyncio.sleep

T = TypeVar("T")

#: Builds the multipart ``files`` mapping for one attempt (see ``_request_on``).
FilesFactory = Callable[[], AbstractContextManager[Mapping[str, Any]]]


class ToolboxCapabilityClient:
    """Holds the connections, auth headers and provider of one capability family.

    Configuration is passed in explicitly; the SDK reads no settings or
    environment. Subclasses set ``provider_key`` (a key of
    ``PROVIDER_DEFAULTS``) and only shape parameters and results around
    :meth:`_execute`.

    Pass ``base_url`` for one Toolbox, normally a load balancer in front of
    stateless replicas that share the artifact store: that is the primary way
    to stay available, and artifact ids stay valid across replicas. Pass
    ``endpoints`` (``ToolboxEndpoint`` objects, URLs, or a comma-separated
    string) only to reach *independent* Toolbox deployments, tried in order
    (see :mod:`acessilia_sdk.toolbox.endpoints`). A secondary endpoint is used
    only when its catalogue publishes the capability at the contract version
    this SDK expects, for the client's provider; ``catalog_refresh_seconds``
    and ``catalog_stale_seconds`` tune those secondary catalogues and have no
    effect with a single endpoint. When only one endpoint was tried, its own
    error is raised; ``ToolboxUnavailable`` is raised once two or more failed.

    ``retries`` re-sends a request to the same endpoint after a timeout or an
    unavailable instance, waiting ``retry_backoff_seconds * 2**attempt`` with
    jitter, before moving on. Retries and failover apply only to capabilities
    the registry marks ``idempotent`` (ADR-0006). A call to any other
    capability gets one attempt on the first endpoint: after a timeout or an
    unavailable instance the client cannot tell whether the operation ran, and
    independent deployments share no deduplication, so its error is raised as
    it is. The policy is decided per call, so one instance serves both kinds.

    ``resend_file_on_missing_artifact`` sends the file again when an endpoint
    does not know an ``artifact_id``. It only applies when the call passes
    **both** the ``artifact_id`` and the file (``file_path`` or ``upload``);
    calls that send one or the other are unaffected. It is off by default, so
    a missing artifact is reported instead of silently re-uploaded.

    ``self._client`` and ``self.base_url`` address the **primary** endpoint
    only. A capability whose result must be fetched afterwards (an artifact)
    must use :meth:`_execute_on` and fetch it through the HTTP client it
    returns, or it will read from the wrong instance after a failover.
    """

    #: Provider key whose default applies when no ``provider`` is given.
    #: ``None`` for clients of REST routes that take no provider (artifacts,
    #: datasets).
    provider_key: ClassVar[str | None] = None
    #: Key of the caller's own timeout setting for this client, for exports
    #: that should not wait as long as the shared timeout. ``None`` uses the
    #: shared one. The SDK does not read it; callers that build clients from
    #: settings do.
    timeout_key: ClassVar[str | None] = None

    def __init__(
        self,
        *,
        base_url: str | None = None,
        endpoints: str | Sequence[str | ToolboxEndpoint] | None = None,
        provider: str | None = None,
        timeout_seconds: float | None = None,
        api_key: str | None = None,
        on_failover: FailoverHook | None = None,
        retries: int = 0,
        retry_backoff_seconds: float = 0.5,
        resend_file_on_missing_artifact: bool = False,
        catalog_refresh_seconds: float = 60.0,
        catalog_stale_seconds: float = 900.0,
    ) -> None:
        if (base_url is None) == (endpoints is None):
            raise ValueError("Pass exactly one of base_url or endpoints")
        if retries < 0:
            raise ValueError("retries must be zero or positive")
        if retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds must be zero or positive")
        self.endpoints = (
            (ToolboxEndpoint(base_url or "", api_key),)
            if endpoints is None
            else _normalize_endpoints(endpoints)
        )
        self.provider = provider or (
            provider_default(self.provider_key) if self.provider_key else None
        )
        self.timeout_seconds = timeout_seconds or DEFAULT_TIMEOUT_SECONDS
        self.api_key = api_key or ""
        self.on_failover = on_failover
        self.retries = retries
        self.retry_backoff_seconds = retry_backoff_seconds
        self.resend_file_on_missing_artifact = resend_file_on_missing_artifact
        self._clients = [
            httpx.AsyncClient(
                base_url=endpoint.base_url,
                timeout=httpx.Timeout(self.timeout_seconds),
                headers=self._headers_for(endpoint),
            )
            for endpoint in self.endpoints
        ]
        # Secondary endpoints are independent deployments: their catalogue is
        # checked before use. The primary one is checked by the caller's
        # availability gate, as before.
        self._catalogs: list[CatalogCache | None] = [None] + [
            CatalogCache(
                partial(fetch_catalog, http),
                refresh_seconds=catalog_refresh_seconds,
                stale_seconds=catalog_stale_seconds,
            )
            for http in self._clients[1:]
        ]
        # The primary endpoint, kept for callers that address one instance.
        self.base_url = self.endpoints[0].base_url
        self._client = self._clients[0]

    async def _execute(
        self,
        capability_id: str,
        *,
        provider: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        _, result = await self._execute_on(capability_id, provider=provider, **kwargs)
        return result

    async def _execute_on(
        self,
        capability_id: str,
        *,
        provider: str | None = None,
        **kwargs: Any,
    ) -> tuple[httpx.AsyncClient, dict[str, Any]]:
        """Execute with failover; return the HTTP client of the endpoint that served it.

        A capability that returns an artifact must download it through that
        client, not through ``self._client``.
        """
        provider = provider or self.provider
        if provider is None:
            raise ValueError(f"{capability_id} needs a provider")

        async def check(catalog: CatalogCache) -> None:
            await _require_compatible(catalog, capability_id, provider)

        return await self._with_failover(
            lambda http: self._execute_once(http, capability_id, provider, kwargs),
            check,
            idempotent=_idempotent(capability_id),
        )

    async def _request_on(
        self,
        method: str,
        path: str,
        *,
        capability_id: str,
        timeout_seconds: float | None = None,
        files_factory: FilesFactory | None = None,
        **kwargs: Any,
    ) -> tuple[httpx.AsyncClient, httpx.Response]:
        """A request to a dedicated REST route, with the same failover and retries.

        ``capability_id`` names the ``rest`` capability the route implements
        (see :meth:`_rest_with_failover`). ``files_factory`` builds the
        multipart files for each attempt: a callable returning a context
        manager that yields the ``files`` mapping, so a file can be opened,
        streamed and closed again on every retry. Other keyword arguments go
        to ``httpx.AsyncClient.request``. Returns the HTTP client of the
        endpoint that answered and its successful response.
        """
        if timeout_seconds is not None:
            kwargs["timeout"] = httpx.Timeout(timeout_seconds)
        extra_headers = kwargs.pop("headers", {})

        async def call(http: httpx.AsyncClient) -> httpx.Response:
            # Built inside the attempt so every retry gets a fresh attempt id.
            headers = {**operation_headers(), **extra_headers}
            try:
                if files_factory is None:
                    response = await http.request(method, path, headers=headers, **kwargs)
                else:
                    with files_factory() as files:
                        response = await http.request(
                            method, path, files=files, headers=headers, **kwargs
                        )
            except httpx.TimeoutException as e:
                raise ToolboxTimeout(f"Timed out on {method} {path}: {e}") from e
            except httpx.RequestError as e:
                raise ToolboxProviderUnavailable(
                    f"Toolbox unavailable at {http.base_url}: {e}"
                ) from e
            raise_for_error(response, capability_id)
            return response

        return await self._rest_with_failover(capability_id, call)

    async def _rest_with_failover(
        self,
        capability_id: str,
        call: Callable[[httpx.AsyncClient], Awaitable[T]],
        *,
        missing_artifact_failover: bool = False,
    ) -> tuple[httpx.AsyncClient, T]:
        """Run ``call`` against a REST capability with failover and retries.

        Only capabilities registered with ``transport="rest"`` are accepted. On
        a secondary endpoint the capability must be published at the expected
        version (REST capabilities have no provider to check). Use it directly
        when ``call`` needs the HTTP client itself, for example to stream a
        download; otherwise use :meth:`_request_on`.
        """
        spec = TOOLBOX_CAPABILITIES.get(capability_id)
        if spec is None or spec.transport != "rest":
            raise ToolboxCapabilityError(
                f"{capability_id} is not a registered REST capability"
            )

        async def check(catalog: CatalogCache) -> None:
            await _require_published(catalog, capability_id)

        return await self._with_failover(
            call,
            check,
            idempotent=spec.idempotent,
            missing_artifact_failover=missing_artifact_failover,
        )

    async def _with_failover(
        self,
        call: Callable[[httpx.AsyncClient], Awaitable[T]],
        check: Callable[[CatalogCache], Awaitable[None]],
        *,
        idempotent: bool,
        missing_artifact_failover: bool = False,
    ) -> tuple[httpx.AsyncClient, T]:
        """Run ``call`` on each endpoint in turn, with retries on each one.

        ``check`` runs first on a secondary endpoint and raises
        :class:`ToolboxIncompatibleEndpoint` to skip it. When ``idempotent`` is
        false, a timeout or an unavailable instance ends the call: no retry,
        no other endpoint, and the error of that attempt is raised as it is.

        An identified operation that asked for authority binding (its
        :func:`current_operation` carries an ``on_before_attempt`` hook, see
        :mod:`acessilia_sdk.toolbox.authority`) never fails over across the
        configured ``endpoints``: each is an independent authority (see
        :mod:`acessilia_sdk.toolbox.endpoints`), and silently moving a pinned
        operation to another one would run it under an authority that never
        admitted it (#632 AR-02, ref c5f75142). Before the first attempt
        reaches such an endpoint, its effective authority is probed and bound
        (or verified against the binding a previous admission made for that
        URL); a mismatch raises :class:`ToolboxAuthoritySubstituted` instead
        of being treated as a reason to fail over. A call made with no
        operation context, or whose operation did not ask for binding, is
        completely unaffected: no probe, no change to its failover behaviour.
        """
        operation = current_operation()
        wants_binding = operation is not None and operation.on_before_attempt is not None
        targets = self._failover_targets(wants_binding)
        causes: list[tuple[str, ToolboxError]] = []
        errors = _failover_error_types(missing_artifact_failover)
        for endpoint, http, catalog in targets:
            try:
                if catalog is not None:
                    await check(catalog)
                authority_id = await self._bound_authority(
                    endpoint, http, wants_binding=wants_binding
                )
                result = await self._with_retries(
                    lambda: call(http),
                    retries=self.retries if idempotent else 0,
                    authority_id=authority_id,
                )
            except errors as exc:
                if not idempotent and isinstance(exc, FAILOVER_ERRORS):
                    # The request may have reached the Toolbox: repeating it,
                    # here or on another deployment, could run it twice.
                    raise
                self._record_failover(causes, endpoint, exc)
                continue
            return http, result
        if missing_artifact_failover:
            # An endpoint that cannot serve the download says nothing about
            # the artifact, so only the endpoints that answered decide.
            answered = [
                (url, error)
                for url, error in causes
                if not isinstance(error, ToolboxIncompatibleEndpoint)
            ]
            if answered and all(
                isinstance(error, ToolboxResourceNotFound) for _, error in answered
            ):
                if len(answered) == 1:
                    raise answered[0][1]
                details = "; ".join(f"{url}: {error}" for url, error in answered)
                raise ToolboxArtifactNotFound(
                    f"Artifact not found on any configured endpoint ({details})"
                ) from answered[-1][1]
        raise _combined(causes)

    def _failover_targets(
        self, wants_binding: bool
    ) -> list[tuple[ToolboxEndpoint, httpx.AsyncClient, CatalogCache | None]]:
        """Endpoints eligible for this call.

        An operation that asked for authority binding never fails over
        across the configured ``endpoints``: each is an independent
        authority (#632 AR-02), so it is restricted to the primary one.
        """
        targets = list(zip(self.endpoints, self._clients, self._catalogs))
        if wants_binding and len(targets) > 1:
            return targets[:1]
        return targets

    async def _bound_authority(
        self, endpoint: ToolboxEndpoint, http: httpx.AsyncClient, *, wants_binding: bool
    ) -> str | None:
        """Verify and bind ``endpoint``'s effective authority before submission.

        ``None`` when the call did not ask for binding. Otherwise probes the
        endpoint's own admission response (``authority.py``) and binds it to
        the endpoint's URL, the first time cheaply, and on every later
        admission against what was bound before -- so a redeployment
        answering at the same URL under a different authority is refused
        instead of silently continuing (#632 AR-02).
        """
        if not wants_binding:
            return None
        observed = await probe_authority(http)
        return authority_binding.bind(endpoint.base_url, observed)

    async def _with_retries(
        self,
        attempt_call: Callable[[], Awaitable[T]],
        *,
        retries: int,
        authority_id: str | None = None,
    ) -> T:
        """Call, re-sending after a timeout or an unavailable instance ``retries`` times.

        ``retries`` is passed per call, never written to ``self.retries``,
        so concurrent calls on one instance cannot change each other's policy.
        ``authority_id``, when given, is the endpoint's verified effective
        authority for this call; it reaches the active operation's
        ``on_before_attempt`` hook right before each attempt dispatches, so
        the hosting service can persist it before any bytes are sent.
        """
        for attempt in range(retries + 1):
            try:
                with operation_attempt() as attempt_ctx:
                    _notify_before_attempt(attempt_ctx, authority_id)
                    return await attempt_call()
            except FAILOVER_ERRORS:
                if attempt == retries:
                    raise
            await _sleep(self._backoff(attempt))
        raise AssertionError("unreachable")

    def _backoff(self, attempt: int) -> float:
        """Exponential delay with equal jitter, so retries do not move in lockstep."""
        delay = self.retry_backoff_seconds * 2**attempt
        return delay / 2 + random.uniform(0, delay / 2)

    async def _execute_once(
        self,
        http: httpx.AsyncClient,
        capability_id: str,
        provider: str,
        kwargs: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            return await execute_capability(
                http, capability_id, provider=provider, **kwargs
            )
        except ToolboxResourceNotFound:
            has_file = (
                kwargs.get("file_path") is not None or kwargs.get("upload") is not None
            )
            if (
                not self.resend_file_on_missing_artifact
                or not kwargs.get("artifact_id")
                or not has_file
            ):
                raise
        return await execute_capability(
            http,
            capability_id,
            provider=provider,
            **{**kwargs, "artifact_id": None},
        )

    async def health(self) -> dict[str, Any]:
        """Health of the first endpoint that answers.

        Fails over like :meth:`_execute` and calls ``on_failover``, but never
        retries: a probe reports the current state instead of waiting it out.
        """
        causes: list[tuple[str, ToolboxError]] = []
        for endpoint, http in zip(self.endpoints, self._clients):
            try:
                return await _health(http, endpoint.base_url)
            except FAILOVER_ERRORS as exc:
                self._record_failover(causes, endpoint, exc)
        raise _combined(causes)

    async def close(self) -> None:
        """Libera as conexões HTTP."""
        for http in self._clients:
            await http.aclose()

    @property
    def _auth_headers(self) -> dict[str, str]:
        """Auth header of the primary endpoint."""
        return self._headers_for(self.endpoints[0])

    def _headers_for(self, endpoint: ToolboxEndpoint) -> dict[str, str]:
        return auth_headers(
            endpoint.api_key if endpoint.api_key is not None else self.api_key
        )

    def _record_failover(
        self,
        causes: list[tuple[str, ToolboxError]],
        endpoint: ToolboxEndpoint,
        exc: ToolboxError,
    ) -> None:
        causes.append((endpoint.base_url, exc))
        if self.on_failover is not None and len(self.endpoints) > 1:
            self.on_failover(endpoint, exc)


def _normalize_endpoints(
    endpoints: str | Sequence[str | ToolboxEndpoint],
) -> tuple[ToolboxEndpoint, ...]:
    if isinstance(endpoints, str):
        return parse_endpoints(endpoints)
    normalized: list[ToolboxEndpoint] = []
    for item in endpoints:
        if isinstance(item, ToolboxEndpoint):
            normalized.append(item)
        elif isinstance(item, str):
            normalized.append(ToolboxEndpoint(item))
        else:
            raise TypeError(
                f"Toolbox endpoints must be URLs or ToolboxEndpoint, got {item!r}"
            )
    if not normalized:
        raise ValueError("At least one Toolbox endpoint is required")
    return tuple(normalized)


def _notify_before_attempt(
    attempt_ctx: OperationContext | None, authority_id: str | None
) -> None:
    """Fire the active operation's ``on_before_attempt`` hook, if any is set.

    A no-op outside an operation context, without a hook, or without a
    verified authority for this attempt -- so identifier-free and
    stateless (non-identified) calls are unaffected.
    """
    if (
        attempt_ctx is None
        or attempt_ctx.on_before_attempt is None
        or attempt_ctx.attempt_id is None
        or authority_id is None
    ):
        return
    attempt_ctx.on_before_attempt(
        OperationAttemptInfo(
            task_id=attempt_ctx.task_id,
            operation_id=attempt_ctx.operation_id,
            attempt_id=attempt_ctx.attempt_id,
            authority_id=authority_id,
        )
    )


def _failover_error_types(
    missing_artifact_failover: bool,
) -> tuple[type[ToolboxError], ...]:
    """Failures after which ``_with_failover`` moves to the next endpoint."""
    errors: tuple[type[ToolboxError], ...] = (*FAILOVER_ERRORS, ToolboxIncompatibleEndpoint)
    if missing_artifact_failover:
        # A typed configuration 404 on the artifact route says nothing about
        # the artifact and ran nothing, so another endpoint may still serve
        # it; ADR-0014's exception covers this 404 too (#949).
        return (
            *errors,
            ToolboxResourceNotFound,
            ToolboxCapabilityNotFound,
            ToolboxProviderNotFound,
        )
    return errors


def _idempotent(capability_id: str) -> bool:
    """The registry's ``idempotent`` for ``capability_id``.

    An unregistered id counts as not idempotent; the transport refuses it
    anyway (``require_capability``), before anything is sent.
    """
    spec = TOOLBOX_CAPABILITIES.get(capability_id)
    return spec.idempotent if spec is not None else False


def _combined(causes: list[tuple[str, ToolboxError]]) -> ToolboxError:
    """The only failure itself, or every cause once two or more endpoints failed."""
    if len(causes) == 1:
        return causes[0][1]
    return ToolboxUnavailable(causes)


async def _require_compatible(
    catalog: CatalogCache, capability_id: str, provider: str
) -> None:
    reasons = missing_requirements(
        await catalog.get(), [Requirement(capability_id, provider)]
    )
    if reasons:
        raise ToolboxIncompatibleEndpoint("; ".join(reasons))


async def _require_published(catalog: CatalogCache, capability_id: str) -> None:
    """A REST capability has no provider: check only that it is published."""
    snapshot = await catalog.get()
    if snapshot is None:
        raise ToolboxIncompatibleEndpoint(f"{capability_id}: Toolbox catalogue unavailable")
    published = snapshot.capabilities.get(capability_id)
    expected = TOOLBOX_CAPABILITIES[capability_id].contract_version
    if published != expected:
        raise ToolboxIncompatibleEndpoint(
            f"{capability_id}: Toolbox publishes v{published}, client expects v{expected}"
        )


async def _health(http: httpx.AsyncClient, base_url: str) -> dict[str, Any]:
    try:
        response = await http.get("/v1/health")
    except httpx.TimeoutException as e:
        raise ToolboxTimeout(f"Timeout ao verificar health da Toolbox: {e}") from e
    except httpx.RequestError as e:
        raise ToolboxProviderUnavailable(
            f"Toolbox indisponível em {base_url}: {e}"
        ) from e
    raise_for_error(response, "health")
    return response.json()


__all__ = [
    "DEFAULT_TIMEOUT_SECONDS",
    "FailoverHook",
    "FilesFactory",
    "ToolboxCapabilityClient",
]
