"""No import cycle among the core's modules (libs/core/src/acessilia_core).

CodeQL found one between ``export/pandoc_exporter`` and the HTML renderer the
core then had (code scanning #291, #292): the renderer
imported a msgid from the exporter, which imported the renderer inside a
function. It ran only because one side was lazy, so this scan counts imports
inside functions too, and ``from package import submodule`` as an import of
the submodule.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "libs" / "core" / "src" / "acessilia_core"


def _module_name(path: Path, root: Path) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _package_parts(name: str, path: Path) -> tuple[str, ...]:
    """Package components against which relative imports in ``path`` resolve."""
    if not name:
        return ()
    parts = name.split(".")
    if path.name == "__init__.py":
        return tuple(parts)
    return tuple(parts[:-1])


def _resolve_import_from(
    node: ast.ImportFrom, package_parts: tuple[str, ...]
) -> str | None:
    """Resolve an absolute or relative ``from ... import`` base module name."""
    if not node.level:
        return node.module
    if node.level > len(package_parts):
        return None
    base_parts = package_parts[: len(package_parts) - (node.level - 1)]
    base = ".".join(base_parts)
    return f"{base}.{node.module}" if node.module else base


def import_graph(package: Path, root: Path) -> dict[str, set[str]]:
    """Each module of ``package`` -> the modules of ``package`` it imports, at any depth.

    Resolves both absolute and relative ``import``/``from ... import``
    statements at any AST depth (including lazy imports inside functions and
    statically written conditional branches). Dynamic imports such as
    ``importlib.import_module()``, ``__import__()``, or runtime-computed module
    names are outside the AST scan and remain invisible to this graph.
    """
    paths = {_module_name(path, root): path for path in package.rglob("*.py")}
    prefix = _module_name(package / "__init__.py", root)
    graph: dict[str, set[str]] = {}
    for name, path in paths.items():
        package_parts = _package_parts(name, path)
        imported: set[str] = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                target = _resolve_import_from(node, package_parts)
                if target:
                    imported.add(target)
                    imported |= {
                        f"{target}.{alias.name}"
                        for alias in node.names
                        if alias.name != "*"
                    }
        graph[name] = {
            module for module in imported
            if module in paths and module != name and module.startswith(prefix)
        }
    return graph


def cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    """Every cycle of ``graph``, each starting at its smallest module, sorted."""
    found: set[tuple[str, ...]] = set()

    def walk(node: str, stack: list[str]) -> None:
        for nxt in graph.get(node, ()):
            if nxt in stack:
                cycle = stack[stack.index(nxt):]
                start = cycle.index(min(cycle))
                found.add(tuple(cycle[start:] + cycle[:start]))
            elif nxt not in seen:
                seen.add(nxt)
                walk(nxt, [*stack, nxt])

    for module in graph:
        seen = {module}
        walk(module, [module])
    return [list(cycle) for cycle in sorted(found)]


#: The package's source root: module names are ``acessilia_core.*`` from here.
SOURCE_ROOT = CORE.parent


def test_the_scan_sees_the_core_imports() -> None:
    """A graph without edges would pass the cycle check on nothing: after the
    move to libs/core, names computed from the repository root matched no
    import (review of #572)."""
    graph = import_graph(CORE, SOURCE_ROOT)

    assert "acessilia_core.pipeline.orchestrator" in graph
    assert sum(len(edges) for edges in graph.values()) > 300
    assert "acessilia_core.ports" in graph["acessilia_core.pipeline.orchestrator"]


def test_the_core_has_no_import_cycle() -> None:
    """The static graph sees explicit absolute and relative imports, at any depth.

    It does not model the implicit ``pkg.sub -> pkg`` edge created by package
    initialization. That edge is too coarse for the static graph: a package
    may safely re-export a submodule that imports a sibling, and the resulting
    ``pkg -> sub -> pkg`` edge is not a failure. The package-initialization
    path is therefore checked by importing every module in a clean
    interpreter (:func:`test_every_core_module_imports_in_a_clean_interpreter`),
    which observes module-first and package-first order. Lazy cycles remain
    covered here, while dynamic imports (``importlib.import_module``,
    ``__import__``) remain outside the static AST scan.
    """
    found = cycles(import_graph(CORE, SOURCE_ROOT))
    assert not found, "import cycles in libs/core/src/acessilia_core:\n" + "\n".join(
        " -> ".join([*cycle, cycle[0]]) for cycle in found
    )


def test_the_scan_sees_a_lazy_cycle_through_a_package(tmp_path: Path) -> None:
    """A cycle like the one CodeQL found: one import is lazy, one goes through the package."""
    package = tmp_path / "pkg"
    (package / "sub").mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "sub" / "__init__.py").write_text("")
    (package / "exporter.py").write_text(
        "TITLE = 'x'\n\ndef export():\n    from pkg.sub import renderer\n    return renderer\n"
    )
    (package / "sub" / "renderer.py").write_text("from pkg.exporter import TITLE\n")

    assert cycles(import_graph(package, tmp_path)) == [["pkg.exporter", "pkg.sub.renderer"]]


