"""The page judge: which provider's reading of a page the vision model prefers.

For ``FUSION_MODE=dual``, ``_judge_candidates`` picks the two transcriptions of
a page and which provider each belongs to, and ``_judge_one_page`` renders the
page (``_render_page_png``) and asks ``document.adjudicate.page``
(``_judge_page``) through the SDK's atomic clients (#1136), with the run's
``ToolboxConfig``. Which pages are worth judging is no longer decided here: the
Toolbox's ``document.fusion.compare@1`` ``judge_prefilter`` operation compares
the two transcriptions since #1130 (C-05, ``D-F2-3``) and the handler follows
its answer. The clients carry the calls and ``page_judgement_probability`` reads
``pB``; the core keeps its decisions: the source check, which pages have two
transcriptions, the render size, the truncation warning, the threshold that
turns ``pB`` into a choice and what each failure means.
``_judgement_result`` records each page's judgement on its elements and reports
the method's outcome.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from acessilia_core.config import ToolboxConfig
from acessilia_core.execution.models import MethodResult
from acessilia_core.i18n import t
from acessilia_core.logger import logger
from acessilia_core.manifest.models import Artifact, ManifestElement, ProcessingManifest
from acessilia_core.pipeline.handlers import messages as step_messages
from acessilia_core.pipeline.handlers.common import _page_elements
from acessilia_core.pipeline.secondary import (
    _CALIBRATED_PAIR,
    _page_markdown,
    _SecondaryExtraction,
)
from acessilia_core.pipeline.toolbox import _render_client, _source_artifact_id
from acessilia_sdk.toolbox.clients.pdf import check_renderable

#: The judge's probability above which the other candidate's page replaces the
#: chosen one. The judge measures; when to swap is the Core's decision (ADR-0028).
PREFER_OTHER_THRESHOLD = 0.5
#: Resolution of the page image sent to the judge.
_JUDGE_PAGE_DPI = 144
#: Longest side, in pixels, of that image: two candidates plus the image must
#: fit one 8192-token slot of the production vision model.
_JUDGE_PAGE_MAX_SIDE = 1600


def _render_page_png(
    source_path: Path,
    page_number: int,
    artifact_id: str | None = None,
    media_type: str | None = None,
    *,
    toolbox: ToolboxConfig,
) -> bytes:
    """Page ``page_number`` (1-based) of a PDF, PNG or JPEG as PNG, rendered by the Toolbox.

    The whole page, at ``_JUDGE_PAGE_DPI`` with its longest side bounded by
    ``_JUDGE_PAGE_MAX_SIDE``, with the run's ``toolbox``. The source is checked
    first, as for every render (``ValueError``), and the client resends a
    source the Toolbox lost.
    """
    from acessilia_sdk.runtime import run_sync

    check_renderable(source_path, media_type)

    async def render() -> bytes:
        client = _render_client(artifact_id, toolbox)
        try:
            page = await client.render(
                source_path,
                artifact_id,
                page_number=page_number,
                dpi=_JUDGE_PAGE_DPI,
                max_side=_JUDGE_PAGE_MAX_SIDE,
            )
        finally:
            await client.close()
        return page.image

    return run_sync(render())


def _answer_document(envelope: dict[str, Any]) -> dict[str, Any]:
    """The answer's ``document`` when it is an object, else ``{}`` (no ``pB``)."""
    document = envelope.get("document")
    return document if isinstance(document, dict) else {}


def _judge_page(
    image: bytes, candidate_a: str, candidate_b: str, *, toolbox: ToolboxConfig
) -> dict[str, Any]:
    """``document.adjudicate.page`` on ``image``: the answer's document."""
    from acessilia_core.toolbox.toolbox_client import make_toolbox_client
    from acessilia_sdk.runtime import run_sync
    from acessilia_sdk.toolbox.clients import ToolboxAdjudicateClient

    async def call() -> dict[str, Any]:
        client = make_toolbox_client(ToolboxAdjudicateClient, toolbox)
        try:
            with tempfile.TemporaryDirectory(prefix="acessilia-judge-") as directory:
                path = Path(directory) / "page.png"
                path.write_bytes(image)
                envelope = await client.judge_page(
                    candidate_a, candidate_b, file_path=path
                )
        finally:
            await client.close()
        document = _answer_document(envelope)
        logger.info(
            "Toolbox: page adjudication finished (pB={})", document.get("pB", "?")
        )
        return document

    return run_sync(call())


