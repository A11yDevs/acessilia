"""Page-aligned batching, D1-D4 protocol, parity, overflow, and atomicity tests (#1118, PR #1133)."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
import unicode_repair_support
from core_config_support import core_config
from jsonschema import Draft202012Validator
from pddl_support import build_element, build_manifest

from acessilia_core.manifest import toolbox_unicode_repair as tur
from acessilia_core.manifest.builder import build_processing_manifest
from acessilia_core.manifest.detectors.text import detect_legacy_unicode_needs
from acessilia_core.manifest.models import (
    Artifact,
    BoundingBox,
    ManifestElement,
    Obligation,
    PageDescriptor,
    Provenance,
)
from acessilia_core.manifest.toolbox_extractor import ToolboxExtraction
from acessilia_core.manifest.toolbox_unicode_repair import (
    UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND,
)
from acessilia_core.pipeline.handlers import text as text_handlers
from acessilia_core.pipeline.handlers.rescue import _handle_rescue_omitted_method
from acessilia_core.pipeline.handlers.unicode_repair import (
    _handle_unicode_repair_method,
)
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.clients import ToolboxUnicodeRepairClient
from acessilia_sdk.toolbox.errors import ToolboxError, ToolboxProviderOutputInvalid

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "unicode_repair"
REQUEST_SCHEMA = json.loads((FIXTURE_DIR / "unicode-repair-request@1.json").read_text())
REQUEST_VALIDATOR = Draft202012Validator(REQUEST_SCHEMA)

CONFIG = core_config()

# Legacy Unicode tokens using ASCII/unicode escapes (keeps test_no_portuguese clean).
BRASILIA = "Bras\u0131\u0301lia"
SPACING_CALCULO = "C\u00b4 alculo"
SPACING_MEDIA = "m\u00b4 edia"
SPACING_NUMERO = "n\u00b4 umero"
TEX_GRAVE_AND_LIGATURE = "ratio ` a rate where h fi ca close and signal \u00b4 e clear"


def _placed(
    element_id: str,
    element_type: str,
    box: tuple[float, float, float, float],
    *,
    text: str | None = None,
    metadata: dict[str, Any] | None = None,
    page: int = 1,
    reading_order: int = 1,
) -> ManifestElement:
    element = build_element(
        element_id,
        element_type,
        text=text,
        metadata=metadata,
        reading_order=reading_order,
    )
    element.page_number = page
    left, top, right, bottom = box
    element.provenance = [
        Provenance(
            page_number=page,
            bbox=BoundingBox(
                left=left,
                top=top,
                right=right,
                bottom=bottom,
                coord_origin="BOTTOMLEFT",
            ),
        )
    ]
    return element


def _slash(x: float, y: float, *, slash_id: str, page: int, reading_order: int = 1) -> ManifestElement:
    return _placed(
        slash_id,
        "paragraph",
        (x, y + 6, x, y - 6),
        text="\u0338",
        page=page,
        reading_order=reading_order,
    )


def _obligation(targets: list[str]) -> Obligation:
    return Obligation(
        id="o-unicode",
        kind="repair-legacy-unicode",
        target_ids=targets,
        admissible_methods=["unicode-repair", "human-review"],
        method_costs={"unicode-repair": 5, "human-review": 100},
        rationale="Legacy text needs Unicode repair",
    )


def _snapshot(elements: list[ManifestElement]) -> list[dict[str, Any]]:
    return [
        {
            "id": el.id,
            "text": el.text,
            "metadata": copy.deepcopy(el.metadata),
        }
        for el in elements
    ]


def _case036_synthetic_elements(*, page3_spacing_word_internal: int) -> list[ManifestElement]:
    """Synthetic 3-page fixture reproducing case-036 artifacts across page boundaries.

    - Page 1: 2 word-internal spaced accents + prose host with detached U+0338.
    - Page 2: 2 word-internal spaced accents + table header host with detached U+0338.
    - Page 3: ``page3_spacing_word_internal`` word-internal accents (1 -> doc total 5,
      crossing the threshold; 0 -> doc total 4, below threshold) + TeX spacing grave
      (`` ` a``), split ``fi`` ligature (``fi ca``), standalone accent (``\u00b4 e``),
      and plain formula host with detached U+0338.
    """
    p1_accent = _placed(
        "p1-accent",
        "paragraph",
        (60, 700, 500, 680),
        text=f"{SPACING_CALCULO} and {SPACING_MEDIA}",
        page=1,
        reading_order=1,
    )
    p1_host = _placed(
        "p1-host",
        "paragraph",
        (65, 488, 533, 442),
        text=(
            "for each value h = 0, the rate between initial t = 2 and "
            "final t = 2 + h with extra words for the second line"
        ),
        page=1,
        reading_order=2,
    )
    p1_slash = _slash(165, 480, slash_id="p1-slash", page=1, reading_order=3)

    p2_accent = _placed(
        "p2-accent",
        "paragraph",
        (60, 700, 500, 680),
        text=f"{SPACING_CALCULO} and {SPACING_NUMERO}",
        page=2,
        reading_order=4,
    )
    p2_table = _placed(
        "p2-table",
        "table",
        (188, 430, 409, 286),
        metadata={
            "table_ast": {
                "caption": f"Table {SPACING_CALCULO}",
                "body": [
                    {
                        "cells": [
                            {"text": "h = 0"},
                            {"text": "t = 2 + h"},
                            {"text": SPACING_MEDIA},
                        ]
                    },
                    {"cells": [{"text": "2"}, {"text": "4"}, {"text": "28"}]},
                ],
            }
        },
        page=2,
        reading_order=5,
    )
    # Note: p2_table already contributes 2 word-internal accents (caption + cell),
    # so keep p2_accent clean when testing exact threshold math!
    p2_accent.text = "Plain context paragraph on page 2."
    p2_slash = _slash(205, 419, slash_id="p2-slash", page=2, reading_order=6)

    p3_extra = " ".join([SPACING_NUMERO] * page3_spacing_word_internal)
    p3_tex = _placed(
        "p3-tex",
        "paragraph",
        (60, 650, 520, 620),
        text=f"{p3_extra} {TEX_GRAVE_AND_LIGATURE}".strip(),
        page=3,
        reading_order=7,
    )
    p3_formula = _placed(
        "p3-formula",
        "formula",
        (100, 112, 200, 100),
        text="h = 0",
        metadata={"mathml": "<math><mi>h</mi><mo>=</mo><mn>0</mn></math>"},
        page=3,
        reading_order=8,
    )
    p3_slash = _slash(130, 106, slash_id="p3-slash", page=3, reading_order=9)

    return [
        p1_accent,
        p1_host,
        p1_slash,
        p2_accent,
        p2_table,
        p2_slash,
        p3_tex,
        p3_formula,
        p3_slash,
    ]


class TestPartitioning:
    def test_published_constants_match_contract_and_precedent(self) -> None:
        assert tur.MAX_ELEMENTS == 2_000
        assert tur.MAX_PAYLOAD_BYTES == 8 * 1024 * 1024
        assert (
            UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND
            == "legacy-unicode-batch-overflow"
        )
        assert (
            tur.UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND
            == UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND
        )

    def test_partition_payload_bytes_matches_client_wire_serialization(self) -> None:
        elements = _case036_synthetic_elements(page3_spacing_word_internal=1)
        partition = tur.partition_unicode_repair_batches(elements, language="pt-BR")

        assert len(partition.batches) == 1
        assert partition.excluded_pages == ()
        batch = partition.batches[0]
        wire_request = tur.build_request(
            batch.elements,
            mode="repair",
            language="pt-BR",
            allow_standalone_override=False,
        )
        wire_bytes = len(json.dumps(wire_request, ensure_ascii=False).encode("utf-8"))
        assert batch.payload_bytes == wire_bytes
        for mode in ("detect", "repair"):
            for override in (None, False, True):
                req = tur.build_request(
                    batch.elements,
                    mode=mode,  # type: ignore[arg-type]
                    language="pt-BR",
                    allow_standalone_override=override,
                )
                assert len(json.dumps(req, ensure_ascii=False).encode("utf-8")) <= batch.payload_bytes

    def test_t1_document_exceeding_2000_elements_splits_into_bounded_batches(self) -> None:
        elements: list[ManifestElement] = []
        order = 1
        for page in range(1, 6):
            for idx in range(500):
                el = build_element(
                    f"p{page}-e{idx}",
                    "paragraph",
                    text="word",
                    reading_order=order,
                )
                el.page_number = page
                elements.append(el)
                order += 1

        partition = tur.partition_unicode_repair_batches(elements, language="pt-BR")

        assert partition.excluded_pages == ()
        assert len(partition.batches) == 2
        assert partition.batches[0].pages == (1, 2, 3, 4)
        assert partition.batches[1].pages == (5,)
        assert len(partition.batches[0].elements) == 2_000
        assert len(partition.batches[1].elements) == 500
        for batch in partition.batches:
            req = tur.build_request(
                batch.elements, mode="detect", language="pt-BR"
            )
            REQUEST_VALIDATOR.validate(req)
            assert len(req["elements"]) <= tur.MAX_ELEMENTS
            assert (
                len(json.dumps(req, ensure_ascii=False).encode("utf-8"))
                <= tur.MAX_PAYLOAD_BYTES
            )

    def test_t1_document_exceeding_8_mib_splits_into_bounded_batches(self) -> None:
        # Three pages of ~3.2 MiB each exceed 8 MiB total, while each page fits alone.
        chunk = "a" * (3_200_000)
        elements = []
        for page in (1, 2, 3):
            el = build_element(f"p{page}-big", "paragraph", text=chunk, reading_order=page)
            el.page_number = page
            elements.append(el)

        partition = tur.partition_unicode_repair_batches(elements, language="pt-BR")

        assert partition.excluded_pages == ()
        assert [batch.pages for batch in partition.batches] == [(1, 2), (3,)]
        for batch in partition.batches:
            req = tur.build_request(
                batch.elements, mode="repair", language="pt-BR", allow_standalone_override=False
            )
            wire_size = len(json.dumps(req, ensure_ascii=False).encode("utf-8"))
            assert wire_size == batch.payload_bytes
            assert wire_size <= tur.MAX_PAYLOAD_BYTES

    def test_t2b_exact_limit_page_never_leaks_into_next_batch(self) -> None:
        elements: list[ManifestElement] = []
        for idx in range(5):
            el = build_element(f"p1-e{idx}", "paragraph", text="x", reading_order=idx + 1)
            el.page_number = 1
            elements.append(el)
        p2 = build_element("p2-e0", "paragraph", text="y", reading_order=6)
        p2.page_number = 2
        elements.append(p2)

        partition = tur.partition_unicode_repair_batches(
            elements, language="pt-BR", max_elements=5
        )

        assert partition.excluded_pages == ()
        assert [batch.pages for batch in partition.batches] == [(1,), (2,)]
        assert [e.id for e in partition.batches[0].elements] == [f"p1-e{i}" for i in range(5)]
        assert [e.id for e in partition.batches[1].elements] == ["p2-e0"]

    def test_groups_by_wire_page_and_isolates_unnumbered_elements(self) -> None:
        p2_a = build_element("p2-a", "paragraph", text="two-a", reading_order=1)
        p2_a.page_number = 2
        unnumbered = build_element("u-1", "paragraph", text="no-page", reading_order=2)
        unnumbered.page_number = None
        # Multi-page table has provenance[0] on page 1, provenance[1] on page 2.
        multipage_table = build_element(
            "t-multi",
            "table",
            metadata={"table_ast": {"body": [{"cells": [{"text": "h = 0"}]}]}},
            reading_order=3,
        )
        multipage_table.page_number = 2
        multipage_table.provenance = [
            Provenance(
                page_number=1,
                bbox=BoundingBox(left=10, top=20, right=100, bottom=50, coord_origin="TOPLEFT"),
            ),
            Provenance(
                page_number=2,
                bbox=BoundingBox(left=10, top=20, right=100, bottom=50, coord_origin="TOPLEFT"),
            ),
        ]
        p2_b = build_element("p2-b", "paragraph", text="two-b", reading_order=4)
        p2_b.page_number = 2

        partition = tur.partition_unicode_repair_batches(
            [p2_a, unnumbered, multipage_table, p2_b], language="pt-BR"
        )

        assert partition.excluded_pages == ()
        assert len(partition.batches) == 2
        assert partition.batches[0].pages == (1, 2)
        assert [e.id for e in partition.batches[0].elements] == ["t-multi", "p2-a", "p2-b"]
        assert partition.batches[1].pages == (None,)
        assert [e.id for e in partition.batches[1].elements] == ["u-1"]

    def test_t5_single_oversized_page_excluded_by_elements_or_bytes(self) -> None:
        p1 = [
            build_element(f"p1-e{i}", "paragraph", text="ok", reading_order=i + 1)
            for i in range(4)
        ]
        for el in p1:
            el.page_number = 1
        p2 = build_element("p2-e0", "paragraph", text="ok", reading_order=5)
        p2.page_number = 2

        by_elements = tur.partition_unicode_repair_batches(
            [*p1, p2], language="pt-BR", max_elements=3
        )
        assert [batch.pages for batch in by_elements.batches] == [(2,)]
        assert len(by_elements.excluded_pages) == 1
        assert by_elements.excluded_pages[0].page_number == 1
        assert by_elements.excluded_pages[0].limit == "elements"
        assert by_elements.excluded_pages[0].element_count == 4
        assert by_elements.pages_excluded == [1]

        big_p1 = build_element("p1-big", "paragraph", text="x" * 2_000, reading_order=1)
        big_p1.page_number = 1
        by_bytes = tur.partition_unicode_repair_batches(
            [big_p1, p2], language="pt-BR", max_payload_bytes=1_000
        )
        assert [batch.pages for batch in by_bytes.batches] == [(2,)]
        assert len(by_bytes.excluded_pages) == 1
        assert by_bytes.excluded_pages[0].page_number == 1
        assert by_bytes.excluded_pages[0].limit == "bytes"
        assert by_bytes.excluded_pages[0].payload_bytes > 1_000


class TestForcedBatchParityAndProtocol:
    def test_t2_t3_forced_batch_parity_above_threshold_and_single_client_reuse(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recorded_requests: list[dict[str, Any]] = []
        clients_created = 0
        clients_closed = 0

        class _SpyClient:
            async def repair(
                self, request: dict[str, Any], *, use_remote_cache: bool = True
            ) -> dict[str, Any]:
                recorded_requests.append(copy.deepcopy(request))
                return unicode_repair_support.fake_repair_envelope(request)

            async def close(self) -> None:
                nonlocal clients_closed
                clients_closed += 1

        def _make_client(_cls: Any, _toolbox: Any) -> _SpyClient:
            nonlocal clients_created
            clients_created += 1
            return _SpyClient()

        monkeypatch.setattr(tur, "make_toolbox_client", _make_client)

        single_elements = _case036_synthetic_elements(page3_spacing_word_internal=1)
        batched_elements = copy.deepcopy(single_elements)
        targets = [el.id for el in single_elements]

        # Baseline: single batch (default MAX_ELEMENTS=2000).
        single_evidence = tur.detect_document_evidence(
            single_elements, language="pt-BR", toolbox=CONFIG.toolbox
        )
        single_manifest = build_manifest(single_elements, [_obligation(targets)])
        single_result = _handle_unicode_repair_method(
            single_manifest, "o-unicode", config=CONFIG
        )
        assert single_result.success is True
        assert [req["mode"] for req in recorded_requests] == ["detect", "repair"]
        assert recorded_requests[1]["policy"]["allow_standalone_override"] is None

        # Forced multi-batch: max_elements=3 splits the 3 pages into 3 distinct batches
        # (each page has 3 elements and < 5 spacing_word_internal on its own).
        recorded_requests.clear()
        clients_created = 0
        clients_closed = 0
        monkeypatch.setattr(tur, "MAX_ELEMENTS", 3)

        batched_evidence = tur.detect_document_evidence(
            batched_elements, language="pt-BR", toolbox=CONFIG.toolbox
        )
        assert batched_evidence == single_evidence
        assert batched_evidence is not None
        assert batched_evidence["spacing_word_internal"] == 5
        assert batched_evidence["allow_standalone_applied"] is True
        assert clients_created == 1 and clients_closed == 1
        assert [req["mode"] for req in recorded_requests] == [
            "detect",
            "detect",
            "detect",
        ]

        recorded_requests.clear()
        clients_created = 0
        clients_closed = 0
        batched_manifest = build_manifest(batched_elements, [_obligation(targets)])
        batched_result = _handle_unicode_repair_method(
            batched_manifest, "o-unicode", config=CONFIG
        )

        assert batched_result.success is True
        assert batched_result.message == single_result.message
        # Single shared client across 3 detect probe batches + 3 repair batches.
        assert clients_created == 1 and clients_closed == 1
        assert [req["mode"] for req in recorded_requests] == [
            "detect",
            "detect",
            "detect",
            "repair",
            "repair",
            "repair",
        ]
        # Probe leaves override unset; repair forces document-wide True on every batch.
        assert all(
            req["policy"]["allow_standalone_override"] is None
            for req in recorded_requests[:3]
        )
        assert all(
            req["policy"]["allow_standalone_override"] is True
            for req in recorded_requests[3:]
        )

        # Exact element-by-element parity between single-batch and forced multi-batch.
        assert _snapshot(batched_elements) == _snapshot(single_elements)

        # Concrete value assertions for TeX grave crase, split fi ligature, and overlays.
        by_id = {el.id: el for el in batched_elements}
        assert by_id["p1-host"].text is not None
        assert "h \u2260 0" in by_id["p1-host"].text
        assert by_id["p1-slash"].metadata["negation_overlay"] == {
            "outcome": "composed",
            "host": "p1-host",
        }
        assert (
            by_id["p2-table"].metadata["table_ast"]["body"][0]["cells"][0]["text"]
            == "h \u2260 0"
        )
        assert by_id["p2-slash"].metadata["negation_overlay"] == {
            "outcome": "composed",
            "host": "p2-table",
        }
        assert by_id["p3-tex"].text == (
            "n\u00famero ratio \u00e0 rate where h fica close and signal \u00e9 clear"
        )
        assert {"grave-crase", "split-ligature", "spacing-diacritic"}.issubset(
            set(by_id["p3-tex"].metadata["unicode_repair"]["rules"])
        )
        assert by_id["p3-formula"].text == "h \u2260 0"
        assert "mathml" not in by_id["p3-formula"].metadata
        assert "unicode_repair" not in by_id["p3-formula"].metadata
        assert by_id["p3-slash"].metadata["negation_overlay"] == {
            "outcome": "composed",
            "host": "p3-formula",
        }

    def test_t3b_forced_batch_parity_below_threshold(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recorded_requests: list[dict[str, Any]] = []

        async def _spy_repair(
            self: Any, request: dict[str, Any], *, use_remote_cache: bool = True
        ) -> dict[str, Any]:
            recorded_requests.append(copy.deepcopy(request))
            return unicode_repair_support.fake_repair_envelope(request)

        monkeypatch.setattr(ToolboxUnicodeRepairClient, "repair", _spy_repair)

        single_elements = _case036_synthetic_elements(page3_spacing_word_internal=0)
        batched_elements = copy.deepcopy(single_elements)
        targets = [el.id for el in single_elements]

        single_manifest = build_manifest(single_elements, [_obligation(targets)])
        _handle_unicode_repair_method(single_manifest, "o-unicode", config=CONFIG)

        recorded_requests.clear()
        monkeypatch.setattr(tur, "MAX_ELEMENTS", 3)
        batched_manifest = build_manifest(batched_elements, [_obligation(targets)])
        _handle_unicode_repair_method(batched_manifest, "o-unicode", config=CONFIG)

        repair_reqs = [req for req in recorded_requests if req["mode"] == "repair"]
        assert len(repair_reqs) == 3
        assert all(
            req["policy"]["allow_standalone_override"] is False for req in repair_reqs
        )
        assert _snapshot(batched_elements) == _snapshot(single_elements)
        by_id = {el.id: el for el in batched_elements}
        # Below threshold (4 < 5): crase and standalone accent remain untouched.
        assert "` a" in (by_id["p3-tex"].text or "")
        assert "\u00b4 e" in (by_id["p3-tex"].text or "")
        assert by_id["p3-tex"].metadata["unicode_repair"]["needs_review"] is True

    def test_t8_single_batch_skips_detect_probe(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen_modes: list[tuple[str, bool | None]] = []

        async def _spy_repair(
            self: Any, request: dict[str, Any], *, use_remote_cache: bool = True
        ) -> dict[str, Any]:
            seen_modes.append(
                (request["mode"], request["policy"]["allow_standalone_override"])
            )
            return unicode_repair_support.fake_repair_envelope(request)

        monkeypatch.setattr(ToolboxUnicodeRepairClient, "repair", _spy_repair)

        el = build_element("e-1", "paragraph", text=BRASILIA)
        manifest = build_manifest([el], [_obligation(["e-1"])])

        result = _handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert result.success is True
        assert seen_modes == [("repair", None)]
        assert el.text == "Bras\u00edlia"

    def test_t2_cross_page_and_multipage_table_overlay_stays_no_host_across_batches(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            ToolboxUnicodeRepairClient,
            "repair",
            unicode_repair_support.fake_repair_client,
        )
        monkeypatch.setattr(tur, "MAX_ELEMENTS", 1)

        table = build_element(
            "t-multi",
            "table",
            metadata={"table_ast": {"body": [{"cells": [{"text": "h = 0"}]}]}},
            reading_order=1,
        )
        table.provenance = [
            Provenance(
                page_number=1,
                bbox=BoundingBox(left=100, top=400, right=300, bottom=200, coord_origin="BOTTOMLEFT"),
            ),
            Provenance(
                page_number=2,
                bbox=BoundingBox(left=100, top=400, right=300, bottom=200, coord_origin="BOTTOMLEFT"),
            ),
        ]
        slash_p2 = _slash(130, 300, slash_id="slash-p2", page=2, reading_order=2)
        manifest = build_manifest([table, slash_p2], [_obligation(["t-multi", "slash-p2"])])

        result = _handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert result.success is True
        assert table.metadata["table_ast"]["body"][0]["cells"][0]["text"] == "h = 0"
        assert "negation_overlays" not in table.metadata
        assert slash_p2.metadata["negation_overlay"] == {
            "outcome": "no-host",
            "host": None,
        }


class TestScopingAtomicityIdempotencyAndProvenance:
    def test_t6_rv02_and_rv07_preserved_across_batches(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            ToolboxUnicodeRepairClient,
            "repair",
            unicode_repair_support.fake_repair_client,
        )
        monkeypatch.setattr(tur, "MAX_ELEMENTS", 4)

        p1_target = _placed(
            "p1-target", "paragraph", (50, 500, 300, 480), text=BRASILIA, page=1, reading_order=1
        )
        p1_formula_host = _placed(
            "p1-formula",
            "formula",
            (100, 112, 200, 100),
            text="h = 0",
            metadata={"mathml": "<math/>"},
            page=1,
            reading_order=2,
        )
        p1_slash = _slash(130, 106, slash_id="p1-slash", page=1, reading_order=3)
        p2_non_target = _placed(
            "p2-other",
            "paragraph",
            (50, 500, 300, 480),
            text=SPACING_CALCULO,
            page=2,
            reading_order=4,
        )
        p2_non_target_table = _placed(
            "p2-table",
            "table",
            (50, 300, 300, 200),
            metadata={"table_ast": {"body": [{"cells": [{"text": SPACING_NUMERO}]}]}},
            page=2,
            reading_order=5,
        )
        manifest = build_manifest(
            [p1_target, p1_formula_host, p1_slash, p2_non_target, p2_non_target_table],
            [_obligation(["p1-target"])],
        )

        result = _handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert result.success is True
        assert "1/1" in (result.message or "")
        assert p1_target.text == "Bras\u00edlia"
        assert p1_target.metadata["unicode_repair"]["edited"] is True
        # RV-07: non-target formula host receives composed relation without unicode_repair metadata.
        assert p1_formula_host.text == "h \u2260 0"
        assert p1_formula_host.metadata["negation_overlays"] == 1
        assert "unicode_repair" not in p1_formula_host.metadata
        assert "mathml" not in p1_formula_host.metadata
        # RV-02: page 2 non-target elements remain untouched.
        assert p2_non_target.text == SPACING_CALCULO
        assert "unicode_repair" not in p2_non_target.metadata
        assert (
            p2_non_target_table.metadata["table_ast"]["body"][0]["cells"][0]["text"]
            == SPACING_NUMERO
        )
        assert "unicode_repair" not in p2_non_target_table.metadata

    def test_t4_partial_batch_failure_is_atomic_and_retry_is_idempotent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(tur, "MAX_ELEMENTS", 3)

        fail_on_third_repair = True
        repair_calls = 0

        async def _flaky_repair(
            self: Any, request: dict[str, Any], *, use_remote_cache: bool = True
        ) -> dict[str, Any]:
            nonlocal repair_calls
            if request["mode"] == "repair":
                repair_calls += 1
                if fail_on_third_repair and repair_calls == 3:
                    raise ToolboxError("simulated failure on batch 3")
            return unicode_repair_support.fake_repair_envelope(request)

        monkeypatch.setattr(ToolboxUnicodeRepairClient, "repair", _flaky_repair)

        elements = _case036_synthetic_elements(page3_spacing_word_internal=1)
        clean_copy = copy.deepcopy(elements)
        targets = [el.id for el in elements]
        before = _snapshot(elements)
        manifest = build_manifest(elements, [_obligation(targets)])

        failed = _handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert failed.success is False
        assert "simulated failure on batch 3" in (failed.message or "")
        # Collect-then-apply atomicity: batches 1 and 2 succeeded remotely, yet nothing mutated.
        assert _snapshot(elements) == before

        # Retry succeeds and produces identical final state to a clean single-attempt run.
        fail_on_third_repair = False
        repair_calls = 0
        retried = _handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)
        assert retried.success is True

        clean_manifest = build_manifest(clean_copy, [_obligation(targets)])
        clean_result = _handle_unicode_repair_method(
            clean_manifest, "o-unicode", config=CONFIG
        )
        assert clean_result.success is True
        assert _snapshot(elements) == _snapshot(clean_copy)

    def test_t4b_repeated_multibatch_repair_is_idempotent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            ToolboxUnicodeRepairClient,
            "repair",
            unicode_repair_support.fake_repair_client,
        )
        monkeypatch.setattr(tur, "MAX_ELEMENTS", 3)

        elements = _case036_synthetic_elements(page3_spacing_word_internal=1)
        targets = [el.id for el in elements]
        manifest = build_manifest(elements, [_obligation(targets)])

        first = _handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)
        after_first = _snapshot(elements)
        second = _handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert first.success is True
        assert second.success is True
        by_id = {el.id: el for el in elements}
        assert by_id["p1-host"].metadata["negation_overlays"] == 1
        assert by_id["p1-host"].text == after_first[1]["text"]
        assert by_id["p2-table"].metadata["negation_overlays"] == 1
        assert by_id["p3-formula"].metadata["negation_overlays"] == 1
        assert by_id["p3-tex"].metadata["unicode_repair"]["edits"] == 0
        assert by_id["p3-tex"].text == after_first[6]["text"]

    @pytest.mark.parametrize("diverge_phase", ["detect", "repair"])
    def test_t7_divergent_binding_versions_fails_closed_without_partial_apply(
        self, monkeypatch: pytest.MonkeyPatch, diverge_phase: str
    ) -> None:
        monkeypatch.setattr(tur, "MAX_ELEMENTS", 1)
        call_index = 0

        async def _divergent_client(
            self: Any, request: dict[str, Any], *, use_remote_cache: bool = True
        ) -> dict[str, Any]:
            nonlocal call_index
            call_index += 1
            envelope = unicode_repair_support.fake_repair_envelope(request)
            if diverge_phase == "detect" and call_index == 2:
                envelope["document"]["binding"]["versions"] = {"docstruct": "9.9.9"}
            elif diverge_phase == "repair" and request["mode"] == "repair" and call_index == 4:
                envelope["document"]["binding"]["versions"] = {"docstruct": "9.9.9"}
            return envelope

        monkeypatch.setattr(ToolboxUnicodeRepairClient, "repair", _divergent_client)

        p1 = build_element("p1-e", "paragraph", text=BRASILIA, reading_order=1)
        p1.page_number = 1
        p2 = build_element("p2-e", "paragraph", text=SPACING_CALCULO, reading_order=2)
        p2.page_number = 2
        before = _snapshot([p1, p2])

        if diverge_phase == "detect":
            with pytest.raises(ToolboxProviderOutputInvalid, match="binding.versions"):
                tur.detect_document_evidence(
                    [p1, p2], language="pt-BR", toolbox=CONFIG.toolbox
                )
            call_index = 0

        manifest = build_manifest([p1, p2], [_obligation(["p1-e", "p2-e"])])
        with pytest.raises(ToolboxProviderOutputInvalid, match="binding.versions"):
            _handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)
        assert _snapshot([p1, p2]) == before