def test_the_scan_sees_a_cycle_through_a_relative_import(tmp_path: Path) -> None:
    """The #1060 shape: the same cycle as
    :func:`test_the_scan_sees_a_lazy_cycle_through_a_package`, but written with
    relative imports (``from .sub import renderer`` and ``from ..exporter
    import TITLE``).
    """
    package = tmp_path / "pkg"
    (package / "sub").mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (package / "exporter.py").write_text(
        "from .sub import renderer\nTITLE = renderer\n", encoding="utf-8"
    )
    (package / "sub" / "renderer.py").write_text(
        "from ..exporter import TITLE\n", encoding="utf-8"
    )

    assert cycles(import_graph(package, tmp_path)) == [["pkg.exporter", "pkg.sub.renderer"]]


def test_the_scan_resolves_a_bare_relative_submodule_import(tmp_path: Path) -> None:
    """``from . import submodule`` (``node.module is None``) must resolve
    against the importing module's own package, including from the
    package's own ``__init__``: the case the issue names explicitly."""
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("from . import sibling\n", encoding="utf-8")
    (package / "sibling.py").write_text("VALUE = 1\n", encoding="utf-8")

    graph = import_graph(package, tmp_path)
    assert "pkg.sibling" in graph["pkg"]


def test_the_scan_resolves_nested_package_init_and_sibling_relative_imports(
    tmp_path: Path,
) -> None:
    """Nested ``__init__`` modules resolve ``from .`` inside their own package
    and ``from ..`` against the parent package, while regular modules resolve
    ``from .`` against their enclosing package and ``from ..pkg import name``
    across sibling subpackages."""
    package = tmp_path / "pkg"
    (package / "sub").mkdir(parents=True)
    (package / "other").mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "top.py").write_text("VALUE = 1\n", encoding="utf-8")
    (package / "sub" / "__init__.py").write_text(
        "from . import leaf\nfrom .. import top\n", encoding="utf-8"
    )
    (package / "sub" / "leaf.py").write_text(
        "from . import peer\nfrom ..other import helper\n", encoding="utf-8"
    )
    (package / "sub" / "peer.py").write_text("VALUE = 2\n", encoding="utf-8")
    (package / "other" / "__init__.py").write_text("", encoding="utf-8")
    (package / "other" / "helper.py").write_text("VALUE = 3\n", encoding="utf-8")

    graph = import_graph(package, tmp_path)
    assert "pkg.sub.leaf" in graph["pkg.sub"]
    assert "pkg.top" in graph["pkg.sub"]
    assert "pkg.sub" not in graph["pkg.sub"]
    assert "pkg.sub.peer" in graph["pkg.sub.leaf"]
    assert "pkg.other.helper" in graph["pkg.sub.leaf"]


def test_the_scan_sees_a_lazy_relative_cycle_with_package_init(tmp_path: Path) -> None:
    """A cycle between a package ``__init__`` (``from . import worker``) and a
    lazy relative import back to a package symbol (``from . import SHARED``) is
    detected statically."""
    package = tmp_path / "pkg"
    (package / "sub").mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "sub" / "__init__.py").write_text(
        "SHARED = 1\nfrom . import worker\n", encoding="utf-8"
    )
    (package / "sub" / "worker.py").write_text(
        "def run():\n    from . import SHARED\n    return SHARED\n", encoding="utf-8"
    )

    assert cycles(import_graph(package, tmp_path)) == [["pkg.sub", "pkg.sub.worker"]]


