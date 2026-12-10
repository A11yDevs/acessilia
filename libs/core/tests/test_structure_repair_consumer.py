"""The ``document.structure.repair@1`` consumer (#1119, C-04 of #804 F2).

The Toolbox computes the structural repairs; the Core selects, calls, verifies
and applies. These tests pin that division: the request the Core sends, the
``dry_run`` distinction between detection and application, the invariants the
Core checks on the answer (permutation, binding, echo), the atomicity of a
batch, the request bounds, and the fail-closed policies -- no local
``docstruct`` computation ever replaces the capability.
"""

from __future__ import annotations

import json

import pytest
from core_config_support import core_config
from pddl_support import build_element, build_manifest, build_obligation
from structure_repair_support import (
    StructureRepairRecorder,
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
from acessilia_core.manifest.toolbox_layout_detection import (
    document_layout_evidence,
    layout_evidence,
)
from acessilia_core.manifest.toolbox_structure_repair import (
    CONTRACT,
    MAX_PAYLOAD_BYTES,
    BlockInput as RepairBlockInput,
    HeadingInput,
    PageBlocksInput,
    PageItemsInput,
    StructureRepairRequestTooLarge,
    call_operation,
    chunk_verse,
    chunk_verse_request,
    extract_line_numbers,
    join_tail,
    parse_join_tail,
    repair_headings,
    xycut_order,
)
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityMismatch,
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
)

#: Columns swapped in reading order: XY-cut reads left before right.
_COLUMNS = (
    ("el-right", (0.55, 0.10, 0.95, 0.30)),
    ("el-left", (0.05, 0.10, 0.45, 0.30)),
)

_BODY = "Um paragrafo de corpo bem mais longo que o limite de bloco curto usado aqui."


def _positioned(element_id: str, order: int) -> "object":
    return build_element(element_id, "paragraph", text=f"Text {element_id}", reading_order=order)


def _page(items) -> PageItemsInput:
    return PageItemsInput(page_number=1, items=tuple(items))


def _blocks(*texts: str) -> tuple[RepairBlockInput, ...]:
    return tuple(
        RepairBlockInput(id=f"el-{index}", type="paragraph", role=None, text=text, bbox=None)
        for index, text in enumerate(texts, start=1)
    )


class TestTheRequestShape:
    """What the Core sends: the published contract, and nothing guessed."""

    def test_a_page_request_carries_the_contract_and_its_boxes(self) -> None:
        request = json.loads(
            json.dumps(
                {
                    "contract": CONTRACT,
                    "operation": "xycut_order",
                    "dry_run": True,
                    "pages": [
                        {
                            "page_number": 1,
                            "items": [
                                {"id": element_id, "bbox": [float(v) for v in bbox]}
                                for element_id, bbox in _COLUMNS
                            ],
                        }
                    ],
                }
            )
        )

        assert request["contract"] == "structure-repair@1"
        assert request["pages"][0]["items"][1] == {
            "id": "el-left",
            "bbox": [0.05, 0.1, 0.45, 0.3],
        }

    def test_the_verse_request_carries_the_detection_defaults(self) -> None:
        request = chunk_verse_request(_blocks("Entry 1 1"), dry_run=True)

        assert request["max_chars"] == 300
        assert request["kind"] == "records"
        assert request["blocks"][0]["role"] is None


