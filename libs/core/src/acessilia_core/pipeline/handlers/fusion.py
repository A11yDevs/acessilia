"""Deterministic handlers for the providers' extraction: fusing, choosing or confirming it.

``dual-provider-fusion`` runs both providers and fuses their extraction
(``acessilia_core.pipeline.fusion.extract_fused``), reusing a fusion already recorded
for the same source. ``single-provider`` is the other method for
``fuse-providers``; it chooses nothing, and only checks that the manifest
already carries the configured provider's extraction.

``table-smart-fusion`` chooses between the two providers of
``FUSION_MODE=dual``; it ports the Dr.DocBench rule (tree_differ_v2.py of the
drbench-2026-snapshot tag) through the Toolbox's
``document.fusion.compare@1`` ``table_select`` operation since #1130 (C-05,
``D-F2-3``), which reads the secondary provider's extraction
(``acessilia_core.pipeline.secondary``). The rule was calibrated on the
docling + mineru pair, so any other pair fails explicitly. The Core keeps every
adoption decision: it validates the recommendation against the page it sent,
adopts the secondary table only for the calibrated preference, and records
``table_source``/``table_source_reason``. ``agreement-rule`` was retired by
``D-F2-3`` (#1130): the page router it re-ran already ran on the evidence, so
no obligation is planned for it.

Moved from the PDDL orchestrator (#402, phase 3, step 6): the code verbatim,
with the two docstrings of the dual-provider fusion translated from Portuguese.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from acessilia_core.config import CoreConfig, ToolboxConfig
from acessilia_core.execution.models import MethodResult
from acessilia_core.i18n import t
from acessilia_core.manifest.derived import content_revision, invalidate_derived_results
from acessilia_core.manifest.models import (
    Artifact,
    ManifestElement,
    PageDescriptor,
    ProcessingManifest,
)
from acessilia_core.manifest.toolbox_fusion_candidate import (
    FusionCandidateBindingError,
    FusionCandidateError,
    FusionCandidateStrategyUnsupportedError,
)
from acessilia_core.manifest.toolbox_fusion_candidate_records import (
    TOOLBOX_PRODUCER,
    storing_fusion_evidence,
)
from acessilia_core.pipeline.fusion_compare_answers import TableSelection
from acessilia_core.pipeline.fusion_compare_evidence import decide, failure_result
from acessilia_core.pipeline.fusion_compare_wire import (
    PageInput,
    element_payload,
    manifest_page_size,
    page_input,
    raw_element_payload,
    recorded_page_size,
)
from acessilia_core.pipeline.handlers.common import (
    _missing_obligation,
    _page_elements,
    _target_elements,
    write_atomic_artifact,
)
from acessilia_core.pipeline.handlers.fusion_candidates import (
    FusionPayloadSource,
    candidate_expected,
    persist_fusion_adoption,
    reusable_fusion_record,
    verified_candidate_source,
)
from acessilia_core.pipeline.handlers.messages import (
    MSG_DUAL_FUSION_DONE,
    MSG_DUAL_FUSION_FAILED,
    MSG_DUAL_FUSION_SINGLE_PROVIDER,
    MSG_DUAL_FUSION_UNSUCCESSFUL,
    MSG_SINGLE_PROVIDER_ONLY,
    MSG_TABLE_SOURCE,
)
from acessilia_core.pipeline.secondary import (
    _CALIBRATED_PAIR,
    _secondary_or_failure,
    _SecondaryExtraction,
)
from acessilia_core.pipeline.toolbox import _source_artifact_id
from acessilia_core.pipeline.toolbox_fusion_compare import (
    compare_context,
    compare_operation,
)
from acessilia_core.ports import RemoteOperations, RunPorts
from acessilia_core.run_identity import fusion_reuse_identity
from acessilia_core.toolbox.toolbox_client import resume_config
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox import (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
)
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired

#: Accepted Dr.DocBench table preference (TEDS): MinerU's table, unless Docling's
#: has spans or is the only one.
_TABLE_PREFERENCE = "mineru"


def _adopt_secondary_table(
    element: ManifestElement, chosen: dict[str, Any]
) -> None:
    before = content_revision(element)
    # Docling's table_* keys (AST, row/column counts, header) describe
    # the table being replaced; the output prefers table_ast over the
    # text, so a stale AST would hide the adopted MinerU text.
    for key in [k for k in element.metadata if k.startswith("table_")]:
        del element.metadata[key]
    if chosen.get("text"):
        element.text = chosen["text"]
    chosen_meta = chosen.get("metadata") or {}
    for key, value in chosen_meta.items():
        if key.startswith("table_"):
            element.metadata[key] = value
    # The inline math marked Docling's cells; the adopted cells are new, so the
    # generic invalidation drops the mark and the table is flagged for the
    # inline math step on the replan (#640, M4b; the pass after execution until
    # 0.3.19). Adoption keeps its stronger signal even when the primary table
    # had never been marked, so the new cells are read.
    # The element keeps the primary's boxes, the table's region on the page;
    # assign_runs_to_cells only gives a run to a cell whose text holds it, so a
    # run that the adopted text does not carry is left out. A detached-slash
    # claim stays: it is about the source's overlay, and keeping it keeps the
    # bar out of the payload.
    if invalidate_derived_results(element, before=before):
        element.metadata["inline_math_stale"] = True


def _handle_table_smart_fusion_method(
    manifest: ProcessingManifest,
    obligation_id: str,
    *,
    config: CoreConfig,
    ports: RunPorts,
) -> MethodResult:
    """Pick each table's source between the two providers (Dr.DocBench rule).

    ``document.fusion.compare@1``'s ``table_select`` ranks every primary table
    of the page against the page's secondary tables, by position or text, and
    recommends a source with its reason; a page with a single table on each
    side pairs them only when there is no position to compare. The request
    carries the whole page on both sides, because the recommendation names the
    secondary table by its index in that side, and only the obligation's
    tables are adopted or recorded here.

    Docling's table is kept when it has spans (MinerU flattens them, a rule the
    capability evaluates) or when it is the only one; otherwise MinerU's table
    is adopted. The choice and its reason are recorded in ``table_source`` /
    ``table_source_reason``, and adoption keeps the primary's boxes and flags
    the table for the inline math step, as it always did.
    """
    tables = [
        element
        for element in _target_elements(manifest, obligation_id)
        if element.type == "table"
    ]
    if not tables:
        return _missing_obligation(obligation_id)
    secondary, failure = _secondary_or_failure(manifest)
    if failure is not None:
        return failure
    assert secondary is not None

    reasons: Counter[str] = Counter()
    artifact = None
    paged = [element for element in tables if element.page_number is not None]
    if paged:
        outcome = compare_operation(
            _table_page_inputs(manifest, secondary, paged),
            operation="table_select",
            context=compare_context(
                manifest,
                primary_provider=str(
                    (manifest.extractor.configuration or {}).get("toolbox_provider") or ""
                ),
                secondary_provider=secondary.provider,
            ),
            toolbox=config.toolbox,
            ports=ports,
            target_id=obligation_id,
            target_ids=_table_targets(manifest, paged),
        )
        if outcome.failure is not None:
            return failure_result(
                manifest,
                obligation_id,
                outcome,
                ports=ports,
                data_dir=config.paths.data_dir,
            )
        # Preflight every decision before the first mutation: a reference the
        # answer does not resolve leaves the whole method without effect.
        decided = _planned_table_sources(manifest, paged, outcome.pages, secondary)
        adopted = _record_table_sources(decided, reasons)
        artifact = decide(
            manifest,
            obligation_id,
            outcome,
            applied="adopted",
            reason="preference-secondary" if adopted else "confirmed",
            detail={
                "tables": len(decided),
                "reasons": dict(sorted(reasons.items())),
            },
            ports=ports,
            data_dir=config.paths.data_dir,
        )
    # A table with no page has no secondary side to compare: the capability
    # needs a page to carry the two sides, and the recommendation is the
    # primary's, which is what this manifest already carries.
    for element in tables:
        if element.page_number is not None:
            continue
        element.metadata["table_source"] = _CALIBRATED_PAIR[0]
        element.metadata["table_source_reason"] = "no-secondary-table"
        reasons["no-secondary-table"] += 1

    return MethodResult(
        success=True,
        validated=True,
        message=t(MSG_TABLE_SOURCE).format(
            reasons=", ".join(
                f"{reason}={count}" for reason, count in sorted(reasons.items())
            )
        ),
        artifacts=[] if artifact is None else [artifact],
    )


def _table_targets(
    manifest: ProcessingManifest, tables: list[ManifestElement]
) -> dict[int, tuple[str, ...]]:
    """The ids each page's decision covers (H3): the tables the Core decided on."""
    by_page: dict[int, list[str]] = {}
    for element in tables:
        if element.page_number is not None:
            by_page.setdefault(element.page_number, []).append(element.id)
    return {page: tuple(ids) for page, ids in by_page.items()}


