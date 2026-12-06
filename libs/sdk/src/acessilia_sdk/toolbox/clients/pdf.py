"""Client for ``pdf.split``, ``pdf.render`` and ``document.text.spans``."""

from __future__ import annotations

import math
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

from acessilia_sdk.toolbox.artifacts import ArtifactRef, read_artifact
from acessilia_sdk.toolbox.client import ToolboxCapabilityClient
from acessilia_sdk.toolbox.errors import ToolboxContractViolation
from acessilia_sdk.toolbox.results import (
    RenderedPageMetadata,
    TextSpansResult,
    read_result,
)
from acessilia_sdk.toolbox.transport import media_type_for
from docstruct.imaging import image_dimensions

SPLIT_CAPABILITY = "pdf.split"
RENDER_CAPABILITY = "pdf.render"
#: Inputs ``pdf.render@2`` opens: PDF, PNG and JPEG. TIFF, BMP, GIF and WebP
#: are not rendered, and the capability's contract does not list its inputs.
RENDER_MEDIA_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg"})
TEXT_SPANS_CAPABILITY = "document.text.spans"
#: Pages ``document.text.spans@1`` reads per call at most.
TEXT_SPANS_MAX_PAGES = 200


#: Origin of the coordinates of a requested ``clip``.
ClipOrigin = Literal["TOPLEFT", "BOTTOMLEFT"]

_CLIP_KEYS = ("left", "top", "right", "bottom")


@dataclass(frozen=True)
class RenderedPage:
    """A page rendered by ``pdf.render@2``: the PNG and what was applied.

    ``clip`` is the region rendered, ``(left, top, right, bottom)`` in page
    units with a top-left origin, already intersected with the page.
    ``document`` is the whole ``artifact/image@2`` result: ``scale``, ``dpi``,
    ``width_px``/``height_px``, ``page_width``/``page_height`` (page units)
    and ``page_count`` among others.
    """

    image: bytes
    clip: tuple[float, float, float, float]
    document: dict[str, Any]

    @property
    def metadata(self) -> RenderedPageMetadata:
        """Strict metadata binding; image bytes were verified by ``render``."""
        return read_result(self.document, RenderedPageMetadata)

    @property
    def page_count(self) -> int:
        return self.document["page_count"]


def _finite_number(value: Any) -> bool:
    """A JSON number this client can safely use as a finite float."""
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        # An arbitrarily large JSON integer is not representable as float.
        return False


def _number(value: Any) -> bool:
    return _finite_number(value)


def _checked_render(
    document: Any, page_number: int
) -> tuple[float, float, float, float]:
    """Validate the parts of an ``image@2`` result the caller relies on; return its clip."""
    context = f"{RENDER_CAPABILITY}@2"
    if not isinstance(document, dict):
        raise ToolboxContractViolation(f"{context} response has no document")
    if not document.get("artifact_id"):
        raise ToolboxContractViolation(f"{context} response has no image artifact")
    if document.get("media_type") != "image/png":
        raise ToolboxContractViolation(
            f"{context} returned {document.get('media_type')!r}, not image/png"
        )
    if document.get("page_number") != page_number:
        raise ToolboxContractViolation(
            f"{context} rendered page {document.get('page_number')!r}, not {page_number}"
        )
    page_count = document.get("page_count")
    if type(page_count) is not int or page_count < 1:
        raise ToolboxContractViolation(f"{context} response has no valid page_count")
    box = document.get("clip")
    # image@2 reports the clip with exactly these keys, always with a top-left
    # origin; anything else (an origin field, a missing side) is not v2.
    if (
        not isinstance(box, dict)
        or set(box) != set(_CLIP_KEYS)
        or not all(_number(box[key]) for key in _CLIP_KEYS)
    ):
        raise ToolboxContractViolation(
            f"{context} response does not report the applied clip"
        )
    left, top, right, bottom = (float(box[key]) for key in _CLIP_KEYS)
    return left, top, right, bottom


