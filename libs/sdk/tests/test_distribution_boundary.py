"""SDK-02 (#639, G04): the SDK composes no document operation.

The transitional ``acessilia_sdk.operations`` (formula, fusion, page_judge) and
the ``cli`` commands that ran them are gone. These tests keep the package from
growing them back, in the source tree and in the wheel a consumer installs.
"""

from __future__ import annotations

import ast
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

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


def _operational(names: set[str]) -> set[str]:
    return {name for name in names if f"{name}.".startswith("acessilia_sdk.operations.")}


def test_no_operational_composition_is_left_in_the_sources() -> None:
    # Source files only: a clone that ran an older version keeps ``__pycache__``.
    package = SRC / "acessilia_sdk"
    assert not [*package.glob("operations*.py"), *package.glob("operations/**/*.py")]
    assert {_rel(path) for path in SRC.rglob("*.py") if _operational(_imports(path))} == set()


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


_INSTALLED_PROBE = """
import contextlib, importlib, io, pkgutil, sys
import acessilia_sdk
from acessilia_sdk.cli import main

names = {m.name for m in pkgutil.walk_packages(acessilia_sdk.__path__, "acessilia_sdk.")}
for name in sorted(names - {"acessilia_sdk.__main__"}):
    importlib.import_module(name)
found = sorted(
    name for name in names | set(sys.modules)
    if name.startswith(("acessilia_sdk.operations", "docstruct.fusion"))
)
print("operational:", found)
for command in ("formula", "judge"):
    with contextlib.redirect_stderr(io.StringIO()):
        print(command, main([command, "--file", "doc.pdf", "--page", "1"]))
"""


def test_the_installed_distribution_composes_nothing(tmp_path) -> None:
    """The package as installed, not this checkout: isolated from the working
    directory and ``PYTHONPATH``. The "SDK alone" CI job installs the wheel."""
    result = subprocess.run(
        [sys.executable, "-I", "-c", _INSTALLED_PROBE],
        capture_output=True, text=True, check=False, cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["operational: []", "formula 3", "judge 3"]


def test_no_console_script_is_declared() -> None:
    """The only entry point of the distribution is ``python -m acessilia_sdk``."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert "scripts" not in project and "gui-scripts" not in project
    assert "entry-points" not in project
