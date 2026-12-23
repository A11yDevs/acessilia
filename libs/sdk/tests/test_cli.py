"""``python -m acessilia_sdk``: the catalogue and verified downloads, without the core."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import subprocess
import sys
import warnings
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import respx

from acessilia_sdk import cli
from acessilia_sdk.i18n.context import reset_request_locale, set_request_locale
from acessilia_sdk.toolbox.clients.artifact import ToolboxArtifactClient
from acessilia_sdk.toolbox.clients.dataset import ToolboxDatasetClient

A = "http://toolbox-a.test"
B = "http://toolbox-b.test"
SRC = Path(__file__).resolve().parents[1] / "src"
CAPABILITIES = [
    {"id": "document.structure.extract", "version": 1},
    {"id": "math.recognize", "version": 1},
]
PROVIDERS = [
    {"id": "docling", "capabilities": ["document.structure.extract"]},
    {"id": "pp-formulanet", "capabilities": ["math.recognize"]},
]
CONTENT = b"%PDF-1.7 accessible\n"
DIGEST = hashlib.sha256(CONTENT).hexdigest()
ARTIFACT_ID = f"sha256:{DIGEST}"


FORMULA_NOTICE = (
    "warning: the 'formula' command is deprecated and will be removed in the next major "
    "version of the SDK; call these capabilities with the SDK's Python clients instead "
    "(see 'Deprecated commands' in its README): "
    "pdf.render@3, math.recognize@2, math.convert, math.verbalize\n"
)
JUDGE_NOTICE = (
    "warning: the 'judge' command is deprecated and will be removed in the next major "
    "version of the SDK; call these capabilities with the SDK's Python clients instead "
    "(see 'Deprecated commands' in its README): "
    "pdf.render@2, document.adjudicate.page\n"
)


def _run(*argv: str, stdin: str = "") -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    status = cli.main(list(argv), stdin=io.StringIO(stdin), stdout=out, stderr=err)
    return status, out.getvalue(), err.getvalue()


def _serve_catalog(router: respx.MockRouter, base_url: str = A) -> respx.Route:
    router.get(f"{base_url}/v1/providers").mock(
        return_value=httpx.Response(200, json=PROVIDERS)
    )
    return router.get(f"{base_url}/v1/capabilities").mock(
        return_value=httpx.Response(200, json=CAPABILITIES)
    )


@pytest.fixture
def key_file(tmp_path: Path) -> Path:
    path = tmp_path / "key"
    path.write_text("secret-key\n", encoding="utf-8")
    return path


# catalog


def test_catalog_prints_the_first_endpoint_s_catalogue(key_file) -> None:
    with respx.mock(assert_all_called=False) as router:
        route = _serve_catalog(router)
        other = _serve_catalog(router, B)
        status, out, err = _run(
            "--endpoint", A, "--endpoint", B, "--api-key-file", str(key_file), "catalog"
        )

    assert (status, err) == (0, "")
    document = json.loads(out)
    assert document["endpoint"] == A
    assert document["capabilities"] == {"document.structure.extract": [1], "math.recognize": [1]}
    assert document["providers"] == {
        "docling": ["document.structure.extract"],
        "pp-formulanet": ["math.recognize"],
    }
    assert len(document["revision"]) == 16
    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer secret-key"
    assert set(request.extensions["timeout"].values()) == {cli.CATALOG_TIMEOUT_SECONDS}
    assert not other.called


def test_catalog_lists_every_coexisting_version_sorted() -> None:
    coexisting = [*CAPABILITIES, {"id": "document.structure.extract", "version": 2}]
    with respx.mock() as router:
        router.get(f"{A}/v1/providers").mock(return_value=httpx.Response(200, json=PROVIDERS))
        router.get(f"{A}/v1/capabilities").mock(
            return_value=httpx.Response(200, json=coexisting)
        )
        status, out, _ = _run("--endpoint", A, "catalog")

    assert status == 0
    document = json.loads(out)
    assert document["capabilities"] == {
        "document.structure.extract": [1, 2],
        "math.recognize": [1],
    }


def test_the_key_can_come_from_standard_input_and_the_timeout_from_an_argument() -> None:
    with respx.mock() as router:
        route = _serve_catalog(router)
        status, _, _ = _run(
            "--endpoint", A, "--api-key-file", "-", "--timeout", "3", "catalog",
            stdin="piped-key\n",
        )

    assert status == 0
    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer piped-key"
    assert set(request.extensions["timeout"].values()) == {3.0}


def test_without_a_key_file_no_key_is_sent() -> None:
    with respx.mock() as router:
        route = _serve_catalog(router)
        assert _run("--endpoint", A, "catalog")[0] == 0
    assert "Authorization" not in route.calls.last.request.headers


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx.ReadTimeout("slow"), "ToolboxTimeout"),
        (httpx.ConnectError("refused"), "ToolboxProviderUnavailable"),
        (httpx.Response(401), "ToolboxAuthenticationError"),
        (httpx.Response(200, text="not json"), "ToolboxContractViolation"),
    ],
    ids=["timeout", "unreachable", "401", "invalid-json"],
)
def test_a_catalogue_failure_is_reported_typed_with_status_1(failure, error) -> None:
    with respx.mock() as router:
        route = router.get(f"{A}/v1/capabilities")
        if isinstance(failure, Exception):
            route.mock(side_effect=failure)
        else:
            route.mock(return_value=failure)
        status, out, err = _run("--endpoint", A, "catalog")

    assert (status, out) == (1, "")
    assert err.startswith(f"error: {error}: ")


# download


def test_download_writes_the_verified_artifact(tmp_path, key_file) -> None:
    output = tmp_path / "out.pdf"
    with respx.mock() as router:
        route = router.get(f"{A}/v1/artifacts/{ARTIFACT_ID}").mock(
            return_value=httpx.Response(200, content=CONTENT)
        )
        status, out, err = _run(
            "--endpoint", A, "--api-key-file", str(key_file), "download", ARTIFACT_ID, str(output)
        )

    assert (status, out, err) == (0, f"{output}\n", "")
    assert output.read_bytes() == CONTENT
    assert route.calls.last.request.headers["Authorization"] == "Bearer secret-key"


def _publish_retrieve(router: respx.MockRouter, base_url: str) -> None:
    """A secondary is used only if its catalogue publishes the capability."""
    router.get(f"{base_url}/v1/capabilities").mock(
        return_value=httpx.Response(200, json=[{"id": "artifact.retrieve", "version": 1}])
    )
    router.get(f"{base_url}/v1/providers").mock(return_value=httpx.Response(200, json=[]))


def test_download_moves_on_when_an_endpoint_does_not_have_the_artifact(tmp_path) -> None:
    output = tmp_path / "out.pdf"
    with respx.mock() as router:
        router.get(f"{A}/v1/artifacts/{DIGEST}").mock(return_value=httpx.Response(404))
        _publish_retrieve(router, B)
        router.get(f"{B}/v1/artifacts/{DIGEST}").mock(
            return_value=httpx.Response(200, content=CONTENT)
        )
        status, out, err = _run(
            "--endpoint", A, "--endpoint", B, "download", DIGEST, str(output)
        )

    assert (status, out) == (0, f"{output}\n")
    assert output.read_bytes() == CONTENT
    # The switch to another deployment is visible (ADR-0006, ADR-0014).
    lines = err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f"warning: endpoint {A} failed: ToolboxArtifactNotFound: ")


def test_a_timeout_on_the_primary_is_reported_when_the_secondary_succeeds(tmp_path) -> None:
    output = tmp_path / "out.pdf"
    with respx.mock() as router:
        router.get(f"{A}/v1/artifacts/{ARTIFACT_ID}").mock(
            side_effect=httpx.ReadTimeout("slow")
        )
        _publish_retrieve(router, B)
        router.get(f"{B}/v1/artifacts/{ARTIFACT_ID}").mock(
            return_value=httpx.Response(200, content=CONTENT)
        )
        status, out, err = _run(
            "--endpoint", A, "--endpoint", B, "download", ARTIFACT_ID, str(output)
        )

    assert (status, out) == (0, f"{output}\n")
    assert output.read_bytes() == CONTENT
    lines = err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f"warning: endpoint {A} failed: ToolboxTimeout: ")


def test_when_every_endpoint_fails_each_is_reported_then_the_error(tmp_path) -> None:
    with respx.mock() as router:
        router.get(f"{A}/v1/artifacts/{ARTIFACT_ID}").mock(
            side_effect=httpx.ConnectError("refused")
        )
        _publish_retrieve(router, B)
        router.get(f"{B}/v1/artifacts/{ARTIFACT_ID}").mock(
            side_effect=httpx.ReadTimeout("slow")
        )
        status, out, err = _run(
            "--endpoint", A, "--endpoint", B, "download", ARTIFACT_ID, str(tmp_path / "x")
        )

    assert (status, out) == (1, "")
    lines = err.splitlines()
    assert lines[0].startswith(f"warning: endpoint {A} failed: ToolboxProviderUnavailable: ")
    assert lines[1].startswith(f"warning: endpoint {B} failed: ToolboxTimeout: ")
    assert lines[2].startswith("error: ToolboxUnavailable: ")
    assert len(lines) == 3


def test_one_endpoint_reports_its_error_without_a_failover_line(tmp_path) -> None:
    with respx.mock() as router:
        router.get(f"{A}/v1/artifacts/{ARTIFACT_ID}").mock(
            side_effect=httpx.ReadTimeout("slow")
        )
        status, _, err = _run("--endpoint", A, "download", ARTIFACT_ID, str(tmp_path / "x"))

    assert status == 1
    assert [line.split(":", 1)[0] for line in err.splitlines()] == ["error"]


def test_a_digest_mismatch_fails_and_leaves_no_file(tmp_path) -> None:
    output = tmp_path / "out.pdf"
    with respx.mock() as router:
        router.get(f"{A}/v1/artifacts/{ARTIFACT_ID}").mock(
            return_value=httpx.Response(200, content=b"something else")
        )
        status, out, err = _run("--endpoint", A, "download", ARTIFACT_ID, str(output))

    assert (status, out) == (1, "")
    assert err.startswith("error: ToolboxContractViolation: ")
    assert list(tmp_path.iterdir()) == []


def test_a_missing_output_directory_is_a_file_system_error(tmp_path) -> None:
    output = tmp_path / "missing" / "out.pdf"
    with respx.mock() as router:
        router.get(f"{A}/v1/artifacts/{ARTIFACT_ID}").mock(
            return_value=httpx.Response(200, content=CONTENT)
        )
        status, _, err = _run("--endpoint", A, "download", ARTIFACT_ID, str(output))

    assert status == 1
    assert err.startswith("error: FileNotFoundError: ")


def test_download_closes_its_client_on_success_and_on_failure(tmp_path, monkeypatch) -> None:
    closed: list[bool] = []
    original = ToolboxArtifactClient.close

    async def recording_close(self) -> None:
        await original(self)
        closed.append(True)

    monkeypatch.setattr(ToolboxArtifactClient, "close", recording_close)
    with respx.mock() as router:
        route = router.get(f"{A}/v1/artifacts/{ARTIFACT_ID}")
        route.mock(return_value=httpx.Response(200, content=CONTENT))
        assert _run("--endpoint", A, "download", ARTIFACT_ID, str(tmp_path / "a"))[0] == 0
        route.mock(side_effect=httpx.ReadTimeout("slow"))
        assert _run("--endpoint", A, "download", ARTIFACT_ID, str(tmp_path / "b"))[0] == 1

    assert closed == [True, True]


# run


EXECUTE = f"{A}/v1/capabilities/media.inspect:execute"
ENVELOPE = {
    "status": "succeeded",
    "capability": "media.inspect",
    "provider": "pure-media-inspect",
    "document": {"media_type": "application/pdf", "page_count": 2},
}


def _form(request: httpx.Request) -> str:
    return request.content.decode("utf-8", errors="replace")


def _field(name: str, value: str) -> str:
    return f'name="{name}"\r\n\r\n{value}\r\n'


@pytest.fixture
def pdf(tmp_path: Path) -> Path:
    path = tmp_path / "source.pdf"
    path.write_bytes(CONTENT)
    return path


def test_run_calls_an_execute_capability_and_prints_its_envelope(pdf, key_file) -> None:
    with respx.mock() as router:
        route = router.post(EXECUTE).mock(return_value=httpx.Response(200, json=ENVELOPE))
        status, out, err = _run(
            "--endpoint", A, "--api-key-file", str(key_file),
            "run", "media.inspect", "--file", str(pdf),
        )

    assert (status, err) == (0, "")
    assert json.loads(out) == ENVELOPE
    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer secret-key"
    body = _form(request)
    # The registry's provider and contract version, and the file itself.
    assert _field("provider", "pure-media-inspect") in body
    assert _field("version", "1") in body
    assert 'filename="source.pdf"' in body and "application/pdf" in body
    # The clients' own timeout, not the catalogue's 10 s.
    assert set(request.extensions["timeout"].values()) == {3600}


def test_run_forwards_the_provider_language_parameters_and_cache_choice(pdf) -> None:
    with respx.mock() as router:
        route = router.post(f"{A}/v1/capabilities/pdf.render:execute").mock(
            return_value=httpx.Response(200, json={**ENVELOPE, "capability": "pdf.render"})
        )
        status, _, err = _run(
            "--endpoint", A, "--timeout", "30",
            "run", "pdf.render", "--file", str(pdf),
            "--provider", "other-pdf", "--language", "en",
            "--parameters", '{"page_number": 2, "max_side": 512}', "--no-cache",
        )

    assert (status, err) == (0, "")
    request = route.calls.last.request
    body = _form(request)
    assert _field("provider", "other-pdf") in body
    assert _field("language", "en") in body
    assert _field("version", "2") in body
    assert json.loads(body.split('name="parameters"\r\n\r\n', 1)[1].split("\r\n", 1)[0]) == {
        "page_number": 2, "max_side": 512,
    }
    assert 'name="no_cache"' in body
    assert set(request.extensions["timeout"].values()) == {30.0}


def test_a_formula_in_a_txt_file_goes_as_plain_text_to_the_math_provider(tmp_path) -> None:
    """The README's math.verbalize example: the same media type the math client sends."""
    formula = tmp_path / "formula.txt"
    formula.write_text(r"\frac{a}{b}", encoding="utf-8")
    with respx.mock() as router:
        route = router.post(f"{A}/v1/capabilities/math.verbalize:execute").mock(
            return_value=httpx.Response(
                200, json={**ENVELOPE, "capability": "math.verbalize", "document": {}}
            )
        )
        status, _, err = _run(
            "--endpoint", A, "run", "math.verbalize", "--file", str(formula), "--language", "pt-BR"
        )

    assert (status, err) == (0, "")
    body = _form(route.calls.last.request)
    assert 'filename="formula.txt"' in body and "Content-Type: text/plain" in body
    assert _field("provider", "math-speech") in body


