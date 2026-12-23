"""The harness's formula sequence matches the SDK alias it replaced (#639, #804).

``acessilia_sdk.operations.formula`` is deprecated (#1136) and waits for its
last first-party callers. The harness calls the atomic clients itself, so these
tests run both paths through the real clients over a mocked transport and
compare every request and the result, and keep ``scripts/`` off the operations.
"""

from __future__ import annotations

import ast
import hashlib
import warnings
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from acessilia_sdk.operations import formula as alias
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox import (
    ToolboxContractViolation,
    ToolboxError,
    ToolboxInvalidInput,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
    make_client,
    provider_default,
)
from acessilia_sdk.toolbox.clients import ToolboxMathClient, ToolboxPdfClient
from scripts.bench import formula_chain, toolbox

BASE = "http://toolbox-parity.test"
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
OPERATIONS = "acessilia_sdk.operations"
PNG = b"\x89PNG\r\n\x1a\ncrop"
CROP_ID = "sha256:" + hashlib.sha256(PNG).hexdigest()
SOURCE_ID = "sha256:" + "a" * 64
#: Headers that carry a fresh identity on every request, by design (ADR-0019).
_FRESH_HEADERS = {"x-acessilia-operation-id", "x-acessilia-attempt-id"}


@dataclass(frozen=True)
class Box:
    left: float = 10
    top: float = 20
    right: float = 110
    bottom: float = 60
    coord_origin: str | None = "TOPLEFT"


@pytest.fixture(autouse=True)
def toolbox_env(monkeypatch) -> None:
    for name, value in {
        "TOOLBOX_BASE_URL": BASE,
        "TOOLBOX_BASE_URLS": "",
        "TOOLBOX_API_KEY": "bench-key",
        "TOOLBOX_RETRIES": "0",
    }.items():
        monkeypatch.setenv(name, value)
    for name in (
        "TOOLBOX_PDF_PROVIDER",
        "TOOLBOX_MATH_RECOGNIZE_PROVIDER",
        "TOOLBOX_MATH_RECOGNIZE_V2_PROVIDER",
        "TOOLBOX_MATH_PROVIDER",
    ):
        monkeypatch.delenv(name, raising=False)


def _render(**document: Any) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "status": "succeeded",
            "capability": "pdf.render@3",
            "provider": "pymupdf-pdf",
            "document": {
                "artifact_id": CROP_ID,
                "media_type": "image/png",
                "size_bytes": len(PNG),
                "page_number": 1,
                "page_count": 1,
                "page_width": 595,
                "page_height": 842,
                "clip": {"left": 10, "top": 20, "right": 110, "bottom": 60},
                "scale": 2.78,
                "dpi": 200.0,
                "width_px": 278,
                "height_px": 111,
                "source_media_type": "application/pdf",
                "source_filename": "doc.pdf",
                "applied": True,
                "binding": {
                    "request_fingerprint": "sha256:" + "0" * 64,
                    "input_digest": "sha256:" + "1" * 64,
                    "versions": {"composition": "1", "provider": "1.25.0"},
                },
                **document,
            },
        },
    )


def _recognition(*latex: str, outcome: str = "recognized") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "status": "succeeded",
            "document": {
                "contract": "math-recognition@2",
                "outcome": outcome,
                "candidates": [
                    {"latex": text, "confidence": 0.9, "text_layer_agreement": None}
                    for text in latex
                ],
                "equation_number": {"label": "", "stripped_latex": ""},
                "provenance": {
                    "capability": "math.recognize",
                    "capability_version": 2,
                    "provider": "rapid-latex-ocr",
                    "provider_version": "0.1",
                    "docstruct_version": "0.6.2",
                    "cache_hit": False,
                    "recognition_mode": "remote_ocr",
                },
            },
        },
    )


def _document(**document: Any) -> httpx.Response:
    return httpx.Response(200, json={"status": "succeeded", "document": document})


def _failure(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"code": code, "message": "no"})


def _answers(**overrides: httpx.Response) -> dict[str, httpx.Response]:
    return {
        "pdf.render": _render(),
        "math.recognize": _recognition("x^2", "x^3"),
        "math.convert": _document(mathml="<math/>", latex="x"),
        "math.verbalize": _document(verbalized="x squared"),
        **{key.replace("_", "."): value for key, value in overrides.items()},
    }


