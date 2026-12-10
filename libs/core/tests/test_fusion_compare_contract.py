"""The ``fusion-compare@1`` projection and answer verification (#1130, C-05).

The Core sends a strict projection of the manifest and of the recorded
extraction, and applies nothing it has not verified: the envelope, the
operation, the strategy, the binding's digest and versions, and then the ids,
indices, permutations and anchors of the answer. These tests pin the wire, not
the four operations (``test_fusion_compare_consumer.py`` covers them).
"""

from __future__ import annotations

import pytest
from fusion_compare_support import fake_fusion_compare
from pddl_support import build_element, build_manifest

from acessilia_core.hashing import canonical_json
from acessilia_core.manifest.models import BoundingBox, PageDescriptor, Provenance
from acessilia_core.pipeline.fusion_compare_answers import (
    parse_judge,
    parse_rescue,
    parse_skeleton,
    parse_tables,
    verified_binding,
    verified_document,
)
from acessilia_core.pipeline.fusion_compare_wire import (
    COMPOSITION,
    CONTRACT,
    STRATEGY,
    CompareRequestTooLarge,
    build_request,
    element_payload,
    manifest_page_size,
    page_input,
    page_size,
    pages_digest,
    raw_element_payload,
    recorded_page_size,
    request_bytes,
    table_ast_payload,
    unique_ids,
)
from acessilia_core.pipeline.toolbox_fusion_compare import batches_for, compare_context
from acessilia_sdk.toolbox.errors import ToolboxProviderOutputInvalid


def _element(**overrides):
    element = build_element("e-1", "paragraph", text="The body text.")
    element.page_number = 1
    element.provenance = [
        Provenance(
            page_number=1,
            bbox=BoundingBox(
                left=72.0, top=60.0, right=540.0, bottom=110.0, coord_origin="TOPLEFT"
            ),
        )
    ]
    return element.model_copy(update=overrides)


# ── The element projection ───────────────────────────────────────────────────


def test_the_projection_carries_only_the_contracted_fields() -> None:
    element = _element(
        metadata={"table_ast": {"body": []}, "table_source": "mineru", "inline_math": []}
    )

    projected = element_payload(element, page_number=1)

    assert set(projected) == {"id", "type", "text", "parent_id", "bbox", "table_ast"}
    assert projected["id"] == "e-1"
    assert projected["bbox"] == {
        "left": 72.0,
        "top": 60.0,
        "right": 540.0,
        "bottom": 110.0,
        "coord_origin": "TOPLEFT",
    }
    # The reading order is the array order, and the page is the one the element
    # belongs to: neither travels, nor does any metadata.
    assert "reading_order" not in projected
    assert "page_number" not in projected
    assert "metadata" not in projected


def test_a_box_from_another_page_is_not_sent() -> None:
    element = _element()
    element.provenance[0].page_number = 2

    assert element_payload(element, page_number=1)["bbox"] is None


def test_an_element_without_provenance_box_sends_no_box() -> None:
    element = _element(provenance=[Provenance(page_number=1)])

    assert element_payload(element, page_number=1)["bbox"] is None


def test_the_table_ast_is_sent_only_for_a_table_and_only_in_the_published_form() -> None:
    table_ast = {
        "caption": "  Results  ",
        "body": [{"cells": [{"text": " A ", "colspan": 2, "rowspan": True}]}],
        "metadata": {"source": "docling"},
    }
    table = _element(type="table", metadata={"table_ast": table_ast})

    projected = element_payload(table, page_number=1)["table_ast"]

    assert projected == {
        "caption": "Results",
        "body": [{"cells": [{"text": "A", "colspan": 2}]}],
    }
    assert table_ast_payload(table_ast) == projected
    # A table without a body is not a table the capability can rank.
    assert table_ast_payload({"header": [{"cells": [{"text": "A"}]}]}) is None
    # And an AST outside a table is refused by the contract, so it never travels.
    text = _element(metadata={"table_ast": table_ast})
    assert element_payload(text, page_number=1)["table_ast"] is None


def test_an_unknown_element_type_travels_as_unknown() -> None:
    raw = {"id": "b-1", "type": "text", "text": "Body", "page_number": 1}

    assert raw_element_payload(raw, page_number=1)["type"] == "unknown"


