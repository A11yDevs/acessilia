"""Reading an ``AvailabilityDecision`` back from a plan checkpoint's JSON.

Split from ``planning.toolbox_gate`` (module size budget, D4) when #940 added
the decision's ``superseded`` record.
"""

from __future__ import annotations

from typing import Any


def restored_pairs(raw: dict[str, Any] | None) -> dict[str, list[tuple[str, str]]]:
    """Method -> ``(capability, provider)`` pairs, from a checkpoint's JSON."""
    return {
        str(method): [(str(capability), str(provider)) for capability, provider in pairs]
        for method, pairs in (raw or {}).items()
    }


def restored_reasons(raw: dict[str, Any] | None) -> dict[str, list[str]]:
    """Method -> reasons, from a checkpoint's JSON."""
    return {str(method): [str(reason) for reason in reasons] for method, reasons in (raw or {}).items()}


def restored_evidence(
    raw: list[list[Any]] | None,
) -> dict[tuple[str, str], list[str]] | None:
    """Optional pair -> missing reasons, from a checkpoint's JSON."""
    if raw is None:
        return None
    return {
        (str(capability), str(provider)): [str(reason) for reason in reasons]
        for capability, provider, reasons in raw
    }


__all__ = ["restored_evidence", "restored_pairs", "restored_reasons"]
