"""Catalogue snapshots, requirement checks and the last-good cache."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Iterator

import httpx
import pytest
import respx

from acessilia_sdk.i18n.context import reset_request_locale, set_request_locale
from acessilia_sdk.toolbox import (
    CatalogCache,
    Requirement,
    ToolboxContractViolation,
    ToolboxEndpoint,
    ToolboxProviderUnavailable,
    ToolboxTimeout,
    fetch_catalog,
    missing_requirements,
    read_catalog,
    snapshot_from_payloads,
)
from acessilia_sdk.toolbox.catalog import (
    CLIENT_CLI_DEFAULT_LOCALE,
    DEFAULT_LOCALE,
    capability_unavailable_reason,
)

BASE_URL = "http://toolbox.test"
CAPABILITIES = [
    {"id": "document.structure.extract", "version": 1, "providers": ["docling", "teleocr"]},
    {"id": "document.ocr", "version": 2, "providers": ["docling-ocr"]},
]
PROVIDERS = [
    {"id": "docling", "capabilities": ["document.structure.extract"], "endpoint": "http://a"},
    {"id": "mineru", "capabilities": ["document.structure.extract"], "endpoint": "http://b"},
    {"id": "docling-ocr", "capabilities": ["document.ocr"]},
]
EXTRACT = "document.structure.extract"


def _snapshot(capabilities=CAPABILITIES, providers=PROVIDERS, at=0.0):
    return snapshot_from_payloads(capabilities, providers, fetched_at=at)


def test_revision_ignores_order_and_endpoints() -> None:
    reordered = list(reversed(PROVIDERS))
    moved = [{**PROVIDERS[0], "endpoint": "http://elsewhere"}, *PROVIDERS[1:]]
    assert _snapshot().revision == _snapshot(providers=reordered).revision
    assert _snapshot().revision == _snapshot(providers=moved).revision


def test_revision_changes_with_bindings() -> None:
    fewer = [entry for entry in PROVIDERS if entry["id"] != "mineru"]
    assert _snapshot().revision != _snapshot(providers=fewer).revision


def test_revision_changes_when_a_coexisting_version_is_added_or_removed() -> None:
    coexisting = [*CAPABILITIES, {"id": "document.ocr", "version": 1, "providers": ["docling-ocr"]}]
    assert _snapshot(capabilities=coexisting).revision != _snapshot().revision


def test_revision_of_coexisting_versions_ignores_their_order() -> None:
    coexisting = [*CAPABILITIES, {"id": "document.ocr", "version": 1, "providers": ["docling-ocr"]}]
    reordered = list(reversed(coexisting))
    assert _snapshot(capabilities=coexisting).revision == _snapshot(capabilities=reordered).revision


def test_bindings_come_from_registered_providers() -> None:
    """``teleocr`` is declared by the manifest but not registered."""
    snapshot = _snapshot()
    assert "teleocr" not in snapshot.bindings
    assert missing_requirements(snapshot, [Requirement(EXTRACT, "teleocr")]) == [
        f"{EXTRACT}: provider teleocr não registrado"
    ]


def test_satisfied_requirements_report_nothing() -> None:
    requirements = [Requirement(EXTRACT, "docling"), Requirement(EXTRACT, "mineru")]
    assert missing_requirements(_snapshot(), requirements) == []


@pytest.mark.parametrize(
    ("requirement", "reason"),
    [
        (Requirement("music.omr", "audiveris"), "fora da allowlist do SDK"),
        (Requirement("document.ocr.page", "qwen3-vl-page"), "não publicada"),
        (Requirement("document.ocr", "docling-ocr"), "publica v2, cliente espera v1"),
        (Requirement(EXTRACT, "nougat"), "provider nougat não registrado"),
        (Requirement(EXTRACT, "docling-ocr"), "não implementa a capacidade"),
    ],
)
def test_each_missing_requirement_names_its_reason(requirement, reason) -> None:
    [message] = missing_requirements(_snapshot(), [requirement])
    assert reason in message


def test_coexisting_versions_accept_a_client_requiring_the_older_one() -> None:
    """``document.ocr`` has ``contract_version=1``; the Toolbox also offers v2."""
    coexisting = [*CAPABILITIES, {"id": "document.ocr", "version": 1, "providers": ["docling-ocr"]}]
    snapshot = _snapshot(capabilities=coexisting)
    assert snapshot.capabilities["document.ocr"] == frozenset({1, 2})
    assert missing_requirements(snapshot, [Requirement("document.ocr", "docling-ocr")]) == []


def test_coexisting_versions_still_reject_a_version_neither_publishes() -> None:
    """``document.structure.extract`` needs v1; the Toolbox here only offers v2 and v3."""
    published_2_and_3 = [
        entry for entry in CAPABILITIES if entry["id"] != EXTRACT
    ] + [
        {"id": EXTRACT, "version": 2, "providers": ["docling"]},
        {"id": EXTRACT, "version": 3, "providers": ["docling"]},
    ]
    snapshot = _snapshot(capabilities=published_2_and_3)
    assert snapshot.capabilities[EXTRACT] == frozenset({2, 3})
    [message] = missing_requirements(snapshot, [Requirement(EXTRACT, "docling")])
    assert "publica v2, v3, cliente espera v1" in message


def test_publishing_only_an_older_version_rejects_a_client_requiring_a_newer_one() -> None:
    """``pdf.render`` needs v2; the Toolbox here only offers v1."""
    only_v1 = [*CAPABILITIES, {"id": "pdf.render", "version": 1, "providers": ["any"]}]
    snapshot = _snapshot(capabilities=only_v1)
    [message] = missing_requirements(snapshot, [Requirement("pdf.render", "any")])
    assert "publica v1, cliente espera v2" in message


@pytest.mark.parametrize("capability_id", ["math.convert", "math.verbalize"])
def test_math_v2_rejects_v1_only_toolbox_and_accepts_coexisting_v1_and_v2(
    capability_id: str,
) -> None:
    """#1112: Core expects v2 for math.convert and math.verbalize."""
    providers = [*PROVIDERS, {"id": "math-speech", "capabilities": [capability_id]}]
    v1_only = _snapshot(
        capabilities=[{"id": capability_id, "version": 1, "providers": ["math-speech"]}],
        providers=providers,
    )
    coexisting = _snapshot(
        capabilities=[
            {"id": capability_id, "version": 1, "providers": ["math-speech"]},
            {"id": capability_id, "version": 2, "providers": ["math-speech"]},
        ],
        providers=providers,
    )

    [message] = missing_requirements(v1_only, [Requirement(capability_id, "math-speech")])
    assert "publica v1, cliente espera v2" in message
    assert missing_requirements(coexisting, [Requirement(capability_id, "math-speech")]) == []


