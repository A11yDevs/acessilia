"""Strict JSON readers and writers for the differential fixtures (#926).

The comparator assumes valid JSON values, but Python's default decoder accepts
``NaN``, ``Infinity`` and ``-Infinity``, and deserializes an overflowing float
such as ``1e9999`` to ``inf``. A fixture recorded that way would carry a value
no JSON consumer can read. These helpers reject non-finite numbers at every
fixture boundary and never write one, while preserving finite integers and
floats exactly as the decoder returned them.

The module belongs to the recorded harness (``runner.HARNESS_FILES``): an
older tree must read and write the same cases with the same policy.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any


def _reject_constant(constant: str) -> Any:
    raise ValueError(f"non-JSON numeric constant {constant}")


def _finite_float(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f"number {text} is not finite")
    return number


def loads(text: str, *, source: str = "<json>") -> Any:
    """Parse strict JSON, naming ``source`` in any refusal."""
    try:
        return json.loads(
            text,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
        )
    except ValueError as error:
        raise ValueError(f"{source}: {error}") from error


def load(path: Path) -> Any:
    """Read a strict-JSON fixture from ``path``."""
    return loads(path.read_text(encoding="utf-8"), source=str(path))


def dumps(
    value: Any,
    *,
    indent: int | None = None,
    sort_keys: bool = False,
) -> str:
    """Serialize ``value`` as valid JSON, refusing any non-finite number."""
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            indent=indent,
            sort_keys=sort_keys,
            allow_nan=False,
        )
    except ValueError as error:
        raise ValueError(f"refusing to write non-finite JSON: {error}") from error


def dump(
    value: Any,
    path: Path,
    *,
    indent: int | None = 2,
    sort_keys: bool = False,
) -> None:
    """Write ``value`` to ``path`` as strict JSON with a trailing newline."""
    path.write_text(
        dumps(value, indent=indent, sort_keys=sort_keys) + "\n",
        encoding="utf-8",
    )
