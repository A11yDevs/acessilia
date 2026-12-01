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
    initialization, so an eager cycle that runs through ``pkg/__init__`` stays
    invisible here; ``libs/core/tests/test_deprecation_shims.py`` runs those
    import orders in subprocesses (#928). Lazy cycles remain covered here.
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
