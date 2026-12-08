"""Deterministic handlers for the providers' extraction: fusing, choosing or confirming it.

``dual-provider-fusion`` runs both providers and fuses their extraction
(``acessilia_core.pipeline.fusion.extract_fused``), reusing a fusion already recorded
for the same source. ``single-provider`` is the other method for
``fuse-providers``; it chooses nothing, and only checks that the manifest
already carries the configured provider's extraction.

``table-smart-fusion`` and ``agreement-rule`` choose between the two providers
of ``FUSION_MODE=dual``; they port Dr.DocBench rules (tree_differ_v2.py of the
drbench-2026-snapshot tag and docstruct.fusion.adjudication.decide_v1). They
read the secondary provider's extraction (``acessilia_core.pipeline.secondary``).
The rules were calibrated on the docling + mineru pair, so any other pair fails
explicitly.

Moved from the PDDL orchestrator (#402, phase 3, step 6): the code verbatim,
with the two docstrings of the dual-provider fusion translated from Portuguese.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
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
from acessilia_core.manifest.toolbox_fusion_candidate import FusionCandidateBindingError
from acessilia_core.pipeline.elements import _element_bbox
from acessilia_core.pipeline.handlers.common import (
    _missing_obligation,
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
    MSG_ROUTER_NO_PAGE,
    MSG_ROUTER_PRIMARY,
    MSG_ROUTER_SECONDARY,
    MSG_SINGLE_PROVIDER_ONLY,
    MSG_TABLE_SOURCE,
)
from acessilia_core.pipeline.secondary import (
    _CALIBRATED_PAIR,
    _page_markdown,
    _pair_block,
    _secondary_or_failure,
    _SecondaryExtraction,
)
from acessilia_core.pipeline.toolbox import _source_artifact_id
from acessilia_core.run_identity import fusion_reuse_identity
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox import (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
)
from docstruct.tables.ast import analyze_table_complexity

#: Accepted Dr.DocBench table preference (TEDS): MinerU's table, unless Docling's
#: has spans or is the only one.
_TABLE_PREFERENCE = "mineru"


def _match_secondary_table(
    element: ManifestElement,
    manifest: ProcessingManifest,
    candidates: list[dict[str, Any]],
    secondary: _SecondaryExtraction,
    *,
    single_primary_on_page: bool,
) -> dict[str, Any] | None:
    match = _pair_block(element, manifest, candidates, secondary, set())
    if (
        match is None
        and len(candidates) == 1
        and single_primary_on_page
        and (
            _element_bbox(element, manifest) is None
            or secondary.bbox(candidates[0]) is None
        )
    ):
        # One table on each side and no position to compare them by: the
        # same table. With both positions known and no overlap, they are not.
        match = 0
    return candidates[match] if match is not None else None


def _decide_table_source(
    primary_ast: Any,
    candidates: list[dict[str, Any]],
    chosen: dict[str, Any] | None,
) -> tuple[str, str]:
    primary_name = _CALIBRATED_PAIR[0]
    chosen_meta = (chosen or {}).get("metadata") or {}
    if primary_ast and analyze_table_complexity(primary_ast).has_spans:
        return primary_name, "primary-has-spans"
    if not candidates:
        return primary_name, "no-secondary-table"
    if chosen is None:
        return primary_name, "no-secondary-match"
    if not (chosen.get("text") or chosen_meta.get("table_ast")):
        return primary_name, "secondary-table-empty"
    return _TABLE_PREFERENCE, f"preference-{_TABLE_PREFERENCE}"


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
    manifest: ProcessingManifest, obligation_id: str
) -> MethodResult:
    """Pick each table's source between the two providers (Dr.DocBench rule).

    Docling's table is kept when it has spans (MinerU flattens them) or when it
    is the only one; otherwise MinerU's table is adopted. Tables are paired by
    position or text; a page with a single table on each side pairs them only
    when there is no position to compare. The choice and its reason are recorded
    in ``table_source`` / ``table_source_reason``.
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

    secondary_name = _CALIBRATED_PAIR[1]
    primary_tables_by_page = Counter(
        element.page_number
        for element in manifest.elements
        if element.type == "table"
    )
    reasons: Counter[str] = Counter()
    for element in tables:
        candidates = [
            block
            for block in secondary.pages.get(element.page_number or 0, [])
            if block.get("type") == "table"
        ]
        chosen = _match_secondary_table(
            element,
            manifest,
            candidates,
            secondary,
            single_primary_on_page=primary_tables_by_page[element.page_number] == 1,
        )
        source, reason = _decide_table_source(
            (element.metadata or {}).get("table_ast"), candidates, chosen
        )
        if source == secondary_name and chosen is not None:
            _adopt_secondary_table(element, chosen)
        element.metadata["table_source"] = source
        element.metadata["table_source_reason"] = reason
        reasons[reason] += 1

    return MethodResult(
        success=True,
        validated=True,
        message=t(MSG_TABLE_SOURCE).format(
            reasons=", ".join(
                f"{reason}={count}" for reason, count in sorted(reasons.items())
            )
        ),
    )


