"""Base class for the per-capability Toolbox clients."""

from __future__ import annotations

import asyncio
import json
import logging
import random
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from functools import partial
from typing import Any, ClassVar, TypeVar
from urllib.parse import quote

import httpx

from acessilia_sdk.toolbox.authority import (
    check_operation_response_authority,
    confirm_authority,
    probe_authority,
)
from acessilia_sdk.toolbox.capabilities import provider_default, selected_capability
from acessilia_sdk.toolbox.catalog import (
    CatalogCache,
    capability_unavailable_reason,
    fetch_catalog,
    requirement_reasons,
    t_client as t,
)
from acessilia_sdk.toolbox.endpoints import (
    FAILOVER_ERRORS,
    ToolboxEndpoint,
    parse_endpoints,
)
from acessilia_sdk.toolbox.errors import (
    ToolboxArtifactNotFound,
    ToolboxAuthorityMismatch,
    ToolboxCapabilityError,
    ToolboxCapabilityNotFound,
    ToolboxError,
    ToolboxIncompatibleEndpoint,
    ToolboxOperationCancelled,
    ToolboxOperationFailed,
    ToolboxProviderNotFound,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
    ToolboxResourceNotFound,
    ToolboxTimeout,
    ToolboxUnavailable,
    sent_before_failure,
)
from acessilia_sdk.toolbox.operation import (
    EXPECTED_AUTHORITY_ID_HEADER,
    OperationAttemptInfo,
    OperationContext,
    authority_ids_match,
    bind_authority,
    current_operation,
    operation_attempt,
    operation_headers,
)
from acessilia_sdk.toolbox.recovery import (
    ToolboxRecoveryRequired,
    is_automatic_recovery,
    may_submit,
    recover_result,
)
from acessilia_sdk.toolbox.transport import (
    auth_headers,
    execute_capability,
    json_object,
    raise_for_error,
)