def test_without_a_snapshot_every_requirement_fails_closed() -> None:
    requirements = [Requirement(EXTRACT, "docling")]
    assert missing_requirements(None, requirements) == [
        f"{EXTRACT}: catálogo da Toolbox indisponível"
    ]


def test_allowlist_is_checked_even_without_a_snapshot() -> None:
    [message] = missing_requirements(None, [Requirement("music.omr", "audiveris")])
    assert "fora da allowlist do SDK" in message


def test_absent_version_means_v1() -> None:
    unversioned = [{"id": EXTRACT}]
    assert _snapshot(capabilities=unversioned).capabilities == {EXTRACT: frozenset({1})}


@pytest.mark.parametrize("version", ["abc", "2", 0, -1, True, 1.5])
def test_invalid_version_is_a_contract_violation(version) -> None:
    """Not a ``ValueError``: the cache only absorbs ``ToolboxError``."""
    with pytest.raises(ToolboxContractViolation, match="Versão inválida"):
        _snapshot(capabilities=[{"id": EXTRACT, "version": version}])


@pytest.mark.asyncio
async def test_fetch_returns_a_consistent_snapshot() -> None:
    with respx.mock() as router:
        router.get(f"{BASE_URL}/v1/capabilities").mock(
            return_value=httpx.Response(200, json=CAPABILITIES)
        )
        router.get(f"{BASE_URL}/v1/providers").mock(
            return_value=httpx.Response(200, json=PROVIDERS)
        )
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            snapshot = await fetch_catalog(http, clock=lambda: 5.0)
    assert snapshot.revision == _snapshot().revision
    assert snapshot.fetched_at == 5.0