def test_run_with_a_stored_artifact_sends_its_id_and_no_file() -> None:
    with respx.mock() as router:
        route = router.post(EXECUTE).mock(return_value=httpx.Response(200, json=ENVELOPE))
        status, _, _ = _run("--endpoint", A, "run", "media.inspect", "--artifact", ARTIFACT_ID)

    assert status == 0
    body = _form(route.calls.last.request)
    assert f"artifact_id={ARTIFACT_ID.replace(':', '%3A')}" in body
    assert "filename=" not in body


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(401, json={"detail": "no key"}), "ToolboxAuthenticationError"),
        (httpx.Response(200, json={**ENVELOPE, "status": "failed"}), "ToolboxContractViolation"),
        (httpx.ReadTimeout("slow"), "ToolboxTimeout"),
    ],
    ids=["401", "failed-envelope", "timeout"],
)
def test_a_failed_call_is_reported_typed_with_status_1(pdf, response, error) -> None:
    with respx.mock() as router:
        route = router.post(EXECUTE)
        if isinstance(response, Exception):
            route.mock(side_effect=response)
        else:
            route.mock(return_value=response)
        status, out, err = _run("--endpoint", A, "run", "media.inspect", "--file", str(pdf))

    assert (status, out) == (1, "")
    assert err.startswith(f"error: {error}: ")


