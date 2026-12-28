"""What a finished run says of itself: metadata, technical warnings and cacheability.

The pages and the document are not built here: the Toolbox assembles them
(:mod:`acessilia_core.pipeline.delivery`).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from acessilia_core.execution.models import ExecutionReport
from acessilia_core.i18n import n, t
from acessilia_core.i18n.log_messages import (
    MSG_CAUSAL_FORMULAS_FELL_BACK,
    MSG_STRUCTURAL_EXTRACTION_DEGRADED,
)
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.enrichment.image_only_tables import unread_image_tables
from acessilia_core.pipeline.obligations import (
    _unsatisfied_obligations,
    _unsatisfied_summary,
)
from acessilia_core.pipeline.unread_formulas import (
    MSG_FORMULAS_NOT_READ,
    UNREAD_FORMULA,
)
from acessilia_core.pipeline.visual_failures import (
    _visual_failures,
    records_visual_failures,
    unchecked_formulas,
)
from acessilia_core.planning.models import NominalPlan, PlanningComparison
from docstruct.export.page_text import pages_text

#: Canonical English singular/plural msgids for the document's warning on the
#: pictures and tables a failure left without a description or a reading.
MSG_PICTURES_NOT_DESCRIBED: tuple[str, str] = (
    "{count} image could not be described.",
    "{count} images could not be described.",
)


MSG_TABLES_NOT_READ: tuple[str, str] = (
    "{count} table could not be read.",
    "{count} tables could not be read.",
)


@dataclass(frozen=True)
class _PayloadFacts:
    configuration: dict[str, Any]
    media_inspection_status: Any
    fusion_status: dict[str, Any]
    unsatisfied_obligations: list[dict[str, Any]]
    visual_failures: dict[str, dict[str, int]] | None
    extraction_degraded: bool


def _extract_payload_facts(manifest: ProcessingManifest) -> _PayloadFacts:
    configuration = manifest.extractor.configuration
    return _PayloadFacts(
        configuration=configuration,
        media_inspection_status=configuration.get("media_inspection"),
        fusion_status=configuration.get("fusion") or {},
        unsatisfied_obligations=_unsatisfied_obligations(manifest),
        visual_failures=_visual_failures(manifest),
        extraction_degraded=records_extraction_degradation(
            configuration.get("extraction_degraded")
        ),
    )


def _has_unrepaired_legacy_unicode(manifest: ProcessingManifest) -> bool:
    observations = getattr(manifest, "observations", [])
    obligations = getattr(manifest, "obligations", [])
    return any(
        observation.kind == "repair-legacy-unicode-detected"
        for observation in observations
    ) and not any(
        obligation.kind == "repair-legacy-unicode"
        for obligation in obligations
    )


#: Observation kinds ``manifest/toolbox_layout_detection.py`` and
#: ``manifest/toolbox_unicode_repair.py`` emit when automatic recovery skips
#: a detection that a configured Toolbox would otherwise have run (#1142).
#: Unlike an absent Toolbox or a disabled feature, that skip is not an
#: ordinary negative result: the payload must not be cached and replayed to
#: a later, non-recovery submission as though the detection had run.
_RECOVERY_SKIPPED_DETECTION_OBSERVATION_KINDS = frozenset(
    {"layout-detection-recovery-skipped", "legacy-unicode-recovery-skipped"}
)


def _has_recovery_skipped_detection(manifest: ProcessingManifest) -> bool:
    observations = getattr(manifest, "observations", [])
    return any(
        observation.kind in _RECOVERY_SKIPPED_DETECTION_OBSERVATION_KINDS
        for observation in observations
    )


def _collect_technical_warnings(
    *,
    manifest: ProcessingManifest,
    facts: _PayloadFacts,
    execution_report: ExecutionReport | None,
    comparison: PlanningComparison | None,
) -> list[str]:
    technical_warnings: list[str] = []
    if execution_report is None:
        technical_warnings.append(
            "Executor nao foi executado; somente manifesto e plano foram gerados."
        )
    elif facts.unsatisfied_obligations:
        # Whatever the run's status: a replan that leaves an exhausted
        # refinement out can still report `completed`, and a run that failed on
        # a formula has nothing open once the causal stage delivers it. The
        # ids are in `pddl_unsatisfied_obligations`, so the warning stays short.
        technical_warnings.append(_unsatisfied_summary(manifest))

    if comparison is not None:
        technical_warnings.append(
            f"Comparacao de planners: {comparison.comparison.verdict}."
        )

    for kind, msgids in (
        ("pictures", MSG_PICTURES_NOT_DESCRIBED),
        ("tables", MSG_TABLES_NOT_READ),
    ):
        if count := sum((facts.visual_failures or {}).get(kind, {}).values()):
            technical_warnings.append(n(*msgids, count).format(count=count))

    if _has_unrepaired_legacy_unicode(manifest):
        # Only the observation exists: LEGACY_UNICODE_REPAIR=detect. The
        # warning names the switch because the job delivers the text as
        # extracted, NFD and dotless-i included.
        technical_warnings.append(
            "Texto com sinais de Unicode legado (NFD, i sem ponto ou acento espaçador); "
            "reparo desabilitado (LEGACY_UNICODE_REPAIR=detect)."
        )

    if facts.extraction_degraded:
        technical_warnings.append(
            t(MSG_STRUCTURAL_EXTRACTION_DEGRADED).format(
                provider=facts.configuration.get(
                    "toolbox_provider", manifest.extractor.name
                )
            )
        )
    return technical_warnings


def _error_type(cause: str | None) -> str | None:
    """The exception's type of a recorded ``Type: message``.

    The message may name a host or a URL, so it stays in the manifest and the log.
    """
    return cause.partition(":")[0] if cause else None


def _delivered_availability(availability: dict[str, Any] | None) -> dict[str, Any] | None:
    """The gate's decision as the document carries it: the catalogue's error by type only."""
    if availability is None or not availability.get("catalog_error"):
        return availability
    return {**availability, "catalog_error": _error_type(availability["catalog_error"])}


def _build_canonical_metadata(
    *,
    manifest: ProcessingManifest,
    plan: NominalPlan,
    facts: _PayloadFacts,
    execution_report: ExecutionReport | None,
    comparison: PlanningComparison | None,
    toolbox_availability: dict[str, Any] | None,
) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "pipeline_engine": "pddl",
        "pddl_validation_only": True,
        "accessibility_verified": False,
        "pddl_manifest_id": manifest.manifest_id,
        "pddl_manifest_revision": manifest.revision,
        "pddl_plan_id": plan.plan_id,
        "pddl_planner": plan.planner,
        "pddl_expected_total_cost": plan.expected_total_cost,
        "pddl_execution_id": execution_report.execution_id if execution_report else None,
        "pddl_execution_status": execution_report.status if execution_report else None,
        "pddl_comparison_verdict": comparison.comparison.verdict if comparison else None,
        "pddl_unsatisfied_obligations": facts.unsatisfied_obligations,
        # The open obligations a delivered document still has, for the
        # result e-mail: the job page and e-mail show no technical warning.
        "pddl_unsatisfied_summary": (
            _unsatisfied_summary(manifest) if facts.unsatisfied_obligations else None
        ),
        "pddl_toolbox_availability": _delivered_availability(toolbox_availability),
        "pddl_fusion": facts.fusion_status or None,
    }
    if facts.extraction_degraded:
        metadata["pddl_extraction_degraded"] = True
        metadata["pddl_extraction_failures"] = facts.configuration.get(
            "extraction_failures", {}
        )
    # Pictures and tables left undescribed or unread, by reason; a rerun
    # once the model provider or the Toolbox is back may deliver them.
    metadata["pddl_visual_failures"] = facts.visual_failures
    if unchecked := unchecked_formulas(manifest):
        metadata["pddl_unchecked_formulas"] = unchecked
    if unread := unread_image_tables(manifest):
        metadata["pddl_unread_image_tables"] = unread
    metadata["pddl_media_inspection"] = (
        {
            "status": facts.media_inspection_status,
            "error": _error_type(facts.configuration.get("media_inspection_error")),
            # Why a deck was structured slide by slide (or not).
            "document_genre": facts.configuration.get("document_genre"),
            "genre_signals": facts.configuration.get("genre_signals", []),
        }
        if facts.media_inspection_status is not None
        else None
    )
    return metadata


def _is_payload_cacheable(
    *,
    manifest: ProcessingManifest,
    facts: _PayloadFacts,
    execution_report: ExecutionReport | None,
) -> bool:
    # A step degraded by a Toolbox or model failure must not be replayed
    # from the cache once the service is back.
    return (
        facts.media_inspection_status != "failed"
        and facts.fusion_status.get("status") != "degraded"
        and execution_report is not None
        and execution_report.status in {"completed", "dry-run-completed"}
        and not any(
            item["recovery"] != "human-review"
            for item in facts.unsatisfied_obligations
        )
        and not records_visual_failures(facts.visual_failures)
        and not facts.extraction_degraded
        and not _has_recovery_skipped_detection(manifest)
    )


def build_run_payload(
    *,
    file_path: Path,
    manifest: ProcessingManifest,
    plan: NominalPlan,
    planner_backend: str,
    execution_report: ExecutionReport | None,
    comparison: PlanningComparison | None,
    toolbox_availability: dict[str, Any] | None = None,
    causal_formulas: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """What a run says of itself: its metadata, its warnings and whether to cache it.

    The document's content is not here: :mod:`acessilia_core.pipeline.delivery`
    assembles it from the same manifest and completes this payload.

    ``causal_formulas`` is what the opted-in causal formula stage recorded
    (``pipeline.causal_runtime``, #934 PR 3c-3c-2), ``None`` in a 2.4 run. A
    stage that fell back to the 2.4 delivery adds a warning, and the result
    is not cached: the next job may run the stage.
    """
    facts = _extract_payload_facts(manifest)
    technical_warnings = _collect_technical_warnings(
        manifest=manifest,
        facts=facts,
        execution_report=execution_report,
        comparison=comparison,
    )
    canonical_metadata = _build_canonical_metadata(
        manifest=manifest,
        plan=plan,
        facts=facts,
        execution_report=execution_report,
        comparison=comparison,
        toolbox_availability=toolbox_availability,
    )
    fell_back = False
    if causal_formulas is not None:
        canonical_metadata["pddl_causal_formulas"] = causal_formulas
        if causal_formulas.get("fallback") is not None:
            fell_back = True
            technical_warnings.append(t(MSG_CAUSAL_FORMULAS_FELL_BACK).format(reason=causal_formulas["reason"]))
    return {
        "mode": f"pddl-{planner_backend}",
        "source_path": str(file_path),
        "canonical_metadata": canonical_metadata,
        "technical_warnings": technical_warnings,
        "cacheable": not fell_back and _is_payload_cacheable(
            manifest=manifest,
            facts=facts,
            execution_report=execution_report,
        ),
    }


def with_assembled_pages(
    run_payload: dict[str, Any], pages: list[dict[str, Any]]
) -> dict[str, Any]:
    """The whole payload, as the processing cache keeps it: ``pages``, their text and the run's facts.

    The pages tell how many formulas went out as text, so that warning is added here.
    """
    warnings = list(run_payload.get("technical_warnings") or ())
    if unread := sum(
        bool(block["metadata"].get(UNREAD_FORMULA)) for page in pages for block in page["blocks"]
    ):
        warnings.append(n(*MSG_FORMULAS_NOT_READ, unread).format(count=unread))
    return {
        "text": pages_text(pages),
        "pages": pages,
        "page_count": len(pages),
        **run_payload,
        "technical_warnings": warnings,
    }


def records_extraction_degradation(flag: Any) -> bool:
    """Whether the structural extraction came from one provider of a dual run.

    ``flag`` is the extractor's ``extraction_degraded`` or, on a cached entry,
    ``canonical_metadata.pddl_extraction_degraded``. A run that records it is
    not cached, and a cached entry that does is not replayed.
    """
    return flag is True