@pytest.mark.asyncio
async def test_fetch_rereads_when_the_catalogue_changes_mid_read() -> None:
    fewer = [entry for entry in PROVIDERS if entry["id"] != "mineru"]
    with respx.mock() as router:
        capabilities = router.get(f"{BASE_URL}/v1/capabilities").mock(
            return_value=httpx.Response(200, json=CAPABILITIES)
        )
        router.get(f"{BASE_URL}/v1/providers").mock(
            side_effect=[
                httpx.Response(200, json=PROVIDERS),
                httpx.Response(200, json=fewer),
                httpx.Response(200, json=fewer),
            ]
        )
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            snapshot = await fetch_catalog(http)
    assert "mineru" not in snapshot.bindings
    assert capabilities.call_count == 1  # only providers are re-read


@pytest.mark.asyncio
async def test_fetch_gives_up_when_the_catalogue_keeps_changing() -> None:
    a = PROVIDERS
    b = [entry for entry in PROVIDERS if entry["id"] != "mineru"]
    with respx.mock() as router:
        router.get(f"{BASE_URL}/v1/capabilities").mock(
            return_value=httpx.Response(200, json=CAPABILITIES)
        )
        router.get(f"{BASE_URL}/v1/providers").mock(
            side_effect=[httpx.Response(200, json=p) for p in (a, b, a)]
        )
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            with pytest.raises(ToolboxContractViolation, match="mudou"):
                await fetch_catalog(http)


@pytest.mark.asyncio
async def test_fetch_rejects_a_malformed_catalogue() -> None:
    with respx.mock() as router:
        router.get(f"{BASE_URL}/v1/capabilities").mock(
            return_value=httpx.Response(200, json={"capabilities": []})
        )
        router.get(f"{BASE_URL}/v1/providers").mock(
            return_value=httpx.Response(200, json=PROVIDERS)
        )
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            with pytest.raises(ToolboxContractViolation):
                await fetch_catalog(http)


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.mark.asyncio
async def test_cache_reuses_a_fresh_snapshot_and_serves_it_while_stale() -> None:
    clock = _Clock()
    calls = {"n": 0}

    async def fetch():
        calls["n"] += 1
        if calls["n"] > 1:
            raise ToolboxProviderUnavailable("down")
        return _snapshot(at=clock.now)

    cache = CatalogCache(fetch, refresh_seconds=60, stale_seconds=300, clock=clock)
    first = await cache.get()
    clock.now = 30
    assert await cache.get() is first and calls["n"] == 1  # still fresh

    clock.now = 120  # refresh fails, last good is within the stale limit
    assert await cache.get() is first
    assert "down" in cache.last_error

    clock.now = 400  # past the stale limit: fail closed
    assert await cache.get() is None


@pytest.mark.asyncio
async def test_cache_without_any_snapshot_returns_none() -> None:
    async def fetch():
        raise ToolboxProviderUnavailable("down")

    assert await CatalogCache(fetch).get() is None


@pytest.mark.asyncio
async def test_concurrent_refreshes_share_one_fetch() -> None:
    calls = {"n": 0}
    release = asyncio.Event()

    async def fetch():
        calls["n"] += 1
        await release.wait()
        return _snapshot()

    cache = CatalogCache(fetch, clock=lambda: 0.0)
    pending = [asyncio.create_task(cache.get()) for _ in range(5)]
    await asyncio.sleep(0)
    release.set()
    results = await asyncio.gather(*pending)

    assert calls["n"] == 1
    assert all(result is results[0] is not None for result in results)


@pytest.mark.asyncio
async def test_concurrent_callers_share_a_failed_refresh() -> None:
    calls = {"n": 0}
    release = asyncio.Event()

    async def fetch():
        calls["n"] += 1
        await release.wait()
        raise ToolboxProviderUnavailable("down")

    cache = CatalogCache(fetch)
    pending = [asyncio.create_task(cache.get()) for _ in range(5)]
    await asyncio.sleep(0)
    release.set()

    assert await asyncio.gather(*pending) == [None] * 5
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_read_catalog_uses_the_endpoint_key_and_its_own_timeout() -> None:
    seen: list[httpx.Request] = []

    def serve(payload):
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json=payload)

        return handler

    with respx.mock() as router:
        router.get(f"{BASE_URL}/v1/capabilities").mock(side_effect=serve(CAPABILITIES))
        router.get(f"{BASE_URL}/v1/providers").mock(side_effect=serve(PROVIDERS))
        snapshot = await read_catalog(
            ToolboxEndpoint(f"{BASE_URL}/", "key"), timeout_seconds=7.0, clock=lambda: 3.0
        )

    assert snapshot.revision == _snapshot().revision
    assert snapshot.fetched_at == 3.0
    assert all(r.headers["Authorization"] == "Bearer key" for r in seen)
    assert {v for r in seen for v in r.extensions["timeout"].values()} == {7.0}