def _signature(request: httpx.Request) -> tuple[Any, ...]:
    """What a request asks, without its random multipart boundary and fresh ids."""
    body, headers = request.content, dict(request.headers)
    content_type = headers.get("content-type", "")
    if "boundary=" in content_type:
        boundary = content_type.split("boundary=")[1]
        body = body.replace(boundary.encode(), b"BOUNDARY")
        headers["content-type"] = content_type.replace(boundary, "BOUNDARY")
    kept = {key: value for key, value in headers.items() if key not in _FRESH_HEADERS}
    return request.method, str(request.url), sorted(kept.items()), body


def _observe(call, answers: dict[str, httpx.Response]) -> tuple[list[Any], Any]:
    """Every request ``call`` makes, and its result or the error it raises."""
    seen: list[Any] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(_signature(request))
        if "/artifacts/" in request.url.path:
            return httpx.Response(200, content=PNG)
        capability = request.url.path.rsplit("/", 1)[-1].split(":")[0]
        template = answers[capability]
        return httpx.Response(template.status_code, content=template.content, headers=template.headers)

    with respx.mock(assert_all_called=False) as router:
        router.route(host="toolbox-parity.test").mock(side_effect=respond)
        try:
            result = call()
        except Exception as exc:  # noqa: BLE001 - the error itself is compared
            return seen, exc
    return seen, result


def _alias_chain(source, *, recognize_provider=None, transform_provider=None, **options):
    """The harness's former call: the alias, over clients made the same way."""

    async def call():
        config = toolbox.client_config()
        pdf = make_client(ToolboxPdfClient, config)
        math = make_client(
            ToolboxMathClient,
            config,
            recognize_v2_provider=recognize_provider,
            transform_provider=transform_provider,
        )
        try:
            return await alias.formula_chain(pdf, math, source, **options)
        finally:
            await pdf.close()
            await math.close()

    return run_sync(call())


def _both(tmp_path, answers, **options) -> tuple[list[Any], Any]:
    """Run both paths, require them to be equal, and return what the harness did."""
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.7\n")
    options = {"page_number": 1, "box": Box(), **options}
    with warnings.catch_warnings():
        warnings.filterwarnings("error", r"acessilia_sdk\.", DeprecationWarning)
        requests, result = _observe(
            lambda: toolbox.run_formula_chain(source, **options), answers
        )
    with pytest.warns(DeprecationWarning, match=OPERATIONS):
        expected_requests, expected = _observe(
            lambda: _alias_chain(source, **options), answers
        )
    assert requests == expected_requests
    if isinstance(expected, Exception):
        assert (type(result), str(result)) == (type(expected), str(expected))
    else:
        assert asdict(result) == asdict(expected)
        assert [asdict(step) for step in result.steps] == [
            asdict(step) for step in expected.steps
        ]
    return requests, result


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"candidate": 2},
        {"box": Box(10, 60, 110, 20, None)},
        {"artifact_id": SOURCE_ID},
        {
            "dpi": 300,
            "language": "en",
            "recognize_provider": "pp-formulanet",
            "transform_provider": "math-speech",
            "use_remote_cache": False,
        },
    ],
    ids=["defaults", "second-candidate", "inferred-origin", "source-artifact", "options"],
)
def test_a_formula_makes_the_alias_s_requests_and_result(tmp_path, options) -> None:
    requests, chain = _both(tmp_path, _answers(), **options)

    assert len(requests) == 5  # render, artifact download, recognize, convert, verbalize
    assert chain.latex == ("x^3" if options.get("candidate") == 2 else "x^2")
    assert (chain.speech.mathml, chain.speech.verbalization) == ("<math/>", "x squared")


def _recognition_forms(requests: list[Any]) -> list[dict[str, list[str]]]:
    return [
        parse_qs(body.decode()) for _, url, _, body in requests if "/math.recognize:" in url
    ]