def test_run_fails_over_to_a_secondary_that_publishes_the_capability(pdf) -> None:
    with respx.mock() as router:
        router.post(EXECUTE).mock(side_effect=httpx.ConnectError("refused"))
        router.get(f"{B}/v1/capabilities").mock(
            return_value=httpx.Response(200, json=[{"id": "media.inspect", "version": 1}])
        )
        router.get(f"{B}/v1/providers").mock(
            return_value=httpx.Response(
                200, json=[{"id": "pure-media-inspect", "capabilities": ["media.inspect"]}]
            )
        )
        router.post(f"{B}/v1/capabilities/media.inspect:execute").mock(
            return_value=httpx.Response(200, json=ENVELOPE)
        )
        status, out, err = _run(
            "--endpoint", A, "--endpoint", B, "run", "media.inspect", "--file", str(pdf)
        )

    assert status == 0
    assert json.loads(out) == ENVELOPE
    lines = err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f"warning: endpoint {A} failed: ToolboxProviderUnavailable: ")


def test_run_closes_its_client_on_success_and_on_failure(pdf, monkeypatch) -> None:
    from acessilia_sdk.toolbox.client import ToolboxCapabilityClient

    closed: list[bool] = []
    original = ToolboxCapabilityClient.close

    async def recording_close(self) -> None:
        await original(self)
        closed.append(True)

    monkeypatch.setattr(ToolboxCapabilityClient, "close", recording_close)
    with respx.mock() as router:
        route = router.post(EXECUTE)
        route.mock(return_value=httpx.Response(200, json=ENVELOPE))
        assert _run("--endpoint", A, "run", "media.inspect", "--file", str(pdf))[0] == 0
        route.mock(side_effect=httpx.ReadTimeout("slow"))
        assert _run("--endpoint", A, "run", "media.inspect", "--file", str(pdf))[0] == 1

    assert closed == [True, True]


def test_run_points_every_rest_capability_to_its_command() -> None:
    from acessilia_sdk.toolbox.capabilities import TOOLBOX_CAPABILITIES

    for capability_id, spec in TOOLBOX_CAPABILITIES.items():
        if spec.transport == "execute":
            assert cli.executable_capability(capability_id) is spec
        else:
            with pytest.raises(ValueError, match="is a REST capability") as raised:
                cli.executable_capability(capability_id)
            assert f"'{cli.REST_COMMANDS[capability_id]}' command" in str(raised.value)


# upload


def test_upload_stores_a_file_and_prints_its_artifact_id(pdf, key_file) -> None:
    with respx.mock() as router:
        route = router.post(f"{A}/v1/artifacts").mock(
            return_value=httpx.Response(201, json={"artifact_id": ARTIFACT_ID})
        )
        status, out, err = _run(
            "--endpoint", A, "--api-key-file", str(key_file), "upload", str(pdf)
        )

    assert (status, out, err) == (0, f"{ARTIFACT_ID}\n", "")
    assert route.calls.last.request.headers["Authorization"] == "Bearer secret-key"


def test_a_failed_upload_is_reported_typed(pdf) -> None:
    with respx.mock() as router:
        router.post(f"{A}/v1/artifacts").mock(return_value=httpx.Response(401))
        status, out, err = _run("--endpoint", A, "upload", str(pdf))

    assert (status, out) == (1, "")
    assert err.startswith("error: ToolboxAuthenticationError: ")


# dataset: one command per dataset.* capability, through ToolboxDatasetClient

DS = f"{A}/v1/datasets"

#: capability -> (command arguments, method, route, expected query, response).
DATASET_ROUTES = {
    "dataset.list": (["list"], "GET", f"{DS}", {}, [{"id": "dr-docbench"}]),
    "dataset.describe": (
        ["describe", "dr-docbench", "--revision", "r1"],
        "GET", f"{DS}/dr-docbench", {"revision": "r1"}, {"id": "dr-docbench"},
    ),
    "dataset.list_splits": (
        ["splits", "dr-docbench"], "GET", f"{DS}/dr-docbench/splits", {}, [{"name": "dev"}],
    ),
    "dataset.list_items": (
        ["items", "dr-docbench", "dev", "--limit", "2", "--offset", "4"],
        "GET", f"{DS}/dr-docbench/splits/dev/items", {"limit": "2", "offset": "4"},
        [{"id": "a"}, {"id": "b"}],
    ),
    "dataset.get_item": (
        ["item", "dr-docbench", "dev", "doc_p1"],
        "GET", f"{DS}/dr-docbench/splits/dev/items/doc_p1", {}, {"id": "doc_p1"},
    ),
    "dataset.sample": (
        ["sample", "dr-docbench", "dev", "--n", "3"],
        "GET", f"{DS}/dr-docbench/splits/dev/sample", {"n": "3"}, [{"id": "a"}],
    ),
    "dataset.sync": (
        ["sync", "dr-docbench", "--split", "dev"],
        "POST", f"{DS}/dr-docbench/sync", {"split": "dev"}, {"synced": 3},
    ),
}


def test_every_rest_capability_of_the_registry_has_a_dispatch_test() -> None:
    """Coverage by transport (#402, step 8): each REST route is exercised here."""
    from acessilia_sdk.toolbox.capabilities import TOOLBOX_CAPABILITIES

    rest = {cid for cid, spec in TOOLBOX_CAPABILITIES.items() if spec.transport == "rest"}
    exercised = set(DATASET_ROUTES) | {
        "dataset.get_artifact",  # test_dataset_artifact_is_written_to_the_output
        "artifact.store",  # test_upload_stores_a_file_and_prints_its_artifact_id
        "artifact.retrieve",  # test_download_writes_the_verified_artifact
    }
    assert exercised == rest
    assert set(cli.REST_COMMANDS) == rest


@pytest.mark.parametrize("capability_id", sorted(DATASET_ROUTES))
def test_each_dataset_command_calls_its_route(capability_id, key_file) -> None:
    argv, method, url, query, response = DATASET_ROUTES[capability_id]
    with respx.mock() as router:
        route = router.route(method=method, url__startswith=url).mock(
            return_value=httpx.Response(200, json=response)
        )
        status, out, err = _run(
            "--endpoint", A, "--api-key-file", str(key_file), "dataset", *argv
        )

    assert (status, err) == (0, "")
    assert json.loads(out) == response
    request = route.calls.last.request
    assert str(request.url.copy_with(query=None)) == url
    assert dict(request.url.params) == query
    assert request.headers["Authorization"] == "Bearer secret-key"