def test_a_recorded_block_projects_its_own_provenance_and_page_size() -> None:
    raw = {
        "id": "u-1",
        "type": "paragraph",
        "text": "Body",
        "page_number": 1,
        "provenance": [
            {
                "page_number": 1,
                "bbox": {
                    "left": 10.0,
                    "top": 700.0,
                    "right": 300.0,
                    "bottom": 680.0,
                    "coord_origin": "BOTTOMLEFT",
                },
            }
        ],
    }

    projected = raw_element_payload(raw, page_number=1)

    assert projected["bbox"]["coord_origin"] == "BOTTOMLEFT"
    assert projected["table_ast"] is None


# ── Sizes ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [
        (600.0, 800.0, {"width": 600.0, "height": 800.0}),
        (None, 800.0, None),
        (600.0, None, None),
        (0.0, 800.0, None),
        (-1.0, 800.0, None),
    ],
)
def test_a_page_size_needs_both_positive_sides(width, height, expected) -> None:
    assert page_size(width, height) == expected


def test_the_page_sizes_come_from_the_side_that_carries_the_elements() -> None:
    manifest = build_manifest([_element()], [])
    manifest.pages = [PageDescriptor(page_number=1, width=600.0, height=800.0)]

    assert manifest_page_size(manifest, 1) == {"width": 600.0, "height": 800.0}
    assert manifest_page_size(manifest, 2) is None
    assert recorded_page_size({1: (595.0, 842.0)}, 1) == {"width": 595.0, "height": 842.0}
    assert recorded_page_size({}, 1) is None


# ── Requests ─────────────────────────────────────────────────────────────────


def test_the_digest_is_the_one_the_capability_recomputes() -> None:
    pages = [
        page_input(
            1,
            primary=[element_payload(_element(), page_number=1)],
            secondary=[],
            primary_size={"width": 600.0, "height": 800.0},
        ).payload
    ]

    digest = pages_digest(pages)

    assert digest.startswith("sha256:")
    assert digest == "sha256:" + __import__("hashlib").sha256(
        canonical_json(pages).encode("utf-8")
    ).hexdigest()


def test_a_request_is_one_operation_of_the_published_contract() -> None:
    page = page_input(1, primary=[element_payload(_element(), page_number=1)], secondary=[])
    context = compare_context(
        build_manifest([_element()], []), primary_provider="docling", secondary_provider="mineru"
    )

    request = build_request("skeleton_order", context.payload(), [page.payload])

    assert request["contract"] == CONTRACT
    assert request["strategy"] == STRATEGY
    assert request["operation"] == "skeleton_order"
    assert request["context"]["input_digest"] == pages_digest([page.payload])
    assert request_bytes(request) > 0


def test_two_pages_of_one_request_keep_their_order_and_their_ids() -> None:
    first = page_input(2, primary=[element_payload(_element(), page_number=2)])
    second = page_input(1, primary=[element_payload(_element(id="e-2"), page_number=1)])

    unique = unique_ids([first, second])

    assert [page.page_number for page in unique] == [2, 1]
    assert unique[0].primary_ids == ("e-1",)
    assert unique[1].primary_ids == ("e-2",)


def test_a_secondary_block_without_a_usable_id_is_named_after_its_position() -> None:
    page = page_input(
        1,
        primary=[element_payload(_element(), page_number=1)],
        secondary=[
            raw_element_payload({"type": "paragraph", "text": "a"}, page_number=1),
            raw_element_payload({"type": "paragraph", "text": "b"}, page_number=1),
        ],
    )

    unique = unique_ids([page])

    assert unique[0].secondary_ids == ("secondary-p1-1", "secondary-p1-2")


def test_an_element_id_the_contract_cannot_carry_is_refused() -> None:
    page = page_input(1, primary=[element_payload(_element(id="x" * 300), page_number=1)])

    with pytest.raises(ValueError, match="1 to 256 characters"):
        unique_ids([page])