def _table_page_inputs(
    manifest: ProcessingManifest,
    secondary: _SecondaryExtraction,
    tables: list[ManifestElement],
) -> list[PageInput]:
    """One request page per page that carries a table of the obligation.

    The primary side is the whole page, not only its tables: the capability
    decides whether a page has a single table on each side, and the index it
    answers with is relative to the whole secondary side.
    """
    return [
        page_input(
            page_number,
            primary=[
                element_payload(element, page_number=page_number)
                for element in _page_elements(manifest, page_number)
            ],
            secondary=[
                raw_element_payload(block, page_number=page_number)
                for block in secondary.pages.get(page_number, [])
            ],
            primary_size=manifest_page_size(manifest, page_number),
            secondary_size=recorded_page_size(secondary.sizes, page_number),
        )
        for page_number in sorted(
            {element.page_number for element in tables if element.page_number is not None}
        )
    ]


def _record_table_sources(
    decided: Sequence[tuple[ManifestElement, str, str, "dict[str, Any] | None"]],
    reasons: Counter[str],
) -> bool:
    """Adopt and record each decision; whether any table came from the secondary."""
    secondary_name = _CALIBRATED_PAIR[1]
    primary_name = _CALIBRATED_PAIR[0]
    adopted = False
    for element, source, reason, chosen in decided:
        if reason == "preference-secondary":
            reason = f"preference-{secondary_name}"
        if source == "secondary" and chosen is not None:
            _adopt_secondary_table(element, chosen)
            adopted = True
        element.metadata["table_source"] = (
            secondary_name if source == "secondary" else primary_name
        )
        element.metadata["table_source_reason"] = reason
        reasons[reason] += 1
    return adopted


