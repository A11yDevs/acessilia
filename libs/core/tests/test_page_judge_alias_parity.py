"""The core judges a page with the atomic clients, as the retired alias did (#1136).

``acessilia_sdk.operations.page_judge`` is a deprecated alias over
``pdf.render`` and ``document.adjudicate.page``. The core calls the two clients
itself, so these tests hold both paths to the same calls, and keep the core off
the alias.
"""

from __future__ import annotations

import ast
import inspect
import warnings
from pathlib import Path

import pytest
from core_config_support import toolbox_config

from acessilia_core.pipeline import judge
from acessilia_sdk.operations.page_judge import page_judgement
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox.clients import ToolboxAdjudicateClient
from acessilia_sdk.toolbox.clients.pdf import ToolboxPdfClient

PNG = b"\x89PNG\r\n\x1a\njudged-page"
ALIAS = "acessilia_sdk.operations.page_judge"
CORE_SRC = Path(__file__).resolve().parents[1] / "src" / "acessilia_core"


class _Rendered:
    image = PNG


class _Recorder:
    """Both clients, recording each call with the real client's defaults applied."""

    provider = "fake"

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def _record(self, method, args, kwargs) -> dict:
        bound = inspect.signature(method).bind(None, *args, **kwargs)
        bound.apply_defaults()
        arguments = dict(bound.arguments)
        del arguments["self"]
        self.calls.append((method.__qualname__, arguments))
        return arguments

    async def render(self, *args, **kwargs):
        self._record(ToolboxPdfClient.render, args, kwargs)
        return _Rendered()

    async def judge_page(self, *args, **kwargs):
        arguments = self._record(ToolboxAdjudicateClient.judge_page, args, kwargs)
        # The image travels in a temporary file: compare what it holds, not its path.
        path = arguments.pop("file_path")
        arguments["sent"] = (path.name, path.read_bytes())
        return {"document": {"pB": 0.3}}

    async def close(self) -> None:
        pass


def test_the_core_makes_the_calls_the_alias_makes(monkeypatch, tmp_path) -> None:
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    core, alias = _Recorder(), _Recorder()
    monkeypatch.setattr(
        "acessilia_core.toolbox.toolbox_client.make_toolbox_client",
        lambda *_args, **_overrides: core,
    )

    image = judge._render_page_png(source, 2, toolbox=toolbox_config())
    document = judge._judge_page(image, "A", "B", toolbox=toolbox_config())
    with pytest.warns(DeprecationWarning, match=ALIAS):
        chain = run_sync(
            page_judgement(
                alias, alias, source, page_number=2, candidate_a="A", candidate_b="B"
            )
        )

    assert [name for name, _ in core.calls] == [
        "ToolboxPdfClient.render",
        "ToolboxAdjudicateClient.judge_page",
    ]
    assert core.calls == alias.calls
    assert (image, document) == (chain.page.image, chain.judgement.document)


def test_the_core_judge_emits_no_deprecation_warning_of_the_sdk(monkeypatch, tmp_path) -> None:
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    recorder = _Recorder()
    monkeypatch.setattr(
        "acessilia_core.toolbox.toolbox_client.make_toolbox_client",
        lambda *_args, **_overrides: recorder,
    )

    with warnings.catch_warnings():
        warnings.filterwarnings("error", r"acessilia_sdk\.", DeprecationWarning)
        image = judge._render_page_png(source, 1, toolbox=toolbox_config())
        document = judge._judge_page(image, "A", "B", toolbox=toolbox_config())

    assert document == {"pB": 0.3}


def _imports(tree: ast.AST) -> set[str]:
    """Every module or name a file imports, wherever the import is."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


def test_no_core_module_imports_the_deprecated_alias() -> None:
    modules = list(CORE_SRC.rglob("*.py"))
    assert CORE_SRC / "pipeline" / "judge.py" in modules

    offenders = [
        str(path.relative_to(CORE_SRC))
        for path in modules
        if any(
            name == ALIAS or name.startswith(f"{ALIAS}.")
            for name in _imports(ast.parse(path.read_text(encoding="utf-8")))
        )
    ]

    assert offenders == []