class ToolboxPdfClient(ToolboxCapabilityClient):
    """Split a PDF into pages and render a page as PNG."""

    provider_key = "toolbox_pdf_provider"

    async def split(
        self,
        file_path: Path | None = None,
        artifact_id: str | None = None,
        *,
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        """``POST /v1/capabilities/pdf.split:execute``.

        Returns the response envelope; its ``document`` holds ``page_count``,
        ``pages`` (per-page metadata) and ``source_filename``.
        """
        return await self._execute(
            SPLIT_CAPABILITY,
            file_path=file_path,
            artifact_id=artifact_id,
            no_cache=use_remote_cache is False,
        )

    async def render(
        self,
        file_path: Path | None = None,
        artifact_id: str | None = None,
        *,
        page_number: int = 1,
        dpi: int = 150,
        max_side: int | None = None,
        clip: tuple[float, float, float, float] | None = None,
        clip_origin: ClipOrigin = "TOPLEFT",
        use_remote_cache: bool | None = None,
    ) -> RenderedPage:
        """Render one page of a PDF, PNG or JPEG on the Toolbox (``pdf.render@2``).

        ``clip`` is ``(left, top, right, bottom)`` in page units with
        ``clip_origin``; the Toolbox converts, normalizes and intersects it.
        ``max_side`` bounds the longest side in pixels; with ``dpi``, the
        smaller scale wins. The PNG is stored on the Toolbox and fetched, and
        verified, from the endpoint that rendered it.
        """
        parameters: dict[str, Any] = {"page_number": page_number, "dpi": dpi}
        if max_side is not None:
            parameters["max_side"] = max_side
        if clip is not None:
            left, top, right, bottom = clip
            parameters["clip"] = {
                "left": left,
                "top": top,
                "right": right,
                "bottom": bottom,
                "origin": clip_origin,
            }
        http, result = await self._execute_on(
            RENDER_CAPABILITY,
            file_path=file_path,
            artifact_id=artifact_id,
            parameters=parameters,
            no_cache=use_remote_cache is False,
        )
        document = cast(dict[str, Any], result.get("document"))
        clip_applied = _checked_render(document, page_number)
        image = await read_artifact(
            http, ArtifactRef.parse(str(document["artifact_id"])), magic=b"\x89PNG"
        )
        if document.get("size_bytes") != len(image):
            raise ToolboxContractViolation(
                f"{RENDER_CAPABILITY}@2 reported {document.get('size_bytes')!r} bytes, "
                f"got {len(image)}"
            )
        return RenderedPage(image=image, clip=clip_applied, document=document)

    async def text_spans(
        self,
        file_path: Path | None = None,
        artifact_id: str | None = None,
        *,
        pages: list[int] | None = None,
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        """The text layer of a PDF with fonts and geometry (``document.text.spans@1``).

        Returns the ``artifact/text-spans@1`` document: ``page_count``,
        ``coord_origin`` (``TOPLEFT``) and ``pages``, each with ``page_number``,
        ``width``, ``height``, ``rotation`` and ``lines`` of ``spans``
        (``text``, ``font``, ``size``, ``flags``, ``bbox``, ``origin``). At most
        ``TEXT_SPANS_MAX_PAGES`` pages per call.
        """
        parameters: dict[str, Any] = {}
        if pages is not None:
            parameters["pages"] = pages
        result = await self._execute(
            TEXT_SPANS_CAPABILITY,
            file_path=file_path,
            artifact_id=artifact_id,
            parameters=parameters,
            no_cache=use_remote_cache is False,
        )
        document = result.get("document")
        context = f"{TEXT_SPANS_CAPABILITY}@1"
        if not isinstance(document, dict) or not isinstance(
            document.get("pages"), list
        ):
            raise ToolboxContractViolation(f"{context} response has no pages")
        if document.get("coord_origin") != "TOPLEFT":
            raise ToolboxContractViolation(
                f"{context} returned coordinates from {document.get('coord_origin')!r}"
            )
        for page in document["pages"]:
            _check_text_spans_page(page, context)
        return document

    async def text_spans_by_page(
        self,
        file_path: Path | None = None,
        artifact_id: str | None = None,
        *,
        pages: Iterable[int],
        use_remote_cache: bool | None = None,
    ) -> dict[int, dict[str, Any]]:
        """The ``text-spans@1`` page of each of ``pages``, by page number.

        The pages are asked once each, in order, in calls of at most
        ``TEXT_SPANS_MAX_PAGES`` pages (``text_spans``); no page, no call. A
        page an answer repeats replaces the one read before it.
        """
        wanted = sorted(set(pages))
        by_page: dict[int, dict[str, Any]] = {}
        for offset in range(0, len(wanted), TEXT_SPANS_MAX_PAGES):
            document = await self.text_spans(
                file_path=file_path,
                artifact_id=artifact_id,
                pages=wanted[offset : offset + TEXT_SPANS_MAX_PAGES],
                use_remote_cache=use_remote_cache,
            )
            for page in document["pages"]:
                by_page[int(page["page_number"])] = page
        return by_page

    async def text_spans_result(
        self,
        file_path: Path | None = None,
        artifact_id: str | None = None,
        *,
        pages: list[int] | None = None,
        use_remote_cache: bool | None = None,
    ) -> TextSpansResult:
        """Typed published result of :meth:`text_spans`; raw compatibility is unchanged."""
        return read_result(
            await self.text_spans(
                file_path=file_path,
                artifact_id=artifact_id,
                pages=pages,
                use_remote_cache=use_remote_cache,
            ),
            TextSpansResult,
        )


def _is_number(value: Any) -> bool:
    return _finite_number(value)


def _is_point_list(value: Any, length: int) -> bool:
    return (
        isinstance(value, list)
        and len(value) == length
        and all(_is_number(item) for item in value)
    )


def _check_text_spans_page(page: Any, context: str) -> None:
    """Refuse a page whose spans lack what readers of ``text-spans@1`` use."""
    if (
        not isinstance(page, dict)
        or isinstance(page.get("page_number"), bool)
        or not isinstance(page.get("page_number"), int)
    ):
        raise ToolboxContractViolation(
            f"{context} returned a page without a page_number"
        )
    number = page["page_number"]
    lines = page.get("lines", [])
    if not isinstance(lines, list):
        raise ToolboxContractViolation(f"{context} page {number} has no list of lines")
    for line in lines:
        spans = line.get("spans", []) if isinstance(line, dict) else None
        if not isinstance(spans, list):
            raise ToolboxContractViolation(
                f"{context} page {number} has a line without spans"
            )
        for span in spans:
            if not (
                isinstance(span, dict)
                and isinstance(span.get("text"), str)
                and isinstance(span.get("font"), str)
                and _is_number(span.get("size"))
                and _is_point_list(span.get("bbox"), 4)
                and _is_point_list(span.get("origin"), 2)
            ):
                raise ToolboxContractViolation(
                    f"{context} page {number} has a malformed span: {span!r}"
                )


def check_renderable(source: Path, media_type: str | None = None) -> str:
    """Refuse, before any request, a source ``pdf.render@2`` would not open.

    The upload is labelled from the file extension via
    :func:`~acessilia_sdk.toolbox.transport.media_type_for`. When
    ``media_type`` is provided, it must agree with that label, and the label
    must belong to :data:`RENDER_MEDIA_TYPES`. Returns the validated media type
    or raises :class:`ValueError`.
    """
    sent_as = media_type_for(source)
    if media_type is not None and media_type != sent_as:
        raise ValueError(f"Source is {media_type} but would be sent as {sent_as}")
    if sent_as not in RENDER_MEDIA_TYPES:
        raise ValueError(
            f"pdf.render@2 renders PDF, PNG and JPEG inputs, not {sent_as}"
        )
    return sent_as


def plan_downscale(payload: bytes, scale: float = 0.5) -> tuple[int, str] | None:
    """The ``max_side`` and file suffix a downscale of ``payload`` would use.

    Reads PNG/JPEG dimensions with :func:`docstruct.imaging.image_dimensions`
    and multiplies the longest side by ``scale``, rounding down. Returns
    ``None`` when ``payload`` is not a PNG/JPEG with readable positive
    dimensions or when the result would not shrink the longest side. Raises
    :class:`ValueError` if ``scale`` is not a finite positive number.

    A positive integer is always at least 1, so it returns ``None`` without a
    float conversion; an integer beyond the float range therefore never
    reaches ``math.isfinite`` or the multiplication (#864).

    This is the whole decision :func:`downscale_image` makes before it touches
    the Toolbox, so a caller that must avoid building a client, such as the
    core's vision payload, skips exactly the images the render would skip
    (issue #636).
    """
    if isinstance(scale, bool) or not isinstance(scale, (int, float)):
        raise ValueError("scale must be a finite positive number")
    if isinstance(scale, int):
        if scale < 1:
            raise ValueError("scale must be a finite positive number")
        return None
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError(f"scale must be a finite positive number, got {scale!r}")
    if scale >= 1:
        # ``longest * scale >= longest`` for every image, so the render would
        # always decline. Returning before the multiplication also keeps a
        # huge but finite float from overflowing to ``inf`` (#864).
        return None
    size = image_dimensions(payload)
    if size is None:
        return None
    width, height, suffix = size
    longest = max(width, height)
    max_side = max(1, int(longest * scale))
    if max_side >= longest:
        return None
    return max_side, suffix


async def downscale_image(
    client: ToolboxPdfClient,
    payload: bytes,
    scale: float = 0.5,
    *,
    use_remote_cache: bool | None = None,
) -> bytes | None:
    """Render ``payload`` on the Toolbox with its longest side scaled by ``scale``.

    Plans the render with :func:`plan_downscale` and delegates resizing to
    :meth:`ToolboxPdfClient.render` (ADR-0003). Returns ``None`` when the plan
    declines ``payload``; raises :class:`ValueError` if ``scale`` is not a
    finite positive number. Toolbox and filesystem errors propagate unchanged.
    """
    plan = plan_downscale(payload, scale)
    if plan is None:
        return None
    max_side, suffix = plan
    with tempfile.TemporaryDirectory(prefix="acessilia-downscale-") as directory:
        source = Path(directory) / f"image{suffix}"
        source.write_bytes(payload)
        rendered = await client.render(
            file_path=source,
            max_side=max_side,
            use_remote_cache=use_remote_cache,
        )
    return rendered.image


__all__ = [
    "RENDER_CAPABILITY",
    "RENDER_MEDIA_TYPES",
    "SPLIT_CAPABILITY",
    "TEXT_SPANS_CAPABILITY",
    "TEXT_SPANS_MAX_PAGES",
    "ClipOrigin",
    "RenderedPage",
    "ToolboxPdfClient",
    "check_renderable",
    "downscale_image",
    "plan_downscale",
]
