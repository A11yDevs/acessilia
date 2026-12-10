"""Make the differential Toolbox answer ``document.structure.repair@1`` (#1119).

Lives outside ``tests/differential/runner.py:HARNESS_FILES`` so the recorded
historical differential references keep their ``harness_sha256`` untouched --
the same reason :mod:`tests.differential.math_v2_fake` exists (#1112) and
:class:`~tests.differential.profiles.CatalogueToolbox` is a subclass.

Why the fake has to answer it at all: since #1119 the Core no longer computes
XY-cut reading order, verse chunks, marginal line numbers, the tail join or the
heading hierarchy locally, so every differential case asks the Toolbox for
them. The Toolbox's ``docstruct-structure`` provider is the very ``docstruct``
code the Core used to run in process, so the fake runs it too
(:func:`structure_repair_support.fake_structure_repair`, shared with the
Core's own capability tests) rather than replaying per-case answers: the
references were recorded against that algorithm, and a run must still reach the
same needs, plan and text.

The handler is attached to :class:`~tests.differential.fake_toolbox.FakeToolbox`
as a method, not swapped in as a subclass, so the fakes every suite builds
(the base one, ``MathV2FakeToolbox``, ``CatalogueToolbox``) all inherit it.
Only the current tree can call the capability; a historical tree computes all
of it locally, which is why the recorded references need nothing from here.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from tests.differential.fake_toolbox import FakeToolbox, _Unanswerable

#: The core's own test support lives in its suite (``libs/core/tests``), the
#: same import path ``build_cases.py`` prepares for ``pddl_support``.
CORE_TESTS = Path(__file__).resolve().parents[2] / "libs" / "core" / "tests"
if str(CORE_TESTS) not in sys.path:
    sys.path.insert(0, str(CORE_TESTS))


def _structure_repair(request: dict[str, Any]) -> dict[str, Any]:
    """One ``structure-repair@1`` payload, computed by the shared stand-in."""
    from structure_repair_support import fake_structure_repair

    try:
        return fake_structure_repair(request)
    except (KeyError, ValueError) as exc:
        raise _Unanswerable(f"invalid structure-repair request: {exc}") from exc


def _document_structure_repair(
    self: FakeToolbox, form: dict[str, str], files: dict[str, bytes]
) -> dict[str, Any]:
    if form.get("provider") not in (None, "", "docstruct-structure"):
        raise _Unanswerable("unsupported structure-repair provider")
    request = json.loads(self._input(form, files))
    if not isinstance(request, dict) or request.get("contract") != "structure-repair@1":
        raise _Unanswerable("unsupported structure-repair contract")
    return _structure_repair(request)


def install() -> None:
    """Attach the capability handler to the differential fake, once."""
    if "_document_structure_repair" not in vars(FakeToolbox):
        FakeToolbox._document_structure_repair = _document_structure_repair  # type: ignore[attr-defined]


__all__ = ["install"]
