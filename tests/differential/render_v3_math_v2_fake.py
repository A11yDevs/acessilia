"""FakeToolbox handlers faithful to the published ``pdf.render@3`` and ``math.recognize@2`` contracts (#1131, C-08).

Lives outside ``tests/differential/runner.py:HARNESS_FILES`` so the recorded
historical differential references keep their ``harness_sha256`` untouched,
matching the :mod:`tests.differential.math_v2_fake` and
:mod:`tests.differential.structure_repair_fake` precedents. ``install()``
attaches the two handlers to ``FakeToolbox``, so every fake (the base one,
``MathV2FakeToolbox``, ``CatalogueToolbox``) serves them.

What the handlers mirror from ``A11yDevs/acessilia-toolbox``:

- ``pdf.render@3``: ``raw_clip`` asks for a best-effort crop -- normalize the
  corners, convert the origin, intersect with the page, grow each side around
  the centre up to ``clip_min_side`` and shift (never enlarge past the page)
  to stay on it -- and the answer is an ``artifact/image@3`` applied branch
  with ``applied`` and ``binding``. Version 2 keeps its published ``clip`` and
  ``max_side`` behaviour and its ``artifact/image@2`` answer.
- ``math.recognize@2``: the image travels by artifact reference, the answer is
  an ``artifact/math-recognition-result@2`` document -- an explicit outcome,
  the ranked candidates each scored against the ``text_layer_hint`` the request
  sent (with the shared ``docstruct`` comparison), the separated equation
  number and the provenance -- and an empty reading is only ever the
  provider's stated ``legitimate_absence``, never an inferred one.
  ``@1`` keeps its ``artifact/latex@1`` shapes.
"""

from __future__ import annotations

import hashlib
import json
from importlib.metadata import version as package_version
from typing import Any

from docstruct.text.equations import split_equation_number
from docstruct.text.latex import bare_latex, latex_text_agreement
from tests.differential.fake_toolbox import FakeToolbox, _box, _solid_png

DOCSTRUCT_VERSION = package_version("acessilia-docstruct")
#: The version ``rapid-latex-ocr`` reports for itself, as the fake's descriptor does.
RECOGNIZE_PROVIDER_VERSION = "0.1"
#: The default and floor of ``clip_min_side``, in page units.
CLIP_MIN_SIDE_DEFAULT = 4.0


def _expand_to_min_side(
    box: tuple[float, float, float, float],
    size: tuple[float, float],
    min_side: float,
) -> tuple[float, float, float, float]:
    """``pdf.render@3``'s best-effort crop: grow each side around the centre.

    The region is the box unless a side is below ``min_side``, in which case it
    grows to that minimum and shifts (never enlarges) to stay on the page.
    """
    width, height = size
    left, right = max(0.0, min(box[0], box[2])), min(width, max(box[0], box[2]))
    top, bottom = max(0.0, min(box[1], box[3])), min(height, max(box[1], box[3]))
    wanted_width = min(max(right - left, min_side), width)
    wanted_height = min(max(bottom - top, min_side), height)
    centre_x, centre_y = (left + right) / 2, (top + bottom) / 2
    left, right = centre_x - wanted_width / 2, centre_x + wanted_width / 2
    top, bottom = centre_y - wanted_height / 2, centre_y + wanted_height / 2
    if left < 0:
        right, left = right - left, 0.0
    if right > width:
        left, right = left - (right - width), width
    if top < 0:
        bottom, top = bottom - top, 0.0
    if bottom > height:
        top, bottom = top - (bottom - height), height
    return (max(left, 0.0), max(top, 0.0), min(right, width), min(bottom, height))


def _binding(payload: bytes) -> dict[str, Any]:
    return {
        "request_fingerprint": "sha256:" + "0" * 64,
        "input_digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
        "versions": {"composition": "1", "provider": "1.25.0"},
    }


