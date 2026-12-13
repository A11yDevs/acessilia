"""SDK-02 (#639, G04): the client surface reaches no operational document composition.

``acessilia_sdk.operations`` (formula, fusion, page_judge) and the ``cli``
commands that run them are *transitional*: Core #804 owns migrating or retiring
their consumers, #639 owns removing them from the distribution afterwards. Until
then this test pins the inventory so the surface cannot grow, and proves the
durable client surface (what a Core consumer imports to talk to the Toolbox)
does not reach them, directly or indirectly.
"""

from __future__ import annotations

import ast
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

#: Transitional modules that still compose operations locally (tracked by #804).
TRANSITIONAL_OPERATIONAL = {
    "acessilia_sdk/operations/formula.py",
    "acessilia_sdk/operations/fusion.py",
    "acessilia_sdk/operations/page_judge.py",
}
#: The only module that may import ``acessilia_sdk.operations`` besides the
#: operations package itself: the transitional command line.
OPERATIONS_CONSUMERS = {"acessilia_sdk/cli.py"}
#: The only modules that may import Docstruct *algorithms* (``docstruct.fusion``):
#: none since the fusion operation became an alias over the candidate (#1136).
DOCSTRUCT_ALGORITHM_USERS: set[str] = set()
#: Docstruct contract/vocabulary dependencies the transport bindings keep.
DOCSTRUCT_CONTRACT_USERS = {"acessilia_sdk/toolbox/results/layout.py"}


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module)
    return names


def _rel(path: Path) -> str:
    return path.relative_to(SRC).as_posix()


def test_operational_modules_are_exactly_the_transitional_inventory() -> None:
    present = {_rel(p) for p in (SRC / "acessilia_sdk" / "operations").glob("*.py") if p.name != "__init__.py"}
    assert present == TRANSITIONAL_OPERATIONAL


def test_only_the_transitional_cli_consumes_operations() -> None:
    consumers = {
        _rel(path)
        for path in SRC.rglob("*.py")
        if "/operations/" not in path.as_posix()
        and any(name.startswith("acessilia_sdk.operations") for name in _imports(path))
    }
    assert consumers == OPERATIONS_CONSUMERS


def test_docstruct_algorithms_and_contract_imports_are_inventoried() -> None:
    algorithms, contracts = set(), set()
    for path in SRC.rglob("*.py"):
        for name in _imports(path):
            if name == "docstruct" or name.startswith("docstruct."):
                (algorithms if name.startswith("docstruct.fusion") else contracts).add(_rel(path))
    assert algorithms == DOCSTRUCT_ALGORITHM_USERS
    # The bindings are the retained contract users.
    assert contracts - DOCSTRUCT_ALGORITHM_USERS == DOCSTRUCT_CONTRACT_USERS


_PROBE = """
import sys
sys.path.insert(0, {src!r})
import acessilia_sdk.toolbox, acessilia_sdk.toolbox.clients
from acessilia_sdk.toolbox.clients import ToolboxDurableClient
loaded = sorted(
    name for name in sys.modules
    if name.startswith(("acessilia_sdk.operations", "acessilia_sdk.cli", "docstruct.fusion"))
)
print("\\n".join(loaded))
sys.exit(1 if loaded else 0)
"""


def test_the_client_surface_reaches_no_operational_composition() -> None:
    result = subprocess.run(
        [sys.executable, "-I", "-c", _PROBE.format(src=str(SRC))],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_no_console_script_exposes_the_transitional_commands() -> None:
    """Entry points of the installed distribution are inventoried, not implied.

    The distribution declares no console script; the only route to the
    transitional commands is ``python -m acessilia_sdk`` (``__main__``), whose
    consumers #804 migrates before this alias is retired.
    """
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert "scripts" not in project and "gui-scripts" not in project
    assert "entry-points" not in project
    main = _imports(SRC / "acessilia_sdk" / "__main__.py")
    assert "acessilia_sdk.cli" in main
