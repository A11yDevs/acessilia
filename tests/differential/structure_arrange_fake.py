"""Make the differential Toolbox answer ``document.structure.arrange@1`` (#804).

Lives outside ``tests/differential/runner.py:HARNESS_FILES`` so the recorded
historical differential references keep their ``harness_sha256`` untouched, like
:mod:`tests.differential.table_normalize_fake`.

The Core used to route pages, order the elements and structure the slides in
process; the references were recorded against that algorithm, so the fake runs
the same one (:func:`structure_arrange_support.fake_structure_arrange`).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from acessilia_sdk.toolbox.errors import ToolboxInvalidInput
from tests.differential.fake_toolbox import FakeToolbox, _Unanswerable

#: The core's own test support lives in its suite (``libs/core/tests``), the
#: same import path ``build_cases.py`` prepares for ``pddl_support``.
CORE_TESTS = Path(__file__).resolve().parents[2] / "libs" / "core" / "tests"
if str(CORE_TESTS) not in sys.path:
    sys.path.insert(0, str(CORE_TESTS))


def _document_structure_arrange(
    self: FakeToolbox, form: dict[str, str], files: dict[str, bytes]
) -> dict[str, Any]:
    from structure_arrange_support import fake_structure_arrange

    if form.get("provider") not in (None, "", "docstruct-arrange"):
        raise _Unanswerable("unsupported structure-arrange provider")
    request = json.loads(self._input(form, files))
    try:
        return fake_structure_arrange(request)
    except (KeyError, TypeError, ToolboxInvalidInput) as exc:
        raise _Unanswerable(f"invalid structure-arrange request: {exc}") from exc


def install() -> None:
    """Attach the capability handler to the differential fake, once."""
    if "_document_structure_arrange" not in vars(FakeToolbox):
        FakeToolbox._document_structure_arrange = _document_structure_arrange  # type: ignore[attr-defined]


__all__ = ["install"]
