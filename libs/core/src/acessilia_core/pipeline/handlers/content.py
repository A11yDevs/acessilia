"""Deterministic handlers that check or finish an element's content.

Picture descriptions are produced by the ``picture-description`` method that
``describe-image`` depends on (#640, M1), and table structures by the
``table-enrichment`` method that ``linearize-table`` depends on (M2);
their handlers verify that the work happened instead of pretending to do it.
Moved verbatim from the PDDL orchestrator (#402, phase 3, step 6). The code
method ``pandoc-code`` was retired in Core 0.3.42 (#993): the payload builder
normalizes every code block with ``normalize_code_text``, idempotent since
Docstruct 0.6.1.
"""

from __future__ import annotations

from acessilia_core.config import CoreConfig
from acessilia_core.execution.models import MethodResult
from acessilia_core.i18n import n, t
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.manifest.toolbox_table_normalize import (
    NormalizeOutcome,
    verify_linearizable,
)
from acessilia_core.pipeline.elements import _table_element_has_structured_content
from acessilia_core.pipeline.handlers.common import _target_elements
from acessilia_core.pipeline.handlers.messages import (
    MSG_TABLE_LIMITS_EXCEEDED,
    MSG_TABLE_NO_STRUCTURE,
    MSG_TABLE_NO_TABLE,
    MSG_TABLE_NORMALIZE_UNAVAILABLE,
    MSG_TABLE_VALIDATED,
    MSG_VISION_NO_PICTURE,
    MSG_VISION_UNDESCRIBED,
    MSG_VISION_VALIDATED,
)
from acessilia_core.ports import RunPorts
from acessilia_sdk.runtime import run_sync
from docstruct.placeholders import has_meaningful_text
from docstruct.tables.ast import raw_rows_from_table_ast as _rows_from_table_ast


def _handle_vision_description_method(
    manifest: ProcessingManifest, obligation_id: str
) -> MethodResult:
    """Require every picture target to already carry a description.

    The description itself is produced by the `picture-description` method this
    obligation depends on (`_enrich_picture_descriptions` asks the vision model,
    #640 M1), so this method validates that the work the planner is
    asking for actually happened instead of pretending to perform it. A picture
    that is still undescribed is a real failure and keeps the next admissible
    method available; `describe-image` is non-critical, so it does not fail the job.
    """
    elements = [
        el
        for el in _target_elements(manifest, obligation_id)
        if el.type == "picture"
    ]
    if not elements:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_VISION_NO_PICTURE),
        )

    undescribed = [
        el for el in elements
        if not (
            bool((el.text or "").strip())
            if el.metadata.get("vision_description_complete")
            else has_meaningful_text(el)
        )
    ]
    if undescribed:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_VISION_UNDESCRIBED).format(
                ids=", ".join(
                    f"{el.id} ({reason})"
                    if (reason := el.metadata.get("vision_failure_reason"))
                    else el.id
                    for el in undescribed
                )
            ),
        )
    return MethodResult(
        success=True,
        validated=True,
        message=n(*MSG_VISION_VALIDATED, len(elements)).format(
            count=len(elements)
        ),
    )


def _handle_pandoc_table_method(
    manifest: ProcessingManifest,
    obligation_id: str,
    *,
    config: CoreConfig,
    ports: RunPorts,
) -> MethodResult:
    """Require the table targets to carry a structured, linearizable AST.

    The structure and the non-empty text stay local checks; the
    linearizability is the Toolbox capability's verdict since #1135
    (``document.table.normalize@1``, ``verify_linearizable=true``), read as
    ``linearizable`` **and** ``error_reason``: a table over the published limits
    is refused as a limit, never reported as "not linearizable" (spec §5.8,
    CA18). Nothing is written to the manifest except the content-free marker of
    a refused or unavailable capability (spec §8.2.1).
    """
    elements = [
        el for el in _target_elements(manifest, obligation_id) if el.type == "table"
    ]
    if not elements:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_TABLE_NO_TABLE),
        )

    missing: list[ManifestElement] = []
    limited: list[ManifestElement] = []
    unavailable: list[ManifestElement] = []
    for element in elements:
        if _table_structure_verdict(element) == "unusable":
            missing.append(element)
            continue
        outcome = run_sync(
            verify_linearizable(
                manifest,
                element_id=element.id,
                table_ast=element.metadata.get("table_ast"),
                toolbox=config.toolbox,
                ports=ports,
            )
        )
        verdict = _linearizability_verdict(manifest, element, outcome, ports=ports)
        if verdict == "limited":
            limited.append(element)
        elif verdict == "unavailable":
            unavailable.append(element)
        elif verdict == "not_linearizable":
            missing.append(element)
    if limited:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_TABLE_LIMITS_EXCEEDED).format(
                ids=", ".join(el.id for el in limited)
            ),
        )
    if unavailable:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_TABLE_NORMALIZE_UNAVAILABLE).format(
                ids=", ".join(el.id for el in unavailable)
            ),
        )
    if missing:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_TABLE_NO_STRUCTURE).format(
                ids=", ".join(el.id for el in missing)
            ),
        )
    return MethodResult(
        success=True,
        validated=True,
        message=n(*MSG_TABLE_VALIDATED, len(elements)).format(
            count=len(elements)
        ),
    )


def _table_structure_verdict(element: ManifestElement) -> str:
    """The local verdict: the table's structure and text, never its linearization."""
    try:
        usable = _table_element_has_structured_content(element)
        table_ast = element.metadata.get("table_ast")
        if usable and isinstance(table_ast, dict):
            usable = any(
                value.strip() for row in _rows_from_table_ast(table_ast) for value in row
            )
    except (TypeError, ValueError, AttributeError):
        usable = False
    return "usable" if usable else "unusable"


def _linearizability_verdict(
    manifest: ProcessingManifest,
    element: ManifestElement,
    outcome: NormalizeOutcome,
    *,
    ports: RunPorts,
) -> str:
    """What the capability said, recorded as the decision it led to.

    A limit rejection and a malformed table are ``failed``; a verdict the Core
    followed -- linearizable or not -- is ``adopted`` (spec §9).
    """
    failure = outcome.failure
    if failure is not None:
        outcome.settle(manifest, applied="failed", ports=ports)
        if failure.kind == "limits":
            return "limited"
        if failure.kind == "malformed":
            # An AST the capability cannot even be asked about has no usable
            # structure, which is what the method reports.
            return "not_linearizable"
        return "unavailable"
    assert outcome.answer is not None
    outcome.settle(manifest, applied="adopted", ports=ports)
    return "usable" if outcome.answer.valid else "not_linearizable"