#: Characters per candidate the Toolbox's judge reads (``judge_max_chars`` of
#: ``qwen3-vl-8b`` in its ``providers-config.yaml``); beyond it the candidate is
#: cut on the Toolbox side, so the verdict does not cover the whole page.
_JUDGE_MAX_CHARS = 6000


def _judge_candidates(
    manifest: ProcessingManifest, secondary: _SecondaryExtraction, page_number: int
) -> tuple[str, str, list[dict[str, Any]]] | None:
    """``(content, other, other blocks)`` of a page, or ``None`` when it has no pair.

    Candidate A is the page the manifest carries and B the other provider's. A
    page the router took from the secondary provider is skipped when the
    artifact does not keep the primary page it replaced: comparing it with the
    secondary page would compare one provider with itself.
    """
    primary_name = _CALIBRATED_PAIR[0]
    page_elements = _page_elements(manifest, page_number)
    adopted = any(
        element.metadata.get("provider") == secondary.provider
        for element in page_elements
    )
    if adopted:
        if page_number not in secondary.replaced_primary:
            logger.warning(
                "vlm-pairwise-judge: page {} came from {}, but the artifact does not "
                "keep the {} page it replaced; skipped",
                page_number,
                secondary.provider,
                primary_name,
            )
            return None
        content, other = secondary.provider, primary_name
        other_blocks = secondary.replaced_primary[page_number]
    else:
        content, other = primary_name, secondary.provider
        other_blocks = secondary.pages.get(page_number, [])
    return content, other, other_blocks


def _candidate_texts(
    page_elements: list[ManifestElement], other_blocks: list[dict[str, Any]]
) -> tuple[str, str]:
    """The two transcriptions the VLM reads, as the page's text.

    Not a comparison: the judge is asked about the very texts this builds, and
    the prefilter decides whether it is asked at all.
    """
    return (
        _page_markdown((element.type, element.text) for element in page_elements),
        _page_markdown(
            (str(block.get("type") or ""), block.get("text")) for block in other_blocks
        ),
    )