def _planned_table_sources(
    manifest: ProcessingManifest,
    tables: list[ManifestElement],
    answers: Sequence[TableSelection],
    secondary: _SecondaryExtraction,
) -> list[tuple[ManifestElement, str, str, dict[str, Any] | None]]:
    """Each target table's recommendation, resolved against the page it names.

    The parser already refused a recommendation that points outside the request;
    this resolves the adopted source against the recorded extraction and
    refuses a decision that is not the table's own.
    """
    by_table = {
        (answer.page_number, answer.primary_id): answer for answer in answers
    }
    planned: list[tuple[ManifestElement, str, str, dict[str, Any] | None]] = []
    for element in tables:
        page = element.page_number
        if page is None:  # pragma: no cover - the caller passes paged tables only
            continue
        answer = by_table.get((page, element.id))
        if answer is None:
            raise ToolboxProviderOutputInvalid(
                "The Toolbox fusion compare capability answered no decision for "
                f"table {element.id!r}"
            )
        chosen = None
        if answer.matched_secondary_index is not None:
            chosen = secondary.pages[page][answer.matched_secondary_index]
        planned.append(
            (element, answer.recommended_source, answer.reason, chosen)
        )
    return planned


def _handle_single_provider_method(
    manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig
) -> MethodResult:
    """Satisfy ``fuse-providers`` with the extraction the manifest already carries.

    There is nothing to re-run: the manifest's elements are the configured
    provider's extraction, with the pages the deterministic router took from
    the secondary provider in dual mode (``fusion.apply_page_routes``). The
    method does not claim a single-provider document; it checks only that the
    manifest was extracted by the configured provider and has content. It used
    to extract the whole document again, uploaded anew and with the Toolbox
    cache off, once per ``fuse-providers`` step, and changed nothing in the
    manifest: a full extraction of cost for no content.
    """
    configured = config.toolbox.providers["toolbox_provider"]
    obligation = next(
        (item for item in manifest.obligations if item.id == obligation_id), None
    )
    if obligation is None:
        return _missing_obligation(obligation_id)
    if obligation.kind != "fuse-providers":
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_SINGLE_PROVIDER_ONLY),
        )

    provider = str(manifest.extractor.configuration.get("toolbox_provider") or "")
    if not provider:
        return MethodResult(
            success=False,
            validated=False,
            message="The manifest does not record the provider it was extracted by",
        )
    if provider != configured:
        return MethodResult(
            success=False,
            validated=False,
            message=(
                f"The manifest was extracted by {provider}, not by the configured "
                f"provider ({configured})"
            ),
        )
    if not manifest.elements:
        return MethodResult(
            success=False,
            validated=False,
            message="The manifest extraction has no elements",
        )
    return MethodResult(
        success=True,
        validated=True,
        message=(
            f"The manifest already carries the extraction ({provider}); "
            "nothing to re-extract"
        ),
    )


