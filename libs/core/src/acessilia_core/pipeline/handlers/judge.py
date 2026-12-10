"""The ``vlm-pairwise-judge`` handler: a page judge between the two providers.

It runs the page judge (``libs/core/src/acessilia_core/pipeline/judge.py``) on
the pages of the obligation's targets, with the secondary provider's extraction
(``_secondary_or_failure``), and reports the outcome. Moved verbatim from the
PDDL orchestrator once ADR-0017 was accepted (#402, phase 3, step 6).

Which pages are worth judging is the Toolbox's since #1130 (C-05, ``D-F2-3``):
``document.fusion.compare@1``'s ``judge_prefilter`` compares the two
transcriptions and answers whether they diverge enough for the VLM. The Core
still owns the candidates (which transcription belongs to which provider, and
the replaced primary page of a routed one), the render, the truncation warning,
the ``pB`` threshold and the recording, and it never swaps a page mid-plan.
"""

from __future__ import annotations

from typing import Any

from acessilia_core.config import CoreConfig
from acessilia_core.execution.models import MethodResult
from acessilia_core.logger import logger
from acessilia_core.manifest.models import Artifact, ManifestElement, ProcessingManifest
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
)
from acessilia_core.pipeline.judge import (
    _candidate_texts,
    _judge_candidates,
    _judge_one_page,
    _judgement_result,
)
from acessilia_core.pipeline.secondary import (
    _secondary_or_failure,
    _SecondaryExtraction,
)
from acessilia_core.pipeline.toolbox_fusion_compare import (
    CompareOutcome,
    compare_context,
    compare_operation,
)
from acessilia_core.ports import RunPorts


def _handle_vlm_pairwise_judge_method(
    manifest: ProcessingManifest,
    obligation_id: str,
    *,
    config: CoreConfig,
    ports: RunPorts,
) -> MethodResult:
    """Pairwise VLM judge between the two providers' pages.

    ``judge_prefilter`` names the pages whose two transcriptions diverge; only
    those reach the Toolbox (``document.adjudicate.page``), which returns the
    position-debiased probability that the secondary page is the more faithful
    transcription. Candidate A is the page the manifest carries and B the other
    provider's: the secondary page, or, on a page the deterministic router
    already took from the secondary provider (its elements carry that
    ``metadata.provider``), the primary elements it replaced. Such a page
    without the replaced elements in the artifact is skipped: comparing it with
    the secondary page would compare MinerU with itself and report a
    confirmation. A page whose prefilter answer is ``missing-transcription`` is
    skipped as it always was, and ``agree``/``no-comparable-text`` are recorded
    as the agreement they are. Of docstruct's two-threshold rule
    (``decide_pair``) only the ``p_new > DEFAULT_NEW_THR`` branch applies: there
    is no previous judge to consult here. A confirmed page satisfies the
    obligation; a preferred alternative is recorded in ``page_judgement`` but
    not swapped in (that would reopen the manifest mid-plan), so the method
    fails and the non-critical obligation becomes a technical warning. An
    answer without a valid ``pB`` fails the method instead of counting as a
    confirmation.
    """
    elements = _target_elements(manifest, obligation_id)
    if not elements:
        return _missing_obligation(obligation_id)
    secondary, failure = _secondary_or_failure(manifest)
    if failure is not None:
        return failure
    assert secondary is not None

    scheduled = _scheduled_pages(manifest, elements, secondary)
    if not scheduled:
        return _judgement_result(elements, {})
    outcome = compare_operation(
        _judge_page_inputs(manifest, secondary, scheduled),
        operation="judge_prefilter",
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
        target_ids=_judge_targets(manifest, scheduled),
    )
    if outcome.failure is not None:
        return failure_result(
            manifest,
            obligation_id,
            outcome,
            ports=ports,
            data_dir=config.paths.data_dir,
        )

    judgements, judged_failure = _judged_pages(manifest, outcome, scheduled, config)
    artifact = _judge_evidence(
        manifest,
        obligation_id,
        outcome,
        judged=judgements,
        state=_judge_state(outcome, judgements),
        detail={"vlm_failure": judged_failure is not None},
        config=config,
        ports=ports,
    )
    if judged_failure is not None:
        return judged_failure.model_copy(update={"artifacts": [artifact]})
    return _judgement_result(elements, judgements, artifacts=[artifact])


