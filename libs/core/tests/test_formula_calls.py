"""The core crops and reads formulas with the atomic clients (#1136).

``pdf.render``, ``math.recognize@2``, ``math.convert`` and ``math.verbalize``.
The expected crop is that of the SDK's former formula composition, recorded
before it was removed (#639). Nothing in the core imports the SDK's operations.
"""

from __future__ import annotations

import ast
import inspect
import warnings
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest
from core_config_support import toolbox_config

from acessilia_core.pipeline import toolbox as toolbox_module
from acessilia_core.toolbox import toolbox_math_tools
from acessilia_sdk.toolbox.clients.pdf import ToolboxPdfClient

CORE_SRC = Path(__file__).resolve().parents[1] / "src" / "acessilia_core"
PNG = b"\x89PNG\r\n\x1a\nformula-crop"
ARTIFACT = "sha256:" + "a" * 64


class _Box:
    left, top, right, bottom, coord_origin = 10.0, 20.0, 110.0, 70.0, "TOPLEFT"


class _Rendered:
    image = PNG
    clip = (10.0, 20.0, 110.0, 70.0)
    artifact_id = ARTIFACT
    applied = True
    no_op_reason = None


class _Recorder:
    """The render client, recording each call with the real client's defaults applied."""

    provider = "pymupdf-pdf"

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def render(self, *args, **kwargs):
        bound = inspect.signature(ToolboxPdfClient.render).bind(None, *args, **kwargs)
        bound.apply_defaults()
        arguments = dict(bound.arguments)
        del arguments["self"]
        self.calls.append(("ToolboxPdfClient.render", arguments))
        return _Rendered()

    async def close(self) -> None:
        pass


class _MathRecorder:
    """The math client, answering the three capabilities the math tools read."""

    provider = "pp-formulanet"
    transform_provider = "math-speech"
    recognize_v2_provider = "rapid-latex-ocr"

    async def recognize_v2_result(self, **_kwargs):
        return SimpleNamespace(candidates=())

    async def convert(self, _latex, *, direction):
        assert direction == "latex-to-mathml"
        return {"document": {"mathml": "<math/>", "latex": "x"}}

    async def verbalize(self, _latex, *, language):
        assert language == "pt-BR"
        return {"document": {"verbalized": "x ao quadrado"}}

    async def close(self) -> None:
        pass


@pytest.fixture
def no_sdk_deprecation():
    """Fail on any deprecation warning the SDK emits for its operations alias."""
    with warnings.catch_warnings():
        warnings.filterwarnings("error", r"acessilia_sdk\.", DeprecationWarning)
        yield


def test_the_core_crop_sends_the_raw_box(monkeypatch, tmp_path, no_sdk_deprecation) -> None:
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.7\n")
    recorder = _Recorder()
    monkeypatch.setattr(
        "acessilia_core.toolbox.toolbox_client.make_toolbox_client",
        lambda *_args, **_kwargs: recorder,
    )

    crop = toolbox_module._toolbox_formula_crop(source, 2, _Box(), toolbox=toolbox_config())

    assert recorder.calls == [
        (
            "ToolboxPdfClient.render",
            {
                "file_path": source,
                "artifact_id": None,
                "page_number": 2,
                "dpi": 200,
                "max_side": None,
                "clip": None,
                "clip_origin": "TOPLEFT",
                "shrink_to": None,
                "raw_clip": (10.0, 20.0, 110.0, 70.0),
                "raw_clip_origin": "TOPLEFT",
                "clip_min_side": 4.0,
                "clip_policy": "best_effort",
                "use_remote_cache": None,
            },
        )
    ]
    assert asdict(crop) == {
        "image": PNG,
        "page_number": 2,
        "clip": (10.0, 20.0, 110.0, 70.0),
        "reason": None,
        "artifact_id": ARTIFACT,
    }


def test_the_core_math_tools_emit_no_deprecation_warning(
    monkeypatch, no_sdk_deprecation
) -> None:
    monkeypatch.setattr(
        toolbox_math_tools, "make_toolbox_client", lambda *_args, **_kwargs: _MathRecorder()
    )

    assert toolbox_math_tools.toolbox_convert_latex("x", toolbox=toolbox_config()) == "<math/>"
    assert (
        toolbox_math_tools.toolbox_verbalize_latex("x", toolbox=toolbox_config())
        == "x ao quadrado"
    )
    found = toolbox_math_tools.toolbox_recognize_formula(b"png", toolbox=toolbox_config())
    assert found is not None and found.candidates == ()


def _imports(tree: ast.AST) -> set[str]:
    """Every module or name a file imports, wherever the import is."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


OPERATIONS = "acessilia_sdk.operations"
def test_the_core_takes_nothing_from_the_sdk_operations() -> None:
    modules = list(CORE_SRC.rglob("*.py"))
    assert CORE_SRC / "pipeline" / "toolbox.py" in modules

    offenders = [
        path.relative_to(CORE_SRC).as_posix()
        for path in modules
        if any(
            f"{name}.".startswith(f"{OPERATIONS}.")
            for name in _imports(ast.parse(path.read_text(encoding="utf-8")))
        )
    ]
    assert offenders == []
