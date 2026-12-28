"""What the picture and table enrichment stages share.

``_extract_picture_bytes`` gives the image the vision model reads for an
element: its crop, rendered through the core's binding
(``acessilia_core.pipeline.toolbox``), or the image a DOCX or HTML picture
embeds. ``_retry_failed`` gives one more pass to the elements whose failure a
second try may fix. Moved verbatim from the PDDL orchestrator (#402, phase 3,
step 6).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.agents.salvage import is_unusable_answer
from acessilia_core.config import ToolboxConfig, VisionConfig
from acessilia_core.i18n import n, t
from acessilia_core.i18n.log_messages import (
    LOG_PDDL_ELEMENT_CROP_FAILED,
    LOG_PDDL_VISION_RETRY_PASS_FORMULAS,
    LOG_PDDL_VISION_RETRY_PASS_PICTURES,
    LOG_PDDL_VISION_RETRY_PASS_TABLES,
)
from acessilia_core.logger import logger
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.manifest.toolbox_docstruct_capabilities import PROPAGATING_ERRORS
from acessilia_core.pipeline.toolbox import _toolbox_render
from acessilia_core.ports import RunPorts
from docstruct.data_uri import decode_data_uri
from docstruct.geometry.boxes import best_effort_clip

if TYPE_CHECKING:
    from acessilia_core.agents.provider_breaker import ProviderBreaker
    from acessilia_sdk.toolbox.clients.pdf import ClipOrigin, RenderedPage


#: Vision-stage failures a second try may fix (pictures and tables): the
#: provider gave no answer, or a local admission rejection (capacity may have
#: freed by the second pass). A crop that could not be rendered will not
#: render the second time either, and an empty answer never becomes a
#: recorded failure: the output contract rejects it before any fold (#681).
_RETRIED_VISION_FAILURES = frozenset({"model_failed", "provider_blocked", "admission_rejected"})


def should_retry_vision_failure(reason: str | None) -> bool:
    """Whether a picture, table or formula-check failure gets the collective second pass.

    The policy is shared by the stages; keeping the set private and exposing
    the predicate gives the rule one name and one owner (#590 review).
    """
    return reason in _RETRIED_VISION_FAILURES


@asynccontextmanager
async def propagating_task_group() -> AsyncIterator[asyncio.TaskGroup]:
    """A ``TaskGroup`` whose failures reach the executor with their own type.

    ``asyncio.TaskGroup`` wraps every failure in an ``ExceptionGroup``; the
    executor's own policy tests the exception type, so a cancellation, an
    authority refusal, a wait timeout, a pending recovery or an invalid answer
    is unwrapped here instead of being handled as an ordinary object's failure
    (spec §8.1 of #1135). The group's other failures keep their own handling.
    """
    try:
        async with asyncio.TaskGroup() as group:
            yield group
    except ExceptionGroup as failed:
        _raise_propagating(failed)
        raise


def _raise_propagating(failed: BaseException) -> None:
    """Re-raise the first error of ``failed`` that must reach the executor."""
    pending: list[BaseException] = [failed]
    while pending:
        current = pending.pop(0)
        if isinstance(current, PROPAGATING_ERRORS):
            raise current
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)


#: The warning of the second pass, by the kind of object it tries again.
_RETRY_PASS_MSGIDS = {
    "pictures": LOG_PDDL_VISION_RETRY_PASS_PICTURES,
    "tables": LOG_PDDL_VISION_RETRY_PASS_TABLES,
    "formulas": LOG_PDDL_VISION_RETRY_PASS_FORMULAS,
}


async def _retry_failed(
    failed: list[tuple[int, ManifestElement]],
    attempt: Callable[[int, ManifestElement], Coroutine[Any, Any, bool]],
    *,
    kind: str,
    breaker: ProviderBreaker,
    delay_seconds: int,
    failure_of: Callable[[ManifestElement], str | None] = lambda _element: None,
) -> int:
    """Try once more, one at a time, what a vision stage left without a
    usable answer: the calls the model failed.

    A provider that failed for a while (006.pdf v5 lost every picture after
    slide 10) may be back after a wait. The breaker lets the first try through
    even when open, and a failure of it opens the breaker again, so a provider
    that is still down costs one call, not one per object. The pass waits
    ``delay_seconds`` first (``VisionConfig.retry_pass_delay_seconds``), unless
    ``failure_of`` says that the model answered every one of them, only badly.
    Returns how many objects the pass enriched.
    """
    if not failed:
        return 0
    answered = all(is_unusable_answer(failure_of(element)) for _, element in failed)
    delay = 0 if answered and not breaker.open else max(0, delay_seconds)
    kind_msgids = _RETRY_PASS_MSGIDS[kind]
    logger.warning(
        n(*kind_msgids, len(failed)).format(count=len(failed), delay=delay)
    )
    await asyncio.sleep(delay)
    breaker.probe()
    enriched = 0
    for position, element in failed:
        enriched += await attempt(position, element)
    return enriched


#: Longest side of a document's picture crop sent to the vision model. Reading the image is
#: most of a call on a CPU model server, and its time follows the number of pixels:
#: at 1280 a call took 37% to 61% less than at 2000, and a chart kept its 20 values
#: (#370). The bound also keeps every source renderable: the Toolbox refuses more
#: than 20 MP, which an unbounded crop of a large standalone image exceeds.
_PICTURE_MAX_SIDE = 1280


#: Longest side when the source is itself an image, such as a photo sent through the
#: interface: it is the whole content, and at 1280 a description lost a detail that the
#: one at 2000 had (#370).
_IMAGE_SOURCE_MAX_SIDE = 2000


#: Largest image decoded from a picture's embedded ``src``. A DOCX or HTML
#: image is the author's file, not a bounded render, so an oversized one is
#: left undescribed instead of being held in memory and sent to the model.
_EMBEDDED_PICTURE_MAX_BYTES = 20 * 1024 * 1024


#: Embedded image types sent to the vision model as they are: the raster
#: formats the providers read (and that ``pdf.render`` also accepts as input).
#: A vector image (SVG) is not something the model can be shown.
_EMBEDDED_PICTURE_TYPES = frozenset({"image/png", "image/jpeg", "image/jpg"})


def fallback_page_number(
    manifest: ProcessingManifest, element: ManifestElement
) -> int | None:
    """The page a picture or table step uses when the element has no box."""
    if element.page_number is None and len(manifest.pages) == 1:
        return manifest.pages[0].page_number
    return element.page_number


def element_crop_page(
    element: ManifestElement, fallback_page_number: int | None = None
) -> int:
    """The page a crop renders for ``element``, or ``0`` when it has none.

    The first provenance box's page, else ``fallback_page_number``. A formula
    passes its own page and no document fallback: a whole page is not a
    formula crop."""
    provenance = element.provenance[0] if element.provenance else None
    page = provenance.page_number if provenance is not None else fallback_page_number
    return page or 0


#: Where a formula records the readers that refused it in the causal pilot
#: (reader -> a record of the refused readings and what they were about:
#: ``formula_evidence``), so none is asked twice about the same evidence (#934).
FORMULA_READING_REFUSED = "formula_reading_refused"


def saved_crop_path(element: ManifestElement) -> Path | None:
    """The saved ``region_crop`` path in ``element.metadata``, if any."""
    saved = element.metadata.get("region_crop")
    return Path(saved) if isinstance(saved, str) and saved else None


def formula_region_evidence(element: ManifestElement, *, renderable: bool) -> bool:
    """Whether the manifest shows ``pdf.render`` can crop ``element``.

    Read from the manifest only, with no render and no file read (the causal
    pilot's ``has-region``, #934): in a renderable source, a crop page and a
    usable first provenance box, the checks ``_formula_recognition_crop`` and
    ``_toolbox_formula_crop`` make before rendering. It is evidence that a crop
    is possible, not that rendering will succeed: the executor observes that.
    A current crop (``formula_evidence.FormulaEvidence.crop``) is ``has-crop``, not this.
    """
    provenance = element.provenance[0] if element.provenance else None
    return (
        renderable
        and provenance is not None
        and element_crop_page(element, element.page_number) >= 1
        and best_effort_clip(provenance.bbox)[0] is not None
    )


def saved_crop_is_readable(element: ManifestElement) -> bool:
    """Whether the element's saved ``region_crop`` can be read, as the step reads it."""
    path = saved_crop_path(element)
    if path is None:
        return False
    try:
        path.read_bytes()
    except OSError:
        return False
    return True


def _picture_max_side(source_file: Path, media_type: str | None) -> int:
    """The longest side of a picture crop, by the media type of the source.

    Without ``media_type`` the file name decides, as it does for the render.
    """
    from acessilia_sdk.toolbox import media_type_for

    if (media_type or media_type_for(source_file)).startswith("image/"):
        return _IMAGE_SOURCE_MAX_SIDE
    return _PICTURE_MAX_SIDE


def _extract_picture_bytes(
    source_file: Path,
    element: ManifestElement,
    fallback_page_number: int | None,
    artifact_id: str | None = None,
    media_type: str | None = None,
    *,
    toolbox: ToolboxConfig,
    max_side: int | None = None,
) -> tuple[bytes | None, int]:
    """The picture's box rendered by the Toolbox, or its whole page.

    ``max_side`` bounds the longest side of the render, in pixels. Without it, the
    bound follows the source: an image keeps more pixels than a document's picture.

    A box the Toolbox refuses (outside the page) or a sliver of one is not a
    picture, so the page is described instead. Any other failure, the Toolbox
    being unavailable included, is not retried with the page: it is logged
    with its cause and the element is left without an image.

    A picture with no page (a DOCX or HTML source) has nothing to render; its
    image is the one the extraction embedded in it, if any, returned with
    page ``0``.
    """
    from acessilia_sdk.toolbox import (
        ToolboxCapabilityError,
        ToolboxCapabilityNotFound,
        ToolboxIncompatibleEndpoint,
        ToolboxOperationCancelled,
        ToolboxProviderNotFound,
        ToolboxProviderOutputInvalid,
    )

    provenance = element.provenance[0] if element.provenance else None
    page_number = element_crop_page(element, fallback_page_number)
    if page_number < 1:
        image = decode_data_uri(
            element.metadata.get("src"),
            media_types=_EMBEDDED_PICTURE_TYPES,
            max_bytes=_EMBEDDED_PICTURE_MAX_BYTES,
        )
        return image, 0

    bound = _picture_max_side(source_file, media_type) if max_side is None else max_side

    def render(clip=None, origin: ClipOrigin = "TOPLEFT") -> RenderedPage:
        return _toolbox_render(
            source_file, page_number, media_type=media_type, dpi=160,
            max_side=bound, clip=clip,
            clip_origin=origin, artifact_id=artifact_id, toolbox=toolbox,
        )

    clip, origin = best_effort_clip(provenance.bbox if provenance is not None else None)
    try:
        if clip is None:
            return render().image, page_number
        try:
            page = render(clip, origin)
        except (ToolboxIncompatibleEndpoint, ToolboxCapabilityNotFound, ToolboxProviderNotFound):
            # A missing capability/provider is configuration, not a refused
            # box: a second render cannot help (#949).
            raise
        except ToolboxCapabilityError:
            # The Toolbox refuses (HTTP 400) a box that does not intersect the page.
            return render().image, page_number
        if page.clip is None:
            return render().image, page_number
        left, top, right, bottom = page.clip
        if right - left < 4 or bottom - top < 4:
            return render().image, page_number
        return page.image, page_number
    except (ToolboxOperationCancelled, ToolboxProviderOutputInvalid):
        # A cancellation (#1080) or a contract violation on the render is
        # terminal/a defect, not a refused or unavailable box: returning
        # None here would silently degrade the picture instead of
        # surfacing either (ADR-0040).
        raise
    except Exception:
        logger.exception(
            t(LOG_PDDL_ELEMENT_CROP_FAILED).format(element_id=element.id)
        )
        return None, page_number


def run_breaker(ports: RunPorts, vision: VisionConfig) -> ProviderBreaker:
    """The vision provider breaker of the run (``ports``).

    One per run, shared by the enrichment before planning and the methods that
    enrich inside the plan, so an outage counts for the whole document. The
    first call builds it with its ``vision.breaker_threshold``; later calls
    get that breaker (``RunServices.shared``).
    """
    return ports.services.shared(
        "provider-breaker", lambda: ProviderBreaker(vision.breaker_threshold)
    )
