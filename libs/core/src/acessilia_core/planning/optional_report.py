"""Amend the optional-call report from the plan's frozen evidence (#996)."""

from __future__ import annotations

from dataclasses import replace

from acessilia_core.config import CoreConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.planning.toolbox_gate import (
    METHOD_OPTIONAL_CAPABILITIES,
    AvailabilityDecision,
    capability_ref,
    requested_methods,
)


def refresh_optional_report(
    availability: AvailabilityDecision | None,
    manifest: ProcessingManifest,
    config: CoreConfig,
) -> AvailabilityDecision | None:
    """Amend the optional-call report from the plan's frozen catalogue evidence (#996).

    The plan keeps the catalogue facts of its first decision, and the optional
    report is evaluated against the same evidence: no catalogue read, no
    network, no re-evaluation of required methods. A replan can add a formula
    that makes a ``math.recognize`` call the first report never listed; that
    call and its missing reasons are added from ``optional_evidence``. Entries
    from the first plan are never dropped, so the report stays an upper bound.

    A decision without evidence (a pre-#996 checkpoint, gate ``off``, or an
    unavailable catalogue) cannot invent availability. It still adds the new
    calls it knows about and records ``report_partial_reason`` instead of
    claiming they are available.
    """
    if availability is None or availability.mode == "off":
        return availability
    evidence = availability.optional_evidence
    optional = {method: list(pairs) for method, pairs in availability.optional.items()}
    degraded = {method: list(reasons) for method, reasons in availability.degraded.items()}
    unknown: list[tuple[str, str]] = []
    for method in sorted(requested_methods(manifest)):
        _amend_optional_method(
            method, manifest, config, evidence, optional, degraded, unknown
        )
    partial = availability.report_partial_reason
    if unknown and partial is None:
        partial = "optional call availability was not captured for: " + ", ".join(
            f"{capability} ({provider})" for capability, provider in sorted(set(unknown))
        )
    updated = replace(
        availability,
        optional=optional,
        degraded=degraded,
        report_partial_reason=partial,
    )
    _log_optional_update(availability, updated)
    return updated


def _amend_optional_method(
    method: str,
    manifest: ProcessingManifest,
    config: CoreConfig,
    evidence: dict[tuple[str, str], list[str]] | None,
    optional: dict[str, list[tuple[str, str]]],
    degraded: dict[str, list[str]],
    unknown: list[tuple[str, str]],
) -> None:
    """Merge one method's optional calls and reasons from the frozen evidence."""
    calls = METHOD_OPTIONAL_CAPABILITIES.get(method)
    if calls is None:
        return
    wanted = calls(manifest, config)
    pairs = sorted(
        {(capability_ref(item.capability_id, item.version), item.provider) for item in wanted}
    )
    if pairs:
        optional[method] = sorted({*optional.get(method, []), *pairs})
    reasons: list[str] = []
    for item in wanted:
        pair = (capability_ref(item.capability_id, item.version), item.provider)
        if evidence is None or pair not in evidence:
            unknown.append(pair)
            continue
        reasons.extend(evidence[pair])
    if reasons:
        degraded[method] = list(
            dict.fromkeys([*degraded.get(method, []), *reasons])
        )


def _log_optional_update(
    before: AvailabilityDecision, after: AvailabilityDecision
) -> None:
    """Log only what the cumulative report added, so repeated refresh is quiet."""
    added = {
        method: [
            reason
            for reason in reasons
            if reason not in before.degraded.get(method, [])
        ]
        for method, reasons in after.degraded.items()
    }
    added = {method: reasons for method, reasons in added.items() if reasons}
    if added:
        logger.warning(
            "Toolbox gate (catalogue {}): methods that will run degraded after "
            "the replan — {}",
            after.catalog_revision or "unavailable",
            "; ".join(
                f"{method}: {', '.join(reasons)}" for method, reasons in added.items()
            ),
        )
    if (
        after.report_partial_reason is not None
        and after.report_partial_reason != before.report_partial_reason
    ):
        logger.warning(
            "Toolbox gate (catalogue {}): optional-call report is partial — {}",
            after.catalog_revision or "unavailable",
            after.report_partial_reason,
        )

__all__ = ["refresh_optional_report"]