#: SDK-side fallback used only when the caller passes no ``timeout_seconds``.
#: The core always injects ``settings.toolbox_timeout_seconds``, so this value
#: does not need to track the core default.
DEFAULT_TIMEOUT_SECONDS = 3600
_logger = logging.getLogger(__name__)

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

    ``reconcile_uncertain`` enables the authoritative reconciliation of an
    uncertain ``:execute`` attempt (ADR-0044, #1199 D4): before considering a
    resend, the client reads ``GET /v1/operations/{operation_id}`` from the
    authority that received it, under the same operation identity and a fresh
    attempt id. Enable it only when that operations surface is available.
    Regardless of this flag an uncertain attempt is never blindly re-sent and
    an operation call never fails over after dispatch.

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
        reconcile_uncertain: bool = False,
        catalog_refresh_seconds: float = 60.0,
        catalog_stale_seconds: float = 900.0,
    ) -> None:
        if (base_url is None) == (endpoints is None):
            raise ValueError(t("Pass exactly one of base_url or endpoints"))
        if retries < 0:
            raise ValueError(t("retries must be zero or positive"))
        if retry_backoff_seconds < 0:
            raise ValueError(t("retry_backoff_seconds must be zero or positive"))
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
        self.reconcile_uncertain = reconcile_uncertain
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
        # Legacy routing placeholder, never evidence of operational identity.
        # Verified callers persist the live-confirmed pre-attempt hook value.
        self.authority_id = self.endpoints[0].authority_id
        self._client = self._clients[0]

    async def execute_json(
        self,
        capability_id: str,
        request: dict[str, Any],
        *,
        name: str,
        use_remote_cache: bool = True,
    ) -> dict[str, Any]:
        """Send one JSON document as the capability's input, return the envelope.

        The shape of the ``document.*`` capabilities whose input is a single
        request object: the bytes are the request serialized as UTF-8, and the
        cache policy is the run's. Nothing else is validated here -- the
        caller reads ``envelope["document"]`` and verifies it.
        """
        return await self._execute(
            capability_id,
            upload=(
                name,
                json.dumps(request, ensure_ascii=False).encode("utf-8"),
                "application/json",
            ),
            no_cache=not use_remote_cache,
        )

    async def _execute(
        self,
        capability_id: str,
        *,
        provider: str | None = None,
        version: int | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        _, result = await self._execute_on(
            capability_id, provider=provider, version=version, **kwargs
        )
        return result

    async def _execute_on(
        self,
        capability_id: str,
        *,
        provider: str | None = None,
        version: int | None = None,
        **kwargs: Any,
    ) -> tuple[httpx.AsyncClient, dict[str, Any]]:
        """Execute with failover; return the HTTP client of the endpoint that served it.

        ``version`` is the contract version the call was written against;
        ``None`` asks for the capability id's default one, so a client that
        does not choose keeps calling the version it always did.

        A capability that returns an artifact must download it through that
        client, not through ``self._client``.
        """
        provider = provider or self.provider
        if is_automatic_recovery() and not may_submit(capability_id, version):
            http = self._clients[0]
            return http, await recover_result(
                http, capability_id, provider=provider, version=version,
                wait_seconds=self.timeout_seconds,
            )
        if provider is None:
            raise ValueError(
                t("{capability_id} needs a provider").format(capability_id=capability_id)
            )

        async def check(catalog: CatalogCache) -> None:
            await _require_compatible(catalog, capability_id, provider, version)

        return await self._with_failover(
            lambda http: self._execute_once(
                http, capability_id, provider, kwargs, version
            ),
            check,
            idempotent=_idempotent(capability_id, version),
            operation_call=True,
            on_uncertain=(
                (
                    lambda http, exc: self._reconcile_execute(
                        http, capability_id, provider, version, exc
                    )
                )
                if self.reconcile_uncertain
                else None
            ),
        )

    async def _request_on(
        self,
        method: str,
        path: str,
        *,
        capability_id: str,
        version: int | None = None,
        timeout_seconds: float | None = None,
        files_factory: FilesFactory | None = None,
        **kwargs: Any,
    ) -> tuple[httpx.AsyncClient, httpx.Response]:
        """A request to a dedicated REST route, with the same failover and retries.

        ``capability_id`` names the ``rest`` capability the route implements
        (see :meth:`_rest_with_failover`), and ``version`` its contract version,
        the default one when omitted. ``files_factory`` builds the
        multipart files for each attempt: a callable returning a context
        manager that yields the ``files`` mapping, so a file can be opened,
        streamed and closed again on every retry. Other keyword arguments go
        to ``httpx.AsyncClient.request``. Returns the HTTP client of the
        endpoint that answered and its successful response.
        """
        if method != "GET" and not (
            capability_id == "artifact.store" and current_operation() is None
        ) and not may_submit(capability_id, version):
            raise ToolboxRecoveryRequired("rest_submission_forbidden")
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
                raise ToolboxTimeout(
                    t("Timed out on {method} {path}: {e}").format(method=method, path=path, e=e)
                ) from e
            except httpx.RequestError as e:
                raise ToolboxProviderUnavailable(
                    t("Toolbox unavailable at {base_url}: {e}").format(
                        base_url=http.base_url, e=e
                    )
                ) from e
            _check_dispatched_authority(response, http.base_url)
            # Only an operation call can have been admitted; artifact storage
            # and dataset calls share this path but are not operations.
            raise_for_error(
                response, capability_id, operation=path.endswith(":execute")
            )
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
        spec = selected_capability(capability_id)
        if spec is None or spec.transport != "rest":
            raise ToolboxCapabilityError(
                t("{capability_id} is not a registered REST capability").format(
                    capability_id=capability_id
                )
            )

        async def check(catalog: CatalogCache) -> None:
            await _require_published(catalog, capability_id)

        return await self._with_failover(
            call,
            check,
            idempotent=spec.idempotent,
            missing_artifact_failover=missing_artifact_failover,
        )

    def _select_targets(
        self, operation: OperationContext | None
    ) -> list[tuple[ToolboxEndpoint, httpx.AsyncClient, CatalogCache | None]]:
        """Endpoints eligible for this call, enforcing any pinned operation authority.

        Matches against each endpoint's configured ``authority_id`` -- a
        placeholder defaulting to ``base_url`` until it is live-verified --
        never its ``base_url`` directly: a verified identity may
        differ from the configured reachability address at the same URL
        (#639/#1084 AR-02).

        A call that opted into live verification
        (``operation.verify_authority``) skips this static placeholder
        match entirely: its expected identity is a confirmed opaque value
        from a prior admission (recovered from the Core journal), which the
        static per-endpoint placeholder was never meant to equal, and
        :meth:`_confirm_authority` enforces the real match against each
        endpoint's live-probed identity instead, inside the failover loop.
        """
        targets = list(zip(self.endpoints, self._clients, self._catalogs))
        if (
            operation is None
            or operation.authority_id is None
            or operation.verify_authority
        ):
            return targets
        matched = [
            target for target in targets
            if target[0].authority_id == operation.authority_id
        ]
        if not matched:
            configured = [endpoint.authority_id for endpoint in self.endpoints]
            raise ToolboxAuthorityMismatch(
                t(
                    "Operation {operation_id!r} is bound to authority {authority_id!r}, "
                    "which is not among configured authorities {configured}"
                ).format(
                    operation_id=operation.operation_id,
                    authority_id=operation.authority_id,
                    configured=configured,
                )
            )
        return matched

    async def _with_failover(
        self,
        call: Callable[[httpx.AsyncClient], Awaitable[T]],
        check: Callable[[CatalogCache], Awaitable[None]],
        *,
        idempotent: bool,
        missing_artifact_failover: bool = False,
        operation_call: bool = False,
        on_uncertain: (
            Callable[[httpx.AsyncClient, ToolboxError], Awaitable[T]] | None
        ) = None,
    ) -> tuple[httpx.AsyncClient, T]:
        """Run ``call`` on each endpoint in turn, with retries on each one.

        ``check`` runs first on a secondary endpoint and raises
        :class:`ToolboxIncompatibleEndpoint` to skip it. When ``idempotent`` is
        false, a timeout or an unavailable instance ends the call: no retry,
        no other endpoint, and the error of that attempt is raised as it is.
        For an identified operation (``current_operation()`` is set), once an
        attempt has been dispatched to an authority, an availability/timeout
        failure leaves admission uncertain and never silently fails over to
        another independent endpoint (#639).

        ``operation_call`` marks an operation call (``:execute``): after an
        attempt was dispatched, a failure that is not provably pre-admission
        is never blindly re-sent, and the call never fails over to another
        endpoint. ``on_uncertain``, when given, reconciles the original
        identity instead -- or raises :class:`ToolboxRecoveryRequired` when it
        cannot (#1199, D4).

        When the operation opted into live verification
        (``OperationContext.verify_authority``, #1084/#1085 AR-02), the
        endpoint's effective authority is probed and confirmed against the
        identity recovered from the Core journal (``operation.authority_id``)
        BEFORE the first attempt dispatches -- this runs here unconditionally
        for such an operation, never merely as a side effect of an optional
        ``on_before_attempt`` hook. A probe failure
        (:class:`ToolboxAuthorityUnconfirmed`) or a confirmed mismatch
        (:class:`ToolboxAuthoritySubstituted`) is neither retried on this
        endpoint nor a reason to fail over to another one: both propagate at
        once, since they are never evidence that the endpoint is merely
        unavailable.
        """
        operation = current_operation()
        targets = self._select_targets(operation)
        causes: list[tuple[str, ToolboxError]] = []
        errors = _failover_error_types(missing_artifact_failover)
        for endpoint, http, catalog in targets:
            dispatched = False

            def _mark_dispatched() -> None:
                nonlocal dispatched
                dispatched = True

            try:
                if catalog is not None:
                    await check(catalog)
                confirmed = await self._confirm_authority(operation, endpoint, http)
                with bind_authority(confirmed):
                    result = await self._with_retries(
                        lambda: call(http),
                        retries=self.retries if idempotent else 0,
                        authority_id=confirmed or endpoint.authority_id,
                        on_dispatch=_mark_dispatched,
                        strict_after_dispatch=operation_call,
                        on_uncertain=(
                            None
                            if on_uncertain is None
                            else lambda exc: on_uncertain(http, exc)
                        ),
                    )
            except errors as exc:
                if _blocks_failover(
                    exc,
                    idempotent=idempotent,
                    identified=operation is not None,
                    dispatched=dispatched,
                    operation_call=operation_call,
                ):
                    raise
                self._record_failover(causes, endpoint, exc)
                continue
            return http, result
        if missing_artifact_failover:
            missing_error = _missing_artifact_error(causes)
            if missing_error is not None:
                raise missing_error
        raise _combined(causes)

    async def _confirm_authority(
        self,
        operation: OperationContext | None,
        endpoint: ToolboxEndpoint,
        http: httpx.AsyncClient,
    ) -> str | None:
        """The endpoint's live-confirmed authority, or ``None`` when not requested.

        ``None`` means the call did not opt into verification
        (``operation.verify_authority``): the caller keeps using
        ``endpoint.authority_id`` (the #1084 placeholder) exactly as before.
        Otherwise probes and confirms (see
        :mod:`acessilia_sdk.toolbox.authority`), returning the identity every
        attempt on this endpoint should now report and expect.
        """
        if operation is None or not operation.verify_authority:
            return None
        probe = await probe_authority(http, expected=operation.authority_id)
        _logger.debug(
            "Toolbox authority probe: outcome=%s authority=%s diagnostic_fingerprint=%s",
            probe.outcome, probe.authority_id, probe.diagnostic_fingerprint,
        )
        confirmation = confirm_authority(
            probe, expected=operation.authority_id, base_url=endpoint.base_url
        )
        return confirmation.authority_id

    async def _with_retries(
        self,
        attempt_call: Callable[[], Awaitable[T]],
        *,
        retries: int,
        authority_id: str | None = None,
        on_dispatch: Callable[[], None] | None = None,
        strict_after_dispatch: bool = False,
        on_uncertain: Callable[[ToolboxError], Awaitable[T]] | None = None,
    ) -> T:
        """Call, re-sending after a timeout or an unavailable instance ``retries`` times.

        ``retries`` is passed per call, never written to ``self.retries``,
        so concurrent calls on one instance cannot change each other's policy.

        With ``strict_after_dispatch`` (an operation call, #1199 D4), a
        failure after the request left the client is never re-sent unless the
        answer is provably pre-admission (the explicit 503 marker or a connect
        failure). ``on_uncertain`` reconciles the original operation instead;
        it must either return the authoritative result or raise, never fall
        through to another attempt.
        """
        for attempt in range(retries + 1):
            try:
                with operation_attempt() as attempt_ctx:
                    if (
                        attempt_ctx is not None
                        and attempt_ctx.on_before_attempt is not None
                        and attempt_ctx.attempt_id is not None
                        and authority_id is not None
                    ):
                        attempt_ctx.on_before_attempt(
                            OperationAttemptInfo(
                                task_id=attempt_ctx.task_id,
                                operation_id=attempt_ctx.operation_id,
                                attempt_id=attempt_ctx.attempt_id,
                                authority_id=authority_id,
                            )
                        )
                    if on_dispatch is not None:
                        on_dispatch()
                    return await attempt_call()
            except FAILOVER_ERRORS as exc:
                if strict_after_dispatch and sent_before_failure(exc) is not False:
                    # The authority may have admitted the operation: a second
                    # :execute without an authoritative reconciliation would be
                    # a blind resend (ADR-0019, ADR-0044, #1199 D4).
                    if on_uncertain is not None:
                        return await on_uncertain(exc)
                    raise
                if attempt == retries:
                    raise
            await _sleep(self._backoff(attempt))
        raise AssertionError("unreachable")

    def _backoff(self, attempt: int) -> float:
        """Exponential delay with equal jitter, so retries do not move in lockstep."""
        delay = self.retry_backoff_seconds * 2**attempt
        return delay / 2 + random.uniform(0, delay / 2)

    async def _reconcile_execute(
        self,
        http: httpx.AsyncClient,
        capability_id: str,
        provider: str,
        version: int | None,
        exc: ToolboxError,
    ) -> dict[str, Any]:
        """Reconcile one uncertain ``:execute`` attempt before any resend (#1199 D4).

        Reads ``GET /v1/operations/{operation_id}`` from the authority that
        received the attempt, keeping the original ``operation_id`` and using
        a fresh ``attempt_id`` for the read (ADR-0019). A confirmed terminal
        outcome is consumed under that identity: a success retrieves the
        retained result (no second ``:execute``), a failure propagates its
        typed error and a cancellation stays terminal. Anything else -- a bare
        or authoritative empty ``404``, a query outage, a transport failure,
        a non-terminal state or an unverifiable body -- is inconclusive and
        raises :class:`ToolboxRecoveryRequired`, so the Core can replan from an
        explicit uncertain outcome without executing anything again
        (ADR-0044).
        """
        operation = current_operation()
        if operation is None or not operation.operation_id:
            # No identity to reconcile: never resend. The original uncertain
            # error keeps its evidence (``sent_before_failure``), which is what
            # the Core already turns into an explicit uncertain outcome.
            raise exc
        operation_path = f"/v1/operations/{quote(operation.operation_id, safe='')}"
        payload = await _read_operation(http, operation_path, operation, exc)
        _verify_operation_capability(payload, capability_id, provider, version, exc)
        state = _terminal_operation_state(payload, exc)
        if state == "cancelled":
            raise ToolboxOperationCancelled(
                f"Operation {operation.operation_id!r} was cancelled at its authority"
            ) from exc
        if state == "failed":
            raise _confirmed_operation_failure(payload)
        # finished: the retained result is the authoritative answer, never a resend.
        result = await _read_operation(
            http, f"{operation_path}/result", operation, exc
        )
        if result.get("status") != "succeeded":
            raise ToolboxRecoveryRequired("uncertain_outcome", http_status=200) from exc
        _verify_operation_capability(result, capability_id, provider, version, exc)
        return result

    async def _execute_once(
        self,
        http: httpx.AsyncClient,
        capability_id: str,
        provider: str,
        kwargs: dict[str, Any],
        version: int | None = None,
    ) -> dict[str, Any]:
        try:
            return await execute_capability(
                http, capability_id, provider=provider, version=version, **kwargs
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
            version=version,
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
                t("Toolbox endpoints must be URLs or ToolboxEndpoint, got {item!r}").format(
                    item=item
                )
            )
    if not normalized:
        raise ValueError(t("At least one Toolbox endpoint is required"))
    return tuple(normalized)


def _idempotent(capability_id: str, version: int | None = None) -> bool:
    """The registry's ``idempotent`` for ``capability_id`` at ``version``.

    An unregistered id or version counts as not idempotent; the transport
    refuses it anyway (``require_capability``), before anything is sent.
    """
    spec = selected_capability(capability_id, version)
    return spec.idempotent if spec is not None else False


def _failover_error_types(
    missing_artifact_failover: bool,
) -> tuple[type[ToolboxError], ...]:
    errors: tuple[type[ToolboxError], ...] = (
        *FAILOVER_ERRORS,
        ToolboxIncompatibleEndpoint,
    )
    if missing_artifact_failover:
        # A typed configuration 404 on the artifact route says nothing
        # about the artifact and ran nothing, so another endpoint may
        # still serve it; ADR-0014's exception covers this 404 too (#949).
        return (
            *errors,
            ToolboxResourceNotFound,
            ToolboxCapabilityNotFound,
            ToolboxProviderNotFound,
        )
    return errors


def _blocks_failover(
    exc: ToolboxError,
    *,
    idempotent: bool,
    identified: bool,
    dispatched: bool,
    operation_call: bool = False,
) -> bool:
    """Block cross-authority failover when non-idempotent or after uncertain admission.

    An operation call (``:execute``) never fails over after dispatch unless the
    failure is provably pre-admission: independent deployments share no
    operational record, so another endpoint cannot settle what the original
    one may already have admitted (#1199 D4).
    """
    if not isinstance(exc, FAILOVER_ERRORS):
        return False
    if not idempotent or (identified and dispatched):
        return True
    return operation_call and dispatched and sent_before_failure(exc) is not False


_TERMINAL_OPERATION_STATES = frozenset({"finished", "failed", "cancelled"})
#: Candidate operations profile this SDK speaks (ADR-0044).
_OPERATIONS_CONTRACT_VERSION = "operations.v1-candidate"


def _operation_read_headers(operation: OperationContext) -> dict[str, str]:
    """Headers of one authoritative read: same identity, fresh attempt id."""
    headers = operation_headers()
    if operation.authority_id:
        headers[EXPECTED_AUTHORITY_ID_HEADER] = operation.authority_id
    return headers


def _verify_operation_read(
    response: httpx.Response,
    payload: Mapping[str, Any],
    operation: OperationContext,
) -> str | None:
    """Why a ``GET /operations/{id}`` body cannot be trusted, or ``None``."""
    try:
        check_operation_response_authority(
            response, operation, base_url=str(response.request.url)
        )
    except ToolboxError as error:
        return f"authority not confirmed: {error}"
    if payload.get("operation_id") != operation.operation_id:
        return "response operation_id does not match"
    if operation.authority_id and not authority_ids_match(
        operation.authority_id, payload.get("authority_id")
    ):
        return "response authority_id does not match"
    if payload.get("contract_version") != _OPERATIONS_CONTRACT_VERSION:
        return "response contract_version does not match"
    if payload.get("task_id", operation.task_id) != operation.task_id:
        return "response task_id does not match"
    if "state" in payload and type(payload.get("terminal")) is not bool:
        return "unknown operation state"
    return None


async def _read_operation(
    http: httpx.AsyncClient,
    path: str,
    operation: OperationContext,
    exc: ToolboxError,
) -> dict[str, Any]:
    """One authoritative read under the original identity and a fresh attempt id."""
    try:
        with operation_attempt():
            response = await http.get(path, headers=_operation_read_headers(operation))
    except httpx.RequestError as error:
        raise ToolboxRecoveryRequired("uncertain_outcome") from error
    payload = json_object(response)
    if response.status_code != 200:
        raise ToolboxRecoveryRequired(
            "uncertain_outcome", http_status=response.status_code
        ) from exc
    problem = _verify_operation_read(response, payload, operation)
    if problem is not None:
        raise ToolboxRecoveryRequired("uncertain_outcome", http_status=200) from exc
    return payload


def _terminal_operation_state(
    payload: Mapping[str, Any], exc: ToolboxError
) -> str:
    """The confirmed terminal state, or an explicit uncertain outcome."""
    state, terminal = payload.get("state"), payload.get("terminal")
    if (
        terminal is not True
        or not isinstance(state, str)
        or state not in _TERMINAL_OPERATION_STATES
    ):
        raise ToolboxRecoveryRequired("uncertain_outcome", http_status=200) from exc
    return state


def _verify_operation_capability(
    payload: Mapping[str, Any],
    capability_id: str,
    provider: str,
    version: int | None,
    exc: ToolboxError,
) -> None:
    """Refuse a body that cannot be this capability's answer.

    ``recover_result`` already requires every one of these fields, so
    reconciliation accepts nothing weaker: a retained result (or status) that
    names another capability, contract version or provider is inconclusive,
    never consumed as this operation's outcome (RV-01).
    """
    spec = selected_capability(capability_id, version)
    if spec is None or any((
        payload.get("capability") != f"{capability_id}@{spec.contract_version}",
        payload.get("capability_version") != spec.contract_version,
        payload.get("provider") != provider,
    )):
        raise ToolboxRecoveryRequired("uncertain_outcome", http_status=200) from exc


def _confirmed_operation_failure(payload: Mapping[str, Any]) -> ToolboxError:
    """The typed error of a confirmed terminal failure, never an availability retry."""
    error = payload.get("error")
    error = error if isinstance(error, Mapping) else payload
    code = error.get("code")
    message = error.get("message") or "the operation failed at its authority"
    detail = f"Operation failed at its authority: {code or 'unknown'} ({message})"
    if code == "operation_cancelled":
        return ToolboxOperationCancelled(detail)
    if code == "provider_output_invalid":
        return ToolboxProviderOutputInvalid(detail)
    # Every other authority-terminal code is terminal evidence. Keeping it as a
    # ToolboxTimeout/ToolboxProviderUnavailable would make the Core journal
    # leave the operation unresolved and retry a record that is already final
    # (RV-03), so the typed code travels on one terminal marker instead.
    return ToolboxOperationFailed(detail, code=str(code) if code else None)


def _missing_artifact_error(
    causes: list[tuple[str, ToolboxError]],
) -> ToolboxError | None:
    answered = [
        (url, error)
        for url, error in causes
        if not isinstance(error, ToolboxIncompatibleEndpoint)
    ]
    if not answered or not all(
        isinstance(error, ToolboxResourceNotFound) for _, error in answered
    ):
        return None
    if len(answered) == 1:
        return answered[0][1]
    details = "; ".join(f"{url}: {error}" for url, error in answered)
    return ToolboxArtifactNotFound(
        t("Artifact not found on any configured endpoint ({details})").format(details=details)
    )


def _combined(causes: list[tuple[str, ToolboxError]]) -> ToolboxError:
    """The only failure itself, or every cause once two or more endpoints failed."""
    if len(causes) == 1:
        return causes[0][1]
    return ToolboxUnavailable(causes)


def _check_dispatched_authority(response: httpx.Response, base_url: httpx.URL) -> None:
    """Defense-in-depth AR-02 check on the actual dispatched request's response.

    A no-op unless the current operation opted into verification and has a
    confirmed/expected authority bound
    (:func:`acessilia_sdk.toolbox.operation.bind_authority` puts it there
    before this call is made). Catches a substitution that happened between
    the endpoint's pre-flight probe and this specific attempt.
    """
    check_operation_response_authority(
        response, current_operation(), base_url=str(base_url)
    )


async def _require_compatible(
    catalog: CatalogCache,
    capability_id: str,
    provider: str,
    version: int | None = None,
) -> None:
    reasons = requirement_reasons(
        await catalog.get(), capability_id, provider, version=version
    )
    if reasons:
        raise ToolboxIncompatibleEndpoint("; ".join(reasons))


async def _require_published(catalog: CatalogCache, capability_id: str) -> None:
    """A REST capability has no provider: check only that it is published."""
    reason = capability_unavailable_reason(await catalog.get(), capability_id)
    if reason is not None:
        raise ToolboxIncompatibleEndpoint(reason)


async def _health(http: httpx.AsyncClient, base_url: str) -> dict[str, Any]:
    try:
        response = await http.get("/v1/health")
    except httpx.TimeoutException as e:
        raise ToolboxTimeout(t("Timeout checking the Toolbox's health: {e}").format(e=e)) from e
    except httpx.RequestError as e:
        raise ToolboxProviderUnavailable(
            t("Toolbox unavailable at {base_url}: {e}").format(base_url=base_url, e=e)
        ) from e
    raise_for_error(response, "health")
    return response.json()


__all__ = [
    "DEFAULT_TIMEOUT_SECONDS",
    "FailoverHook",
    "FilesFactory",
    "ToolboxCapabilityClient",
]