def _run_extract_fused(
    source_path: Path,
    *,
    secondary_provider: str,
    toolbox: ToolboxConfig,
    artifact_id: str | None = None,
    operations: RemoteOperations | None = None,
    target_id: str = "document",
    data_dir: Path | None = None,
) -> dict:
    """Run ``extract_fused`` synchronously via ``acessilia_sdk.runtime.run_sync``.

    Architecture note: when called from a thread with a running event loop
    (Agno Workflow, API), ``run_sync`` executes the coroutine in a worker
    thread and blocks the calling loop until fusion finishes. The handlers'
    contract stays synchronous; async callers must run the whole executor with
    ``await run_blocking(...)`` so as not to block the main event loop.
    """
    from acessilia_core.pipeline.fusion import extract_fused

    return run_sync(
        extract_fused(
            source_path,
            artifact_id=artifact_id,
            secondary_provider=secondary_provider,
            toolbox=toolbox,
            operations=operations,
            target_id=target_id,
            data_dir=data_dir,
        )
    )


def _reusable_fusion_payload_source(
    manifest: ProcessingManifest, config: CoreConfig
) -> FusionPayloadSource | None:
    """The fused extraction stored for this source, if the run would build it again.

    Reused only when the record's identity is the run's
    (:func:`~acessilia_core.run_identity.fusion_reuse_identity`: fusion options,
    deployment, providers, strategy version, #544) and it holds a Toolbox
    candidate, which is verified against its retained digest and request. A
    record the Core's former local fusion wrote is never reused (#804).
    """
    record = reusable_fusion_record(manifest)
    if record is None:
        return None
    expected = fusion_reuse_identity(config.fusion, config.toolbox)
    if json.dumps(record.get("identity"), sort_keys=True) != json.dumps(
        expected, sort_keys=True
    ):
        if candidate_expected(manifest):
            raise FusionCandidateBindingError(
                "The reusable fusion record does not belong to this run"
            )
        return None
    if record.get("producer") == TOOLBOX_PRODUCER or record.get("candidate"):
        return verified_candidate_source(manifest, record)
    return None