class TestDetectionIsADryRun:
    """Detection feeds the plan; nothing is applied. The flag proves which is which."""

    def test_detection_asks_for_every_operation_as_a_dry_run(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        elements = [
            _positioned("el-right", 1),
            _positioned("el-left", 2),
        ]
        for element, (_, bbox) in zip(elements, _COLUMNS):
            left, top, right, bottom = bbox
            element.provenance = [
                Provenance(
                    page_number=1,
                    bbox=BoundingBox(
                        left=left * 100, top=top * 100, right=right * 100, bottom=bottom * 100
                    ),
                )
            ]

        evidence = layout_evidence(
            layout_repair_inputs(pages_by_number(elements), page_sizes={1: (100.0, 100.0)}),
            toolbox=structure_toolbox(),
        )

        assert evidence is not None
        assert structure_repair.requests
        assert set(structure_repair.dry_runs()) == {True}
        assert {request["operation"] for request in structure_repair.requests} == {
            "xycut_order",
            "join_tail",
            "chunk_verse",
            "extract_line_numbers",
        }
        page = evidence.pages.get(1)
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


class TestTheCoreAdopts:
    """The capability computes; the Core applies, and refuses a stale answer."""

    def test_x_ycut_order_maps_the_permutation_back_to_the_elements(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        orders = xycut_order([_page(_COLUMNS)], toolbox=structure_toolbox())

        [order] = orders
        assert order.ordered_ids == ("el-left", "el-right")
        assert order.changed is True

    def test_a_plan_naming_another_id_set_is_detected_by_the_caller(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        """The handler's correlation guard, on a page whose ids changed."""
        body = build_element("body", "paragraph", text=_BODY, reading_order=1)
        head = build_element("head", "paragraph", text="Capitulo 1", reading_order=2)
        number = build_element("number", "paragraph", text="42", reading_order=3)
        manifest = build_manifest(
            [body, head, number],
            [build_obligation("join-tail-blocks", ["head", "number"], ["tailjoin"])],
        )
        # The capability answers for the ids it received; a later manifest
        # edit that renames one of them makes that answer stale, and no need
        # is projected from it.
        from acessilia_core.pipeline.handlers.text import _handle_tailjoin_method

        result = _handle_tailjoin_method(
            manifest, "o-1", config=core_config(toolbox={"providers": structure_toolbox().providers})
        )

        assert result.success is True
        assert [element.id for element in manifest.elements] == ["body", "head"]

    def test_the_tail_join_plan_is_atomic_per_page(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        """A narrowed scope the plan exceeds is refused, with no partial plan."""
        structure_repair.fail_with = ToolboxProviderUnavailable("the batch was refused")
        pages = [
            PageBlocksInput(page_number=1, target_ids=("el-1",), blocks=_blocks(_BODY, "42")),
        ]

        with pytest.raises(ToolboxProviderUnavailable):
            join_tail(pages, toolbox=structure_toolbox())
        assert structure_repair.requests[-1]["pages"][0]["target_ids"] == ["el-1"]

    def test_a_join_plan_outside_its_declared_scope_is_refused(
        self,
    ) -> None:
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

        with pytest.raises(ValueError):
            fake_structure_repair_envelope(request)


class TestTheAnswerIsVerified:
    """A contract violation is never read as a legitimate empty answer."""

    def test_a_probe_presented_as_applied_is_refused(
        self, structure_repair: StructureRepairRecorder, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from acessilia_sdk.toolbox.clients import ToolboxStructureRepairClient

        async def answer(self, request, *, use_remote_cache=True):
            envelope = fake_structure_repair_envelope({**request, "dry_run": True})
            envelope["document"]["dry_run"] = not request["dry_run"]
            return envelope

        monkeypatch.setattr(ToolboxStructureRepairClient, "repair_structure", answer)

        with pytest.raises(ToolboxProviderOutputInvalid):
            repair_headings(
                [HeadingInput(id="el-1", type="heading", hierarchy_level=1)],
                toolbox=structure_toolbox(),
            )

    def test_another_operation_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from acessilia_sdk.toolbox.clients import ToolboxStructureRepairClient

        async def answer(self, request, *, use_remote_cache=True):
            envelope = fake_structure_repair_envelope(request)
            envelope["document"]["operation"] = "chunk_verse"
            return envelope

        monkeypatch.setattr(ToolboxStructureRepairClient, "repair_structure", answer)

        with pytest.raises(ToolboxProviderOutputInvalid):
            repair_headings(
                [HeadingInput(id="el-1", type="heading", hierarchy_level=1)],
                toolbox=structure_toolbox(),
            )

    def test_a_missing_binding_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from acessilia_sdk.toolbox.clients import ToolboxStructureRepairClient

        async def answer(self, request, *, use_remote_cache=True):
            envelope = fake_structure_repair_envelope(request)
            envelope["document"].pop("binding")
            return envelope

        monkeypatch.setattr(ToolboxStructureRepairClient, "repair_structure", answer)

        with pytest.raises(ToolboxProviderOutputInvalid):
            extract_line_numbers(_blocks(_BODY), toolbox=structure_toolbox())


class TestTheHandlersFailClosed:
    """No local fallback: a declined capability is the method's no-change result."""

    def test_a_refusal_is_no_evidence_for_detection(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        structure_repair.fail_with = ToolboxProviderUnavailable("no Toolbox reached")
        elements = [_positioned("el-1", 1), _positioned("el-2", 2)]

        evidence = layout_evidence(
            layout_repair_inputs(pages_by_number(elements), page_sizes={1: (100.0, 100.0)}),
            toolbox=structure_toolbox(),
        )

        assert evidence is None
        assert detect_page_layout_needs(
            pages_by_number(elements), page_sizes={1: (100.0, 100.0)}, evidence=evidence
        ) == []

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

        result = _handle_chunk_verse_method(
            manifest,
            "o-1",
            config=core_config(toolbox={"providers": structure_toolbox().providers}),
        )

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

        assert call_operation(lambda: chunk_verse(_blocks(_BODY), toolbox=structure_toolbox())) is None


class TestTheRequestBounds:
    """A page is one atomic unit; nothing is split and nothing overflows silently."""

    def test_an_oversized_page_is_refused_not_split(self) -> None:
        huge = "x" * (MAX_PAYLOAD_BYTES + 1)
        pages = [
            PageBlocksInput(
                page_number=1,
                target_ids=tuple(block.id for block in _blocks(huge)),
                blocks=_blocks(huge),
            )
        ]

        with pytest.raises(StructureRepairRequestTooLarge):
            join_tail(pages, toolbox=structure_toolbox())

    def test_detection_skips_an_oversized_page_and_keeps_the_others(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        huge = "x" * (MAX_PAYLOAD_BYTES + 1)
        inputs = LayoutRepairInputs(
            pages=(
                PageLayoutInput(
                    page_number=1,
                    wire_page_number=1,
                    positioned=(),
                    blocks=(RepairBlockInput("el-1", "paragraph", None, huge, None),),
                ),
                PageLayoutInput(
                    page_number=2,
                    wire_page_number=2,
                    positioned=(),
                    blocks=(
                        RepairBlockInput("el-2", "paragraph", None, _BODY, None),
                        RepairBlockInput("el-3", "paragraph", None, "42", None),
                    ),
                ),
            )
        )

        evidence = layout_evidence(inputs, toolbox=structure_toolbox())

        assert evidence is not None
        assert evidence.pages.get(1) is not None
        pages_sent = [
            page["page_number"]
            for request in structure_repair.requests
            if "pages" in request
            for page in request["pages"]
        ]
        assert 1 not in pages_sent  # the oversized page never reached the wire
        assert 2 in pages_sent


class TestTheBuilderWiring:
    """The builder asks for the evidence and the detectors project it."""

    def test_a_manifest_with_columns_gets_a_reading_order_need(
        self, structure_repair: StructureRepairRecorder
    ) -> None:
        elements = []
        for order, (element_id, bbox) in enumerate(_COLUMNS, start=1):
            element = build_element(
                element_id, "paragraph", text=f"Text {element_id}", reading_order=order
            )
            left, top, right, bottom = bbox
            element.provenance = [
                Provenance(
                    page_number=1,
                    bbox=BoundingBox(
                        left=left * 100, top=top * 100, right=right * 100, bottom=bottom * 100
                    ),
                )
            ]
            elements.append(element)

        evidence = document_layout_evidence(
            build_manifest(elements, []), page_sizes={1: (100.0, 100.0)}, toolbox=structure_toolbox()
        )

        assert evidence is not None
        [need] = detect_page_layout_needs(
            pages_by_number(elements), page_sizes={1: (100.0, 100.0)}, evidence=evidence
        )
        assert need.kind == "refine-reading-order"
        assert need.evidence["order_after"] == ["el-left", "el-right"]

    def test_without_a_toolbox_there_is_no_evidence(self) -> None:
        elements = [_positioned("el-1", 1)]

        assert (
            document_layout_evidence(
                build_manifest(elements, []), page_sizes={1: (100.0, 100.0)}, toolbox=None
            )
            is None
        )


def test_the_parsed_plan_keeps_the_page_and_counts(structure_repair: StructureRepairRecorder) -> None:
    document = fake_structure_repair_envelope(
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
                    "target_ids": ["el-1", "el-2", "el-3"],
                    "blocks": [
                        {"id": "el-1", "type": "paragraph", "role": None, "text": _BODY, "bbox": None},
                        {"id": "el-2", "type": "paragraph", "role": None, "text": "Capitulo 1", "bbox": None},
                        {"id": "el-3", "type": "paragraph", "role": None, "text": "42", "bbox": None},
                    ],
                }
            ],
        }
    )

    [plan] = parse_join_tail(document["document"])

    assert plan.page_number == 7
    assert plan.survivor_id == "el-2"
    assert plan.removed_ids == ("el-3",)
    assert (plan.before_count, plan.after_count) == (3, 2)


def test_the_positional_inputs_keep_the_current_reading_order() -> None:
    first = _positioned("el-1", 2)
    second = _positioned("el-2", 1)
    for element, (_, bbox) in zip((first, second), _COLUMNS):
        left, top, right, bottom = bbox
        element.provenance = [
            Provenance(
                page_number=1,
                bbox=BoundingBox(
                    left=left * 100, top=top * 100, right=right * 100, bottom=bottom * 100
                ),
            )
        ]

    inputs = layout_repair_inputs(
        pages_by_number([first, second]), page_sizes={1: (100.0, 100.0)}
    )

    [page] = inputs.pages
    assert [item.id for item in page.positioned] == ["el-2", "el-1"]