def test_dataset_items_all_reads_every_page_up_to_the_limit() -> None:
    def page(request: httpx.Request) -> httpx.Response:
        limit = int(request.url.params["limit"])
        offset = int(request.url.params["offset"])
        size = max(0, min(limit, 2500 - offset))
        return httpx.Response(200, json=[{"id": str(n)} for n in range(offset, offset + size)])

    with respx.mock() as router:
        route = router.get(f"{DS}/dr-docbench/splits/dev/items").mock(side_effect=page)
        status, out, _ = _run(
            "--endpoint", A, "dataset", "items", "dr-docbench", "dev", "--all", "--limit", "1500"
        )

    assert status == 0
    assert len(json.loads(out)) == 1500
    assert [
        (call.request.url.params["limit"], call.request.url.params["offset"])
        for call in route.calls
    ] == [("1000", "0"), ("500", "1000")]


def test_dataset_artifact_is_written_to_the_output(tmp_path) -> None:
    output = tmp_path / "page_1.jpg"
    url = f"{DS}/dr-docbench/splits/dev/items/doc_p1/artifacts/images/page%201.jpg"
    with respx.mock() as router:
        router.get(url).mock(return_value=httpx.Response(200, content=b"jpeg"))
        status, out, err = _run(
            "--endpoint", A, "dataset", "artifact", "dr-docbench", "dev", "doc_p1",
            "images/page 1.jpg", str(output),
        )

    assert (status, out, err) == (0, f"{output}\n", "")
    assert output.read_bytes() == b"jpeg"
    assert [path.name for path in tmp_path.iterdir()] == ["page_1.jpg"]


def test_a_dataset_failure_is_typed_and_leaves_no_partial_artifact(tmp_path) -> None:
    with respx.mock() as router:
        router.get(f"{DS}/dr-docbench/splits/dev/items/x/artifacts/a.md").mock(
            return_value=httpx.Response(404, json={"detail": "no such artifact"})
        )
        status, out, err = _run(
            "--endpoint", A, "dataset", "artifact", "dr-docbench", "dev", "x", "a.md",
            str(tmp_path / "a.md"),
        )

    assert (status, out) == (1, "")
    assert err.startswith("error: ToolboxArtifactNotFound: ")
    assert list(tmp_path.iterdir()) == []


def test_dataset_sample_is_not_repeated_on_another_endpoint() -> None:
    """dataset.sample is not idempotent (#406): one attempt, no failover."""
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{DS}/dr-docbench/splits/dev/sample").mock(
            side_effect=httpx.ReadTimeout("slow")
        )
        other = router.get(f"{B}/v1/datasets/dr-docbench/splits/dev/sample")
        status, _, err = _run(
            "--endpoint", A, "--endpoint", B, "dataset", "sample", "dr-docbench", "dev"
        )

    assert status == 1
    assert err.startswith("error: ToolboxTimeout: ")
    assert not other.called


def test_dataset_commands_close_their_client(monkeypatch) -> None:
    closed: list[bool] = []
    original = ToolboxDatasetClient.close

    async def recording_close(self) -> None:
        await original(self)
        closed.append(True)

    monkeypatch.setattr(ToolboxDatasetClient, "close", recording_close)
    with respx.mock() as router:
        route = router.get(DS)
        route.mock(return_value=httpx.Response(200, json=[]))
        assert _run("--endpoint", A, "dataset", "list")[0] == 0
        route.mock(side_effect=httpx.ConnectError("refused"))
        assert _run("--endpoint", A, "dataset", "list")[0] == 1

    assert closed == [True, True]


# arguments


@pytest.mark.parametrize(
    "argv",
    [
        ["--endpoint", "not-a-url", "catalog"],
        ["--endpoint", "http://toolbox.test:bad", "catalog"],
        ["--endpoint", "http://toolbox.test:bad", "download", ARTIFACT_ID, "out"],
        ["--endpoint", A, "--endpoint", "http://toolbox-b.test:99999", "catalog"],
        ["--endpoint", A, "--endpoint", "ftp://toolbox-b.test", "download", ARTIFACT_ID, "out"],
        ["--endpoint", A, "--timeout", "0", "catalog"],
        ["--endpoint", A, "download", "not-an-id", "out"],
        ["--endpoint", A, "download", "a" * 64 + "\n", "out"],
        ["--endpoint", A, "download", ARTIFACT_ID + " ", "out"],
        ["--endpoint", A, "run", "no.such.capability", "--artifact", ARTIFACT_ID],
        ["--endpoint", A, "run", "artifact.retrieve", "--artifact", ARTIFACT_ID],
        ["--endpoint", A, "run", "dataset.list", "--artifact", ARTIFACT_ID],
        ["--endpoint", A, "run", "media.inspect", "--artifact", "not-an-id"],
        ["--endpoint", A, "run", "media.inspect", "--file", "/no/such/file.pdf"],
        ["--endpoint", A, "run", "media.inspect", "--artifact", ARTIFACT_ID, "--parameters", "{"],
        ["--endpoint", A, "run", "media.inspect", "--artifact", ARTIFACT_ID, "--parameters", "[1]"],
        ["--endpoint", A, "upload", "/no/such/file.pdf"],
        ["--endpoint", A, "dataset", "items", "d", "dev", "--all", "--offset", "5"],
    ],
    ids=[
        "no-scheme",
        "bad-port-catalog",
        "bad-port-download",
        "bad-secondary-port",
        "bad-secondary-scheme",
        "bad-timeout",
        "bad-id",
        "id-with-trailing-newline",
        "id-with-trailing-space",
        "run-unknown-capability",
        "run-rest-artifact",
        "run-rest-dataset",
        "run-bad-artifact",
        "run-missing-file",
        "run-bad-json",
        "run-json-not-object",
        "upload-missing-file",
        "dataset-all-with-offset",
    ],
)
def test_invalid_arguments_exit_2_without_a_request(argv) -> None:
    with respx.mock() as router:
        status, out, err = _run(*argv)
        assert not router.calls

    assert (status, out) == (2, "")
    assert err.startswith("error: ")


def test_run_needs_exactly_one_input() -> None:
    for extra in ([], ["--file", "a.pdf", "--artifact", ARTIFACT_ID]):
        with pytest.raises(SystemExit) as raised:
            cli.main(["--endpoint", A, "run", "media.inspect", *extra], stderr=io.StringIO())
        assert raised.value.code == 2


@pytest.mark.parametrize(
    "argv",
    [
        ["dataset"],
        ["dataset", "items", "d"],
        ["dataset", "items", "d", "dev", "--limit", "-1"],
        ["dataset", "sample", "d", "dev", "--n", "0"],
    ],
    ids=["no-route", "no-split", "negative-limit", "zero-sample"],
)
def test_dataset_argument_errors_exit_2(argv) -> None:
    with pytest.raises(SystemExit) as raised:
        cli.main(["--endpoint", A, *argv], stderr=io.StringIO())
    assert raised.value.code == 2


def test_an_endpoint_is_required() -> None:
    with pytest.raises(SystemExit) as raised:
        cli.main(["catalog"], stderr=io.StringIO())
    assert raised.value.code == 2


# Isolation: the command line runs on the SDK alone (#402 acceptance).

_BLOCKED = """
import runpy, sys

class _Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("backend", "acessilia_toolbox"):
            raise ImportError(f"blocked: {name}")
        return None

sys.meta_path.insert(0, _Block())
sys.path.insert(0, %r)
sys.argv = ["acessilia_sdk"] + sys.argv[1:]
runpy.run_module("acessilia_sdk", run_name="__main__")
"""