def _handle_agreement_rule_method(
    manifest: ProcessingManifest, obligation_id: str
) -> MethodResult:
    """Deterministic page router between the providers (``decide_v1``).

    When the router keeps the primary (Docling) page the obligation is
    satisfied without changing the text. When it picks the secondary page the
    decision is recorded but not applied: replacing a whole page would reopen
    the manifest mid-plan, and Dr.DocBench measured this router below the
    block-level fusion the core already runs. The method then fails, so the
    obligation goes to ``human-review`` with the route in ``page_route``.
    """
    from docstruct.fusion.adjudication import decide_v1

    elements = _target_elements(manifest, obligation_id)
    if not elements:
        return _missing_obligation(obligation_id)
    secondary, failure = _secondary_or_failure(manifest)
    if failure is not None:
        return failure
    assert secondary is not None

    primary_name = _CALIBRATED_PAIR[0]
    routes: dict[int, tuple[str, str]] = {}
    for page_number in sorted({e.page_number for e in elements if e.page_number}):
        primary_md = _page_markdown(
            (element.type, element.text)
            for element in sorted(manifest.elements, key=lambda e: e.reading_order)
            if element.page_number == page_number
        )
        secondary_md = _page_markdown(
            (str(block.get("type") or ""), block.get("text"))
            for block in secondary.pages.get(page_number, [])
        )
        routes[page_number] = decide_v1(primary_md, secondary_md)

    for element in elements:
        if element.page_number in routes:
            choice, reason = routes[element.page_number]
            element.metadata["page_route"] = {"choice": choice, "reason": reason}

    rerouted = {page: route for page, route in routes.items() if route[0] != primary_name}
    if not routes:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_ROUTER_NO_PAGE),
        )
    if rerouted:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_ROUTER_SECONDARY).format(
                routes=", ".join(
                    f"p{page}: {reason}"
                    for page, (_, reason) in sorted(rerouted.items())
                )
            ),
        )
    return MethodResult(
        success=True,
        validated=True,
        message=t(MSG_ROUTER_PRIMARY).format(
            pages=", ".join(map(str, sorted(routes)))
        ),
    )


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
    policy=None,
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
            policy=policy,
            secondary_provider=secondary_provider,
            toolbox=toolbox,
        )
    )


