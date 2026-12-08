"""Literal copy of the Toolbox's own wire-encoding primitives (RV-02, #804 F1b).

``canonical_json``/``fingerprint_bytes`` below are copied unchanged, as plain
algorithms, from ``A11yDevs/acessilia-toolbox`` at
``27919d2b7178442fe04b4fb8df1f1887a52767fc``,
``src/acessilia_toolbox/core/fingerprint.py`` (the module
``operations/fusion_candidate.py``'s own ``encode``/``digest`` build on). They
exist here only so a test can build a ``fusion-candidate@1`` envelope without
calling ``acessilia_core.manifest.toolbox_fusion_candidate``'s own
``canonical_json``/``digest``: a test built entirely from Core's functions
cannot tell a correct encoding from a self-consistent wrong one, because both
the envelope and the check would use the same formula. Do not import this
from production code, and do not "fix" it to match
``toolbox_fusion_candidate.py`` if the two ever disagree — that disagreement
is exactly what this module exists to catch.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

DIGEST_PREFIX = "sha256:"


def canonical_json(value: Any, *, allow_nan: bool = True) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=allow_nan
    )


def fingerprint_bytes(data: bytes) -> str:
    return DIGEST_PREFIX + hashlib.sha256(data).hexdigest()


def digest(value: Any) -> str:
    """``encode``/``digest`` in ``operations/fusion_candidate.py``: ``allow_nan=False``."""
    return fingerprint_bytes(canonical_json(value, allow_nan=False).encode("utf-8"))