def _pdf_render(
    self: FakeToolbox, form: dict[str, str], files: dict[str, bytes]
) -> dict[str, Any]:
    """``pdf.render@2`` or ``@3``, whichever version the request names."""
    input_bytes = self._input(form, files)
    parameters = json.loads(form.get("parameters") or "{}")
    version = form.get("version") or "2"
    page = int(parameters.get("page_number") or parameters.get("page") or 1)
    size = self._page_size(page)
    raw = parameters.get("raw_clip")
    box = _box(raw or parameters.get("clip") or parameters.get("bbox"), size[1]) or (
        0.0,
        0.0,
        *size,
    )
    if raw is not None:
        box = _expand_to_min_side(
            box, size, float(parameters.get("clip_min_side", CLIP_MIN_SIDE_DEFAULT))
        )
    clip = dict(zip(("left", "top", "right", "bottom"), box))
    index = len(self.renders)
    self.renders.append({"page": page, "clip": clip})
    png = _solid_png(index)
    reference = self._store(png, "image/png")
    document: dict[str, Any] = {
        "artifact_id": reference["artifact_id"],
        "media_type": "image/png",
        "size_bytes": len(png),
        "page_number": page,
        "page_count": len(self.case["document"].get("pages") or [1]),
        "page_width": size[0],
        "page_height": size[1],
        "clip": clip,
        "dpi": parameters.get("dpi", 144),
        "width": 64,
        "height": 64,
    }
    if version == "3":
        document["applied"] = True
        document["binding"] = _binding(bytes(input_bytes))
    return document


def _recognition(
    latex: str, text_layer_hint: str | None
) -> dict[str, Any]:
    """The ``artifact/math-recognition-result@2`` document for one reading."""
    expression, label = split_equation_number(bare_latex(latex))
    candidates = [
        {
            "latex": expression,
            "confidence": 0.99,
            "text_layer_agreement": (
                None if text_layer_hint is None else latex_text_agreement(
                    expression, text_layer_hint
                )
            ),
        }
    ]
    return {
        "contract": "math-recognition@2",
        "outcome": "recognized",
        "candidates": candidates,
        "equation_number": {
            "label": label or "",
            "stripped_latex": expression if label else "",
        },
        "provenance": {
            "capability": "math.recognize",
            "capability_version": 2,
            "provider": "rapid-latex-ocr",
            "provider_version": RECOGNIZE_PROVIDER_VERSION,
            "docstruct_version": DOCSTRUCT_VERSION,
            "cache_hit": False,
            "recognition_mode": "remote_ocr",
        },
    }


def _absent() -> dict[str, Any]:
    """The provider's stated absence: no candidate, and an empty equation number."""
    document = _recognition("", None)
    document["outcome"] = "legitimate_absence"
    document["candidates"] = []
    document["equation_number"] = {"label": "", "stripped_latex": ""}
    return document


def _math_recognize(
    self: FakeToolbox, form: dict[str, str], files: dict[str, bytes]
) -> dict[str, Any]:
    """``math.recognize@2`` by artifact reference, or ``@1``'s ``artifact/latex@1``."""
    if (form.get("version") or "1") != "2":
        return _BaseHandlers.math_recognize(self, form, files)
    element = self._element_of_image(self._input(form, files))
    answers = self.case.get("latex") or {}
    if element not in answers:
        from tests.differential.fake_toolbox import _Unanswerable

        raise _Unanswerable(f"the case reads no LaTeX for {element}")
    self._interrupting("math.recognize")
    self.served.append(("math.recognize", element))
    latex = answers[element]
    parameters = json.loads(form.get("parameters") or "{}")
    hint = parameters.get("text_layer_hint")
    return _recognition(latex, hint) if latex else _absent()


class _BaseHandlers:
    """The version-1 handlers the base fake already implements, kept reachable."""

    #: Filled by :func:`install` with the base ``_math_recognize``.
    math_recognize = None


def install() -> None:
    """Attach the version-3 render and the version-2 recognition to the fake, once."""
    if _BaseHandlers.math_recognize is None:
        _BaseHandlers.math_recognize = FakeToolbox._math_recognize  # type: ignore[attr-defined]
    FakeToolbox._pdf_render = _pdf_render  # type: ignore[attr-defined]
    FakeToolbox._math_recognize = _math_recognize  # type: ignore[attr-defined]


__all__ = [
    "CLIP_MIN_SIDE_DEFAULT",
    "DOCSTRUCT_VERSION",
    "RECOGNIZE_PROVIDER_VERSION",
    "install",
]