@pytest.mark.asyncio
async def test_read_catalog_without_a_key_sends_no_authorization() -> None:
    with respx.mock() as router:
        route = router.get(f"{BASE_URL}/v1/capabilities").mock(
            return_value=httpx.Response(200, json=CAPABILITIES)
        )
        router.get(f"{BASE_URL}/v1/providers").mock(
            return_value=httpx.Response(200, json=PROVIDERS)
        )
        await read_catalog(ToolboxEndpoint(BASE_URL), timeout_seconds=1.0)

    assert "Authorization" not in route.calls.last.request.headers


@pytest.mark.asyncio
async def test_read_catalog_does_not_retry_a_timeout() -> None:
    with respx.mock() as router:
        route = router.get(f"{BASE_URL}/v1/capabilities").mock(
            side_effect=httpx.ReadTimeout("slow")
        )
        with pytest.raises(ToolboxTimeout):
            await read_catalog(ToolboxEndpoint(BASE_URL), timeout_seconds=1.0)

    assert route.call_count == 1


def _opened_clients(monkeypatch) -> list[httpx.AsyncClient]:
    """Record every HTTP client read_catalog opens."""
    from acessilia_sdk.toolbox import catalog

    opened: list[httpx.AsyncClient] = []

    class Recording(httpx.AsyncClient):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            opened.append(self)

    monkeypatch.setattr(catalog.httpx, "AsyncClient", Recording)
    return opened


def _never_answers(sent: asyncio.Event):
    async def wait(request: httpx.Request) -> httpx.Response:
        sent.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    return wait


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("capabilities", "expected"),
    [
        (httpx.Response(200, json=CAPABILITIES), None),
        (httpx.ReadTimeout("slow"), ToolboxTimeout),
        (httpx.Response(200, text="not json"), ToolboxContractViolation),
    ],
    ids=["success", "timeout", "invalid-json"],
)
async def test_read_catalog_closes_its_client(monkeypatch, capabilities, expected) -> None:
    opened = _opened_clients(monkeypatch)
    with respx.mock(assert_all_called=False) as router:
        route = router.get(f"{BASE_URL}/v1/capabilities")
        if isinstance(capabilities, Exception):
            route.mock(side_effect=capabilities)
        else:
            route.mock(return_value=capabilities)
        router.get(f"{BASE_URL}/v1/providers").mock(
            return_value=httpx.Response(200, json=PROVIDERS)
        )
        if expected is None:
            await read_catalog(ToolboxEndpoint(BASE_URL), timeout_seconds=1.0)
        else:
            with pytest.raises(expected):
                await read_catalog(ToolboxEndpoint(BASE_URL), timeout_seconds=1.0)

    assert len(opened) == 1
    assert opened[0].is_closed


@pytest.mark.asyncio
async def test_read_catalog_closes_its_client_when_cancelled(monkeypatch) -> None:
    opened = _opened_clients(monkeypatch)
    sent = asyncio.Event()
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE_URL}/v1/capabilities").mock(side_effect=_never_answers(sent))
        task = asyncio.create_task(
            read_catalog(ToolboxEndpoint(BASE_URL), timeout_seconds=30.0)
        )
        async with asyncio.timeout(5):
            await sent.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert len(opened) == 1
    assert opened[0].is_closed


@pytest.mark.asyncio
async def test_read_catalog_falls_back_to_the_callers_key() -> None:
    with respx.mock() as router:
        router.get(f"{BASE_URL}/v1/providers").mock(
            return_value=httpx.Response(200, json=PROVIDERS)
        )
        route = router.get(f"{BASE_URL}/v1/capabilities").mock(
            return_value=httpx.Response(200, json=CAPABILITIES)
        )
        await read_catalog(ToolboxEndpoint(BASE_URL), timeout_seconds=1.0, api_key="shared")
    assert route.calls.last.request.headers["Authorization"] == "Bearer shared"


