"""PDDL symbols for manifest values, shared by the problem compilers (#934).

Both the domain-2.4 compiler (``pddl_processor``) and the causal pilot
(``causal_formulas``) turn ids into PDDL object names here, so one value gets
one symbol whatever profile projects it.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable

PDDL_SYMBOL = re.compile(r"^[a-z][a-z0-9-]*$")


def pddl_symbol(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9-]+", "-", value.lower().replace("_", "-"))
    normalized = re.sub(r"-+", "-", normalized).strip("-")
    if not normalized or not normalized[0].isalpha():
        normalized = f"x-{normalized or 'item'}"
    if not PDDL_SYMBOL.fullmatch(normalized):
        raise ValueError(f"Cannot make a PDDL symbol for: {value!r}")
    return normalized


def symbol_table(
    values: Iterable[str],
    namespace: str,
    taken: dict[str, tuple[str, str]],
) -> dict[str, str]:
    """PDDL symbols for ``values``, unique across the whole problem.

    PDDL objects share one namespace whatever their type, so ``taken`` (symbol
    -> namespace and value) is shared by every table of a problem. A value
    whose symbol is already taken gets a hash suffix: within one type from the
    value alone, as before domain 2.4, and across types from the type too, so
    a method and a provider both called ``docling`` stay distinct.
    """
    result: dict[str, str] = {}
    for value in sorted(set(values)):
        symbol = pddl_symbol(value)
        owner = taken.get(symbol)
        if owner is not None and owner != (namespace, value):
            seed = value if owner[0] == namespace else f"{namespace}:{value}"
            symbol = f"{symbol}-{hashlib.sha256(seed.encode()).hexdigest()[:8]}"
        taken[symbol] = (namespace, value)
        result[value] = symbol
    return result
