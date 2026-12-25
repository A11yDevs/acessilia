"""Fixtures shared by the core library tests."""

from __future__ import annotations

import asyncio
import contextvars
import math
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

import pytest
from canonical_export_support import CanonicalExportRecorder, canonical_export  # noqa: F401 - a fixture
from canonical_prepare_support import canonical_prepare  # noqa: F401 - a fixture
from fusion_candidate_support import fusion_candidate  # noqa: F401 - a fixture (#804)
from fusion_compare_support import fusion_compare  # noqa: F401 - a fixture (#1130)
from reading_support import toolbox  # noqa: F401 - a fixture (#934 PR 3c-2)
from structure_arrange_support import StructureArrangeRecorder, structure_arrange  # noqa: F401 - a fixture (#804)
from structure_repair_support import structure_repair  # noqa: F401 - a fixture (#1119)
from table_normalize_support import TableNormalizeRecorder, table_normalize  # noqa: F401 - a fixture (#1135)
from visual_context_support import VisualContextRecorder, visual_context  # noqa: F401 - a fixture (#1135)

from acessilia_core.agents.model_calls import (
    ModelCallRunner,
    ModelCallTimeout,
    model_call_scope,
)

T = TypeVar("T")


class TestModelCallRunner(ModelCallRunner):
    """Simple test runner executing model calls in a thread pool."""

    def __init__(self, workers: int = 4) -> None:
        self._pool = ThreadPoolExecutor(max_workers=workers)

    async def run(self, call: Callable[[], T], *, timeout: float, label: str) -> T:
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("A model call requires a finite nonnegative timeout")
        loop = asyncio.get_running_loop()
        # Match the service runner: the worker sees the caller's context, so
        # request-scoped values such as the locale survive the thread hop.
        future = loop.run_in_executor(self._pool, contextvars.copy_context().run, call)
        try:
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError as exc:
            raise ModelCallTimeout(f"{label} timed out") from exc

    def close(self, wait: bool = True) -> None:
        self._pool.shutdown(wait=wait)


@pytest.fixture(autouse=True)
def model_calls() -> Iterator[TestModelCallRunner]:
    """Ensure a model call runner is in scope for any test exercising agents."""
    runner = TestModelCallRunner(workers=4)
    try:
        with model_call_scope(runner):
            yield runner
    finally:
        runner.close(wait=True)


@pytest.fixture(scope="session", autouse=True)
def _canonical_export_is_answered():
    """TXT and HTML exports answer with the docstruct stand-in.

    The Core asks the Toolbox for both, so a test about what a document delivers
    needs an answer; the stand-in reruns the functions the Core used to call.
    """
    with pytest.MonkeyPatch.context() as patch:
        CanonicalExportRecorder().install(patch)
        yield


@pytest.fixture(scope="session", autouse=True)
def _the_document_assembly_is_answered():
    """``document.canonical.prepare@1`` answers with the core suite's stand-in."""
    from canonical_prepare_support import CanonicalPrepareRecorder

    with pytest.MonkeyPatch.context() as patch:
        CanonicalPrepareRecorder().install(patch)
        yield


@pytest.fixture(scope="session", autouse=True)
def _docstruct_capabilities_are_answered():
    """The structure arrangement (#804) and the two C-10 capabilities (#1135)
    answer with their docstruct stand-ins.

    The picture and table methods ask the Toolbox for the visual-text and table
    decisions the Core used to compute in process, so every core test that runs
    them needs an answer. The stand-ins rerun the same docstruct functions, so
    the existing tests still assert today's behaviour; a test that needs a
    failure or wants to inspect the wire asks for ``visual_context`` or
    ``table_normalize`` explicitly, which replaces this answer.

    Session-scoped on purpose: a module-scoped fixture is set up before a
    function-scoped one, and a test that runs the whole stage from one would
    otherwise meet the unpatched client.
    """
    with pytest.MonkeyPatch.context() as patch:
        VisualContextRecorder().install(patch)
        TableNormalizeRecorder().install(patch)
        StructureArrangeRecorder().install(patch)
        yield


@pytest.fixture(scope="session", autouse=True)
def _inline_math_capability_is_answered():
    """``document.math.mark_inline@1`` answers with its docstruct stand-in.

    Since #1132 the prose and table inline math steps ask the Toolbox for the
    detection and the splice the Core used to compute in process, so every
    test that runs them needs an answer. The stand-in reruns the same docstruct
    functions over the wire request, with no text layer: a test that wants
    marks installs ``InlineMathRecorder`` with its spans, and one that wants a
    failure sets its ``error``; both replace this answer.
    """
    from inline_math_support import InlineMathRecorder

    with pytest.MonkeyPatch.context() as patch:
        InlineMathRecorder().install(patch)
        yield


@pytest.fixture(autouse=True)
def _locales_start_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts from unconfigured locales."""
    from acessilia_core import i18n

    monkeypatch.setattr(i18n, "_SERVER_LOCALE", None)
    monkeypatch.setattr(i18n, "_ACTIVE_LOCALES", None)