def _reusable_fusion_payload(
    manifest: ProcessingManifest, config: CoreConfig
) -> dict | None:
    """Backward-compatible view of the candidate-aware reuse consumer."""
    source = _reusable_fusion_payload_source(manifest, config)
    return None if source is None else source.payload


def _obtain_fusion_payload(
    manifest: ProcessingManifest,
    config: CoreConfig,
    *,
    source_path: Path,
    artifact_id: str | None,
    toolbox: ToolboxConfig,
    operations: RemoteOperations | None = None,
    obligation_id: str = "document",
) -> FusionPayloadSource:
    """The retained candidate, or a new dual extraction the Toolbox fuses.

    ``toolbox`` is the run's effective config (already elevated by
    :func:`~acessilia_core.toolbox.toolbox_client.resume_config`), so a resumed
    verified operation keeps the no-resend guard of ``extract_fused``.
    """
    source = _reusable_fusion_payload_source(manifest, config)
    if source is not None:
        return source
    if manifest.extractor.configuration.get("fusion_policy"):
        raise FusionCandidateStrategyUnsupportedError(
            "The manifest records a custom fusion policy, and the Toolbox fuses "
            "only with its default strategy"
        )
    payload = dict(
        _run_extract_fused(
            source_path,
            artifact_id=artifact_id,
            secondary_provider=config.fusion.secondary_provider,
            toolbox=toolbox,
            operations=operations,
            target_id=obligation_id,
            data_dir=config.paths.data_dir,
        )
    )
    candidate = payload.pop("fusion_candidate", None)
    return FusionPayloadSource(payload=payload, candidate=candidate)


def _replace_manifest_with_fused_elements(
    manifest: ProcessingManifest, elements: list[ManifestElement]
) -> None:
    manifest.elements = elements
    page_ids = {element.page_number or 1 for element in elements}
    existing_pages = {page.page_number: page for page in manifest.pages}
    manifest.pages = [
        PageDescriptor(
            page_number=number,
            width=existing_pages[number].width if number in existing_pages else None,
            height=existing_pages[number].height if number in existing_pages else None,
            element_ids=[
                element.id
                for element in elements
                if (element.page_number or 1) == number
            ],
        )
        for number in sorted(page_ids)
    ]
    manifest.summary.page_count = len(manifest.pages)
    manifest.summary.element_count = len(elements)
    manifest.summary.element_types = dict(
        Counter(element.type for element in elements)
    )


def _fusion_payload_problem(payload: dict[str, Any]) -> MethodResult | None:
    """The method failure for a payload outside the dual-provider semantics.

    The planned action is dual-provider: if only one provider took part, the
    planned semantics did not run, so the method fails to allow replanning to a
    single-provider method.
    """
    if payload.get("status") != "succeeded":
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_DUAL_FUSION_UNSUCCESSFUL),
        )
    provider = str(payload.get("provider") or "")
    if "+" not in provider:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_DUAL_FUSION_SINGLE_PROVIDER).format(
                provider=provider or "unknown"
            ),
        )
    return None


