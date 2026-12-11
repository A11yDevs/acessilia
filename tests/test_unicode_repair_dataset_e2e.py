"""Local-only parity test for real ``velocidade-instantanea.pdf`` (#1118, PR #1133).

Gated on ``ACESSILIA_UNICODE_REPAIR_CASE_PDF`` pointing to the local copy of
``velocidade-instantanea.pdf`` (from ``acessilia-dataset``); skips cleanly when
absent. Marked ``e2e`` so CI relies on synthetic fixtures without triggering the
CI skipped-test gate.

Run locally with::

    ACESSILIA_UNICODE_REPAIR_CASE_PDF=/path/to/velocidade-instantanea.pdf \\
        uv run --extra dev pytest tests/test_unicode_repair_dataset_e2e.py -m e2e
"""

from __future__ import annotations

import copy
import os
import sys
from pathlib import Path
from typing import Any

import pymupdf
import pytest

from acessilia_core.manifest import toolbox_unicode_repair as tur
from acessilia_core.manifest.models import (
    BoundingBox,
    ManifestElement,
    Obligation,
    Provenance,
)
from acessilia_core.pipeline.handlers.unicode_repair import (
    _handle_unicode_repair_method,
)
from acessilia_sdk.toolbox.clients import ToolboxUnicodeRepairClient
from tests.core_config_support import core_config

CASE_PDF_ENV = "ACESSILIA_UNICODE_REPAIR_CASE_PDF"
CORE_TESTS_DIR = Path(__file__).resolve().parents[1] / "libs" / "core" / "tests"


def _load_support_modules() -> tuple[Any, Any]:
    if str(CORE_TESTS_DIR) not in sys.path:
        sys.path.insert(0, str(CORE_TESTS_DIR))
    import pddl_support
    import unicode_repair_support

    return pddl_support, unicode_repair_support


def _extract_pdf_elements(pdf_path: Path) -> list[ManifestElement]:
    elements: list[ManifestElement] = []
    reading_order = 1
    with pymupdf.open(pdf_path) as document:
        for page_index, page in enumerate(document, start=1):
            for block_index, block in enumerate(page.get_text("blocks")):
                x0, y0, x1, y1, text, *_ = block
                if not isinstance(text, str) or not text.strip():
                    continue
                elements.append(
                    ManifestElement(
                        id=f"p{page_index}-b{block_index}",
                        type="paragraph",
                        raw_label="paragraph",
                        reading_order=reading_order,
                        hierarchy_level=1,
                        text=text.strip(),
                        page_number=page_index,
                        provenance=[
                            Provenance(
                                page_number=page_index,
                                bbox=BoundingBox(
                                    left=float(x0),
                                    top=float(y0),
                                    right=float(x1),
                                    bottom=float(y1),
                                    coord_origin="TOPLEFT",
                                ),
                            )
                        ],
                    )
                )
                reading_order += 1
    return elements


def _snapshot(elements: list[ManifestElement]) -> list[dict[str, Any]]:
    return [
        {
            "id": el.id,
            "text": el.text,
            "metadata": copy.deepcopy(el.metadata),
        }
        for el in elements
    ]


@pytest.mark.e2e
def test_velocidade_instantanea_forced_batch_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_path = os.environ.get(CASE_PDF_ENV, "").strip()
    if not raw_path:
        pytest.skip(f"{CASE_PDF_ENV} is not set")
    pdf_path = Path(raw_path).expanduser()
    if not pdf_path.is_file():
        pytest.skip(f"{CASE_PDF_ENV} does not exist: {pdf_path}")

    pddl_support, unicode_repair_support = _load_support_modules()
    config = core_config()

    elements = _extract_pdf_elements(pdf_path)
    pages = sorted({el.page_number for el in elements if el.page_number is not None})
    assert len(pages) >= 2, "expected a multi-page PDF for forced-batch parity"

    seen_requests: list[dict[str, Any]] = []

    async def _recording_client(
        self: Any, request: dict[str, Any], *, use_remote_cache: bool = True
    ) -> dict[str, Any]:
        seen_requests.append(copy.deepcopy(request))
        return unicode_repair_support.fake_repair_envelope(request)

    monkeypatch.setattr(ToolboxUnicodeRepairClient, "repair", _recording_client)

    single_elements = copy.deepcopy(elements)
    batched_elements = copy.deepcopy(elements)
    target_ids = [el.id for el in elements]
    obligation = Obligation(
        id="o-unicode",
        kind="repair-legacy-unicode",
        target_ids=target_ids,
        admissible_methods=["unicode-repair", "human-review"],
        method_costs={"unicode-repair": 5, "human-review": 100},
        rationale="Legacy text needs Unicode repair",
    )

    # Single-batch baseline.
    single_evidence = tur.detect_document_evidence(
        single_elements, language="pt-BR", toolbox=config.toolbox
    )
    single_manifest = pddl_support.build_manifest(single_elements, [obligation])
    single_result = _handle_unicode_repair_method(
        single_manifest, "o-unicode", config=config
    )
    assert single_result.success is True

    # Force multi-batching at the largest single-page element count so every page fits
    # intact while the full document splits into >= 2 batches.
    per_page_counts: dict[int, int] = {}
    for el in batched_elements:
        if el.page_number is not None:
            per_page_counts[el.page_number] = per_page_counts.get(el.page_number, 0) + 1
    forced_max_elements = max(per_page_counts.values())
    assert len(batched_elements) > forced_max_elements

    seen_requests.clear()
    monkeypatch.setattr(tur, "MAX_ELEMENTS", forced_max_elements)

    batched_evidence = tur.detect_document_evidence(
        batched_elements, language="pt-BR", toolbox=config.toolbox
    )
    batched_manifest = pddl_support.build_manifest(batched_elements, [obligation])
    batched_result = _handle_unicode_repair_method(
        batched_manifest, "o-unicode", config=config
    )

    assert batched_result.success is True
    assert batched_evidence == single_evidence
    assert _snapshot(batched_elements) == _snapshot(single_elements)
    repair_calls = [req for req in seen_requests if req["mode"] == "repair"]
    assert len(repair_calls) >= 2
    expected_override = bool(
        single_evidence and single_evidence.get("allow_standalone_applied")
    )
    assert all(
        req["policy"]["allow_standalone_override"] is expected_override
        for req in repair_calls
    )