def test_a_single_page_outside_the_element_bound_is_refused_not_split() -> None:
    page = page_input(
        1,
        primary=[element_payload(_element(id=f"e-{index}"), page_number=1) for index in range(2001)],
    )
    context = compare_context(
        build_manifest([_element()], []), primary_provider="docling", secondary_provider="mineru"
    )

    with pytest.raises(CompareRequestTooLarge, match="2001 primary elements"):
        batches_for([page], operation="skeleton_order", context=context)


def test_pages_are_batched_whole_and_in_order() -> None:
    # 2,000 pages with two primary elements each exceed the 2,000-element bound
    # of one request, so they are split at page boundaries, never inside one.
    pages = [
        page_input(
            index,
            primary=[
                element_payload(_element(id=f"p{index}-1"), page_number=index),
                element_payload(_element(id=f"p{index}-2"), page_number=index),
            ],
        )
        for index in range(1, 2001)
    ]
    context = compare_context(
        build_manifest([_element()], []), primary_provider="docling", secondary_provider="mineru"
    )

    batches = batches_for(pages, operation="skeleton_order", context=context)

    assert [len(batch) for batch in batches] == [1000, 1000]
    assert [page.page_number for batch in batches for page in batch] == list(
        range(1, 2001)
    )


# ── Answers ──────────────────────────────────────────────────────────────────


def _request_and_answer(operation: str = "skeleton_order") -> tuple[dict, dict]:
    page = page_input(
        1,
        primary=[element_payload(_element(), page_number=1)],
        secondary=[raw_element_payload({"type": "paragraph", "text": "x"}, page_number=1)],
        primary_size={"width": 600.0, "height": 800.0},
    )
    context = compare_context(
        build_manifest([_element()], []), primary_provider="docling", secondary_provider="mineru"
    )
    request = build_request(operation, context.payload(), [page.payload])
    return request, fake_fusion_compare(request)


def test_a_verified_answer_echoes_the_request_and_its_versions() -> None:
    request, document = _request_and_answer()

    assert verified_document({"document": document}, "skeleton_order") is document
    binding = verified_binding(document, request)

    assert binding.input_digest == request["context"]["input_digest"]
    assert binding.versions["composition"] == COMPOSITION
    assert set(binding.versions) == {"composition", "docstruct", "provider", "strategy"}


@pytest.mark.parametrize("field", ["contract", "operation", "strategy"])
def test_an_answer_to_another_contract_or_operation_is_refused(field) -> None:
    _, document = _request_and_answer()
    document[field] = "something-else"

    with pytest.raises(ToolboxProviderOutputInvalid):
        verified_document({"document": document}, "skeleton_order")


def test_an_answer_without_a_document_is_refused() -> None:
    with pytest.raises(ToolboxProviderOutputInvalid, match="without a document"):
        verified_document({}, "skeleton_order")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda document: document["binding"].update(input_digest="sha256:" + "0" * 64),
        lambda document: document["binding"]["versions"].pop("strategy"),
        lambda document: document["binding"].pop("request_fingerprint"),
        lambda document: document["binding"]["versions"].update(composition="other/1.0.0"),
        lambda document: document.pop("binding"),
    ],
    ids=["digest", "version-missing", "fingerprint", "composition", "binding"],
)
def test_an_answer_with_another_binding_is_refused(mutate) -> None:
    request, document = _request_and_answer()
    mutate(document)

    with pytest.raises(ToolboxProviderOutputInvalid):
        verified_binding(document, request)


def _submitted(*elements):
    return [
        page_input(
            index,
            primary=[element_payload(element, page_number=index)],
            secondary=[],
        )
        for index, element in enumerate(elements, start=1)
    ]


def test_a_skeleton_order_that_is_not_a_permutation_is_refused() -> None:
    pages = _submitted(_element(id="a"), _element(id="b"))
    document = {
        "pages": [
            {
                "page_number": 1,
                "status": "reordered",
                "ordered_ids": ["a", "c"],
                "matched_count": 2,
                "match_ratio": 1.0,
            }
        ]
    }

    with pytest.raises(ToolboxProviderOutputInvalid, match="permutation"):
        parse_skeleton(document, pages[:1])


def test_a_page_the_answer_omits_is_refused() -> None:
    pages = _submitted(_element(id="a"), _element(id="b"))
    document = {
        "pages": [
            {
                "page_number": 1,
                "status": "confirmed",
                "ordered_ids": ["a"],
                "matched_count": 1,
                "match_ratio": 1.0,
            }
        ]
    }

    with pytest.raises(ToolboxProviderOutputInvalid, match="not the submitted"):
        parse_skeleton(document, pages)