def _handle_dual_provider_fusion_method(
    manifest: ProcessingManifest, obligation_id: str, *,
    config: CoreConfig, ports: RunPorts,
) -> MethodResult:
    """Fuse two providers (docling+mineru) for the target obligation.

    Reuses ``acessilia_core.pipeline.fusion.extract_fused`` (phase 4) to produce the
    fused payload, writes the JSON to ``data_dir/artifacts/fusion/`` and returns
    it in ``MethodResult.artifacts``, leaving the ``ExecutorAgent`` to fold it
    into the manifest. Not admissible in single mode (FUSION_MODE=single).

    Reuses the initial fusion when the hash, document and configuration match.
    With no retained Toolbox candidate, both providers extract again and the
    Toolbox fuses them, as one journaled operation per request. Once a
    ``fusion-candidate@1`` record exists for this run instead, a missing,
    corrupt, stale or mismatched candidate raises the contract's typed
    ``FusionCandidateBindingError`` rather than quietly becoming a fresh
    extraction (#804 F1b, MG-07).

    ``ToolboxRecoveryRequired`` suspends the job: automatic recovery admits no
    new call, and evidence that cannot be written is not adopted. ``ToolboxOperationCancelled``, ``ToolboxProviderOutputInvalid``
    and ``FusionCandidateError`` propagate uncaught below: each is the
    input's own evidence failing on its own terms (cancellation, a provider's
    output failing its own published schema, a retained candidate failing its
    own contract's invariants), not a quality gap the executor's
    alternative-method replan (``single-provider``) should recover from
    (ADR-0040, #1003). The executor's own no-replan handling for these types
    lives in ``ExecutorAgent._run_obligation_handler``. ``ports`` keeps a
    recovered verified profile through :func:`resume_config` (#1202, #1203).
    """
    obligation = next(
        (o for o in manifest.obligations if o.id == obligation_id), None
    )
    if obligation is None:
        return _missing_obligation(obligation_id)
    source_path = Path(manifest.source.path)
    # Reuse the document the structure extractor already stored in the Toolbox.
    artifact_id = _source_artifact_id(manifest)
    try:
        source = _obtain_fusion_payload(
            manifest,
            config,
            source_path=source_path,
            artifact_id=artifact_id,
            toolbox=resume_config(config.toolbox, ports.operations),
            operations=ports.operations,
            obligation_id=obligation_id,
        )
    # Authority refusals must reach the executor without alternative-method recovery.
    except (
        ToolboxAuthorityMismatch, ToolboxAuthoritySubstituted,
        ToolboxAuthorityUnconfirmed, ToolboxOperationCancelled,
        ToolboxProviderOutputInvalid, ToolboxRecoveryRequired, FusionCandidateError,
    ):
        raise
    except Exception as exc:  # noqa: BLE001
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_DUAL_FUSION_FAILED).format(
                error_type=type(exc).__name__, error=exc
            ),
        )
    payload = source.payload
    problem = _fusion_payload_problem(payload)
    if problem is not None:
        return problem

    try:
        elements = _fused_text_elements(manifest, obligation.target_ids, payload)
    except (TypeError, ValueError) as exc:
        return MethodResult(success=False, validated=False, message=str(exc))

    # Every record is written before the manifest changes, so a failed write
    # suspends the run without an adoption nobody could verify (#1254).
    data_dir = config.paths.data_dir
    with storing_fusion_evidence():
        artifact = _persist_fusion_payload(
            manifest, payload, obligation_id, kind="fusion-payload", data_dir=data_dir
        )
        artifacts = [artifact]
        if source.candidate is not None:
            # Distinct adoption evidence: which obligation consumed which candidate.
            artifacts.append(persist_fusion_adoption(
                manifest, source, obligation_id, payload_artifact=artifact, data_dir=data_dir
            ))
    _replace_manifest_with_fused_elements(manifest, elements)
    return MethodResult(
        success=True,
        validated=True,
        message=t(MSG_DUAL_FUSION_DONE),
        artifacts=artifacts,
    )


def _parse_fused_page_number(
    raw: dict[str, Any], manifest: ProcessingManifest
) -> int:
    page = raw.get("page_number", raw.get("page"))
    if page is None:
        if len(manifest.pages) > 1:
            raise ValueError("Fusion omitted page identity for a multipage document")
        page = manifest.pages[0].page_number if manifest.pages else 1
    if type(page) is not int or page < 1:
        raise ValueError("Fusion returned an invalid page number")
    return page


