"""The document's prose inline math as a planned method (#640, M4b).

Until 0.3.19 the orchestrator marked the prose's inline math before
planning, and again in a pass after execution over the blocks the plan added
(#599). ``inline-math-marker`` runs the step as the method of the document's
``mark-inline-math`` obligation (``docs/architecture/workflow-actions.md``):
``_enrich_inline_math`` finds each run of math in the obligation's prose from
the text layer's fonts and writes it as ``$…$``, and marks again a table
whose marks went stale when the secondary provider's cells were adopted. A
block the plan adds (a ``rescue-omitted`` paragraph) gets its marks on the
replan, through the reconciliation, so the pass after execution is gone.

The formula conversions (``verbalize-formula``) wait
for this step whatever their targets: they mark implicit products with the
variables the prose's inline math gives. The step does not invalidate a
conversion as it marks: the payload projection does that once against the
final delivered context, so a conversion is not discarded before the plan
knows the final variables (#871, ADR-0036).

The detection and the splice are the Toolbox's ``document.math.mark_inline@1``
(#1132), an optional call (``METHOD_OPTIONAL_CAPABILITIES``, #848): a Toolbox
whose catalogue does not offer it (or does not know or bind its provider), or a
text layer with no usable spans, records the detection ``unavailable`` and the
method still succeeds. An outage of the service or a missing source artifact is
not an absence: it propagates and the executor's policy decides (#1162). The
Core keeps the targets, the policy and the adoption, and the capability is not
required yet, so the method stays ``transitional``. With the detection off,
or for another medium, the step changes nothing. The method fails when the
step raises (a contract violation, an authority mismatch, a cancellation or an
operational failure), or when none of its targets is in the manifest any more.
"""

from __future__ import annotations

from pathlib import Path

from acessilia_core.config import CoreConfig
from acessilia_core.execution.models import MethodResult
from acessilia_core.i18n import n, t
from acessilia_core.i18n.stage_messages import STAGE_MARKING_INLINE_MATH
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.enrichment.inline_math import (
    _enrich_inline_math,
    inline_math_detection_status,
)
from acessilia_core.pipeline.handlers.common import run_status
from acessilia_core.pipeline.handlers.messages import (
    MSG_HANDLER_OBLIGATION_NOT_FOUND,
    MSG_INLINE_MATH_MARKED,
)
from acessilia_core.ports import RunPorts
from acessilia_sdk.runtime import run_sync


async def _mark(
    manifest: ProcessingManifest, source: Path, config: CoreConfig, ports: RunPorts, targets: frozenset[str]
) -> dict[str, int]:
    status = run_status(ports)
    if status is not None:
        await status(t(STAGE_MARKING_INLINE_MATH))
    return await _enrich_inline_math(
        manifest, source, config.document, toolbox=config.toolbox, ports=ports, targets=targets
    )


def _handle_inline_math_marker_method(
    manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig, ports: RunPorts
) -> MethodResult:
    """Mark the document's inline math; satisfied once the step ran for its elements."""
    obligation = next((item for item in manifest.obligations if item.id == obligation_id), None)
    targets = frozenset(obligation.target_ids) if obligation is not None else frozenset()
    elements = [element for element in manifest.elements if element.id in targets]
    if not elements:
        return MethodResult(
            success=False, validated=False,
            message=t(MSG_HANDLER_OBLIGATION_NOT_FOUND).format(obligation_id=obligation_id),
        )
    counts = run_sync(_mark(manifest, Path(manifest.source.path), config, ports, targets))
    return MethodResult(
        success=True,
        validated=True,
        message=n(*MSG_INLINE_MATH_MARKED, len(elements)).format(
            count=len(elements),
            marked=counts["marked"],
            elements=counts["elements"],
            unmatched=counts["unmatched"],
            detection=inline_math_detection_status(manifest, config.document),
        ),
    )


__all__ = ["_handle_inline_math_marker_method"]