@pytest.mark.parametrize(
    ("option", "variable", "expected"),
    [
        ("from-option", "from-variable", "from-option"),
        (None, "from-variable", "from-variable"),
        (None, "", provider_default(toolbox.RECOGNIZE_PROVIDER_KEY)),
        (None, None, provider_default(toolbox.RECOGNIZE_PROVIDER_KEY)),
    ],
    ids=["option", "variable", "empty-variable", "default"],
)
def test_the_requested_provider_reaches_recognition(
    tmp_path, monkeypatch, option, variable, expected
) -> None:
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.7\n")
    # Version 1's variable names another provider and must not leak in.
    monkeypatch.setenv("TOOLBOX_MATH_RECOGNIZE_PROVIDER", "version-1-provider")
    if variable is not None:
        monkeypatch.setenv("TOOLBOX_MATH_RECOGNIZE_V2_PROVIDER", variable)

    requests, chain = _observe(
        lambda: toolbox.run_formula_chain(
            source, page_number=1, box=Box(), recognize_provider=option
        ),
        _answers(),
    )

    (form,) = _recognition_forms(requests)
    assert (form["provider"], form["version"]) == ([expected], ["2"])
    assert chain.recognition.step.provider == expected


def test_a_provider_without_version_2_fails_without_a_substitute(tmp_path) -> None:
    refusal = _failure(502, "provider_execution_failed")

    requests, raised = _both(
        tmp_path, _answers(math_recognize=refusal), recognize_provider="pp-formulanet"
    )

    assert isinstance(raised, ToolboxError)
    (form,) = _recognition_forms(requests)
    assert (form["provider"], form["version"]) == (["pp-formulanet"], ["2"])


@pytest.mark.parametrize(
    ("options", "answers", "reason", "count"),
    [
        ({"page_number": 0}, {}, "no page", 0),
        ({"box": None}, {}, "no usable box", 0),
        ({"box": Box(left=float("nan"))}, {}, "no usable box", 0),
        (
            {},
            {"pdf_render": _render(clip={"left": 10, "top": 20, "right": 110, "bottom": 22})},
            "crop too small",
            2,
        ),
    ],
    ids=["no-page", "no-box", "non-finite-box", "too-small"],
)
def test_without_a_crop_the_chain_stops_and_keeps_the_reason(
    tmp_path, options, answers, reason, count
) -> None:
    requests, chain = _both(tmp_path, _answers(**answers), **options)

    assert len(requests) == count
    assert chain.crop.reason == reason
    assert (chain.recognition, chain.latex, chain.speech) == (None, "", None)


@pytest.mark.parametrize(
    ("answer", "candidate"),
    [(_recognition(outcome="legitimate_absence"), 1), (_recognition("x^2"), 2)],
    ids=["absence", "rank-beyond-the-list"],
)
def test_without_that_candidate_the_chain_stops_after_recognition(
    tmp_path, answer, candidate
) -> None:
    requests, chain = _both(tmp_path, _answers(math_recognize=answer), candidate=candidate)

    assert len(requests) == 3
    assert chain.recognition is not None
    assert (chain.latex, chain.speech) == ("", None)


@pytest.mark.parametrize(
    ("answers", "error"),
    [
        ({"pdf_render": _failure(400, "invalid_input")}, ToolboxInvalidInput),
        ({"math_recognize": _failure(503, "provider_unavailable")}, ToolboxProviderUnavailable),
        ({"math_recognize": _recognition()}, ToolboxProviderOutputInvalid),
        ({"math_convert": _failure(400, "invalid_input")}, ToolboxInvalidInput),
        ({"math_verbalize": _document(verbalized=1)}, ToolboxContractViolation),
    ],
    ids=["render", "recognize-outage", "recognize-output", "convert", "verbalize-output"],
)
def test_a_typed_error_is_raised_as_the_alias_raises_it(tmp_path, answers, error) -> None:
    _requests, raised = _both(tmp_path, _answers(**answers))

    assert isinstance(raised, error)


def test_a_candidate_below_one_is_refused_before_any_request(tmp_path) -> None:
    requests, raised = _both(tmp_path, _answers(), candidate=0)

    assert requests == []
    assert isinstance(raised, ValueError)


