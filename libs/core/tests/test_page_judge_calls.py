"""The core judges a page with the atomic clients (#1136).

``pdf.render`` and ``document.adjudicate.page``, one call each. The expected
calls are those of the SDK's former page judge composition, recorded before it
was removed (#639).
"""

from __future__ import annotations

import inspect
import warnings

from core_config_support import toolbox_config

from acessilia_core.pipeline import judge
from acessilia_sdk.toolbox.clients import ToolboxAdjudicateClient
from acessilia_sdk.toolbox.clients.pdf import ToolboxPdfClient

PNG = b"\x89PNG\r\n\x1a\njudged-page"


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


def test_the_core_renders_the_page_then_asks_the_judge(monkeypatch, tmp_path) -> None:
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    recorder = _Recorder()
    monkeypatch.setattr(
        "acessilia_core.toolbox.toolbox_client.make_toolbox_client",
        lambda *_args, **_overrides: recorder,
    )

    image = judge._render_page_png(source, 2, toolbox=toolbox_config())
    document = judge._judge_page(image, "A", "B", toolbox=toolbox_config())

    assert recorder.calls == [
        (
            "ToolboxPdfClient.render",
            {
                "file_path": source,
                "artifact_id": None,
                "page_number": 2,
                "dpi": 144,
                "max_side": 1600,
                "clip": None,
                "clip_origin": "TOPLEFT",
                "shrink_to": None,
                "raw_clip": None,
                "raw_clip_origin": "TOPLEFT",
                "clip_min_side": None,
                "clip_policy": None,
                "use_remote_cache": None,
            },
        ),
        (
            "ToolboxAdjudicateClient.judge_page",
            {
                "candidate_a": "A",
                "candidate_b": "B",
                "artifact_id": None,
                "prompt": "base",
                "use_remote_cache": None,
                "sent": ("page.png", PNG),
            },
        ),
    ]
    assert (image, document) == (PNG, {"pB": 0.3})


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