def test_the_scan_ignores_relative_imports_beyond_the_top_level_package(
    tmp_path: Path,
) -> None:
    """An invalid relative import that climbs past the top-level package does
    not crash or wrap around via negative slicing to produce spurious edges."""
    package = tmp_path / "pkg"
    (package / "sub").mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "top.py").write_text("VALUE = 1\n", encoding="utf-8")
    (package / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (package / "sub" / "leaf.py").write_text(
        "from ... import top\nfrom .... import top\n", encoding="utf-8"
    )

    graph = import_graph(package, tmp_path)
    assert graph["pkg.sub.leaf"] == set()


def _module_names(package: Path, root: Path) -> list[str]:
    return sorted({_module_name(path, root) for path in package.rglob("*.py")})


def _import_error(module_name: str, *, cwd: Path, extra_path: Path) -> str | None:
    """Import one module in a clean interpreter; return the failure, if any."""
    env = os.environ.copy()
    pythonpath = [str(extra_path)]
    if env.get("PYTHONPATH"):
        pythonpath.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(pythonpath)
    try:
        completed = subprocess.run(
            [sys.executable, "-c", f"import {module_name}"],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"{module_name}: timed out after 60 s"
    if completed.returncode == 0:
        return None
    output = "\n".join(
        stream.strip() for stream in (completed.stderr, completed.stdout) if stream.strip()
    )
    return f"exit code {completed.returncode}: {output or 'no subprocess output'}"


def test_every_core_module_imports_in_a_clean_interpreter() -> None:
    """Every importable core module is imported in its own interpreter.

    This observes module-first and package-first initialization, including
    implicit ``pkg.sub -> pkg/__init__`` edges the static graph does not add.
    It is a dynamic observation, not an exhaustive proof: conditional,
    environment-dependent, lazy, or dynamic imports not executed at module
    import time can escape the sweep, and dynamic imports
    (``importlib.import_module``, ``__import__``) remain outside the static
    AST graph.
    """
    source = ROOT / "libs" / "core" / "src"

    def check(module_name: str) -> tuple[str, str | None]:
        return module_name, _import_error(module_name, cwd=ROOT, extra_path=source)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(check, _module_names(CORE, SOURCE_ROOT)))

    failures = [f"{name} fails to import:\n{error}" for name, error in results if error is not None]
    assert not failures, "\n\n".join(failures)


def test_the_module_first_sweep_sees_the_order_dependent_cycle(tmp_path: Path) -> None:
    """The #928 shape: packages import, the static graph is acyclic, but a leaf
    module imported first sees a partially initialized sibling."""
    package = tmp_path / "pkg"
    pipeline = package / "pipeline"
    pipeline.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "formula_tools.py").write_text(
        "from pkg.pipeline._deprecations import helper\nlabel = helper\n",
        encoding="utf-8",
    )
    (pipeline / "__init__.py").write_text(
        "from pkg.pipeline.canonical_builder import build\n", encoding="utf-8"
    )
    (pipeline / "_deprecations.py").write_text("helper = 1\n", encoding="utf-8")
    (pipeline / "canonical_builder.py").write_text(
        "from pkg.formula_tools import label\nbuild = label\n", encoding="utf-8"
    )

    assert cycles(import_graph(package, tmp_path)) == []
    names = _module_names(package, tmp_path)
    assert "pkg.formula_tools" in names

    errors = {name: _import_error(name, cwd=tmp_path, extra_path=tmp_path) for name in names}
    assert errors["pkg"] is None
    assert errors["pkg.pipeline"] is None
    assert errors["pkg.formula_tools"] is not None
    assert "partially initialized" in errors["pkg.formula_tools"]


def test_the_sweep_sees_a_sibling_module_first_cycle(tmp_path: Path) -> None:
    """A package init imports a sibling module that imports a submodule of the
    package, while all packages import successfully first."""
    package = tmp_path / "pkg"
    pipeline = package / "pipeline"
    pipeline.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "consumer.py").write_text(
        "from pkg.pipeline.helper import helper\nlabel = helper\n", encoding="utf-8"
    )
    (pipeline / "__init__.py").write_text(
        "from pkg.consumer import label\n", encoding="utf-8"
    )
    (pipeline / "helper.py").write_text("helper = 1\n", encoding="utf-8")

    assert cycles(import_graph(package, tmp_path)) == []
    names = _module_names(package, tmp_path)
    errors = {name: _import_error(name, cwd=tmp_path, extra_path=tmp_path) for name in names}
    assert errors["pkg"] is None
    assert errors["pkg.pipeline"] is None
    assert errors["pkg.pipeline.helper"] is None
    assert errors["pkg.consumer"] is not None
    assert "partially initialized" in errors["pkg.consumer"]


def test_a_silent_nonzero_exit_is_a_failure(tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("raise SystemExit(1)\n", encoding="utf-8")

    error = _import_error("pkg", cwd=tmp_path, extra_path=tmp_path)
    assert error is not None
    assert "exit code 1" in error
    assert "no subprocess output" in error


def test_the_import_sweep_accepts_a_safe_sibling_reexport(tmp_path: Path) -> None:
    """A package init imports a submodule that imports a sibling; the explicit
    graph is acyclic and the dynamic import succeeds."""
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("from pkg.sub import value\n", encoding="utf-8")
    (package / "sub.py").write_text("from pkg.other import VALUE\nvalue = VALUE\n", encoding="utf-8")
    (package / "other.py").write_text("VALUE = 1\n", encoding="utf-8")

    assert cycles(import_graph(package, tmp_path)) == []
    assert _import_error("pkg", cwd=tmp_path, extra_path=tmp_path) is None