def test_python_m_acessilia_sdk_runs_with_the_core_blocked() -> None:
    result = subprocess.run(
        [sys.executable, "-c", _BLOCKED % str(SRC), "--help"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "catalog" in result.stdout and "download" in result.stdout
    assert "formula" in result.stdout and "judge" in result.stdout


def test_an_unreachable_toolbox_is_typed_in_a_fresh_interpreter() -> None:
    """A real socket error, end to end, with the core blocked."""
    result = subprocess.run(
        [
            sys.executable, "-c", _BLOCKED % str(SRC),
            "--endpoint", "http://127.0.0.1:9", "--timeout", "2", "catalog",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 1, result.stderr
    assert result.stderr.startswith("error: ToolboxProviderUnavailable: ")


def test_an_invalid_port_is_a_usage_error_from_the_command_line_too() -> None:
    """The endpoint check rejects it before any request, with no traceback."""
    result = subprocess.run(
        [sys.executable, "-c", _BLOCKED % str(SRC), "--endpoint", "http://toolbox.test:bad", "catalog"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 2
    assert result.stderr.startswith(
        "error: Toolbox base_url must have a port between 0 and 65535"
    )
    assert "Traceback" not in result.stderr


# formula


CROP = b"\x89PNG\r\n\x1a\nformula-crop"
CROP_ID = "sha256:" + hashlib.sha256(CROP).hexdigest()
RENDERED = {
    "status": "succeeded",
    "capability": "pdf.render@3",
    "provider": "pymupdf-pdf",
    "document": {
        "artifact_id": CROP_ID,
        "media_type": "image/png",
        "size_bytes": len(CROP),
        "page_number": 2,
        "page_count": 2,
        "page_width": 595,
        "page_height": 842,
        "clip": {"left": 100, "top": 200, "right": 300, "bottom": 240},
        "scale": 2.78,
        "dpi": 200.0,
        "width_px": 556,
        "height_px": 111,
        "source_media_type": "application/pdf",
        "source_filename": "source.pdf",
        "applied": True,
        "binding": {
            "request_fingerprint": "sha256:" + "0" * 64,
            "input_digest": "sha256:" + "1" * 64,
            "versions": {"composition": "1", "provider": "1.25.0"},
        },
    },
}


def _serve_formula_chain(router: respx.MockRouter) -> dict[str, respx.Route]:
    def answer(capability: str, document: dict) -> httpx.Response:
        return httpx.Response(
            200, json={"status": "succeeded", "capability": capability, "document": document}
        )

    router.get(f"{A}/v1/artifacts/{CROP_ID}").mock(return_value=httpx.Response(200, content=CROP))
    return {
        "render": router.post(f"{A}/v1/capabilities/pdf.render:execute").mock(
            return_value=httpx.Response(200, json=RENDERED)
        ),
        "recognize": router.post(f"{A}/v1/capabilities/math.recognize:execute").mock(
            return_value=answer(
                "math.recognize",
                {
                    "contract": "math-recognition@2",
                    "outcome": "recognized",
                    "candidates": [
                        {"latex": "x^2", "confidence": 0.9, "text_layer_agreement": None}
                    ],
                    "equation_number": {"label": "", "stripped_latex": ""},
                    "provenance": {
                        "capability": "math.recognize",
                        "capability_version": 2,
                        "provider": "rapid-latex-ocr",
                        "provider_version": "1.0.4",
                        "docstruct_version": "0.6.2",
                        "cache_hit": False,
                        "recognition_mode": "remote_ocr",
                    },
                },
            )
        ),
        "convert": router.post(f"{A}/v1/capabilities/math.convert:execute").mock(
            return_value=answer("math.convert", {"mathml": "<math><msup/></math>"})
        ),
        "verbalize": router.post(f"{A}/v1/capabilities/math.verbalize:execute").mock(
            return_value=answer("math.verbalize", {"verbalized": "x ao quadrado"})
        ),
    }


def test_formula_runs_the_chain_and_prints_every_step(pdf, tmp_path) -> None:
    crop = tmp_path / "crop.png"
    with respx.mock() as router:
        routes = _serve_formula_chain(router)
        status, out, err = _run(
            "--endpoint", A, "formula", "--file", str(pdf), "--page", "2",
            "--box", "100,200,300,240", "--origin", "TOPLEFT",
            "--recognize-provider", "rapid-latex-ocr", "--crop-output", str(crop),
        )

    assert (status, err) == (0, FORMULA_NOTICE)
    document = json.loads(out)
    assert document["crop"] == {
        "page_number": 2, "clip": [100, 200, 300, 240], "size_bytes": len(CROP), "reason": None
    }
    assert document["latex"] == "x^2"
    assert document["mathml"] == "<math><msup/></math>"
    assert document["verbalization"] == "x ao quadrado"
    assert [step["capability"] for step in document["steps"]] == [
        "pdf.render", "math.recognize", "math.convert", "math.verbalize"
    ]
    assert document["steps"][1]["provider"] == "rapid-latex-ocr"
    assert crop.read_bytes() == CROP
    assert 'filename="source.pdf"' in _form(routes["render"].calls.last.request)


def test_formula_warns_about_itself_and_not_about_the_deprecated_alias(pdf) -> None:
    """``formula_chain`` is deprecated as a function (#1136); the command that
    runs the same composition prints its own notice, and nothing else."""
    with warnings.catch_warnings(), respx.mock() as router:
        warnings.filterwarnings("error", r"acessilia_sdk\.", DeprecationWarning)
        _serve_formula_chain(router)
        status, out, err = _run(
            "--endpoint", A, "formula", "--file", str(pdf), "--page", "2",
            "--box", "100,200,300,240", "--origin", "TOPLEFT",
            "--recognize-provider", "rapid-latex-ocr",
        )

    assert (status, err) == (0, FORMULA_NOTICE)
    assert json.loads(out)["latex"] == "x^2"


def test_formula_without_a_usable_box_prints_no_crop_and_sends_nothing(pdf) -> None:
    with respx.mock(assert_all_called=False) as router:
        routes = _serve_formula_chain(router)
        status, out, _ = _run(
            "--endpoint", A, "formula", "--file", str(pdf), "--page", "2", "--box", "nan,1,2,3",
        )

    assert status == 0
    document = json.loads(out)
    assert document["crop"]["reason"] == "no usable box"
    assert (document["latex"], document["steps"]) == ("", [])
    assert not any(route.called for route in routes.values())


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (("--box", "1,2,3"), "--box takes four numbers"),
        (("--box", "1,2,3,4", "--page", "0"), "--page is 1-based"),
        (("--box", "1,2,3,4", "--candidate", "0"), "--candidate is 1-based"),
    ],
)
def test_formula_checks_its_arguments_before_any_request(pdf, arguments, message) -> None:
    arguments = (*arguments, "--page", "1") if "--page" not in arguments else arguments
    with respx.mock() as router:
        status, _, err = _run("--endpoint", A, "formula", "--file", str(pdf), *arguments)
        assert not router.calls

    assert status == 2
    assert err.startswith(f"{FORMULA_NOTICE}error: {message}")


def test_a_failed_recognition_is_reported_typed_with_status_1(pdf) -> None:
    with respx.mock(assert_all_called=False) as router:
        routes = _serve_formula_chain(router)
        routes["recognize"].mock(return_value=httpx.Response(503, json={"detail": "down"}))
        status, out, err = _run(
            "--endpoint", A, "formula", "--file", str(pdf), "--page", "2", "--box", "1,2,30,40",
        )

    assert (status, out) == (1, "")
    assert err.startswith(f"{FORMULA_NOTICE}error: ToolboxProviderUnavailable: ")
    assert not routes["convert"].called


# deprecated commands


@pytest.mark.parametrize(
    ("command", "notice"), [("formula", FORMULA_NOTICE), ("judge", JUDGE_NOTICE)]
)
def test_the_help_of_a_deprecated_command_shows_its_notice(capsys, command, notice) -> None:
    with pytest.raises(SystemExit) as info:
        _run("--endpoint", A, command, "--help")

    assert info.value.code == 0
    assert notice.strip() in " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize(
    ("command", "notice"), [("formula", FORMULA_NOTICE), ("judge", JUDGE_NOTICE)]
)
@pytest.mark.parametrize(
    "arguments",
    [
        ("--page", "1"),
        ("--file", "doc.pdf", "--page", "one"),
        ("--file", "doc.pdf", "--artifact", "x", "--page", "1"),
    ],
    ids=["missing", "not an integer", "exclusive"],
)
def test_a_deprecated_command_with_invalid_arguments_still_warns(
    capsys, command, notice, arguments
) -> None:
    err = io.StringIO()
    with pytest.raises(SystemExit) as info:
        cli.main(["--endpoint", A, command, *arguments], stderr=err)

    assert info.value.code == 2
    assert err.getvalue() == notice
    assert capsys.readouterr().out == ""


def test_the_command_list_translates_the_deprecated_summaries(capsys) -> None:
    with _locale("pt_BR"), pytest.raises(SystemExit):
        _run("--help")

    printed = " ".join(capsys.readouterr().out.split())
    assert "(descontinuado) recorta a caixa de uma fórmula" in printed
    assert "(descontinuado) renderiza uma página" in printed


@pytest.mark.parametrize(
    "arguments",
    [
        ("catalog",),
        ("run", "document.ocr", "--file", "doc.pdf"),
        ("upload", "doc.pdf"),
        ("download", ARTIFACT_ID, "doc.pdf"),
        ("dataset", "items", "d", "dev"),
    ],
    ids=lambda arguments: arguments[0],
)
def test_the_other_commands_show_no_deprecation_notice(arguments) -> None:
    """Each stops at the invalid timeout, which is checked after the notice."""
    status, out, err = _run("--endpoint", A, "--timeout", "0", *arguments)

    assert (status, out, err) == (2, "", "error: --timeout must be positive\n")


# judge


JUDGE_PAGE = b"\x89PNG\r\n\x1a\njudge-page"
JUDGE_PAGE_ID = "sha256:" + hashlib.sha256(JUDGE_PAGE).hexdigest()
JUDGE_RENDERED = {
    "status": "succeeded",
    "capability": "pdf.render@2",
    "provider": "pymupdf-pdf",
    "document": {
        "artifact_id": JUDGE_PAGE_ID,
        "media_type": "image/png",
        "size_bytes": len(JUDGE_PAGE),
        "page_number": 2,
        "page_count": 4,
        "page_width": 595,
        "page_height": 842,
        "clip": {"left": 0, "top": 0, "right": 595, "bottom": 842},
        "scale": 1.9,
        "dpi": 137.0,
        "width_px": 1131,
        "height_px": 1600,
        "source_media_type": "application/pdf",
        "source_filename": "source.pdf",
    },
}


def _serve_page_judge(
    router: respx.MockRouter,
    document: object = None,
) -> dict[str, respx.Route]:
    if document is None:
        document = {"pB": 0.83, "pB_ab": 0.9, "pA_ba": 0.24, "model": "qwen3-vl-8b"}
    router.get(f"{A}/v1/artifacts/{JUDGE_PAGE_ID}").mock(
        return_value=httpx.Response(200, content=JUDGE_PAGE)
    )
    return {
        "render": router.post(f"{A}/v1/capabilities/pdf.render:execute").mock(
            return_value=httpx.Response(200, json=JUDGE_RENDERED)
        ),
        "judge": router.post(f"{A}/v1/capabilities/document.adjudicate.page:execute").mock(
            return_value=httpx.Response(
                200,
                json={
                    "status": "succeeded",
                    "capability": "document.adjudicate.page@1",
                    "provider": "qwen3-vl-8b",
                    "document": document,
                },
            )
        ),
    }


def _multipart_parameters(request: httpx.Request) -> dict:
    body = _form(request)
    if 'name="parameters"\r\n\r\n' in body:
        return json.loads(body.split('name="parameters"\r\n\r\n', 1)[1].split("\r\n", 1)[0])
    from urllib.parse import parse_qs

    return json.loads(parse_qs(body)["parameters"][0])


def test_judge_runs_the_chain_with_inline_candidates_and_saves_page(pdf, tmp_path) -> None:
    page_out = tmp_path / "page2.png"
    with respx.mock() as router:
        routes = _serve_page_judge(router)
        status, out, err = _run(
            "--endpoint", A, "judge", "--file", str(pdf), "--page", "2",
            "--candidate-a", "first reading", "--candidate-b", "second reading",
            "--prompt", "para", "--dpi", "96", "--max-side", "1000",
            "--provider", "custom-vlm", "--render-provider", "custom-pdf",
            "--page-output", str(page_out), "--no-cache",
        )

    assert (status, err) == (0, JUDGE_NOTICE)
    document = json.loads(out)
    assert document["page"] == {"page_number": 2, "size_bytes": len(JUDGE_PAGE)}
    assert document["p_b"] == pytest.approx(0.83)
    assert document["p_b_ab"] == pytest.approx(0.9)
    assert document["p_a_ba"] == pytest.approx(0.24)
    assert document["model"] == "qwen3-vl-8b"
    assert document["document"] == {
        "pB": 0.83, "pB_ab": 0.9, "pA_ba": 0.24, "model": "qwen3-vl-8b",
    }
    assert document["steps"] == [
        {
            "capability": "pdf.render",
            "provider": "custom-pdf",
            "parameters": {"page_number": 2, "dpi": 96, "max_side": 1000},
        },
        {
            "capability": "document.adjudicate.page",
            "provider": "custom-vlm",
            "parameters": {"prompt": "para"},
        },
    ]
    assert page_out.read_bytes() == JUDGE_PAGE
    render_req = routes["render"].calls.last.request
    judge_req = routes["judge"].calls.last.request
    assert 'filename="source.pdf"' in _form(render_req)
    assert _field("provider", "custom-pdf") in _form(render_req)
    assert 'name="no_cache"' in _form(render_req)
    assert _field("provider", "custom-vlm") in _form(judge_req)
    assert 'name="no_cache"' in _form(judge_req)
    assert _multipart_parameters(judge_req) == {
        "candidate_a": "first reading",
        "candidate_b": "second reading",
        "prompt": "para",
    }
    assert JUDGE_PAGE in judge_req.content


def test_judge_warns_about_itself_and_not_about_the_deprecated_alias(pdf) -> None:
    """``page_judgement`` is deprecated as a function (#1136); the command that
    runs the same composition prints its own notice, and nothing else."""
    with warnings.catch_warnings(), respx.mock() as router:
        warnings.filterwarnings("error", r"acessilia_sdk\.", DeprecationWarning)
        _serve_page_judge(router)
        status, out, err = _run(
            "--endpoint", A, "judge", "--file", str(pdf), "--page", "2",
            "--candidate-a", "A", "--candidate-b", "B",
        )

    assert (status, err) == (0, JUDGE_NOTICE)
    assert json.loads(out)["p_b"] == pytest.approx(0.83)


def test_judge_reads_candidate_files_and_accepts_a_stored_artifact(tmp_path) -> None:
    cand_a = tmp_path / "a.md"
    cand_b = tmp_path / "b.md"
    cand_a.write_text("# Heading\n\nVersion A\n", encoding="utf-8")
    cand_b.write_text("# Heading\n\nVersion B\n", encoding="utf-8")
    with respx.mock() as router:
        routes = _serve_page_judge(router)
        status, out, err = _run(
            "--endpoint", A, "judge", "--artifact", ARTIFACT_ID, "--page", "2",
            "--candidate-a-file", str(cand_a), "--candidate-b-file", str(cand_b),
        )

    assert (status, err) == (0, JUDGE_NOTICE)
    document = json.loads(out)
    assert document["p_b"] == pytest.approx(0.83)
    render_body = _form(routes["render"].calls.last.request)
    assert f"artifact_id={ARTIFACT_ID.replace(':', '%3A')}" in render_body
    assert "filename=" not in render_body
    assert _multipart_parameters(routes["judge"].calls.last.request) == {
        "candidate_a": "# Heading\n\nVersion A\n",
        "candidate_b": "# Heading\n\nVersion B\n",
        "prompt": "base",
    }


def test_judge_reports_invalid_pb_as_null_without_deciding(pdf) -> None:
    with respx.mock() as router:
        _serve_page_judge(router, document={"pB": "n/a", "model": "qwen3-vl-8b"})
        status, out, err = _run(
            "--endpoint", A, "judge", "--file", str(pdf), "--page", "2",
            "--candidate-a", "A", "--candidate-b", "B",
        )

    assert (status, err) == (0, JUDGE_NOTICE)
    document = json.loads(out)
    assert document["p_b"] is None
    assert document["document"] == {"pB": "n/a", "model": "qwen3-vl-8b"}


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (("--page", "0"), "--page is 1-based"),
        (("--page", "1", "--dpi", "0"), "--dpi must be positive"),
        (("--page", "1", "--max-side", "0"), "--max-side must be positive"),
        (("--page", "1", "--prompt", "   "), "--prompt must not be empty"),
    ],
)
def test_judge_checks_its_arguments_before_any_request(pdf, arguments, message) -> None:
    with respx.mock() as router:
        status, out, err = _run(
            "--endpoint", A, "judge", "--file", str(pdf),
            "--candidate-a", "A", "--candidate-b", "B", *arguments,
        )
        assert not router.calls

    assert (status, out) == (2, "")
    assert err.startswith(f"{JUDGE_NOTICE}error: {message}")


def test_judge_rejects_missing_candidate_file_before_any_request(pdf) -> None:
    with respx.mock() as router:
        status, out, err = _run(
            "--endpoint", A, "judge", "--file", str(pdf), "--page", "1",
            "--candidate-a-file", "/no/such/candidate.md", "--candidate-b", "B",
        )
        assert not router.calls

    assert (status, out) == (2, "")
    assert err.startswith(f"{JUDGE_NOTICE}error: not a file: ")


def test_judge_requires_exactly_one_source_and_each_candidate(pdf) -> None:
    bad_invocations = [
        ["--file", str(pdf), "--page", "1", "--candidate-a", "A"],
        ["--file", str(pdf), "--page", "1", "--candidate-b", "B"],
        [
            "--file", str(pdf), "--page", "1",
            "--candidate-a", "A", "--candidate-a-file", str(pdf), "--candidate-b", "B",
        ],
    ]
    for argv in bad_invocations:
        with pytest.raises(SystemExit) as raised:
            cli.main(["--endpoint", A, "judge", *argv], stderr=io.StringIO())
        assert raised.value.code == 2


def test_judge_reports_render_and_adjudication_failures_typed(pdf) -> None:
    with respx.mock(assert_all_called=False) as router:
        routes = _serve_page_judge(router)
        routes["render"].mock(
            return_value=httpx.Response(400, json={"code": "invalid_input", "message": "bad page"})
        )
        status, out, err = _run(
            "--endpoint", A, "judge", "--file", str(pdf), "--page", "99",
            "--candidate-a", "A", "--candidate-b", "B",
        )

    assert (status, out) == (1, "")
    assert err.startswith(f"{JUDGE_NOTICE}error: ToolboxInvalidInput: ")
    assert not routes["judge"].called

    with respx.mock() as router:
        routes = _serve_page_judge(router)
        routes["judge"].mock(return_value=httpx.Response(503, json={"detail": "busy"}))
        status, out, err = _run(
            "--endpoint", A, "judge", "--file", str(pdf), "--page", "2",
            "--candidate-a", "A", "--candidate-b", "B",
        )

    assert (status, out) == (1, "")
    assert err.startswith(f"{JUDGE_NOTICE}error: ToolboxProviderUnavailable: ")


def test_judge_closes_its_clients_on_success_and_on_failure(pdf, monkeypatch) -> None:
    from acessilia_sdk.toolbox.clients.adjudicate import ToolboxAdjudicateClient
    from acessilia_sdk.toolbox.clients.pdf import ToolboxPdfClient

    closed: list[str] = []
    orig_pdf_close = ToolboxPdfClient.close
    orig_adj_close = ToolboxAdjudicateClient.close

    async def rec_pdf(self) -> None:
        await orig_pdf_close(self)
        closed.append("pdf")

    async def rec_adj(self) -> None:
        await orig_adj_close(self)
        closed.append("adjudicate")

    monkeypatch.setattr(ToolboxPdfClient, "close", rec_pdf)
    monkeypatch.setattr(ToolboxAdjudicateClient, "close", rec_adj)
    with respx.mock() as router:
        routes = _serve_page_judge(router)
        assert _run(
            "--endpoint", A, "judge", "--file", str(pdf), "--page", "2",
            "--candidate-a", "A", "--candidate-b", "B",
        )[0] == 0
        routes["judge"].mock(side_effect=httpx.ReadTimeout("slow"))
        assert _run(
            "--endpoint", A, "judge", "--file", str(pdf), "--page", "2",
            "--candidate-a", "A", "--candidate-b", "B",
        )[0] == 1

    assert closed == ["pdf", "adjudicate", "pdf", "adjudicate"]


# i18n (#1120): cli.py routes its caller-facing text through acessilia_sdk.i18n
# (en default, pt-BR translation); every case above already pins the English
# wording end to end through ``main()`` (exit status and typed-error handling
# unchanged). These pin the matching pt-BR wording for the same sites.


@contextlib.contextmanager
def _locale(name: str) -> Iterator[None]:
    token = set_request_locale(name)
    try:
        yield
    finally:
        reset_request_locale(token)


PT_BR_NOTICES = {
    "formula": "aviso: o comando 'formula' está descontinuado e será removido na próxima "
    "versão principal do SDK; chame estas capacidades pelos clientes Python do SDK no "
    "lugar (veja 'Comandos descontinuados' no README dele): "
    "pdf.render@3, math.recognize@2, math.convert, math.verbalize",
    "judge": "aviso: o comando 'judge' está descontinuado e será removido na próxima "
    "versão principal do SDK; chame estas capacidades pelos clientes Python do SDK no "
    "lugar (veja 'Comandos descontinuados' no README dele): "
    "pdf.render@2, document.adjudicate.page",
}


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (("formula", "--box", "1,2,3"), "--box recebe quatro números"),
        (("formula", "--box", "1,2,3,4", "--page", "0"), "--page é baseado em 1"),
        (("formula", "--box", "1,2,3,4", "--candidate", "0"), "--candidate é baseado em 1"),
        (("judge", "--page", "0"), "--page é baseado em 1"),
        (("judge", "--page", "1", "--dpi", "0"), "--dpi deve ser positivo"),
        (("judge", "--page", "1", "--max-side", "0"), "--max-side deve ser positivo"),
        (("judge", "--page", "1", "--prompt", "   "), "--prompt não deve estar vazio"),
    ],
)
def test_formula_and_judge_argument_checks_pin_their_pt_br_wording(pdf, arguments, message) -> None:
    command, *rest = arguments
    if command == "formula" and "--page" not in rest:
        rest = (*rest, "--page", "1")
    extra = ("--candidate-a", "A", "--candidate-b", "B") if command == "judge" else ()
    with _locale("pt_BR"), respx.mock() as router:
        status, _, err = _run(
            "--endpoint", A, command, "--file", str(pdf), *rest, *extra,
        )
        assert not router.calls

    notice, error = err.splitlines()
    assert status == 2
    assert notice == PT_BR_NOTICES[command]
    assert error.startswith(f"erro: {message}")


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (("--timeout", "-1", "catalog"), "--timeout deve ser positivo"),
    ],
)
def test_top_level_argument_checks_pin_their_pt_br_wording(arguments, message) -> None:
    with _locale("pt_BR"), respx.mock() as router:
        status, _, err = _run("--endpoint", A, *arguments)
        assert not router.calls

    assert status == 2
    assert err.startswith(f"erro: {message}")


