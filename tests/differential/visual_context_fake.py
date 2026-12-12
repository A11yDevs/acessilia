"""Make the differential Toolbox answer ``document.visual.context@1`` (#1135).

Lives outside ``tests/differential/runner.py:HARNESS_FILES`` so the recorded
historical differential references keep their ``harness_sha256`` untouched --
the same reason :mod:`tests.differential.structure_repair_fake` and
:mod:`tests.differential.fusion_compare_fake` exist (#1112, #1119).

Why the fake has to answer it at all: since #1135 the Core no longer computes
the visual-text ownership, the picture context or the deduplicated description
locally; every differential case asks the Toolbox for them. The capability's
``docstruct-visual`` provider is the very ``docstruct`` code the Core used to
run in process, so the fake runs it too
(:func:`visual_context_support.fake_visual_context`, shared with the Core's own
capability tests) rather than replaying per-case answers: the references were
recorded against that algorithm, and a run must still reach the same ownership,
context and description.

The handler is attached to :class:`~tests.differential.fake_toolbox.FakeToolbox`
as a method, not swapped in as a subclass, so the fakes every suite builds all
inherit it. Only the current tree can call the capability; a historical tree
computes all of it locally, which is why the recorded references need nothing
from here.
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


def _visual_context(request: dict[str, Any]) -> dict[str, Any]:
    """One ``visual-context@1`` payload, computed by the shared stand-in."""
    from visual_context_support import fake_visual_context

    try:
        return fake_visual_context(request)
    except (KeyError, TypeError, ValueError) as exc:
        raise _Unanswerable(f"invalid visual-context request: {exc}") from exc


def _document_visual_context(
    self: FakeToolbox, form: dict[str, str], files: dict[str, bytes]
) -> dict[str, Any]:
    if form.get("provider") not in (None, "", "docstruct-visual"):
        raise _Unanswerable("unsupported visual-context provider")
    request = json.loads(self._input(form, files))
    if not isinstance(request, dict) or request.get("contract") != "visual-context@1":
        raise _Unanswerable("unsupported visual-context contract")
    return _visual_context(request)


def install() -> None:
    """Attach the capability handler to the differential fake, once."""
    if "_document_visual_context" not in vars(FakeToolbox):
        FakeToolbox._document_visual_context = _document_visual_context  # type: ignore[attr-defined]


__all__ = ["install"]
