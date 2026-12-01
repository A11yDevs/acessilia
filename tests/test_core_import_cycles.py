"""No import cycle among the core's modules (libs/core/src/acessilia_core).

CodeQL found one between ``export/pandoc_exporter`` and
``export/renderers/html_renderer`` (code scanning #291, #292): the renderer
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


def import_graph(package: Path, root: Path) -> dict[str, set[str]]:
    """Each module of ``package`` -> the modules of ``package`` it imports, at any depth."""
    paths = {_module_name(path, root): path for path in package.rglob("*.py")}
    prefix = _module_name(package / "__init__.py", root)
    graph: dict[str, set[str]] = {}
    for name, path in paths.items():
        imported: set[str] = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                imported.add(node.module)
                imported |= {f"{node.module}.{alias.name}" for alias in node.names}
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
    """The static graph sees explicit imports, at any depth.

    It does not model the implicit ``pkg.sub -> pkg`` edge created by package
    initialization. That edge is too coarse for the static graph: a package
    may safely re-export a submodule that imports a sibling, and the resulting
    ``pkg -> sub -> pkg`` edge is not a failure. The package-initialization
    path is therefore checked by importing every package in a clean
    interpreter (:func:`test_every_core_package_imports_in_a_clean_interpreter`).
    Lazy cycles remain covered here.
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


def _package_names() -> list[str]:
    return sorted(
        {
            _module_name(path, SOURCE_ROOT)
            for path in CORE.rglob("__init__.py")
        }
    )


def _import_error(package_name: str, *, cwd: Path, extra_path: Path) -> str | None:
    """Import one package in a clean interpreter; return the error, if any."""
    env = os.environ.copy()
    pythonpath = [str(extra_path)]
    if env.get("PYTHONPATH"):
        pythonpath.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(pythonpath)
    completed = subprocess.run(
        [sys.executable, "-c", f"import {package_name}"],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return None if completed.returncode == 0 else (completed.stderr or completed.stdout)


def test_every_core_package_imports_in_a_clean_interpreter() -> None:
    """Package initialization is an import edge the static graph does not add.

    Importing each package from a fresh interpreter observes the real edge:
    ``pkg.sub -> pkg/__init__``. The current safe re-exports pass; a future
    eager cycle through ``pkg/__init__`` fails here (#928, #1036).
    """
    source = ROOT / "libs" / "core" / "src"

    def check(package_name: str) -> tuple[str, str | None]:
        return package_name, _import_error(package_name, cwd=ROOT, extra_path=source)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(check, _package_names()))

    failures = [f"{name} fails to import:\n{error}" for name, error in results if error]
    assert not failures, "\n\n".join(failures)


def test_the_import_sweep_sees_a_package_initialization_cycle(tmp_path: Path) -> None:
    """The package init imports a submodule that reads a name not yet defined."""
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text(
        "from pkg.sub import value\nVALUE = 1\n", encoding="utf-8"
    )
    (package / "sub.py").write_text(
        "from pkg import VALUE\nvalue = VALUE\n", encoding="utf-8"
    )

    error = _import_error("pkg", cwd=tmp_path, extra_path=tmp_path)
    assert error is not None
    assert "partially initialized" in error


def test_the_import_sweep_accepts_a_safe_reexport(tmp_path: Path) -> None:
    """A package init importing a submodule that does not import the package is safe."""
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("from pkg.sub import value\n", encoding="utf-8")
    (package / "sub.py").write_text("value = 1\n", encoding="utf-8")

    assert _import_error("pkg", cwd=tmp_path, extra_path=tmp_path) is None
