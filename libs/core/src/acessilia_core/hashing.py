from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def file_sha256(path: str | Path) -> str:
    """SHA-256 of the bytes in ``path``."""
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def canonical_json(payload: Any) -> str:
    """``payload`` in the core's canonical JSON serialization.

    The serialization is: keys sorted, no whitespace (``","`` and ``":"``
    separators), non-ASCII characters written as UTF-8 rather than escaped.
    ADR-0038 documents it for domain fragments, whose digest it defines.
    """
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def json_size(payload: Any) -> int:
    """Exact UTF-8 byte size of the JSON a Toolbox capability receives.

    Byte size, never character count: the published request bounds are in
    bytes, and an accented document serializes to more of them than characters.
    """
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def json_sha256(payload: dict[str, Any]) -> str:
    """SHA-256 of ``payload`` in the core's canonical JSON serialization.

    The planner records this hash of the manifest it planned from, and the
    executor checks it before running the plan.

    It stays in the core (#203, D2): the core is its only consumer. If another
    component ever needs the same hash, this policy is documented first and
    then shared, so both sides hash the same bytes.
    """
    encoded = canonical_json(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