def test_offset_without_all_pins_its_pt_br_wording() -> None:
    with _locale("pt_BR"), respx.mock() as router:
        status, _, err = _run(
            "--endpoint", A, "dataset", "items", "d", "dev", "--all", "--offset", "5",
        )
        assert not router.calls

    assert status == 2
    assert err == "erro: --offset não se aplica com --all\n"


def test_missing_file_pins_its_pt_br_wording(tmp_path: Path) -> None:
    missing = tmp_path / "no-such-file"
    with _locale("pt_BR"):
        status, out, err = _run("--endpoint", A, "upload", str(missing))

    assert (status, out) == (2, "")
    assert err == f"erro: não é um arquivo: {str(missing)!r}\n"


def test_malformed_artifact_id_pins_its_pt_br_wording() -> None:
    with _locale("pt_BR"):
        status, out, err = _run("--endpoint", A, "download", "not-an-id", "out")

    assert (status, out) == (2, "")
    assert err == "erro: não é um id de artefato: 'not-an-id'\n"


def test_unregistered_capability_pins_its_pt_br_wording() -> None:
    with _locale("pt_BR"):
        status, out, err = _run("--endpoint", A, "run", "no.such.capability", "--artifact", ARTIFACT_ID)

    assert (status, out) == (2, "")
    assert err == (
        "erro: 'no.such.capability' não está no registro de capacidades do SDK; "
        "o SDK chama apenas os contratos para os quais foi escrito\n"
    )


