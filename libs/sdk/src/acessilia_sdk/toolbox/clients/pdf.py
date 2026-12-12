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

SPLIT_CAPABILITY = "pdf.split"
RENDER_CAPABILITY = "pdf.render"
#: ``pdf.render@2``: ``clip`` and ``max_side`` over an ``artifact/image@2``
#: result. Every caller that sends neither of the version-3 parameters below
#: keeps calling it, unchanged.
RENDER_V2_VERSION = 2
#: ``pdf.render@3``: the additive revision that adds ``shrink_to``,
#: ``raw_clip`` with ``clip_min_side`` and ``clip_policy``, and answers an
#: ``artifact/image@3`` result whose ``applied`` says whether a render was
#: produced at all.
RENDER_V3_VERSION = 3
#: The only ``clip_policy`` ``pdf.render@3`` publishes.
RENDER_CLIP_POLICY = "best_effort"
#: The only ``no_op_reason`` ``pdf.render@3`` publishes: ``shrink_to`` asked
#: for no reduction because the render would already be within that scale.
RENDER_NO_OP_REASON = "already_within_scale"
#: Inputs ``pdf.render`` opens: PDF, PNG and JPEG. TIFF, BMP, GIF and WebP are
#: not rendered, and the capability's contract does not list its inputs.
RENDER_MEDIA_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg"})
TEXT_SPANS_CAPABILITY = "document.text.spans"
#: Pages ``document.text.spans@1`` reads per call at most.
TEXT_SPANS_MAX_PAGES = 200


#: Origin of the coordinates of a requested ``clip``, and of a ``raw_clip``.
ClipOrigin = Literal["TOPLEFT", "BOTTOMLEFT"]

_CLIP_KEYS = ("left", "top", "right", "bottom")
#: The members of an ``artifact/image@3`` no-op branch.
_NO_OP_KEYS = frozenset({"applied", "no_op_reason", "binding"})


@dataclass(frozen=True)
class RenderedPage:
    """A page answered by ``pdf.render``: what was applied, and the PNG if any.

    ``clip`` is the region rendered, ``(left, top, right, bottom)`` in page
    units with a top-left origin, already intersected with the page, and is
    ``None`` on a no-op answer. ``document`` is the whole result: the
    ``artifact/image@2`` fields of ``pdf.render@2``, or the applied or no-op
    branch of ``artifact/image@3``.

    ``applied`` is false only for ``pdf.render@3``'s no-op branch, where the
    capability rendered nothing because the requested ``shrink_to`` was
    already within the requested ``dpi`` scale. ``image`` is ``None`` then and
    must not be fetched (``no_op_reason`` says why).
    """

    image: bytes | None
    clip: tuple[float, float, float, float] | None
    document: dict[str, Any]
    applied: bool = True
    no_op_reason: str | None = None

    @property
    def metadata(self) -> RenderedPageMetadata:
        """Strict metadata binding of an applied render; raises on a no-op one."""
        if not self.applied:
            raise ToolboxContractViolation(
                f"{RENDER_CAPABILITY} produced no image "
                f"({self.no_op_reason or 'no reason reported'})"
            )
        return read_result(self.document, RenderedPageMetadata)

    @property
    def page_count(self) -> int:
        return self.document["page_count"]

    @property
    def artifact_id(self) -> str | None:
        """The stored PNG's artifact, the reference ``math.recognize@2`` takes."""
        value = self.document.get("artifact_id")
        return value if isinstance(value, str) and value else None


def validate_shrink_to(scale: float) -> bool:
    """Whether ``scale`` is a usable proportional bound for ``shrink_to``.

    ``shrink_to`` bounds the output scale of ``pdf.render@3``: a finite number
    strictly between 0 and 1 (``0 < scale < 1``). A value of 1 asks for no
    reduction and anything above it asks to grow, so the render declines both
    and this answers ``False``; a non-finite, zero, negative or non-numeric
    value is equally unusable.

    Purely arithmetic on purpose: it decides before any request and without
    reading image bytes, so a caller that must avoid the render -- the core's
    vision payload skips exactly the payloads the render would decline --
    neither decodes a payload nor imports an imaging library (issue #636,
    #1131).
    """
    if isinstance(scale, bool) or not isinstance(scale, (int, float)):
        return False
    try:
        return math.isfinite(scale) and 0 < scale < 1
    except OverflowError:
        # An arbitrarily large integer is not representable as a float.
        return False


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
    document: Any, page_number: int, version: int
) -> tuple[float, float, float, float]:
    """Validate the parts of an applied render the caller relies on; return its clip."""
    context = f"{RENDER_CAPABILITY}@{version}"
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
    # The result reports the clip with exactly these keys, always with a
    # top-left origin; anything else (an origin field, a missing side) is not
    # what this client reads.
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