@pytest.mark.asyncio
async def test_read_catalog_prefers_the_endpoint_key() -> None:
    with respx.mock() as router:
        router.get(f"{BASE_URL}/v1/providers").mock(
            return_value=httpx.Response(200, json=PROVIDERS)
        )
        route = router.get(f"{BASE_URL}/v1/capabilities").mock(
            return_value=httpx.Response(200, json=CAPABILITIES)
        )
        await read_catalog(
            ToolboxEndpoint(BASE_URL, "own"), timeout_seconds=1.0, api_key="shared"
        )
    assert route.calls.last.request.headers["Authorization"] == "Bearer own"


# i18n (#1120): catalog.py/client.py/cli.py route caller-facing text through
# acessilia_sdk.i18n, with pt-BR and en catalogs. Each module keeps its own
# historical default: catalog.py's messages were pt-BR before this change
# (Core's test_toolbox_availability_gate.py depends on that exact wording),
# while client.py's and cli.py's were already en_US.


@contextlib.contextmanager
def _locale(name: str) -> Iterator[None]:
    token = set_request_locale(name)
    try:
        yield
    finally:
        reset_request_locale(token)


def test_default_locale_keeps_catalogs_historical_portuguese() -> None:
    """Core's test_toolbox_availability_gate.py depends on this exact default."""
    assert DEFAULT_LOCALE == "pt_BR"


