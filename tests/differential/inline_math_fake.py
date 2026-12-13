"""Make the differential Toolbox answer ``document.math.mark_inline@1`` (#1132).

Lives outside ``tests/differential/runner.py:HARNESS_FILES`` so the recorded
historical differential references keep their ``harness_sha256`` untouched --
the same reason :mod:`tests.differential.table_normalize_fake` and
:mod:`tests.differential.visual_context_fake` exist (#1112, #1119, #1135).

Why the fake has to answer it at all: since C-09 the Core no longer detects or
splices inline math in process -- the prose step and the table enrichment ask
the Toolbox. The capability's ``docstruct-math`` provider is the very
``docstruct`` code the Core used to run, so the fake runs it too
(:func:`inline_math_support.fake_inline_math`, shared with the Core's own
capability tests) over the case's text layer, rather than replaying per-case
verdicts: the references were recorded against that algorithm, and a run must
still mark the same runs.

The ``degraded`` case declares ``document.text.spans`` unavailable, the call
the inline math used to make. The fake keeps that declaration meaningful
without touching the case or its reference: when the capability runs and the
case declares the text layer failing, it answers the documented
``spans_unavailable`` degradation and records the declared capability in
``refused``, so the run degrades exactly as it did and the case still proves
its failure.

The handler is attached to :class:`~tests.differential.fake_toolbox.FakeToolbox`
as a method, not swapped in as a subclass, so the fakes every suite builds all
inherit it.
"""

from __future__ import annotations

import hashlib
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


def _text_layer(self: FakeToolbox) -> dict[int, dict[str, Any]]:
    """The case's text layer, in the ``text-spans@1`` page shape per page."""
    spans = self.case.get("text_spans") or {}
    return {
        number: {
            "page_number": number,
            "width": width,
            "height": height,
            "rotation": 0,
            "lines": spans.get(str(number), []),
        }
        for number, (width, height) in enumerate(self._page_sizes(), start=1)
    }


def _document_math_mark_inline(
    self: FakeToolbox, form: dict[str, str], files: dict[str, bytes]
) -> dict[str, Any]:
    if form.get("provider") not in (None, "", "docstruct-math"):
        raise _Unanswerable("unsupported inline math provider")
    parameters = json.loads(form.get("parameters") or "{}")
    if parameters.get("contract") != "inline-math@1":
        raise _Unanswerable("unsupported inline math contract")
    from inline_math_support import fake_inline_math

    # The PDF is the call's input: its digest is the binding's span source.
    source_digest = "sha256:" + hashlib.sha256(self._input(form, files)).hexdigest()
    if "document.text.spans" in self._failing_capabilities:
        # The case declares the text layer unavailable; the inline math is what
        # reads it now. The declaration stays meaningful (and the recorded
        # reference valid) as the documented degradation it produced: nothing
        # readable, recorded under the declared capability's name.
        self.refused.append("document.text.spans")
        return fake_inline_math(parameters, {}, span_source_digest=source_digest)
    return fake_inline_math(
        parameters, _text_layer(self), span_source_digest=source_digest
    )


def install() -> None:
    """Attach the capability handler to the differential fake, once."""
    if "_document_math_mark_inline" not in vars(FakeToolbox):
        FakeToolbox._document_math_mark_inline = _document_math_mark_inline  # type: ignore[attr-defined]


__all__ = ["install"]
