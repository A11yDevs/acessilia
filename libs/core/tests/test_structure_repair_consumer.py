"""The ``document.structure.repair@1`` consumer (#1119, C-04 of #804 F2).

The Toolbox computes the structural repairs; the Core selects, calls, verifies
and applies. These tests pin that division: the request the Core sends, the
``dry_run`` distinction between detection and application, the published
request bounds and how a large document is batched, the invariants the Core
checks on the answer (coverage, ``input_fingerprint``, enumerations,
permutation, binding, echo), the atomicity of the heading sequence, the
degradation a page the bounds cannot carry produces, and the fail-closed
policies -- no local ``docstruct`` computation ever replaces the capability.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from core_config_support import core_config
from pddl_support import build_element, build_manifest, build_obligation
from structure_repair_support import (
    StructureRepairRecorder,
    block_fingerprint as stand_in_fingerprint,
    fake_structure_repair_envelope,
    structure_toolbox,
)

from acessilia_core.manifest.detectors.layout import (
    LayoutRepairInputs,
    PageLayoutInput,
    detect_page_layout_needs,
    layout_repair_inputs,
    pages_by_number,
)
from acessilia_core.manifest.models import BoundingBox, Provenance
from acessilia_core.manifest.structure_repair_wire import (
    CONTRACT,
    MAX_ITEMS,
    MAX_PAYLOAD_BYTES,
    BlockInput,
    HeadingInput,
    PageBlocksInput,
    PageItemsInput,
    StructureRepairRequestTooLarge,
    block_fingerprint,
    chunk_verse_request,
    heading_gap_requests,
    heading_requests,
    parse_chunk_verse,
    parse_join_tail,
    serialized_bytes,
    verified_document,
)
from acessilia_core.manifest.toolbox_layout_detection import (
    LAYOUT_DETECTION_BATCH_EXCLUDED_OBSERVATION_KIND,
    LAYOUT_DETECTION_RECOVERY_SKIPPED_OBSERVATION_KIND,
    document_layout_evidence,
    layout_evidence,
)
from acessilia_core.manifest.toolbox_structure_repair import (
    call_operation,
    chunk_verse,
    detect_heading_gaps,
    execute_requests,
    extract_line_numbers,
    join_tail,
    repair_headings,
    xycut_order,
)
from acessilia_core.pipeline.handlers.text import _handle_tailjoin_method
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityMismatch,
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
)
from acessilia_sdk.toolbox.recovery import automatic_recovery, grant_recovery

#: Columns swapped in reading order: XY-cut reads left before right.
_COLUMNS = (
    ("el-right", (0.55, 0.10, 0.95, 0.30)),
    ("el-left", (0.05, 0.10, 0.45, 0.30)),
)

_BODY = "Um paragrafo de corpo bem mais longo que o limite de bloco curto usado aqui."


def _config():
    return core_config(toolbox={"providers": structure_toolbox().providers})


def _boxed(element, bbox: tuple[float, float, float, float], *, size: float = 100.0):
    left, top, right, bottom = bbox
    element.provenance = [
        Provenance(
            page_number=element.page_number or 1,
            bbox=BoundingBox(
                left=left * size, top=top * size, right=right * size, bottom=bottom * size
            ),
        )
    ]
    return element


def _column_elements() -> list:
    return [
        _boxed(
            build_element(element_id, "paragraph", text=f"Text {element_id}", reading_order=order),
            bbox,
        )
        for order, (element_id, bbox) in enumerate(_COLUMNS, start=1)
    ]


def _page(items) -> PageItemsInput:
    return PageItemsInput(page_number=1, items=tuple(items))


def _blocks(*texts: str) -> tuple[BlockInput, ...]:
    return tuple(
        BlockInput(id=f"el-{index}", type="paragraph", role=None, text=text, bbox=None)
        for index, text in enumerate(texts, start=1)
    )


def _page_input(
    page_number: int, *, wire: int | None = None, texts: tuple[str, ...] = ()
) -> PageLayoutInput:
    return PageLayoutInput(
        page_number=page_number,
        wire_page_number=page_number if wire is None else wire,
        positioned=(),
        blocks=tuple(
            BlockInput(
                id=f"p{page_number}-b{index}",
                type="paragraph",
                role=None,
                text=text,
                bbox=None,
            )
            for index, text in enumerate(texts)
        ),
    )


class TestTheRequestShape:
    """What the Core sends: the published contract, and nothing guessed."""

    def test_the_verse_request_carries_the_detection_defaults(self) -> None:
        request = chunk_verse_request(_blocks("Entry 1 1"), dry_run=True)

        assert request["contract"] == "structure-repair@1"
        assert request["max_chars"] == 300
        assert request["kind"] == "records"
        assert request["blocks"][0]["role"] is None

    def test_the_input_fingerprint_is_the_published_algorithm(self) -> None:
        """The pinned vector was produced by the Toolbox at ``8c452c27``.

        ``BlockItem(id="el-1", type="paragraph", role=None, text="hello",
        bbox=StructureBoundingBox(left=0.1, top=0.2, right=0.3, bottom=0.4))``
        fingerprints to this value there, so the Core's mirror -- used to
        verify every block-scoped answer -- is the capability's own identity,
        not a second interpretation of it.
        """
        block = BlockInput(
            id="el-1", type="paragraph", role=None, text="hello", bbox=(0.1, 0.2, 0.3, 0.4)
        )

        assert (
            block_fingerprint(block)
            == "sha256:c56c34ca5922b3adfd0062c471a098c590a1c6eef32ad17c7a15dfd5c191da30"
        )
        assert stand_in_fingerprint(
            {
                "id": "el-1",
                "type": "paragraph",
                "role": None,
                "text": "hello",
                "bbox": {
                    "left": 0.1,
                    "top": 0.2,
                    "right": 0.3,
                    "bottom": 0.4,
                    "coord_origin": "TOPLEFT",
                },
            }
        ) == block_fingerprint(block)


class TestDetectionIsADryRun:
    """Detection feeds the plan; nothing is applied. The flag proves which is which."""

    def test_detection_asks_for_every_operation_as_a_dry_run(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        elements = _column_elements()

        detection = layout_evidence(
            layout_repair_inputs(pages_by_number(elements), page_sizes={1: (100.0, 100.0)}),
            toolbox=structure_toolbox(),
        )

        assert detection.evidence is not None
        assert structure_repair.requests
        assert set(structure_repair.dry_runs()) == {True}
        assert {request["operation"] for request in structure_repair.requests} == {
            "xycut_order",
            "join_tail",
            "chunk_verse",
            "extract_line_numbers",
        }
        page = detection.evidence.pages.get(1)
        assert page is not None
        assert page.reading_order is not None
        assert page.reading_order.ordered_ids == ("el-left", "el-right")

    def test_an_applied_repair_is_not_a_probe(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        repair_headings(
            [HeadingInput(id="el-1", type="heading", hierarchy_level=3)],
            toolbox=structure_toolbox(),
        )
        xycut_order([_page(_COLUMNS)], toolbox=structure_toolbox())

        assert structure_repair.dry_runs() == [False, False]


class TestThePublishedBounds:
    """A large document takes several valid requests, never one refused one (RV-01)."""

    @staticmethod
    def _many_blocks(pages: int, per_page: int) -> tuple[str, ...]:
        return tuple(f"bloco {index} " + "x" * 40 for index in range(pages * per_page))

    def test_six_thousand_blocks_across_pages_take_several_valid_requests(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        # Two pages, 3,000 blocks each: 6,000 blocks in total, above the 5,000
        # cap the published ``join_tail`` validator applies across pages.
        huge = self._many_blocks(2, 3_000)
        inputs = LayoutRepairInputs(
            pages=(
                _page_input(1, texts=huge[:3_000]),
                _page_input(2, texts=huge[3_000:]),
            )
        )

        detection = layout_evidence(inputs, toolbox=structure_toolbox())

        assert detection.evidence is not None
        assert detection.observations == ()
        join_requests = structure_repair.operations("join_tail")
        assert len(join_requests) == 2  # split by the total-block cap
        for request in join_requests:
            total = sum(len(page["blocks"]) for page in request["pages"])
            assert total <= MAX_ITEMS
            assert serialized_bytes(request) <= MAX_PAYLOAD_BYTES
        # The detections still arrive: both pages are answered for both bytes-scoped
        # families, inside their own bounded requests.
        for operation in ("chunk_verse", "extract_line_numbers"):
            assert len(structure_repair.operations(operation)) == 2

    def test_a_page_above_the_cap_is_excluded_and_reported(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        oversized = self._many_blocks(1, MAX_ITEMS + 1)
        inputs = LayoutRepairInputs(
            pages=(
                _page_input(1, texts=oversized),
                _page_input(2, texts=("texto normal", "42")),
            )
        )

        detection = layout_evidence(inputs, toolbox=structure_toolbox())

        # The other page still gets its detections.
        assert detection.evidence is not None
        assert detection.evidence.pages.get(2) is not None
        assert detection.evidence.pages[2].tail_join is not None
        # The page the bounds cannot carry is reported, not swallowed.
        [observation] = detection.observations
        assert observation.kind == LAYOUT_DETECTION_BATCH_EXCLUDED_OBSERVATION_KIND
        assert observation.evidence["page_number"] == 1
        assert observation.evidence["items"] == MAX_ITEMS + 1
        assert observation.target_ids
        needs = detect_page_layout_needs(
            pages_by_number(
                [
                    build_element("p2-a", "paragraph", text="texto normal", reading_order=1),
                    build_element("p2-b", "paragraph", text="42", reading_order=2),
                ]
            ),
            page_sizes={2: (100.0, 100.0)},
            evidence=detection.evidence,
        )
        assert needs == []  # page 2's own blocks are the ones the detector sees

    def test_a_block_above_the_cap_is_reported_by_both_block_detections(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        """RV-07: a block the byte bound cannot carry loses its need visibly."""
        huge = "x" * (MAX_PAYLOAD_BYTES + 1)
        # The huge block is alone on its page, so only the block-scoped
        # detections have to drop it: the page-scoped ones need two blocks.
        inputs = LayoutRepairInputs(
            pages=(
                _page_input(1, texts=(huge,)),
                _page_input(2, texts=("outro bloco", "42")),
            )
        )

        detection = layout_evidence(inputs, toolbox=structure_toolbox())

        assert detection.evidence is not None
        [observation] = detection.observations
        assert observation.kind == LAYOUT_DETECTION_BATCH_EXCLUDED_OBSERVATION_KIND
        assert observation.target_ids == ["p1-b0"]
        assert observation.evidence["operations"] == [
            "chunk_verse",
            "extract_line_numbers",
        ]
        assert observation.evidence["payload_bytes"] > MAX_PAYLOAD_BYTES
        assert observation.evidence["limit"] == "bytes"
        assert "chunk_verse" in observation.message
        assert "extract_line_numbers" in observation.message
        # The observation is value-bounded: no block text reaches the manifest.
        assert huge[:64] not in json.dumps(observation.model_dump(mode="json"))
        # Both halves in one case: the oversized block is the only one excluded,
        # and the remaining blocks still reach the wire in each block-scoped
        # detection -- a regression that drops them once an exclusion exists
        # fails here instead of passing on an empty comprehension.
        sent = {
            operation: {
                block["id"]
                for request in structure_repair.operations(operation)
                for block in request.get("blocks", [])
            }
            for operation in ("chunk_verse", "extract_line_numbers")
        }
        assert sent == {
            "chunk_verse": {"p2-b0", "p2-b1"},
            "extract_line_numbers": {"p2-b0", "p2-b1"},
        }
        assert "p1-b0" not in sent["chunk_verse"] | sent["extract_line_numbers"]
        # And nothing oversized was sent: every block on the wire fits the cap.
        assert all(
            len(block["text"].encode("utf-8")) <= MAX_PAYLOAD_BYTES
            for request in structure_repair.requests
            for block in request.get("blocks", [])
        )

    def test_a_block_within_the_cap_is_not_reported(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        inputs = LayoutRepairInputs(
            pages=(_page_input(1, texts=("texto normal com versos", "42")),)
        )

        detection = layout_evidence(inputs, toolbox=structure_toolbox())

        assert detection.evidence is not None
        assert detection.observations == ()

    def test_a_handler_refuses_a_page_it_cannot_carry(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        body = build_element("body", "paragraph", text=_BODY, reading_order=1)
        page = PageBlocksInput(
            page_number=1,
            target_ids=("body",),
            blocks=tuple(
                BlockInput(f"b{index}", "paragraph", None, "x" * 40, None)
                for index in range(MAX_ITEMS + 1)
            ),
        )

        with pytest.raises(StructureRepairRequestTooLarge):
            join_tail([page], toolbox=structure_toolbox())
        assert structure_repair.requests == []
        assert body.id == "body"


class TestTheHeadingSequenceIsAtomic:
    """``repair_headings`` is document-global and is never split (RV-02)."""

    @staticmethod
    def _headings(count: int) -> list[HeadingInput]:
        headings: list[HeadingInput] = []
        for index in range(count):
            kind = "title" if index % 97 == 0 else "heading"
            headings.append(
                HeadingInput(
                    id=f"h{index}", type=kind, hierarchy_level=(index % 5) + 1
                )
            )
        return headings

    def test_a_sequence_under_the_cap_is_one_request_and_matches_the_baseline(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        from docstruct.sections import repair_heading_levels

        headings = self._headings(4_000)
        bounded = heading_requests(headings, dry_run=False)

        assert len(bounded.requests) == 1
        updates = repair_headings(headings, toolbox=structure_toolbox())

        baseline = repair_heading_levels([heading.hierarchy_level for heading in headings])
        assert [update.new_level for update in updates] == baseline
        # A title after the first heading is demoted, wherever it sits.
        assert updates[0].demote_title_to_heading is False
        assert any(update.demote_title_to_heading for update in updates[1:])
        assert len(structure_repair.operations("repair_headings")) == 1

    def test_a_sequence_above_the_cap_is_refused_instead_of_split(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        """The old packer split it, and every split reset the sequence."""
        headings = self._headings(MAX_ITEMS + 1)

        with pytest.raises(StructureRepairRequestTooLarge):
            repair_headings(headings, toolbox=structure_toolbox())
        assert structure_repair.requests == []

    def test_the_gap_detection_is_the_same_atomic_sequence_as_a_dry_run(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        from docstruct.sections import find_heading_gaps

        headings = self._headings(4_000)
        bounded = heading_gap_requests(headings)

        assert len(bounded.requests) == 1
        assert bounded.requests[0]["operation"] == "detect_heading_gaps"
        assert bounded.requests[0]["dry_run"] is True
        gaps = detect_heading_gaps(headings, toolbox=structure_toolbox())

        effective = [
            1 if heading.type == "title" else heading.hierarchy_level
            for heading in headings
        ]
        baseline = find_heading_gaps(effective)
        assert [gap.element_id for gap in gaps] == [
            headings[gap.index].id for gap in baseline
        ]
        assert [(gap.previous_level, gap.current_level) for gap in gaps] == [
            (gap.previous_level, gap.current_level) for gap in baseline
        ]

    def test_a_gap_sequence_above_the_cap_is_refused_instead_of_split(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        headings = self._headings(MAX_ITEMS + 1)

        with pytest.raises(StructureRepairRequestTooLarge):
            detect_heading_gaps(headings, toolbox=structure_toolbox())
        assert structure_repair.requests == []

    def test_the_handler_reports_the_refusal_with_its_existing_message(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        from acessilia_core.pipeline.handlers.text import (
            _handle_deterministic_heading_repair_method,
        )

        elements = [build_element("h0", "heading", text="A", reading_order=1)]
        manifest = build_manifest(
            elements,
            [
                build_obligation(
                    "repair-heading-hierarchy",
                    ["h0"],
                    ["deterministic-heading-repair"],
                )
            ],
        )
        element = manifest.elements[0]
        element.hierarchy_level = 4
        structure_repair.fail_with = ToolboxInvalidInput("the request was refused")

        result = _handle_deterministic_heading_repair_method(
            manifest, "o-1", config=_config()
        )

        assert result.success is False
        assert result.message == "No heading found for the obligation"
        assert element.hierarchy_level == 4


class TestTheCoreAdopts:
    """The capability computes; the Core applies, and refuses a stale answer."""

    def test_xycut_order_maps_the_permutation_back_to_the_elements(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        orders = xycut_order([_page(_COLUMNS)], toolbox=structure_toolbox())

        [order] = orders
        assert order.ordered_ids == ("el-left", "el-right")
        assert order.changed is True

    def test_the_tail_join_plan_is_atomic_per_page(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        structure_repair.fail_with = ToolboxProviderUnavailable("the batch was refused")
        pages = [
            PageBlocksInput(page_number=1, target_ids=("el-1",), blocks=_blocks(_BODY, "42")),
        ]

        with pytest.raises(ToolboxProviderUnavailable):
            join_tail(pages, toolbox=structure_toolbox())
        assert structure_repair.requests[-1]["pages"][0]["target_ids"] == ["el-1"]

    def test_a_join_plan_outside_its_declared_scope_is_refused(self) -> None:
        """The capability's own atomic validation, and the typed error it raises."""
        request = {
            "contract": CONTRACT,
            "operation": "join_tail",
            "dry_run": False,
            "position_mode": "none",
            "mode": "end",
            "max_len": 50,
            "k": 3,
            "bot": "keep",
            "pages": [
                {
                    "page_number": 1,
                    "target_ids": ["el-2"],
                    "blocks": [
                        {"id": "el-1", "type": "paragraph", "role": None, "text": _BODY, "bbox": None},
                        {"id": "el-2", "type": "paragraph", "role": None, "text": "42", "bbox": None},
                        {"id": "el-3", "type": "paragraph", "role": None, "text": "43", "bbox": None},
                    ],
                }
            ],
        }

        with pytest.raises(ToolboxInvalidInput):
            fake_structure_repair_envelope(request)

    def test_the_production_request_declares_the_whole_page(self) -> None:
        """RV-03: the adopted scope decision, pinned on the real request shape."""
        from acessilia_core.pipeline.handlers.text import _page_tailjoin_input

        body = build_element("body", "paragraph", text=_BODY, reading_order=1)
        head = build_element("head", "paragraph", text="Capitulo 1", reading_order=2)
        number = build_element("number", "paragraph", text="42", reading_order=3)
        manifest = build_manifest(
            [body, head, number],
            [build_obligation("join-tail-blocks", ["head", "number"], ["tailjoin"])],
        )

        request_page, by_id = _page_tailjoin_input(
            manifest, 1, wire_page_number=1
        )

        assert request_page is not None
        assert set(request_page.target_ids) == {"body", "head", "number"}
        assert set(by_id) == {"body", "head", "number"}

    def test_a_plan_naming_an_unknown_element_is_dropped(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        """RV-06: the stale-plan branch, injected instead of hoped for."""

        def stale(document: dict) -> None:
            plan = document["page_plans"][0]
            plan["survivor_id"] = "ghost"
            plan["removed_ids"] = ["ghost-too"]

        structure_repair.mutate = stale
        body = build_element("body", "paragraph", text=_BODY, reading_order=1)
        head = build_element("head", "paragraph", text="Capitulo 1", reading_order=2)
        number = build_element("number", "paragraph", text="42", reading_order=3)
        manifest = build_manifest(
            [body, head, number],
            [build_obligation("join-tail-blocks", ["head", "number"], ["tailjoin"])],
        )

        result = _handle_tailjoin_method(manifest, "o-1", config=_config())

        assert result.success is False
        assert result.message == "No tail block eligible for joining"
        assert [element.id for element in manifest.elements] == ["body", "head", "number"]
        assert head.text == "Capitulo 1"


class TestTheAnswerIsVerified:
    """A contract violation is never read as a legitimate empty answer (RV-05)."""

    @staticmethod
    def _answer_with(recorder: StructureRepairRecorder, mutate) -> None:
        recorder.mutate = mutate

    def test_a_probe_presented_as_applied_is_refused(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        self._answer_with(
            structure_repair, lambda document: document.update(dry_run=not document["dry_run"])
        )

        with pytest.raises(ToolboxProviderOutputInvalid):
            repair_headings(
                [HeadingInput(id="el-1", type="heading", hierarchy_level=1)],
                toolbox=structure_toolbox(),
            )

    def test_another_operation_is_refused(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        self._answer_with(
            structure_repair, lambda document: document.update(operation="chunk_verse")
        )

        with pytest.raises(ToolboxProviderOutputInvalid):
            repair_headings(
                [HeadingInput(id="el-1", type="heading", hierarchy_level=1)],
                toolbox=structure_toolbox(),
            )

    def test_a_missing_binding_is_refused(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        self._answer_with(structure_repair, lambda document: document.pop("binding"))

        with pytest.raises(ToolboxProviderOutputInvalid):
            extract_line_numbers(_blocks(_BODY), toolbox=structure_toolbox())

    def test_a_fingerprint_for_another_input_is_refused(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        self._answer_with(
            structure_repair,
            lambda document: document["results"][0].update(input_fingerprint="sha256:" + "0" * 64),
        )

        with pytest.raises(ToolboxProviderOutputInvalid):
            extract_line_numbers(_blocks(_BODY), toolbox=structure_toolbox())

    @pytest.mark.parametrize("drop", [True, False])
    def test_a_partial_or_extra_answer_is_refused(
        self, structure_repair: StructureRepairRecorder, drop: bool
    ) -> None:
        def mutate(document: dict) -> None:
            results = document["results"]
            if drop:
                results.pop()
            else:
                results.append({**results[0], "id": "el-ghost"})

        self._answer_with(structure_repair, mutate)

        with pytest.raises(ToolboxProviderOutputInvalid):
            extract_line_numbers(_blocks(_BODY, "42"), toolbox=structure_toolbox())

    def test_a_heading_gap_for_an_unsubmitted_id_is_refused(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        def _mutate(document: dict) -> None:
            document["heading_gaps"] = [
                {"element_id": "not-submitted", "previous_level": 1, "current_level": 3}
            ]

        structure_repair.mutate = _mutate
        headings = [HeadingInput(id="h0", type="title", hierarchy_level=1)]

        with pytest.raises(ToolboxProviderOutputInvalid):
            detect_heading_gaps(headings, toolbox=structure_toolbox())

    def test_duplicate_heading_gaps_are_refused(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        def _mutate(document: dict) -> None:
            document["heading_gaps"] = [
                {"element_id": "h1", "previous_level": 1, "current_level": 3},
                {"element_id": "h1", "previous_level": 1, "current_level": 3},
            ]

        structure_repair.mutate = _mutate
        headings = [
            HeadingInput(id="h0", type="title", hierarchy_level=1),
            HeadingInput(id="h1", type="heading", hierarchy_level=3),
        ]

        with pytest.raises(ToolboxProviderOutputInvalid):
            detect_heading_gaps(headings, toolbox=structure_toolbox())

    def test_a_verse_split_for_an_unknown_block_is_refused(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        self._answer_with(
            structure_repair,
            lambda document: document["splits"][0].update(id="el-ghost"),
        )

        record = "\n".join(f"Entry {index} {index}" for index in range(1, 45))
        with pytest.raises(ToolboxProviderOutputInvalid):
            chunk_verse(_blocks(record), toolbox=structure_toolbox())

    @pytest.mark.parametrize(
        "box", [None, [0.0, 0.0, 1.0], [0.0, 0.0, 1.0, "1"], [0.0, 0.0, 1.0, float("nan")]],
    )
    def test_a_verse_chunk_without_the_box_of_its_part_is_refused(self, box) -> None:
        """The block was sent with a box, so every chunk has its share of it (#1305)."""
        block = BlockInput(id="el-1", type="text", role=None, text="a\n\nb", bbox=(0.1, 0.1, 0.9, 0.5))
        fingerprint = block_fingerprint(block)
        chunks = [{"text": "a", "bbox": [0.1, 0.1, 0.9, 0.3]}, {"text": "b", "bbox": box}]
        document = {"splits": [{"id": "el-1", "input_fingerprint": fingerprint, "chunks": chunks}]}

        with pytest.raises(ToolboxProviderOutputInvalid, match="box of its part"):
            parse_chunk_verse(document, [block])

    def test_a_position_outside_the_enumeration_is_refused(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        self._answer_with(
            structure_repair,
            lambda document: document["page_plans"][0].update(position="middle"),
        )

        with pytest.raises(ToolboxProviderOutputInvalid):
            join_tail(
                [PageBlocksInput(page_number=1, target_ids=("el-1",), blocks=_blocks(_BODY, "42"))],
                toolbox=structure_toolbox(),
            )

    def test_a_reading_order_that_is_not_a_permutation_is_refused(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        self._answer_with(
            structure_repair,
            lambda document: document["page_orders"][0].update(ordered_ids=["el-right"]),
        )

        with pytest.raises(ToolboxProviderOutputInvalid):
            xycut_order([_page(_COLUMNS)], toolbox=structure_toolbox())


class TestTheHandlersFailClosed:
    """No local fallback: a declined capability is the method's no-change result."""

    def test_a_refusal_is_no_evidence_for_detection(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        structure_repair.fail_with = ToolboxProviderUnavailable("no Toolbox reached")
        elements = [
            _boxed(build_element("el-right", "paragraph", text="R", reading_order=1), _COLUMNS[0][1]),
            _boxed(build_element("el-left", "paragraph", text="L", reading_order=2), _COLUMNS[1][1]),
        ]

        detection = layout_evidence(
            layout_repair_inputs(pages_by_number(elements), page_sizes={1: (100.0, 100.0)}),
            toolbox=structure_toolbox(),
        )

        assert detection.evidence is None
        assert detection.observations == ()
        assert (
            detect_page_layout_needs(
                pages_by_number(elements),
                page_sizes={1: (100.0, 100.0)},
                evidence=detection.evidence,
            )
            == []
        )

    def test_one_refused_family_does_not_silence_the_other_three(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        """Degradation is per detection: the three that answered still reach the plan."""
        structure_repair.fail_operations["xycut_order"] = ToolboxProviderUnavailable(
            "xycut is down"
        )
        elements = _column_elements()

        detection = layout_evidence(
            layout_repair_inputs(
                pages_by_number(elements), page_sizes={1: (100.0, 100.0)}
            ),
            toolbox=structure_toolbox(),
        )

        assert detection.evidence is not None
        page = detection.evidence.pages.get(1)
        assert page is not None
        assert page.reading_order is None  # the refused family lost its evidence
        assert page.tail_join is not None  # the others kept theirs
        assert "xycut_order" in {
            request["operation"] for request in structure_repair.requests
        }

    def test_a_refusal_is_the_methods_no_change_result(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        structure_repair.fail_with = ToolboxProviderUnavailable("no Toolbox reached")
        element = build_element("el-1", "paragraph", text=_BODY)
        manifest = build_manifest(
            [element],
            [build_obligation("chunk-verse", ["el-1"], ["verse-chunker"])],
        )

        from acessilia_core.pipeline.handlers.text import _handle_chunk_verse_method

        result = _handle_chunk_verse_method(manifest, "o-1", config=_config())

        assert result.success is False
        assert result.message == "No verse block eligible for splitting"
        assert [item.id for item in manifest.elements] == ["el-1"]

    def test_authority_and_cancellation_abort_the_run(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        for error in (ToolboxAuthorityMismatch("mismatch"), ToolboxOperationCancelled("cancelled")):
            structure_repair.fail_with = error
            with pytest.raises(type(error)):
                call_operation(lambda: chunk_verse(_blocks(_BODY), toolbox=structure_toolbox()))

    def test_an_ordinary_refusal_becomes_no_answer(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        structure_repair.fail_with = ToolboxProviderUnavailable("no Toolbox reached")

        assert (
            call_operation(lambda: chunk_verse(_blocks(_BODY), toolbox=structure_toolbox()))
            is None
        )


class TestTheParsedAnswers:
    """The parsers keep the page and the counts the detectors project."""

    def test_the_parsed_plan_keeps_the_page_and_counts(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        page = PageBlocksInput(
            page_number=7,
            target_ids=("el-1", "el-2", "el-3"),
            blocks=(
                BlockInput("el-1", "paragraph", None, _BODY, None),
                BlockInput("el-2", "paragraph", None, "Capitulo 1", None),
                BlockInput("el-3", "paragraph", None, "42", None),
            ),
        )
        document = verified_document(
            fake_structure_repair_envelope(
                {
                    "contract": CONTRACT,
                    "operation": "join_tail",
                    "dry_run": True,
                    "position_mode": "none",
                    "mode": "end",
                    "max_len": 50,
                    "k": 3,
                    "bot": "keep",
                    "pages": [
                        {
                            "page_number": 7,
                            "target_ids": list(page.target_ids),
                            "blocks": [
                                {
                                    "id": block.id,
                                    "type": block.type,
                                    "role": block.role,
                                    "text": block.text,
                                    "bbox": None,
                                }
                                for block in page.blocks
                            ],
                        }
                    ],
                }
            ),
            "join_tail",
        )

        [plan] = parse_join_tail(document, [page])

        assert plan.page_number == 7
        assert plan.survivor_id == "el-2"
        assert plan.removed_ids == ("el-3",)
        assert (plan.before_count, plan.after_count) == (3, 2)

    def test_the_positional_inputs_keep_the_current_reading_order(self) -> None:
        first = _boxed(build_element("el-1", "paragraph", text="A", reading_order=2), _COLUMNS[0][1])
        second = _boxed(build_element("el-2", "paragraph", text="B", reading_order=1), _COLUMNS[1][1])

        inputs = layout_repair_inputs(
            pages_by_number([first, second]), page_sizes={1: (100.0, 100.0)}
        )

        [page] = inputs.pages
        assert [item.id for item in page.positioned] == ["el-2", "el-1"]


class TestTheBuilderWiring:
    """The builder asks for the evidence and the detectors project it."""

    def test_a_manifest_with_columns_gets_a_reading_order_need(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        elements = _column_elements()

        detection = document_layout_evidence(
            build_manifest(elements, []),
            page_sizes={1: (100.0, 100.0)},
            toolbox=structure_toolbox(),
        )

        assert detection.evidence is not None
        [need] = detect_page_layout_needs(
            pages_by_number(elements),
            page_sizes={1: (100.0, 100.0)},
            evidence=detection.evidence,
        )
        assert need.kind == "refine-reading-order"
        assert need.evidence["order_after"] == ["el-left", "el-right"]

    def test_without_a_toolbox_there_is_no_evidence(self) -> None:
        elements = [_boxed(build_element("el-1", "paragraph", text="A", reading_order=1), _COLUMNS[0][1])]

        detection = document_layout_evidence(
            build_manifest(elements, []), page_sizes={1: (100.0, 100.0)}, toolbox=None
        )

        assert detection.evidence is None
        assert detection.observations == ()

    def test_during_automatic_recovery_the_detection_is_skipped_and_marked(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        """RV-01/RV-02 (#1142 correction): a configured Toolbox is still never called during recovery.

        Unlike the no-``toolbox`` case above, a Toolbox is configured here, so
        an unmarked ``LayoutDetection(evidence=None)`` would be
        indistinguishable from a real negative result. The observation is
        what lets ``payload._is_payload_cacheable`` keep the rebuilt payload
        out of the cache.
        """
        elements = _column_elements()

        with automatic_recovery():
            detection = document_layout_evidence(
                build_manifest(elements, []),
                page_sizes={1: (100.0, 100.0)},
                toolbox=structure_toolbox(),
            )

        assert detection.evidence is None
        assert [observation.kind for observation in detection.observations] == [
            LAYOUT_DETECTION_RECOVERY_SKIPPED_OBSERVATION_KIND
        ]
        assert structure_repair.requests == []

    def test_a_recovery_with_a_permission_detects_as_an_ordinary_run(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        def detect():
            return document_layout_evidence(
                build_manifest(_column_elements(), []),
                page_sizes={1: (100.0, 100.0)},
                toolbox=structure_toolbox(),
            )

        expected = detect()
        requests = len(structure_repair.requests)
        with automatic_recovery():
            grant_recovery(SimpleNamespace(may_send=lambda *_call: True))
            recovered = detect()
        assert recovered == expected and recovered.evidence is not None
        assert requests and len(structure_repair.requests) == 2 * requests


def test_execute_requests_verifies_the_binding(
    structure_repair: StructureRepairRecorder,
) -> None:
    """A batch without ``binding.versions`` is a contract violation, not an answer."""
    structure_repair.mutate = lambda document: document["binding"].update(versions={})

    with pytest.raises(ToolboxProviderOutputInvalid):
        execute_requests(
            structure_toolbox(),
            [{"contract": CONTRACT, "operation": "xycut_order", "dry_run": True, "pages": []}],
            operation="xycut_order",
            dry_run=True,
            parse=lambda document, request: document,
        )