@pytest.mark.parametrize(
    ("harness", "deprecated", "options"),
    [
        (toolbox.convert_latex, alias.convert_formula, {}),
        (toolbox.convert_latex, alias.convert_formula, {"direction": "mathml-to-latex"}),
        (toolbox.convert_latex, alias.convert_formula, {"direction": "sideways"}),
        (toolbox.verbalize_latex, alias.verbalize_formula, {}),
        (
            toolbox.verbalize_latex,
            alias.verbalize_formula,
            {"language": "en", "use_remote_cache": False},
        ),
    ],
)
@pytest.mark.parametrize("refused", [False, True])
def test_convert_and_verbalize_match_the_alias(harness, deprecated, options, refused) -> None:
    async def former() -> str:
        client = make_client(ToolboxMathClient, toolbox.client_config())
        try:
            return (await deprecated(client, "x", **options)).text
        finally:
            await client.close()

    refusal = _failure(400, "invalid_input")
    answers = _answers(math_convert=refusal, math_verbalize=refusal) if refused else _answers()
    requests, result = _observe(lambda: harness("x", **options), answers)
    with pytest.warns(DeprecationWarning, match=OPERATIONS):
        expected_requests, expected = _observe(lambda: run_sync(former()), answers)

    assert requests == expected_requests
    if options.get("direction") == "sideways":
        assert requests == [] and isinstance(result, ValueError)
    elif refused:
        assert isinstance(result, ToolboxInvalidInput)
    if isinstance(expected, Exception):
        assert (type(result), str(result)) == (type(expected), str(expected))
    else:
        assert result == expected != ""


@pytest.mark.parametrize("failing", [False, True])
def test_the_chain_closes_both_clients(tmp_path, monkeypatch, failing) -> None:
    closed: list[str] = []
    for client in (ToolboxPdfClient, ToolboxMathClient):
        original = client.close

        async def close(self, _original=original, _name=client.__name__):
            closed.append(_name)
            await _original(self)

        monkeypatch.setattr(client, "close", close)
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.7\n")
    answers = _answers(math_recognize=_failure(400, "invalid_input")) if failing else _answers()

    _requests, result = _observe(
        lambda: toolbox.run_formula_chain(source, page_number=1, box=Box()), answers
    )

    assert isinstance(result, ToolboxInvalidInput) is failing
    assert closed == ["ToolboxPdfClient", "ToolboxMathClient"]


def test_a_crop_without_an_artifact_is_uploaded(tmp_path) -> None:
    """The fallback of the former alias, for a render that names no artifact."""
    uploaded: list[bytes] = []

    class Math:
        recognize_v2_provider = "rapid-latex-ocr"

        async def recognize_v2_result(self, *, file_path, use_remote_cache):
            uploaded.append(file_path.read_bytes())
            return "found"

    found = run_sync(
        formula_chain._recognize(
            Math(), formula_chain.Crop(PNG, 1), use_remote_cache=None  # type: ignore[arg-type]
        )
    )
    assert uploaded == [PNG]
    assert found.recognition == "found"


def _operations_imports(source: str) -> list[str]:
    """Imports of the SDK's operations in ``source``, in any form and at any depth."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [name.name for name in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names = [f"{node.module}.{name.name}" for name in node.names]
        else:
            continue
        found += [name for name in names if f"{name}.".startswith(f"{OPERATIONS}.")]
    return found


@pytest.mark.parametrize(
    "source",
    [
        "import acessilia_sdk.operations.formula as f",
        "from acessilia_sdk import operations",
        "from acessilia_sdk.operations import page_judge",
        "def f():\n    from acessilia_sdk.operations.fusion import extract_dual_payloads",
    ],
)
def test_the_guard_sees_every_form_of_the_import(source) -> None:
    assert _operations_imports(source)


def test_no_script_imports_the_sdk_operations() -> None:
    """#639 and #804: the deprecated operations keep no caller under ``scripts/``."""
    files = sorted(SCRIPTS.rglob("*.py"))
    assert SCRIPTS / "bench" / "toolbox.py" in files

    offenders = {
        str(path.relative_to(SCRIPTS)): names
        for path in files
        if (names := _operations_imports(path.read_text(encoding="utf-8")))
    }
    assert offenders == {}