def test_a_changed_order_reported_as_confirmed_is_refused() -> None:
    pages = _submitted(_element(id="a"))
    document = {
        "pages": [
            {
                "page_number": 1,
                "status": "confirmed",
                "ordered_ids": ["b"],
                "matched_count": 1,
                "match_ratio": 1.0,
            }
        ]
    }

    with pytest.raises(ToolboxProviderOutputInvalid, match="permutation"):
        parse_skeleton(document, pages)


def test_a_rescue_insertion_must_resolve_on_its_page() -> None:
    pages = [
        page_input(
            1,
            primary=[element_payload(_element(id="p-1"), page_number=1)],
            secondary=[raw_element_payload({"id": "d-1", "type": "paragraph", "text": "x"}, page_number=1)],
        )
    ]
    document = {
        "pages": [
            {
                "page_number": 1,
                "insertions": [
                    {
                        "after_primary_id": "p-9",
                        "secondary_source_index": 0,
                        "source_element_id": "d-1",
                    }
                ],
            }
        ]
    }

    with pytest.raises(ToolboxProviderOutputInvalid, match="anchor"):
        parse_rescue(document, pages)


def test_two_rescue_insertions_may_not_name_the_same_donor_twice() -> None:
    pages = [
        page_input(
            1,
            primary=[element_payload(_element(id="p-1"), page_number=1)],
            secondary=[
                raw_element_payload({"id": "d-1", "type": "paragraph", "text": "x"}, page_number=1),
                raw_element_payload({"id": "d-2", "type": "paragraph", "text": "y"}, page_number=1),
            ],
        )
    ]
    insertion = {
        "after_primary_id": None,
        "secondary_source_index": 1,
        "source_element_id": "d-2",
    }
    document = {"pages": [{"page_number": 1, "insertions": [insertion, insertion]}]}

    with pytest.raises(ToolboxProviderOutputInvalid, match="donor order"):
        parse_rescue(document, pages)


def test_a_prefilter_decision_must_agree_with_its_reason() -> None:
    pages = _submitted(_element(id="a"))
    document = {
        "pages": [{"page_number": 1, "should_judge": True, "reason": "agree"}]
    }

    with pytest.raises(ToolboxProviderOutputInvalid, match="should_judge"):
        parse_judge(document, pages)


def test_a_table_recommendation_must_name_a_secondary_table_of_its_page() -> None:
    pages = [
        page_input(
            1,
            primary=[
                element_payload(_element(id="t-1", type="table"), page_number=1),
            ],
            secondary=[
                raw_element_payload({"id": "s-1", "type": "paragraph", "text": "x"}, page_number=1)
            ],
        )
    ]
    document = {
        "tables": [
            {
                "page_number": 1,
                "primary_id": "t-1",
                "matched_secondary_index": 0,
                "primary_has_spans": False,
                "secondary_empty": False,
                "recommended_source": "secondary",
                "reason": "preference-secondary",
            }
        ]
    }

    with pytest.raises(ToolboxProviderOutputInvalid, match="not a secondary table"):
        parse_tables(document, pages)


def test_a_table_the_answer_does_not_rank_is_refused() -> None:
    pages = [
        page_input(
            1,
            primary=[element_payload(_element(id="t-1", type="table"), page_number=1)],
            secondary=[],
        )
    ]

    with pytest.raises(ToolboxProviderOutputInvalid, match="decisions"):
        parse_tables({"tables": []}, pages)


def test_the_same_page_answered_twice_is_refused() -> None:
    pages = _submitted(_element(id="a"))
    document = {
        "pages": [
            {"page_number": 1, "status": "confirmed", "ordered_ids": ["a"], "matched_count": 1, "match_ratio": 1.0},
            {"page_number": 1, "status": "confirmed", "ordered_ids": ["a"], "matched_count": 1, "match_ratio": 1.0},
        ]
    }

    with pytest.raises(ToolboxProviderOutputInvalid, match="twice"):
        parse_skeleton(document, pages)