def render_parameters(
    *,
    page_number: int = 1,
    dpi: int = 150,
    max_side: int | None = None,
    clip: tuple[float, float, float, float] | None = None,
    clip_origin: ClipOrigin = "TOPLEFT",
    shrink_to: float | None = None,
    raw_clip: tuple[float, float, float, float] | None = None,
    raw_clip_origin: ClipOrigin = "TOPLEFT",
    clip_min_side: float | None = None,
    clip_policy: str | None = None,
) -> tuple[int, dict[str, Any]]:
    """The contract version a render asks for, and its parameters.

    Version 3 only when one of its own parameters is given, so every caller
    that sends none of them keeps calling version 2; :func:`validate_shrink_to` and
    the published policy decide the values before any request.
    """
    if shrink_to is not None and not validate_shrink_to(shrink_to):
        raise ValueError(
            f"shrink_to must be a finite number greater than 0 and less "
            f"than 1, got {shrink_to!r}"
        )
    if clip_policy is not None and clip_policy != RENDER_CLIP_POLICY:
        raise ValueError(
            f"clip_policy must be {RENDER_CLIP_POLICY!r}, not {clip_policy!r}"
        )
    version = (
        RENDER_V3_VERSION
        if any(
            value is not None
            for value in (shrink_to, raw_clip, clip_min_side, clip_policy)
        )
        else RENDER_V2_VERSION
    )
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
    if shrink_to is not None:
        parameters["shrink_to"] = shrink_to
    if raw_clip is not None:
        left, top, right, bottom = raw_clip
        parameters["raw_clip"] = {
            "left": left,
            "top": top,
            "right": right,
            "bottom": bottom,
            "coord_origin": raw_clip_origin,
        }
    if clip_min_side is not None:
        parameters["clip_min_side"] = clip_min_side
    if clip_policy is not None:
        parameters["clip_policy"] = clip_policy
    return version, parameters


async def _rendered_page(
    http: Any, result: Any, page_number: int, version: int
) -> RenderedPage:
    """Read one render answer: fetch the PNG of an applied render, never of a no-op."""
    document = result.get("document")
    if not isinstance(document, dict):
        raise ToolboxContractViolation(
            f"{RENDER_CAPABILITY}@{version} response has no document"
        )
    applied = document.get("applied", True)
    if not isinstance(applied, bool):
        raise ToolboxContractViolation(
            f"{RENDER_CAPABILITY}@{version} reported applied={applied!r}"
        )
    if not applied:
        return RenderedPage(
            image=None,
            clip=None,
            document=document,
            applied=False,
            no_op_reason=_checked_no_op(document),
        )
    clip_applied = _checked_render(document, page_number, version)
    image = await read_artifact(
        http, ArtifactRef.parse(str(document["artifact_id"])), magic=b"\x89PNG"
    )
    if document.get("size_bytes") != len(image):
        raise ToolboxContractViolation(
            f"{RENDER_CAPABILITY}@{version} reported "
            f"{document.get('size_bytes')!r} bytes, got {len(image)}"
        )
    return RenderedPage(image=image, clip=clip_applied, document=document)