def _judge_one_page(
    manifest: ProcessingManifest,
    page_number: int,
    content: str,
    other: str,
    primary_md: str,
    secondary_md: str,
    *,
    toolbox: ToolboxConfig,
) -> tuple[dict[str, Any] | None, MethodResult | None]:
    """Render a page, ask the judge, and read its answer: ``(judgement, failure)``.

    The judgement prefers ``other`` when ``pB > PREFER_OTHER_THRESHOLD``. A page
    that cannot be rendered, a refused or failed call, and an answer without a
    valid ``pB`` are failures of the method.
    """
    from acessilia_sdk.toolbox import (
        ToolboxAuthenticationError,
        ToolboxContractViolation,
        ToolboxError,
        ToolboxOperationCancelled,
        ToolboxProviderOutputInvalid,
    )
    from acessilia_sdk.toolbox.clients.adjudicate import page_judgement_probability

    source_path = Path(manifest.source.path)
    try:
        image = _render_page_png(
            source_path,
            page_number,
            _source_artifact_id(manifest),
            manifest.source.media_type,
            toolbox=toolbox,
        )
    except (ToolboxOperationCancelled, ToolboxProviderOutputInvalid):
        # A cancellation (#1080) or a contract violation on the render is
        # terminal/a defect, not a refusal of this page: a failed
        # MethodResult here would let the executor replan into
        # human-review as though the render merely declined (ADR-0040).
        raise
    except Exception as exc:  # noqa: BLE001 - rendering a broken source
        return None, MethodResult(
            success=False,
            validated=False,
            message=t(step_messages.MSG_JUDGE_RENDER_FAILED).format(
                page_number=page_number, error=exc),
        )
    truncated = max(len(primary_md), len(secondary_md)) > _JUDGE_MAX_CHARS
    if truncated:
        logger.warning(
            "vlm-pairwise-judge: page {} exceeds {} characters; "
            "the judge reads the truncated transcription",
            page_number,
            _JUDGE_MAX_CHARS,
        )
    logger.info("vlm-pairwise-judge: judging page {}", page_number)
    try:
        answer = _judge_page(image, primary_md, secondary_md, toolbox=toolbox)
    except (ToolboxOperationCancelled, ToolboxProviderOutputInvalid):
        # A cancellation (#1080) is a terminal outcome, not a quality gap to
        # report as a failed MethodResult; a contract violation on the
        # judge's own answer is not a refusal of this page or an outage
        # either. Neither must become a failed MethodResult, which would let
        # the executor replan into human-review as though the judge merely
        # declined or was cancelled (ADR-0040, #1080).
        raise
    except (ToolboxAuthenticationError, ToolboxContractViolation) as exc:
        return None, MethodResult(
            success=False,
            validated=False,
            message=t(step_messages.MSG_JUDGE_REFUSED).format(
                error_type=type(exc).__name__, error=exc),
        )
    except ToolboxError as exc:
        return None, MethodResult(
            success=False,
            validated=False,
            message=t(step_messages.MSG_JUDGE_UNAVAILABLE).format(
                error_type=type(exc).__name__, error=exc),
        )
    p_b = page_judgement_probability(answer)
    if p_b is None:
        return None, MethodResult(
            success=False,
            validated=False,
            message=t(step_messages.MSG_JUDGE_INVALID_PB).format(
                page_number=page_number, p_b=repr(answer.get("pB"))),
        )
    return {
        "content": content,
        "choice": other if p_b > PREFER_OTHER_THRESHOLD else content,
        "pB": p_b,
        "pB_ab": answer.get("pB_ab"),
        "pA_ba": answer.get("pA_ba"),
        "model": answer.get("model"),
        "truncated": truncated,
    }, None


def _judgement_result(
    elements: list[ManifestElement],
    judgements: dict[int, dict[str, Any]],
    *,
    artifacts: list[Artifact] | None = None,
) -> MethodResult:
    """Record each page's judgement on its elements and report the method's outcome.

    A page whose judge prefers the other provider fails the method: the swap
    is recorded, not applied. Otherwise the pages are confirmed. ``artifacts``
    carries the comparison's applied-state evidence (#1130).
    """
    evidence = list(artifacts or [])
    if not judgements:
        return MethodResult(
            success=False,
            validated=False,
            message=t(step_messages.MSG_JUDGE_NO_PAGES),
            artifacts=evidence,
        )
    for element in elements:
        if element.page_number in judgements:
            element.metadata["page_judgement"] = judgements[element.page_number]

    preferred = {
        page: judgement
        for page, judgement in judgements.items()
        if judgement["choice"] != judgement["content"]
    }
    if preferred:
        return MethodResult(
            success=False,
            validated=False,
            message=t(step_messages.MSG_JUDGE_PREFERS_OTHER).format(
                routes=", ".join(
                    f"p{page}: {j['choice']} pB={j['pB']:.2f}"
                    for page, j in sorted(preferred.items())
                )
            ),
            artifacts=evidence,
        )
    return MethodResult(
        success=True,
        validated=True,
        message=t(step_messages.MSG_JUDGE_CONFIRMS).format(
            pages=", ".join(
                f"{page} ({j['content']}, pB={j['pB']:.2f})"
                if j["pB"] is not None
                else f"{page} ({j['content']}, {t(step_messages.MSG_JUDGE_AGREES)})"
                for page, j in sorted(judgements.items())
            )
        ),
        artifacts=evidence,
    )
