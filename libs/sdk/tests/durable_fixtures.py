"""Loader for the versioned durable-operation interoperability fixtures (#639 SDK-05).

The fixtures are recorded against the merged Toolbox ``:submit`` route
(A11yDevs/acessilia-toolbox PR #324) and are data only: loading them performs
no HTTP. Client verification against them is a separate step.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "durable_operations"
CASES = (
    "success",
    "conflicting_identity",
    "uncertain_admission",
    "lookup_unavailable",
    "expiry",
    "cancellation",
)


def load_fixture(case: str) -> dict[str, Any]:
    """Return one fixture document; unknown cases raise ``FileNotFoundError``."""
    return json.loads((FIXTURE_DIR / f"{case}.json").read_text(encoding="utf-8"))


def load_all() -> dict[str, dict[str, Any]]:
    return {case: load_fixture(case) for case in CASES}
