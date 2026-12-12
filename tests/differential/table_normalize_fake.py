"""Make the differential Toolbox answer ``document.table.normalize@1`` (#1135).

Lives outside ``tests/differential/runner.py:HARNESS_FILES`` so the recorded
historical differential references keep their ``harness_sha256`` untouched --
the same reason :mod:`tests.differential.visual_context_fake` and
:mod:`tests.differential.structure_repair_fake` exist (#1112, #1119).

Why the fake has to answer it at all: since #1135 the Core no longer runs the
table computations in process -- the ``pandoc-table`` method asks whether a
table is linearizable, the table enrichment asks which structured tables look
misread, backfills a table from its text, compares a reread and normalizes a
model reading -- it asks the Toolbox. The capability's
``docstruct-tables`` provider is the very ``docstruct`` code the Core used to
run in process, so the fake runs it too
(:func:`table_normalize_support.fake_table_normalize`, shared with the Core's
own capability tests) rather than replaying per-case verdicts: the references
were recorded against that algorithm, and a run must still validate -- or
refuse -- the same tables.

The handler is attached to :class:`~tests.differential.fake_toolbox.FakeToolbox`
as a method, not swapped in as a subclass, so the fakes every suite builds all
inherit it.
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


def _table_normalize(request: dict[str, Any]) -> dict[str, Any]:
    """One ``table-normalize@1`` payload, computed by the shared stand-in."""
    from table_normalize_support import fake_table_normalize

    try:
        return fake_table_normalize(request)
    except (KeyError, TypeError, ValueError) as exc:
        raise _Unanswerable(f"invalid table-normalize request: {exc}") from exc


def _document_table_normalize(
    self: FakeToolbox, form: dict[str, str], files: dict[str, bytes]
) -> dict[str, Any]:
    if form.get("provider") not in (None, "", "docstruct-tables"):
        raise _Unanswerable("unsupported table-normalize provider")
    request = json.loads(self._input(form, files))
    if not isinstance(request, dict) or request.get("contract") != "table-normalize@1":
        raise _Unanswerable("unsupported table-normalize contract")
    return _table_normalize(request)


def install() -> None:
    """Attach the capability handler to the differential fake, once."""
    if "_document_table_normalize" not in vars(FakeToolbox):
        FakeToolbox._document_table_normalize = _document_table_normalize  # type: ignore[attr-defined]


__all__ = ["install"]