def test_rest_capability_run_pins_its_pt_br_wording() -> None:
    with _locale("pt_BR"):
        status, out, err = _run(
            "--endpoint", A, "run", "artifact.retrieve", "--artifact", ARTIFACT_ID
        )

    assert (status, out) == (2, "")
    assert err == (
        "erro: artifact.retrieve é uma capacidade REST, não uma de :execute; "
        "use o comando 'download'\n"
    )


def test_malformed_parameters_json_pins_its_pt_br_wording() -> None:
    with _locale("pt_BR"), respx.mock() as router:
        status, out, err = _run(
            "--endpoint", A, "run", "media.inspect", "--artifact", ARTIFACT_ID,
            "--parameters", "{",
        )
        assert not router.calls

    assert (status, out) == (2, "")
    assert err.startswith("erro: --parameters não é um JSON válido: ")


def test_non_object_parameters_pins_its_pt_br_wording() -> None:
    with _locale("pt_BR"), respx.mock() as router:
        status, out, err = _run(
            "--endpoint", A, "run", "media.inspect", "--artifact", ARTIFACT_ID,
            "--parameters", "[1]",
        )
        assert not router.calls

    assert (status, out) == (2, "")
    assert err == "erro: --parameters deve ser um objeto JSON\n"


def test_failover_warning_pins_its_pt_br_wording(tmp_path: Path) -> None:
    output = tmp_path / "out.pdf"
    with _locale("pt_BR"), respx.mock() as router:
        router.get(f"{A}/v1/artifacts/{DIGEST}").mock(return_value=httpx.Response(404))
        _publish_retrieve(router, B)
        router.get(f"{B}/v1/artifacts/{DIGEST}").mock(
            return_value=httpx.Response(200, content=CONTENT)
        )
        status, out, err = _run("--endpoint", A, "--endpoint", B, "download", DIGEST, str(output))

    assert (status, out) == (0, f"{output}\n")
    assert output.read_bytes() == CONTENT
    lines = err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f"aviso: endpoint {A} falhou: ToolboxArtifactNotFound: ")