def _reusable_fusion_payload_source(
    manifest: ProcessingManifest, config: CoreConfig
) -> FusionPayloadSource | None:
    """The fused extraction stored for this source, if the run would build it again.

    Reused only when the record's identity is the run's
    (:func:`~acessilia_core.run_identity.fusion_reuse_identity`: fusion options,
    deployment, providers, strategy version) and, for a local producer, the
    policy matches (#544). A Toolbox-candidate record is verified against its
    retained digest and request instead; its contract strategy is opaque.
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
    if record.get("producer") == "toolbox-fusion-candidate" or record.get("candidate"):
        return verified_candidate_source(manifest, record)
    from dataclasses import asdict

    from docstruct.policy import FusionPolicy

    expected_policy = manifest.extractor.configuration.get("fusion_policy")
    if expected_policy is None:
        expected_policy = asdict(FusionPolicy())
    if record.get("policy") != expected_policy:
        return None
    payload = record["payload"]
    return (
        FusionPayloadSource(payload=payload, producer="core-local")
        if isinstance(payload, dict)
        else None
    )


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
) -> FusionPayloadSource:
    source = _reusable_fusion_payload_source(manifest, config)
    if source is not None:
        return source
    from docstruct.policy import FusionPolicy

    policy_config = manifest.extractor.configuration.get("fusion_policy")
    policy = FusionPolicy.from_dict(policy_config) if policy_config else None
    secondary = config.fusion.secondary_provider
    if policy is None:
        payload = _run_extract_fused(
            source_path,
            artifact_id=artifact_id,
            secondary_provider=secondary,
            toolbox=config.toolbox,
        )
    else:
        payload = _run_extract_fused(
            source_path,
            artifact_id=artifact_id,
            policy=policy,
            secondary_provider=secondary,
            toolbox=config.toolbox,
        )
    return FusionPayloadSource(payload=payload, producer="core-local")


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
    manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig
) -> MethodResult:
    """Fuse two providers (docling+mineru) for the target obligation.

    Reuses ``acessilia_core.pipeline.fusion.extract_fused`` (phase 4) to produce the
    fused payload, writes the JSON to ``data_dir/artifacts/fusion/`` and returns
    it in ``MethodResult.artifacts``, leaving the ``ExecutorAgent`` to fold it
    into the manifest and record the provenance on the attempt.

    In single mode (FUSION_MODE=single) the method is not admissible and the
    compiler must not select it.

    Reuses the initial fusion when the hash, the document and the configuration
    match. For a run with no retained Toolbox candidate, missing, corrupt or
    incompatible evidence triggers a new dual extraction, whose secondary
    provider is the run's ``FusionConfig.secondary_provider``. Once a Toolbox
    ``fusion-candidate@1`` record exists for this run instead, a missing,
    corrupt, stale or mismatched candidate raises the contract's typed
    ``FusionCandidateBindingError`` rather than quietly becoming a fresh local
    extraction (#804 F1b, MG-07): see the propagation note below.

    A ``ToolboxOperationCancelled`` from either provider is not caught here:
    it is a terminal outcome, not a quality gap to report as a failed,
    degraded or single-provider ``MethodResult``. The executor
    (``ExecutorAgent._run_obligation_handler``) does not offer this
    obligation a replan into ``single-provider`` either: a cancellation
    fails the obligation outright instead of going through the ordinary
    failed-method/alternative-method bookkeeping (#1003).

    A ``ToolboxProviderOutputInvalid`` is likewise not caught by the generic
    ``except Exception`` below: letting it become an ordinary failed
    ``MethodResult`` would make it eligible for the executor's
    alternative-method replan (``single-provider``), an implicit recovery
    ADR-0040 forbids for a provider's output failing its own published
    schema. It propagates for the executor to fail the obligation outright,
    kept a type distinct from ``ToolboxOperationCancelled``.

    A ``FusionCandidateBindingError`` propagates for the same ADR-0040
    reasoning: a retained Toolbox candidate failing its own contract's
    invariants (missing, corrupt, tampered, or bound to another source or
    invocation) is the candidate's own evidence failing validation, not an
    ordinary extraction failure the executor may recover from by replanning
    to ``single-provider``.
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
            manifest, config, source_path=source_path, artifact_id=artifact_id
        )
    # Authority refusals must reach the executor without alternative-method recovery.
    except (
        ToolboxAuthorityMismatch, ToolboxAuthoritySubstituted,
        ToolboxAuthorityUnconfirmed, ToolboxOperationCancelled,
        ToolboxProviderOutputInvalid, FusionCandidateBindingError,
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

    artifact = _persist_fusion_payload(
        manifest,
        payload,
        obligation_id,
        kind="fusion-payload",
        data_dir=config.paths.data_dir,
    )
    _replace_manifest_with_fused_elements(manifest, elements)
    artifacts = [artifact]
    if source.producer == "toolbox-fusion-candidate":
        # Distinct adoption evidence: the candidate identity is above, the
        # adoption records which obligation consumed which verified candidate.
        artifacts.append(
            persist_fusion_adoption(
                manifest,
                source,
                obligation_id,
                payload_artifact=artifact,
                data_dir=config.paths.data_dir,
            )
        )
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
