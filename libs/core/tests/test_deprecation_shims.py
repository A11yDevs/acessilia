"""The deprecated-attribute shim of ``formula_tools``."""

from __future__ import annotations

import inspect
import subprocess
import sys
import warnings

import pytest

from acessilia_core import formula_tools


def test_unknown_attributes_are_attribute_errors() -> None:
    with pytest.raises(AttributeError, match="has no attribute 'missing'"):
        getattr(formula_tools, "missing")


def test_formula_tools_replacements_cover_every_deprecated_name() -> None:
    assert set(formula_tools._REPLACEMENTS) == set(formula_tools._DEPRECATED)


def test_a_mapping_missing_a_replacement_fails_clearly() -> None:
    from acessilia_core._deprecations import _deprecated_attribute

    with pytest.raises(RuntimeError, match="has no replacement text"):
        _deprecated_attribute("example.module", "gone", {}, {"gone": object()})


def test_deprecation_warning_points_to_the_caller() -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        line = inspect.currentframe().f_lineno + 1
        getattr(formula_tools, "normalize_latex")

    assert len(caught) == 1
    assert caught[0].filename == __file__
    assert caught[0].lineno == line


#: Consumers of the shared shim under ``pipeline/``, plus the package itself.
#: ``canonical_builder`` and ``handlers.formula`` are the two modules that
#: import ``formula_tools`` back. Importing any of them executes ``pipeline/__init__``.
_PIPELINE_CONSUMERS = (
    "acessilia_core.pipeline",
    "acessilia_core.pipeline.canonical_builder",
    "acessilia_core.pipeline.handlers.formula",
)


def _run_python(code: str) -> None:
    """Run ``code`` in a clean interpreter, surfacing the child's traceback on failure.

    The core suite has no ``pytest-timeout``; the timeout keeps a stalled import
    from holding the job, and ``capture_output`` keeps the traceback of a broken
    import in the assertion instead of only in CI logs.
    """
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout


@pytest.mark.parametrize(
    "consumer",
    _PIPELINE_CONSUMERS,
    ids=["pipeline", "canonical_builder", "handlers.formula"],
)
@pytest.mark.parametrize(
    "formula_tools_first",
    [True, False],
    ids=["formula-tools-first", "pipeline-first"],
)
def test_the_shim_imports_in_either_order(
    consumer: str, formula_tools_first: bool
) -> None:
    """A future ``pipeline/__init__`` import cannot turn the shim into a cycle.

    Importing any ``pipeline`` submodule executes ``pipeline/__init__``, so the
    two orders cover both halves of the eager cycle. This subprocess is
    complementary to ``tests/test_core_import_cycles.py``: the static graph does
    not model the implicit ``pkg.sub -> pkg`` edge created by package
    initialization, so it stays green when this edge breaks. Lazy cycles remain
    the static test's responsibility.
    """
    modules = (
        ("acessilia_core.formula_tools", consumer)
        if formula_tools_first
        else (consumer, "acessilia_core.formula_tools")
    )
    _run_python("\n".join(f"import {module}" for module in modules))


def test_formula_tools_does_not_initialize_the_pipeline() -> None:
    """The shim is neutral: importing ``formula_tools`` must not load ``pipeline``.

    This is the regression guard for #928. A reintroduced
    ``formula_tools -> pipeline._deprecations`` edge loads the package and can
    pass both import orders above, because ``pipeline/__init__`` does not import
    ``canonical_builder`` today.
    """
    _run_python(
        "import sys\n"
        "import acessilia_core.formula_tools\n"
        "pipeline = [\n"
        "    name\n"
        "    for name in sys.modules\n"
        "    if name == 'acessilia_core.pipeline'\n"
        "    or name.startswith('acessilia_core.pipeline.')\n"
        "]\n"
        "assert not pipeline, pipeline\n"
    )