def test_client_and_cli_default_locale_keeps_their_historical_english() -> None:
    assert CLIENT_CLI_DEFAULT_LOCALE == "en_US"


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "music.omr: outside the SDK's allowlist"),
        ("pt_BR", "music.omr: fora da allowlist do SDK"),
    ],
)
def test_capability_unavailable_reason_pins_the_allowlist_branch(locale, expected) -> None:
    with _locale(locale):
        assert capability_unavailable_reason(None, "music.omr") == expected


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", f"{EXTRACT}: Toolbox catalog unavailable"),
        ("pt_BR", f"{EXTRACT}: catálogo da Toolbox indisponível"),
    ],
)
def test_capability_unavailable_reason_pins_the_missing_snapshot_branch(locale, expected) -> None:
    with _locale(locale):
        assert capability_unavailable_reason(None, EXTRACT) == expected


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "document.ocr.page: not published by the Toolbox"),
        ("pt_BR", "document.ocr.page: não publicada pela Toolbox"),
    ],
)
def test_capability_unavailable_reason_pins_the_unpublished_branch(locale, expected) -> None:
    with _locale(locale):
        assert capability_unavailable_reason(_snapshot(), "document.ocr.page") == expected


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "document.ocr: Toolbox publishes v2, client expects v1"),
        ("pt_BR", "document.ocr: Toolbox publica v2, cliente espera v1"),
    ],
)
def test_capability_unavailable_reason_pins_the_version_mismatch_branch(locale, expected) -> None:
    with _locale(locale):
        assert capability_unavailable_reason(_snapshot(), "document.ocr") == expected


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", f"{EXTRACT}: provider teleocr not registered"),
        ("pt_BR", f"{EXTRACT}: provider teleocr não registrado"),
    ],
)
def test_missing_requirements_pins_the_unregistered_provider_wording(locale, expected) -> None:
    with _locale(locale):
        assert missing_requirements(_snapshot(), [Requirement(EXTRACT, "teleocr")]) == [expected]


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", f"{EXTRACT}: provider docling-ocr does not implement the capability"),
        ("pt_BR", f"{EXTRACT}: provider docling-ocr não implementa a capacidade"),
    ],
)
def test_missing_requirements_pins_the_unimplemented_capability_wording(locale, expected) -> None:
    with _locale(locale):
        assert (
            missing_requirements(_snapshot(), [Requirement(EXTRACT, "docling-ocr")]) == [expected]
        )


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "Toolbox catalog must be a list of capabilities and of providers"),
        ("pt_BR", "Catálogo da Toolbox deve ser uma lista de capacidades e de providers"),
    ],
)
def test_snapshot_from_payloads_pins_the_malformed_catalog_wording(locale, expected) -> None:
    with _locale(locale):
        with pytest.raises(ToolboxContractViolation) as info:
            snapshot_from_payloads({"capabilities": []}, PROVIDERS, fetched_at=0.0)
    assert str(info.value) == expected


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "Capability without id in the Toolbox catalog"),
        ("pt_BR", "Capacidade sem id no catálogo da Toolbox"),
    ],
)
def test_snapshot_from_payloads_pins_the_capability_without_id_wording(locale, expected) -> None:
    with _locale(locale):
        with pytest.raises(ToolboxContractViolation) as info:
            snapshot_from_payloads([{"version": 1}], PROVIDERS, fetched_at=0.0)
    assert str(info.value) == expected


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "Provider without id in the Toolbox catalog"),
        ("pt_BR", "Provider sem id no catálogo da Toolbox"),
    ],
)
def test_snapshot_from_payloads_pins_the_provider_without_id_wording(locale, expected) -> None:
    with _locale(locale):
        with pytest.raises(ToolboxContractViolation) as info:
            snapshot_from_payloads(CAPABILITIES, [{"capabilities": []}], fetched_at=0.0)
    assert str(info.value) == expected


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "Invalid version for " + EXTRACT + " in the Toolbox catalog: 'abc'"),
        ("pt_BR", "Versão inválida para " + EXTRACT + " no catálogo da Toolbox: 'abc'"),
    ],
)
def test_invalid_version_pins_its_wording(locale, expected) -> None:
    with _locale(locale):
        with pytest.raises(ToolboxContractViolation) as info:
            _snapshot(capabilities=[{"id": EXTRACT, "version": "abc"}])
    assert str(info.value) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "Toolbox catalog changed during the read; try again"),
        ("pt_BR", "Catálogo da Toolbox mudou durante a leitura; tente novamente"),
    ],
)
async def test_fetch_catalog_pins_the_inconsistent_read_wording(locale, expected) -> None:
    a = PROVIDERS
    b = [entry for entry in PROVIDERS if entry["id"] != "mineru"]
    with respx.mock() as router:
        router.get(f"{BASE_URL}/v1/capabilities").mock(
            return_value=httpx.Response(200, json=CAPABILITIES)
        )
        router.get(f"{BASE_URL}/v1/providers").mock(
            side_effect=[httpx.Response(200, json=p) for p in (a, b, a)]
        )
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            with _locale(locale):
                with pytest.raises(ToolboxContractViolation) as info:
                    await fetch_catalog(http)
    assert str(info.value) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "Timeout on GET /v1/capabilities: {e}"),
        ("pt_BR", "Timeout em GET /v1/capabilities: {e}"),
    ],
)
async def test_get_json_pins_the_timeout_wording(locale, expected) -> None:
    from acessilia_sdk.toolbox.catalog import _get_json

    with respx.mock() as router:
        router.get(f"{BASE_URL}/v1/capabilities").mock(side_effect=httpx.ReadTimeout("slow"))
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            with _locale(locale):
                with pytest.raises(ToolboxTimeout) as info:
                    await _get_json(http, "/v1/capabilities")
    assert str(info.value) == expected.format(e=info.value.__cause__)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "Toolbox unavailable at {base_url}: {e}"),
        ("pt_BR", "Toolbox indisponível em {base_url}: {e}"),
    ],
)
async def test_get_json_pins_the_connection_error_wording(locale, expected) -> None:
    from acessilia_sdk.toolbox.catalog import _get_json

    with respx.mock() as router:
        router.get(f"{BASE_URL}/v1/capabilities").mock(side_effect=httpx.ConnectError("down"))
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            with _locale(locale):
                with pytest.raises(ToolboxProviderUnavailable) as info:
                    await _get_json(http, "/v1/capabilities")
    assert str(info.value) == expected.format(
        base_url=http.base_url, e=info.value.__cause__
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "Response from /v1/capabilities does not contain valid JSON"),
        ("pt_BR", "Resposta de /v1/capabilities não contém JSON válido"),
    ],
)
async def test_get_json_pins_the_invalid_json_wording(locale, expected) -> None:
    from acessilia_sdk.toolbox.catalog import _get_json

    with respx.mock() as router:
        router.get(f"{BASE_URL}/v1/capabilities").mock(
            return_value=httpx.Response(200, text="not json")
        )
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            with _locale(locale):
                with pytest.raises(ToolboxContractViolation) as info:
                    await _get_json(http, "/v1/capabilities")
    assert str(info.value) == expected


def test_an_unsupported_request_locale_falls_back_to_english_not_pt_br() -> None:
    """RV-05: _FALLBACK_LOCALE is en_US, so an unsupported locale (e.g.
    ``es_ES``) resolves ``catalog``'s own messages in English, not in its
    ``pt_BR`` default."""
    with _locale("es_ES"):
        assert (
            capability_unavailable_reason(None, "music.omr")
            == "music.omr: outside the SDK's allowlist"
        )