def _judge_state(
    outcome: CompareOutcome, judgements: dict[int, dict[str, Any]]
) -> tuple[str, str]:
    """The canonical state of the prefilter answer, and its reason code.

    The record describes the capability's answer, not the VLM's: when the
    prefilter named pages to judge the Core followed it (``adopted``), whether
    or not a later VLM call succeeded. A page the prefilter answered
    ``missing-transcription`` or ``no-comparable-text`` for has no decision to
    apply, so the state is ``not_applied`` with that reason.
    """
    if any(entry["pB"] is not None for entry in judgements.values()):
        return "adopted", "judged"
    if judgements:
        return "adopted", "confirmed"
    reasons = {page.reason for page in outcome.pages}
    reason = sorted(reasons)[0] if reasons else "missing-transcription"
    return "not_applied", reason


def _scheduled_pages(
    manifest: ProcessingManifest,
    elements: list[ManifestElement],
    secondary: _SecondaryExtraction,
) -> dict[int, tuple[str, str, list[dict[str, Any]]]]:
    """The pages with two transcriptions, and which provider each side is.

    A page the router took from the secondary provider without the primary
    elements it replaced has no second transcription to compare, so it is not
    scheduled at all; a page with an empty side is scheduled and the prefilter
    answers ``missing-transcription`` for it.
    """
    scheduled: dict[int, tuple[str, str, list[dict[str, Any]]]] = {}
    for page_number in sorted({e.page_number for e in elements if e.page_number}):
        candidates = _judge_candidates(manifest, secondary, page_number)
        if candidates is not None:
            scheduled[page_number] = candidates
    return scheduled


def _judge_targets(
    manifest: ProcessingManifest,
    scheduled: dict[int, tuple[str, str, list[dict[str, Any]]]],
) -> dict[int, tuple[str, ...]]:
    """The ids each page's decision covers (H3): the page's own elements."""
    return {
        page: tuple(element.id for element in _page_elements(manifest, page))
        for page in scheduled
    }


def _judge_page_inputs(
    manifest: ProcessingManifest,
    secondary: _SecondaryExtraction,
    scheduled: dict[int, tuple[str, str, list[dict[str, Any]]]],
) -> list[PageInput]:
    """One request page per scheduled page, with the other provider's side."""
    return [
        page_input(
            page_number,
            primary=[
                element_payload(element, page_number=page_number)
                for element in _page_elements(manifest, page_number)
            ],
            secondary=[
                raw_element_payload(block, page_number=page_number)
                for block in other_blocks
            ],
            primary_size=manifest_page_size(manifest, page_number),
            secondary_size=recorded_page_size(secondary.sizes, page_number),
        )
        for page_number, (_, _, other_blocks) in scheduled.items()
    ]


def _judged_pages(
    manifest: ProcessingManifest,
    outcome: CompareOutcome,
    scheduled: dict[int, tuple[str, str, list[dict[str, Any]]]],
    config: CoreConfig,
) -> tuple[dict[int, dict[str, Any]], MethodResult | None]:
    """Record each page's answer, asking the VLM only where the prefilter says so."""
    judgements: dict[int, dict[str, Any]] = {}
    for answer in outcome.pages:
        content, other, other_blocks = scheduled[answer.page_number]
        if answer.reason == "missing-transcription":
            logger.info(
                "vlm-pairwise-judge: page {} has no two transcriptions; skipped",
                answer.page_number,
            )
            continue
        if not answer.should_judge:
            judgements[answer.page_number] = {
                "content": content,
                "choice": content,
                "pB": None,
                "reason": "agree",
            }
            continue
        primary_md, secondary_md = _candidate_texts(
            _page_elements(manifest, answer.page_number), other_blocks
        )
        judgement, failure = _judge_one_page(
            manifest,
            answer.page_number,
            content,
            other,
            primary_md,
            secondary_md,
            toolbox=config.toolbox,
        )
        if failure is not None:
            return judgements, failure
        assert judgement is not None
        judgements[answer.page_number] = judgement
    return judgements, None


def _judge_evidence(
    manifest: ProcessingManifest,
    obligation_id: str,
    outcome: CompareOutcome,
    *,
    judged: dict[int, dict[str, Any]],
    state: tuple[str, str],
    detail: dict[str, Any],
    config: CoreConfig,
    ports: RunPorts,
) -> Artifact:
    """The decision of the prefilter and of the VLM calls it caused."""
    applied, reason = state
    return decide(
        manifest,
        obligation_id,
        outcome,
        applied=applied,
        reason=reason,
        applied_detail={
            **detail,
            "judged_pages": sorted(judged),
            "agreed_pages": sorted(
                page for page, entry in judged.items() if entry["pB"] is None
            ),
            "vlm_pages": sorted(
                page for page, entry in judged.items() if entry["pB"] is not None
            ),
        },
        ports=ports,
        data_dir=config.paths.data_dir,
    )