# RV-01 (PR #1129 review): the cases above pin the en-US default end to end
# through main(), but seven of them have no equivalent (locale, expected)
# pin for en_US itself -- only for pt_BR. These add that missing en_US pin,
# matching the pt-BR cases above one for one.


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (("--timeout", "-1", "catalog"), "--timeout must be positive"),
    ],
)
def test_top_level_argument_checks_pin_their_en_us_wording(arguments, message) -> None:
    with _locale("en_US"), respx.mock() as router:
        status, _, err = _run("--endpoint", A, *arguments)
        assert not router.calls

    assert status == 2
    assert err.startswith(f"error: {message}")


def test_offset_without_all_pins_its_en_us_wording() -> None:
    with _locale("en_US"), respx.mock() as router:
        status, _, err = _run(
            "--endpoint", A, "dataset", "items", "d", "dev", "--all", "--offset", "5",
        )
        assert not router.calls

    assert status == 2
    assert err == "error: --offset does not apply with --all\n"


def test_malformed_artifact_id_pins_its_en_us_wording() -> None:
    with _locale("en_US"):
        status, out, err = _run("--endpoint", A, "download", "not-an-id", "out")

    assert (status, out) == (2, "")
    assert err == "error: not an artifact id: 'not-an-id'\n"


def test_unregistered_capability_pins_its_en_us_wording() -> None:
    with _locale("en_US"):
        status, out, err = _run("--endpoint", A, "run", "no.such.capability", "--artifact", ARTIFACT_ID)

    assert (status, out) == (2, "")
    assert err == (
        "error: 'no.such.capability' is not in the SDK's capability registry; "
        "the SDK calls only the contracts it was written against\n"
    )


def test_rest_capability_run_pins_its_en_us_wording() -> None:
    with _locale("en_US"):
        status, out, err = _run(
            "--endpoint", A, "run", "artifact.retrieve", "--artifact", ARTIFACT_ID
        )

    assert (status, out) == (2, "")
    assert err == (
        "error: artifact.retrieve is a REST capability, not an :execute one; "
        "use the 'download' command\n"
    )


def test_malformed_parameters_json_pins_its_en_us_wording() -> None:
    with _locale("en_US"), respx.mock() as router:
        status, out, err = _run(
            "--endpoint", A, "run", "media.inspect", "--artifact", ARTIFACT_ID,
            "--parameters", "{",
        )
        assert not router.calls

    assert (status, out) == (2, "")
    assert err.startswith("error: --parameters is not valid JSON: ")


def test_non_object_parameters_pins_its_en_us_wording() -> None:
    with _locale("en_US"), respx.mock() as router:
        status, out, err = _run(
            "--endpoint", A, "run", "media.inspect", "--artifact", ARTIFACT_ID,
            "--parameters", "[1]",
        )
        assert not router.calls

    assert (status, out) == (2, "")
    assert err == "error: --parameters must be a JSON object\n"


# RV-01: cli.py's "no default provider" message (_run) has no registered
# capability that can reach it through main() -- every :execute capability
# in TOOLBOX_CAPABILITIES has a provider_key -- so this calls the module's
# _run directly with a synthetic spec, the same way the registry would if a
# future capability omitted provider_key.


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "demo.capability has no default provider; pass --provider"),
        ("pt_BR", "demo.capability não tem provider padrão; informe --provider"),
    ],
)
async def test_run_pins_the_no_default_provider_wording(locale, expected) -> None:
    spec = cli.ToolboxCapability("demo.capability", 1, "Demo", idempotent=True)
    with _locale(locale), pytest.raises(ValueError) as info:
        await cli._run(
            None,
            spec,
            provider=None,
            file_path=None,
            artifact_id=None,
            language=None,
            parameters=None,
            no_cache=False,
        )
    assert str(info.value) == expected