def _checked_no_op(document: dict[str, Any]) -> str:
    """Validate a ``pdf.render@3`` no-op branch; return its ``no_op_reason``.

    The branch carries no image and nothing to fetch, so a document with image
    metadata, or with a reason the capability does not publish, is a contract
    violation rather than a render to read.
    """
    context = f"{RENDER_CAPABILITY}@{RENDER_V3_VERSION}"
    if set(document) != _NO_OP_KEYS:
        raise ToolboxContractViolation(
            f"{context} no-op response carries {sorted(document)!r}, not "
            f"{sorted(_NO_OP_KEYS)!r}"
        )
    if document.get("applied") is not False:
        raise ToolboxContractViolation(f"{context} no-op response reports applied")
    reason = document.get("no_op_reason")
    if reason != RENDER_NO_OP_REASON:
        raise ToolboxContractViolation(
            f"{context} no-op response reports {reason!r}, not {RENDER_NO_OP_REASON!r}"
        )
    binding = document.get("binding")
    if not isinstance(binding, dict) or not all(
        isinstance(binding.get(key), expected)
        for key, expected in (
            ("request_fingerprint", str),
            ("input_digest", str),
            ("versions", dict),
        )
    ):
        raise ToolboxContractViolation(
            f"{context} no-op response does not report its binding"
        )
    return cast(str, reason)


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
        shrink_to: float | None = None,
        raw_clip: tuple[float, float, float, float] | None = None,
        raw_clip_origin: ClipOrigin = "TOPLEFT",
        clip_min_side: float | None = None,
        clip_policy: str | None = None,
        use_remote_cache: bool | None = None,
    ) -> RenderedPage:
        """Render one page of a PDF, PNG or JPEG on the Toolbox.

        ``pdf.render@2`` while this call sends none of the version-3 parameters
        below: ``clip`` is ``(left, top, right, bottom)`` in page units with
        ``clip_origin``, ``max_side`` bounds the longest side in pixels, and
        with ``dpi`` the smaller scale wins.

        ``shrink_to``, ``raw_clip``, ``clip_min_side`` and ``clip_policy`` are
        ``pdf.render@3``'s parameters, so sending any of them calls that
        version and answers an ``artifact/image@3`` result:

        - ``shrink_to`` bounds the output scale proportionally (``0 < scale
          < 1``, checked with :func:`validate_shrink_to`); a render already within
          it is answered with ``applied=False`` and no image;
        - ``raw_clip`` is a region in ``raw_clip_origin`` that the Toolbox
          adjusts best-effort against the real page, refusing one it cannot
          use (``ToolboxInvalidInput``, never the whole page);
        - ``clip_min_side`` is the minimum side of that adjustment, in page
          units, and ``clip_policy`` is the policy applied to it (the only
          value published is ``"best_effort"``);
        - ``shrink_to`` and ``raw_clip`` are exclusive of each other and of
          ``max_side`` and ``clip``, as the capability's contract states.

        The PNG is stored on the Toolbox; it is fetched, and verified, from the
        endpoint that rendered it, and only when the render produced one.
        """
        version, parameters = render_parameters(
            page_number=page_number,
            dpi=dpi,
            max_side=max_side,
            clip=clip,
            clip_origin=clip_origin,
            shrink_to=shrink_to,
            raw_clip=raw_clip,
            raw_clip_origin=raw_clip_origin,
            clip_min_side=clip_min_side,
            clip_policy=clip_policy,
        )
        http, result = await self._execute_on(
            RENDER_CAPABILITY,
            file_path=file_path,
            artifact_id=artifact_id,
            parameters=parameters,
            no_cache=use_remote_cache is False,
            version=version if version == RENDER_V3_VERSION else None,
        )
        return await _rendered_page(http, result, page_number, version)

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
    """Refuse, before any request, a source ``pdf.render`` would not open.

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
            f"pdf.render renders PDF, PNG and JPEG inputs, not {sent_as}"
        )
    return sent_as


#: Leading bytes of the raster formats ``pdf.render`` opens, with the suffix an
#: upload is labelled by (:func:`~acessilia_sdk.toolbox.transport.media_type_for`).
_RASTER_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
)


def raster_suffix(payload: bytes) -> str | None:
    """The upload suffix of a PNG or JPEG ``payload``; ``None`` for anything else.

    A downscale only ever feeds the Toolbox bytes it can render: a payload it
    would refuse (a PDF, a TIFF, a truncated file) is declined before the
    request instead of paying one failed render for it. Read from the content,
    never from a decoded image, so the helper stays independent of any imaging
    library (#636, #1131).
    """
    for magic, suffix in _RASTER_MAGIC:
        if payload.startswith(magic):
            return suffix
    return None


async def downscale_image(
    client: ToolboxPdfClient,
    payload: bytes,
    scale: float = 0.5,
    *,
    use_remote_cache: bool | None = None,
) -> bytes | None:
    """Render ``payload`` on the Toolbox bounded by the ``scale`` shrink.

    Delegates resizing to :meth:`ToolboxPdfClient.render` (ADR-0003) as
    ``pdf.render@3``'s ``shrink_to``, so the Toolbox decides with the page's
    own dimensions whether there is anything to shrink: a render already
    within the bound answers ``applied=False`` and this returns ``None``.
    Returns ``None`` as well for a payload that is not a PNG or JPEG, or for a
    ``scale`` that asks for no reduction (:func:`validate_shrink_to`); raises
    :class:`ValueError` if ``scale`` is not a finite positive number. Toolbox
    and filesystem errors propagate unchanged.
    """
    if isinstance(scale, bool) or not isinstance(scale, (int, float)):
        raise ValueError("scale must be a finite positive number")
    if isinstance(scale, int):
        if scale < 1:
            raise ValueError("scale must be a finite positive number")
        # A positive integer bound is at least 1: no reduction, decided without
        # a float conversion that a huge value would overflow (#864).
        return None
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError(f"scale must be a finite positive number, got {scale!r}")
    if not validate_shrink_to(scale):
        # A bound of 1 or more asks for no reduction at all.
        return None
    suffix = raster_suffix(payload)
    if suffix is None:
        return None
    with tempfile.TemporaryDirectory(prefix="acessilia-downscale-") as directory:
        source = Path(directory) / f"image{suffix}"
        source.write_bytes(payload)
        rendered = await client.render(
            file_path=source,
            shrink_to=scale,
            use_remote_cache=use_remote_cache,
        )
    return rendered.image


__all__ = [
    "RENDER_CAPABILITY",
    "RENDER_CLIP_POLICY",
    "RENDER_MEDIA_TYPES",
    "RENDER_NO_OP_REASON",
    "RENDER_V2_VERSION",
    "RENDER_V3_VERSION",
    "SPLIT_CAPABILITY",
    "TEXT_SPANS_CAPABILITY",
    "TEXT_SPANS_MAX_PAGES",
    "ClipOrigin",
    "RenderedPage",
    "ToolboxPdfClient",
    "check_renderable",
    "downscale_image",
    "raster_suffix",
    "validate_shrink_to",
]