class TestPartialDegradationD2D4:
    @pytest.mark.parametrize("limit_kind", ["elements", "bytes"])
    def test_d4_oversized_page_excluded_without_contaminating_aggregate(
        self, monkeypatch: pytest.MonkeyPatch, limit_kind: str
    ) -> None:
        sent_element_ids: list[str] = []

        async def _recording_client(
            self: Any, request: dict[str, Any], *, use_remote_cache: bool = True
        ) -> dict[str, Any]:
            sent_element_ids.extend(el["id"] for el in request["elements"])
            return unicode_repair_support.fake_repair_envelope(request)

        monkeypatch.setattr(ToolboxUnicodeRepairClient, "repair", _recording_client)

        # Page 1 carries 6 word-internal spaced accents (would cross threshold 5 if included!).
        if limit_kind == "elements":
            monkeypatch.setattr(tur, "MAX_ELEMENTS", 3)
            page1 = [
                build_element(
                    f"p1-e{i}",
                    "paragraph",
                    text=f"{SPACING_CALCULO} {SPACING_MEDIA}",
                    reading_order=i + 1,
                )
                for i in range(4)
            ]
            for el in page1:
                el.page_number = 1
        else:
            monkeypatch.setattr(tur, "MAX_PAYLOAD_BYTES", 2_000)
            p1_big = build_element(
                "p1-e0",
                "paragraph",
                text=(f"{SPACING_CALCULO} " * 6) + ("z" * 2_500),
                reading_order=1,
            )
            p1_big.page_number = 1
            page1 = [p1_big]

        # Page 2 has only 2 word-internal accents (below threshold 5) + dotless + standalone.
        p2 = build_element(
            "p2-e0",
            "paragraph",
            text=f"{BRASILIA} {SPACING_CALCULO} {SPACING_MEDIA} ` a signal \u00b4 e",
            reading_order=10,
        )
        p2.page_number = 2
        all_elements = [*page1, p2]
        page1_before = _snapshot(page1)

        detection = tur.detect_document_evidence_result(
            all_elements, language="pt-BR", toolbox=CONFIG.toolbox
        )

        # Excluded page never crossed the wire.
        assert sent_element_ids == ["p2-e0"]
        assert detection.evidence is not None
        assert detection.evidence["spacing_word_internal"] == 2
        assert detection.evidence["allow_standalone_applied"] is False
        assert detection.evidence["pages_excluded"] == [1]
        assert len(detection.observations) == 1
        overflow = detection.observations[0]
        assert overflow.id == f"observation-{UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND}-0001"
        assert overflow.kind == UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND
        assert overflow.severity == "error"
        assert overflow.target_ids == [el.id for el in page1]
        assert overflow.evidence["page_number"] == 1
        assert overflow.evidence["limit"] == limit_kind
        assert overflow.evidence["pages_excluded"] == [1]
        assert overflow.evidence["element_count"] == len(page1)

        # Detector excludes page 1 from targets and preserves partiality in observation evidence.
        candidates = detect_legacy_unicode_needs(
            all_elements,
            legacy_unicode_repair="repair",
            unicode_repair_evidence=detection.evidence,
        )
        assert len(candidates) == 1
        assert [el.id for el in candidates[0].targets] == ["p2-e0"]
        assert candidates[0].evidence["elements"] == candidates[0].evidence["elements_with_signal"]
        assert candidates[0].evidence["pages_excluded"] == [1]

        # Repair repairs page 2 cleanly without page 1 contaminating the standalone threshold.
        sent_element_ids.clear()
        manifest = build_manifest(
            all_elements, [_obligation([el.id for el in all_elements])]
        )
        result = _handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert sent_element_ids == ["p2-e0"]
        assert result.success is True
        assert result.validated is True
        assert "1/1" in (result.message or "")
        assert "excluded oversized page(s): 1" in (result.message or "")
        # Page 1 completely untouched and never counted as inspected.
        assert _snapshot(page1) == page1_before
        # Page 2 repaired for dotless/word-internal spacing, while standalone/crase stayed untouched.
        assert p2.text is not None
        assert p2.text.startswith("Bras\u00edlia C\u00e1lculo m\u00e9dia ` a signal \u00b4 e")
        assert any(
            obs.kind == UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND
            and obs.evidence["pages_excluded"] == [1]
            for obs in manifest.observations
        )

    def test_d4_all_pages_oversized_makes_zero_calls_and_reports_distinct_result(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = 0

        async def _forbid_network(
            self: Any, request: dict[str, Any], *, use_remote_cache: bool = True
        ) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            raise AssertionError("network must not be called for oversized page")

        monkeypatch.setattr(ToolboxUnicodeRepairClient, "repair", _forbid_network)
        monkeypatch.setattr(tur, "MAX_ELEMENTS", 2)

        page1 = [
            build_element(f"p1-e{i}", "paragraph", text=BRASILIA, reading_order=i + 1)
            for i in range(3)
        ]
        for el in page1:
            el.page_number = 1

        detection = tur.detect_document_evidence_result(
            page1, language="pt-BR", toolbox=CONFIG.toolbox
        )
        assert calls == 0
        assert detection.evidence is None
        assert len(detection.observations) == 1
        assert detection.observations[0].kind == UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND
        assert detection.observations[0].evidence["pages_excluded"] == [1]

        manifest = build_manifest(page1, [_obligation([el.id for el in page1])])
        result = _handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert calls == 0
        assert result.success is False
        assert result.validated is False
        assert "exceed the request limit" in (result.message or "")
        assert "Unicode repair failed" not in (result.message or "")
        assert any(
            obs.kind == UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND
            for obs in manifest.observations
        )

    def test_d4_builder_emits_overflow_observation_and_repairs_remaining_pages(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            ToolboxUnicodeRepairClient,
            "repair",
            unicode_repair_support.fake_repair_client,
        )
        monkeypatch.setattr(tur, "MAX_ELEMENTS", 2)

        pdf = tmp_path / "sample.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        elements_json = [
            {
                "id": f"p1-e{i}",
                "type": "paragraph",
                "raw_label": "paragraph",
                "reading_order": i + 1,
                "hierarchy_level": 1,
                "text": BRASILIA,
                "page_number": 1,
            }
            for i in range(3)
        ] + [
            {
                "id": "p2-e0",
                "type": "paragraph",
                "raw_label": "paragraph",
                "reading_order": 4,
                "hierarchy_level": 1,
                "text": BRASILIA,
                "page_number": 2,
            }
        ]
        timestamp = datetime(2026, 7, 27, tzinfo=timezone.utc)
        extraction = ToolboxExtraction(
            document={
                "document": {
                    "schema_version": "1.1.0",
                    "manifest_id": "manifest-overflow-test",
                    "created_at": "2026-01-01T00:00:00Z",
                    "title": "Sample",
                    "language": "pt-BR",
                    "source": {
                        "document_id": "doc-1",
                        "filename": "sample.pdf",
                        "path": str(pdf),
                        "media_type": "application/pdf",
                        "byte_size": pdf.stat().st_size,
                        "sha256": "0" * 64,
                    },
                    "extractor": {
                        "name": "docling",
                        "version": "1.0.0",
                        "started_at": "2026-01-01T00:00:00Z",
                        "completed_at": "2026-01-01T00:00:01Z",
                        "duration_ms": 1000,
                        "configuration": {},
                    },
                    "pages": [
                        {"page_number": 1, "element_ids": ["p1-e0", "p1-e1", "p1-e2"]},
                        {"page_number": 2, "element_ids": ["p2-e0"]},
                    ],
                    "elements": elements_json,
                    "observations": [],
                    "obligations": [],
                    "artifacts": [],
                    "summary": {
                        "page_count": 2,
                        "element_count": 4,
                        "observation_count": 0,
                        "obligation_count": 0,
                        "element_types": {"paragraph": 4},
                    },
                }
            },
            started_at=timestamp,
            completed_at=timestamp,
            duration_ms=5,
            version="toolbox-test",
            configuration={},
        )

        manifest = build_processing_manifest(
            pdf,
            extraction,
            legacy_unicode_repair="repair",
            toolbox=CONFIG.toolbox,
        )

        overflow_obs = [
            obs
            for obs in manifest.observations
            if obs.kind == UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND
        ]
        assert len(overflow_obs) == 1
        assert overflow_obs[0].severity == "error"
        assert overflow_obs[0].evidence["page_number"] == 1
        assert overflow_obs[0].evidence["pages_excluded"] == [1]
        assert overflow_obs[0].target_ids == ["p1-e0", "p1-e1", "p1-e2"]

        detected_obs = [
            obs for obs in manifest.observations if obs.kind == "repair-legacy-unicode-detected"
        ]
        assert len(detected_obs) == 1
        assert detected_obs[0].evidence["pages_excluded"] == [1]

        repair_ob = next(
            ob for ob in manifest.obligations if ob.kind == "repair-legacy-unicode"
        )
        assert repair_ob.target_ids == ["p2-e0"]

    def test_d4_rescue_omitted_preserves_overflow_observation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fusion_compare
    ) -> None:
        monkeypatch.setattr(
            ToolboxUnicodeRepairClient,
            "repair",
            unicode_repair_support.fake_repair_client,
        )
        monkeypatch.setattr(tur, "MAX_ELEMENTS", 1)

        current = _placed(
            "sec-1", "paragraph", (10, 700, 200, 680), text="Existing text on page 1.", page=1
        )
        secondary_file = tmp_path / "secondary.json"
        secondary_payload = {
            "provider": "mineru",
            "document": {
                "document": {
                    "pages": [{"page_number": 1, "width": 600.0, "height": 800.0}],
                    "elements": [],
                }
            },
            "replaced_primary_pages": {
                "1": [
                    {
                        "id": "prim-1",
                        "type": "paragraph",
                        "raw_label": "paragraph",
                        "reading_order": 1,
                        "hierarchy_level": 1,
                        "text": f"First rescued paragraph {BRASILIA}.",
                        "page_number": 1,
                        "provenance": [
                            {
                                "page_number": 1,
                                "bbox": {
                                    "left": 10,
                                    "top": 600,
                                    "right": 300,
                                    "bottom": 580,
                                    "coord_origin": "BOTTOMLEFT",
                                },
                            }
                        ],
                    },
                    {
                        "id": "prim-2",
                        "type": "paragraph",
                        "raw_label": "paragraph",
                        "reading_order": 2,
                        "hierarchy_level": 1,
                        "text": f"Second rescued paragraph {SPACING_CALCULO}.",
                        "page_number": 1,
                        "provenance": [
                            {
                                "page_number": 1,
                                "bbox": {
                                    "left": 10,
                                    "top": 500,
                                    "right": 300,
                                    "bottom": 480,
                                    "coord_origin": "BOTTOMLEFT",
                                },
                            }
                        ],
                    },
                ]
            },
        }
        raw = json.dumps(secondary_payload).encode("utf-8")
        secondary_file.write_bytes(raw)
        import hashlib

        digest = hashlib.sha256(raw).hexdigest()
        rescue_ob = Obligation(
            id="o-rescue",
            kind="rescue-omitted-block",
            target_ids=["sec-1"],
            admissible_methods=["rescue-omitted", "human-review"],
            method_costs={"rescue-omitted": 10, "human-review": 100},
            rationale="Rescue omitted blocks",
        )
        manifest = build_manifest([current], [rescue_ob])
        manifest.pages = [PageDescriptor(page_number=1, element_ids=["sec-1"])]
        manifest.artifacts = [
            Artifact(
                id="artifact-secondary-extraction",
                kind="provider-extraction",
                path=str(secondary_file),
                media_type="application/json",
                sha256=digest,
            )
        ]

        result = _handle_rescue_omitted_method(
            manifest,
            "o-rescue",
            config=core_config(document={"legacy_unicode_repair": "repair"}),
            ports=RunPorts.none(),
        )

        assert result.success is True
        overflow_obs = [
            obs
            for obs in manifest.observations
            if obs.kind == UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND
        ]
        assert len(overflow_obs) == 1
        assert overflow_obs[0].severity == "error"
        assert overflow_obs[0].evidence["page_number"] == 1
        assert overflow_obs[0].evidence["pages_excluded"] == [1]
        assert overflow_obs[0].evidence["limit"] == "elements"
        assert text_handlers._handle_unicode_repair_method is _handle_unicode_repair_method