def _group_fused_raw_elements(
    manifest: ProcessingManifest, payload: dict[str, Any]
) -> dict[int, list[dict[str, Any]]]:
    raw_elements = payload.get("document", {}).get("elements")
    if not isinstance(raw_elements, list) or not raw_elements:
        raise ValueError("Fusion returned no usable document elements")
    by_page: dict[int, list[dict[str, Any]]] = {}
    for raw in raw_elements:
        if not isinstance(raw, dict) or raw.get("type") != "paragraph":
            raise ValueError("Fusion returned unsupported structured content")
        text = raw.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Fusion returned an empty text block")
        page = _parse_fused_page_number(raw, manifest)
        by_page.setdefault(page, []).append(raw)
    return by_page


def _build_fused_page_elements(
    manifest: ProcessingManifest,
    *,
    page_number: int,
    rows: list[dict[str, Any]],
    originals: list[ManifestElement],
    start_order: int,
    provider: str,
) -> list[ManifestElement]:
    # Keep every existing ID and reference; ambiguous mappings fail closed.
    if len(rows) < len(originals):
        raise ValueError(
            "Fusion cannot safely map fewer blocks to existing element references"
        )
    page_result: list[ManifestElement] = []
    for index, raw in enumerate(rows):
        reading_order = start_order + len(page_result)
        if index < len(originals):
            element = originals[index].model_copy(deep=True)
            before = content_revision(element)
            element.text = raw["text"]
            element.page_number = page_number
            invalidate_derived_results(element, before=before)
        else:
            identifier = hashlib.sha256(
                json.dumps([manifest.manifest_id, page_number, index, raw["text"]]).encode()
            ).hexdigest()[:24]
            element = ManifestElement(
                id=f"element-fusion-{identifier}",
                type="paragraph",
                raw_label="paragraph",
                reading_order=reading_order,
                hierarchy_level=0,
                page_number=page_number,
                text=raw["text"],
            )
        element.metadata["fusion_provider"] = provider
        element.reading_order = reading_order
        page_result.append(element)
    return page_result


def _fused_text_elements(
    manifest: ProcessingManifest, target_ids: list[str], payload: dict[str, Any]
) -> list[ManifestElement]:
    # The fusion adapter currently emits text-only blocks. It cannot safely
    # replace a structured document or a subset with a whole-document result.
    if any(element.type != "paragraph" for element in manifest.elements) or set(
        target_ids
    ) != {element.id for element in manifest.elements}:
        raise ValueError("Text fusion requires all paragraphs of a text-only manifest")
    originals = sorted(manifest.elements, key=lambda element: element.reading_order)
    by_page = _group_fused_raw_elements(manifest, payload)
    original_pages = {element.page_number or 1 for element in originals}
    if not original_pages.issubset(by_page):
        raise ValueError("Fusion omitted a source page")

    result: list[ManifestElement] = []
    for number, rows in sorted(by_page.items()):
        old = [
            element for element in originals if (element.page_number or 1) == number
        ]
        result.extend(
            _build_fused_page_elements(
                manifest,
                page_number=number,
                rows=rows,
                originals=old,
                start_order=len(result) + 1,
                provider=payload["provider"],
            )
        )
    return result


def _persist_fusion_payload(
    manifest: ProcessingManifest,
    payload: dict[str, Any],
    obligation_id: str,
    *,
    kind: str,
    data_dir: Path,
) -> Artifact:
    """Write the payload atomically, addressed by its manifest scope and content,
    under the run's ``data_dir``."""

    content = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    scope = hashlib.sha256(json.dumps([
        manifest.manifest_id, manifest.source.document_id, manifest.source.sha256,
        manifest.revision, obligation_id,
    ]).encode()).hexdigest()
    return write_atomic_artifact(
        content,
        category="fusion",
        scope=scope,
        kind=kind,
        suffix="json",
        media_type="application/json",
        data_dir=data_dir,
        id_prefix=kind.removesuffix("-payload"),
    )
