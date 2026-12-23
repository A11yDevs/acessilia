"""Make the differential Toolbox answer ``document.fusion.candidate@1`` (#804).

Lives outside ``tests/differential/runner.py:HARNESS_FILES`` so the recorded
historical differential references keep their ``harness_sha256`` untouched --
the same reason :mod:`tests.differential.fusion_compare_fake` exists (#1130).

The Core no longer fuses two extractions in process, so a dual-provider case
asks the Toolbox. The capability's ``docstruct-fusion`` provider is the very
``docstruct`` code the Core used to run, so the fake runs it too
(:func:`fusion_candidate_support.fake_fusion_candidate`): the references were
recorded against that fusion, and a run must still reach the same evidence.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from tests.differential.fake_toolbox import FakeToolbox, _Unanswerable
from tests.differential.fusion_compare_fake import CORE_TESTS

# ``fusion_candidate_support`` lives in the core suite.
if str(CORE_TESTS) not in sys.path:
    sys.path.insert(0, str(CORE_TESTS))


def _document_fusion_candidate(
    self: FakeToolbox, form: dict[str, str], files: dict[str, bytes]
) -> dict[str, Any]:
    from fusion_candidate_support import fake_fusion_candidate

    if form.get("provider") not in (None, "", "docstruct-fusion"):
        raise _Unanswerable("unsupported fusion-candidate provider")
    request = json.loads(self._input(form, files))
    if not isinstance(request, dict) or request.get("contract") != "fusion-candidate@1":
        raise _Unanswerable("unsupported fusion-candidate contract")
    try:
        return fake_fusion_candidate(request)
    except (KeyError, TypeError, ValueError) as exc:
        raise _Unanswerable(f"invalid fusion-candidate request: {exc}") from exc


def install() -> None:
    """Attach the capability handler to the differential fake, once."""
    if "_document_fusion_candidate" not in vars(FakeToolbox):
        FakeToolbox._document_fusion_candidate = _document_fusion_candidate  # type: ignore[attr-defined]


__all__ = ["install"]
