"""The document the Core asks the Toolbox to assemble, and what it accepts back (12B).

``recorded-run-0.3.72.json`` holds one manifest with what core 0.3.72, the last
to assemble in process, delivered for it: the cached payload and the document.
"""

from __future__ import annotations

import copy
import json
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from assembly_support import (
    OPTIONS,
    NoConversion,
    assembled_pages,
    delivered,
    element_block,
    element_blocks,
    executed_run,
)
from canonical_prepare_support import CanonicalPrepareRecorder
from core_config_support import toolbox_config
from pddl_support import READ, build_element, build_manifest

from acessilia_core.export import pandoc_exporter
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline import assembly_wire, canonical_builder
from acessilia_core.pipeline.assembly import assemble_manifest
from acessilia_core.pipeline.assembly_wire import AssemblyRequestError
from acessilia_core.pipeline.delivery import (
    EmptyDocumentError,
    ExecutedRun,
    deliver_cached,
    deliver_run,
    deliver_text,
)
from acessilia_core.pipeline.formula_conversions import record_conversion
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_core.toolbox.toolbox_math_tools import MathCapabilityUnavailable
from acessilia_sdk.toolbox.clients import ToolboxMathClient
from acessilia_sdk.toolbox.clients.canonical_export import document_digest
from acessilia_sdk.toolbox.errors import (
    ToolboxContractViolation,
    ToolboxProviderUnavailable,
)

RECORDED = json.loads(
    (Path(__file__).parent / "fixtures" / "canonical_prepare" / "recorded-run-0.3.72.json")
    .read_text(encoding="utf-8")
)
MATHML = "<math><mi>x</mi></math>"


class Converter:
    """Answers every formula and keeps what it was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []

    def _answer(self, kind: str, latex: str, value: str) -> str:
        self.asked.append((kind, latex))
        return value

    def to_mathml(self, latex: str) -> str:
        return self._answer("mathml", latex, MATHML)

    def verbalize(self, latex: str) -> str:
        return self._answer("speech", latex, "spoken")

    def verbalize_inline(self, latex: str) -> str:
        return self._answer("inline", latex, "spoken inline")


def _assemble(manifest: ProcessingManifest, converter: Any = None, **kwargs: Any) -> Any:
    return assemble_manifest(
        manifest, OPTIONS, toolbox=toolbox_config(), converter=converter or Converter(), **kwargs
    )


def _formula(text: str = "h(12+h)", **metadata: Any) -> ProcessingManifest:
    return build_manifest(
        [
            build_element("p", "paragraph", text="A paragraph."),
            build_element("f", "formula", text=text, metadata={**READ, **metadata}, reading_order=2),
        ],
        [],
    )


# -- The same document as before ----------------------------------------------


@pytest.fixture
def conversions(monkeypatch):
    """The conversions the recorded document was built with."""
    monkeypatch.setattr(
        canonical_builder, "latex_to_mathml",
        lambda latex, _toolbox: f"<math><mtext>{len(latex)}</mtext></math>",
    )
    monkeypatch.setattr(
        canonical_builder, "verbalize_latex", lambda latex, _toolbox: f"inline of {len(latex)} characters"
    )
    monkeypatch.setattr(
        canonical_builder, "label_spoken_formula", lambda spoken: spoken.replace("inline", "formula")
    )


def _content(document: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in document.items() if key != "id"}


def test_a_run_delivers_what_the_core_assembled_in_process(conversions, canonical_prepare):
    recorded = copy.deepcopy(RECORDED)
    # Its formulas have no record of a reading; that core delivered them as LaTeX (#1068).
    recorded["manifest"]["source"]["media_type"] = "text/html"
    assembled = ("text", "pages", "page_count")
    run = ExecutedRun(
        manifest=ProcessingManifest.model_validate(recorded["manifest"]),
        payload={key: value for key, value in recorded["payload"].items() if key not in assembled},
    )

    delivery = delivered(run)

    # That core left the conversion it had made again out of the pages (#1305).
    [added] = [
        metadata
        for page, old in zip(delivery.payload["pages"], recorded["payload"]["pages"], strict=True)
        for block, before in zip(page["blocks"], old["blocks"], strict=True)
        if (metadata := block.get("metadata") or {}) != (before.get("metadata") or {})
    ]
    assert added["manifest_element_id"] and added.pop("mathml")
    assert delivery.payload == recorded["payload"]
    assert _content(delivery.document) == _content(recorded["document"])
    assert len(canonical_prepare.requests) == 2


def test_a_cache_entry_of_the_previous_core_is_still_served(conversions, canonical_prepare):
    payload = copy.deepcopy(RECORDED["payload"])

    delivery = deliver_cached(
        payload, OPTIONS, source_path="/tmp/report.pdf", toolbox=toolbox_config()
    )

    assert _content(delivery.document) == _content(RECORDED["document"])
    assert delivery.payload == RECORDED["payload"]
    assert [item["structure"]["representation"] for item in canonical_prepare.requests] == ["pages"] * 2


# -- What is sent -------------------------------------------------------------


def test_nothing_the_assembly_does_not_read_leaves_the_core(canonical_prepare):
    secret = "SENTINEL"
    element = build_element(
        "p", "paragraph", text="Text",
        metadata={
            **dict.fromkeys(assembly_wire.RETAINED_KEYS - assembly_wire.REDUCED_KEYS, secret),
            **dict.fromkeys(assembly_wire.UNDELIVERED_KEYS, secret),
            "media_inspection": {"artifact_nature": "photo", "path": secret},
            "a_new_key": secret,
            "visual_text_ownership": {"role": "document_text", "reason": secret, "path": secret},
            "vision_failure_reason": f"Error at http://{secret}",
            "injected_picture": secret,
            "table_ast": {"path": secret, "body": [{"path": secret, "cells": [{"text": "a", "path": secret}]}]},
        },
    )
    element.source_ref = f"/data/{secret}.pdf"
    # Such an element is left out of the pages; the fact is all that is sent.
    slash = build_element(
        "slash", "paragraph", text="/", metadata={"negation_overlay": {"host": secret}}, reading_order=2
    )
    manifest = build_manifest([element, slash], [])
    manifest.source.path = manifest.source.filename = secret
    manifest.extractor.configuration["key"] = secret

    [page] = assembled_pages(manifest)
    [block] = page["blocks"]

    assert secret not in json.dumps(canonical_prepare.requests)
    # What the document always carried is put back; the rest stays in the manifest.
    assert block["metadata"]["fusion_provider"] == secret
    assert block["metadata"]["media_inspection"] == {"artifact_nature": "photo", "path": secret}
    assert assembly_wire.UNDELIVERED_KEYS.isdisjoint(block["metadata"])
    assert "a_new_key" not in block["metadata"]
    assert block["metadata"]["source_ref"] is None
    assert block["metadata"]["vision_failure_reason"] == "unknown_failure"
    assert block["metadata"]["visual_text_ownership"] == {"role": "document_text", "reason": ""}


def test_the_provider_the_fusion_records_is_delivered():
    [block] = element_blocks([build_element("p", "paragraph", text="a", metadata={"provider": "mineru"})])

    assert block["metadata"]["provider"] == "mineru"


def test_an_ownership_without_a_valid_role_is_left_out(canonical_prepare):
    element_block(build_element(
        "p", "paragraph", text="a", metadata={"visual_text_ownership": {"role": "Not a code"}}
    ))

    [element] = canonical_prepare.requests[0]["structure"]["elements"]
    assert element["metadata"] == {}


def test_metadata_that_repeats_a_field_of_its_element_is_refused(canonical_prepare):
    with pytest.raises(AssemblyRequestError, match="element p .*confidence"):
        element_block(build_element("p", "paragraph", text="a", metadata={"confidence": 1}))
    assert canonical_prepare.requests == []


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        ({"body": [{"cells": [{"header": True}, {"text": "a"}]}]}, {"body": [{"cells": [{"text": "a"}]}]}),
        ({"body": [{"cells": [{"header": True}]}, {"cells": [{"text": "a"}]}]}, {"body": [{"cells": [{"text": "a"}]}]}),
        ({"header": [{"cells": [{"text": "only"}]}]}, None),
        (
            {"body": [{"cells": [{"text": 7, "rowspan": True, "colspan": 1001, "scope": "sideways"}]}]},
            {"body": [{"cells": [{"text": "7"}]}]},
        ),
        (
            {"body": [{"cells": [{"text": "a", "rowspan": 2, "metadata": {"column_index": 3, "x": 1}}]}], "x": 1},
            {"body": [{"cells": [{"text": "a", "rowspan": 2, "metadata": {"column_index": 3}}]}]},
        ),
        ({"body": [{"cells": [{"text": "word " * 5000}]}]}, {"body": [{"cells": [{"text": "word " * 5000}]}]}),
        ("not a table", None),
        ({"body": "no rows", "caption": 3}, None),
    ],
    ids=["no-text", "empty-row", "header-only", "bad-values", "extra-keys", "long-text", "text", "shapes"],
)
def test_a_table_is_sent_with_what_the_contract_has(canonical_prepare, table, expected):
    element_block(build_element("t", "table", text="fallback", metadata={"table_ast": table}))

    [element] = canonical_prepare.requests[0]["structure"]["elements"]
    assert element["metadata"]["table_ast"] == expected


# -- Formulas -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("metadata", "asked"),
    [
        ({}, [("mathml", "h(12+h)"), ("speech", "h(12+h)")]),
        ({"mathml": MATHML}, [("speech", "h(12+h)")]),
        ({"mathml": MATHML, "verbalization": "x"}, []),
    ],
    ids=["none", "one-missing", "ready"],
)
def test_only_the_missing_conversions_are_asked_for(canonical_prepare, metadata, asked):
    converter = Converter()

    pages = _assemble(_formula(**metadata), converter).pages

    assert converter.asked == asked
    assert len(canonical_prepare.requests) == (2 if asked else 1)
    # The pages keep what the manifest had; the conversions go in the document.
    assert pages[0]["blocks"][1]["metadata"].get("mathml") == metadata.get("mathml")


def test_a_document_without_formulas_takes_one_call(canonical_prepare):
    _assemble(build_manifest([build_element("p", "paragraph", text="a")], []))

    assert len(canonical_prepare.requests) == 1


@pytest.mark.parametrize("corrected", [False, True], ids=["ours", "corrected-by-hand"])
def test_a_conversion_made_under_other_variables_is_made_again(canonical_prepare, corrected):
    manifest = _formula(mathml=MATHML, verbalization="old")
    formula = manifest.elements[1]
    record_conversion(formula, "mathml", MATHML)
    record_conversion(formula, "verbalization", "before" if corrected else "old")
    manifest.elements[0].text = "Let $h \\neq 0$."
    converter = Converter()

    document = _assemble(manifest, converter).document

    [block] = [item for item in document["sections"][0]["blocks"] if item["type"] == "math"]
    display = [kind for kind, latex in converter.asked if "12" in latex]
    assert display == (["mathml"] if corrected else ["mathml", "speech"])
    assert block["alt_text"] == ("old" if corrected else "spoken")
    assert "mathml" not in formula.metadata
    assert formula.metadata.get("verbalization") == ("old" if corrected else None)
    assert len(canonical_prepare.requests) == 2


def test_a_delivery_from_the_cache_converts_nothing_again(monkeypatch, canonical_prepare):
    """AR-01 (#1321): the cached pages lacked every conversion the assembly had made again."""
    asked = []
    monkeypatch.setattr(canonical_builder, "latex_to_mathml", lambda latex, *_: asked.append(latex) or MATHML)
    monkeypatch.setattr(canonical_builder, "verbalize_latex", lambda latex, *_: asked.append(latex) or "spoken")
    manifest = _formula(mathml="<math>old</math>", verbalization="old")
    evidence = {**READ, "mathml": MATHML, "verbalization": "h"}
    manifest.elements[0] = build_element("p", "formula", text=r"h \neq 0", metadata=evidence)
    for key in ("mathml", "verbalization"):
        record_conversion(manifest.elements[1], key, manifest.elements[1].metadata[key])

    first = delivered(ExecutedRun(manifest, {}))
    assert asked == ["h\u2062(12+h)"] * 2 and len(canonical_prepare.requests) == 2
    again = deliver_cached(first.payload, OPTIONS, source_path="/tmp/report.pdf", toolbox=toolbox_config())

    assert len(asked) == 2 and len(canonical_prepare.requests) == 3
    results = [
        [(block["metadata"]["mathml"], block["alt_text"]) for block in item.document["sections"][0]["blocks"]]
        for item in (first, again)
    ]
    assert results[0] == results[1]


def test_a_formula_without_an_answer_keeps_its_latex(canonical_prepare):
    document = _assemble(_formula(), NoConversion()).document

    [block] = [item for item in document["sections"][0]["blocks"] if item["type"] == "math"]
    assert block["text"] == "h(12+h)"
    assert not (block.get("metadata") or {}).get("mathml")
    assert len(canonical_prepare.requests) == 1


def test_an_unavailable_conversion_is_a_warning_of_the_document(monkeypatch):
    def unavailable(*_args):
        raise MathCapabilityUnavailable("math.convert", ToolboxProviderUnavailable("down"))

    for name in ("latex_to_mathml", "verbalize_latex"):
        monkeypatch.setattr(canonical_builder, name, unavailable)
    run = ExecutedRun(_formula(), {"technical_warnings": ["from the run"]})

    warnings = delivered(run).document["technical_warnings"]

    assert warnings[0] == "from the run"
    assert any("ToolboxProviderUnavailable" in item for item in warnings[1:])


def test_a_formula_on_its_own_and_in_a_sentence_is_spoken_by_one_call(monkeypatch):
    asked = []
    monkeypatch.setattr(
        canonical_builder, "toolbox_verbalize_latex",
        lambda latex, *, toolbox: asked.append(latex) or " x plus one ",
    )
    enricher = canonical_builder.ToolboxMathEnricher(toolbox_config())

    assert enricher.verbalize("x+1") == canonical_builder.label_spoken_formula("x plus one")
    assert enricher.verbalize_inline("x+1") == "x plus one"
    assert asked == ["x+1"]


@pytest.mark.parametrize("providers", [{}, {"toolbox_math_provider": "another"}])
def test_a_conversion_is_identified_by_the_provider_that_answers_it(monkeypatch, providers):
    named = []

    @contextmanager
    def operation(*_args, provider, **_kwargs):
        named.append(provider)
        yield

    monkeypatch.setattr(canonical_builder, "delivery_operation", operation)
    monkeypatch.setattr(canonical_builder, "latex_to_mathml", lambda *_args: MATHML)
    toolbox = toolbox_config(providers=providers)

    canonical_builder.ToolboxMathEnricher(toolbox).to_mathml("x")

    client = make_toolbox_client(ToolboxMathClient, toolbox)
    assert named == [client.transform_provider]


def test_cached_blocks_that_name_no_element_are_sent_and_nothing_is_kept_of_them():
    pages = [{
        "page_number": 1, "text": "a b",
        "blocks": [
            {"id": key, "type": "paragraph", "text": key, "metadata": {"norm_fixed": fixed}}
            for key, fixed in (("a", True), ("b", False))
        ],
    }]

    projection = assembly_wire.project_pages(pages, "a b")

    assert [block["id"] for block in projection.structure["pages"][0]["blocks"]] == ["a", "b"]
    assert projection.retained == {}


def test_an_empty_cell_keeps_its_column_and_what_is_left_out_of_it_is_named():
    cells = [{"text": None}, {"text": "b", "metadata": {"column_index": 1, "score": 0.5}}]
    block = {
        "id": "t", "type": "table", "metadata": {"manifest_element_id": "t"},
        "table_ast": {"body": [{"cells": cells}]},
    }

    projection = assembly_wire.project_pages(
        [{"page_number": 1, "text": "b", "blocks": [block]}], "b"
    )

    [sent] = projection.structure["pages"][0]["blocks"]
    assert sent["table_ast"]["body"] == [
        {"cells": [{"text": ""}, {"text": "b", "metadata": {"column_index": 1}}]}
    ]
    assert projection.table_keys == {"cell.metadata.score"}


# -- What is refused ----------------------------------------------------------


def _lose_an_element(result):
    result["pages"][0]["blocks"].pop()


def _name_another_element(result):
    result["omitted"].append({"element_id": "stranger", "reason": "empty_list_item"})


def _repeat_a_block(result):
    blocks = result["pages"][0]["blocks"]
    blocks.append(copy.deepcopy(blocks[0]))


def _omit_a_delivered_element(result):
    key = result["pages"][0]["blocks"][0]["metadata"]["manifest_element_id"]
    result["omitted"].append({"element_id": key, "reason": "empty_list_item"})


def _return_a_retained_key(result):
    result["pages"][0]["blocks"][0]["metadata"]["fusion_provider"] = "x"


def _return_a_retained_key_in_a_section(result):
    result["document"]["sections"][0]["blocks"][0]["metadata"]["region_crop"] = "/tmp/x"


def _read_another_text(result):
    result["pages"][0]["blocks"][0]["text"] = "Another paragraph."


def _signed(answer, change):
    """``change`` with a digest that holds: the answer is wrong, not corrupted."""
    result = answer["document"]
    change(result)
    result["binding"]["result_digest"] = document_digest(
        {key: value for key, value in result.items() if key != "binding"}
    )


def _another_composition(result):
    result["binding"]["versions"]["composition"] = "canonical-prepare/2.0.0"


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (_lose_an_element, "accounts for 1 of the 2"),
        (_name_another_element, "1 that were not"),
        (_repeat_a_block, "1 more than once"),
        (_omit_a_delivered_element, "1 more than once"),
        (_return_a_retained_key, "fusion_provider"),
        (_return_a_retained_key_in_a_section, "region_crop"),
        (_another_composition, "canonical-prepare/2.0.0"),
    ],
)
def test_an_answer_that_does_not_hold_is_no_document(canonical_prepare, change, why):
    canonical_prepare.change = lambda answer: _signed(answer, change)

    with pytest.raises(ToolboxContractViolation, match=why):
        deliver_run(
            ExecutedRun(_formula(mathml=MATHML, verbalization="x"), {}),
            OPTIONS, source_path="/tmp/a.pdf", toolbox=toolbox_config(),
        )


def test_another_provider_version_is_refused(canonical_prepare):
    canonical_prepare.change = lambda answer: answer["provenance"].update(provider_version="9.9.9")

    with pytest.raises(ToolboxContractViolation, match="provider=9.9.9"):
        _assemble(_formula())


def test_the_second_answer_must_read_the_same_document(canonical_prepare):
    def change(answer):
        if len(canonical_prepare.requests) == 2:
            _signed(answer, _read_another_text)

    canonical_prepare.change = change
    with pytest.raises(ToolboxContractViolation, match="second answer: pages"):
        _assemble(_formula())


@pytest.mark.parametrize("second", ["Table 2. Others", ""], ids=["another", "lost"])
def test_the_second_answer_must_give_a_table_the_same_caption(canonical_prepare, second):
    """In the document itself, whose tables the comparison of the pages does not reach."""
    caption = build_element("c", "caption", text="Table 1. Samples")
    caption.parent_id = "t"
    table = build_element("t", "table", metadata={"table_ast": {"body": [{"cells": [{"text": "a"}]}]}})
    manifest = build_manifest([caption, table, *_formula().elements], [])

    def change(answer):
        [found] = [
            block for section in answer["document"]["document"]["sections"]
            for block in section["blocks"] if block["type"] == "table"
        ]
        assert found["table_ast"]["caption"] == "Table 1. Samples"
        if len(canonical_prepare.requests) == 2:
            _signed(answer, lambda _result: found["table_ast"].update(caption=second))

    canonical_prepare.change = change
    with pytest.raises(ToolboxContractViolation, match="second answer: blocks"):
        _assemble(manifest)


def test_an_unavailable_toolbox_leaves_no_document(monkeypatch, canonical_prepare: CanonicalPrepareRecorder):
    def fail(_answer):
        raise ToolboxProviderUnavailable("down")

    canonical_prepare.change = fail
    with pytest.raises(ToolboxProviderUnavailable):
        delivered(executed_run())


def test_pages_without_text_are_not_delivered():
    with pytest.raises(EmptyDocumentError):
        delivered(ExecutedRun(build_manifest([build_element("l", "list_item", text="")], []), {}))


# -- Cancellation -------------------------------------------------------------


@pytest.mark.parametrize("at", [1, 2, 3, 4], ids=["before", "after-first", "before-second", "after-second"])
def test_a_cancel_stops_at_the_next_call(canonical_prepare, at):
    checks = []

    def check_cancelled():
        checks.append(True)
        if len(checks) == at:
            raise InterruptedError

    converter = Converter()
    with pytest.raises(InterruptedError):
        _assemble(_formula(), converter, check_cancelled=check_cancelled)

    assert len(canonical_prepare.requests) == at // 2
    assert bool(converter.asked) is (at > 2)


# -- Plain text ---------------------------------------------------------------


def test_the_toolbox_assembles_plain_text(conversions, canonical_prepare):
    text = "# Report\n\nA sentence that\ncontinues here.\n\n$$x=y$$"

    document = deliver_text(text, OPTIONS, toolbox=toolbox_config())

    first, second = canonical_prepare.requests
    assert first["structure"] == second["structure"] == {"representation": "text", "text": text}
    assert first["conversions"] == [] != second["conversions"]
    paragraph, formula = document["sections"][0]["blocks"]
    assert document["title"] == "Report"
    assert paragraph["text"] == "A sentence that continues here."
    assert formula["metadata"]["mathml"] == "<math><mtext>7</mtext></math>"
    assert document["metadata"]["pages"] == [] and document["metadata"]["page_count"] == 0
    pandoc_exporter._validate_export_schema(document)


@pytest.mark.parametrize("text", ["", " \n\t"])
def test_blank_text_is_refused_before_any_call(canonical_prepare, text):
    with pytest.raises(ValueError, match="needs some text"):
        deliver_text(text, OPTIONS, toolbox=toolbox_config())
    assert canonical_prepare.requests == []


def test_the_text_kept_with_the_pages_does_not_change_their_document(conversions, canonical_prepare):
    """The cache keeps the pages' text as it is; an entry whose lines were joined gives the same."""
    joined = copy.deepcopy(RECORDED["payload"])
    as_it_is = {**copy.deepcopy(joined), "text": joined["text"].replace(" ", "\n")}

    documents = [
        deliver_cached(payload, OPTIONS, source_path="/tmp/report.pdf", toolbox=toolbox_config()).document
        for payload in (joined, as_it_is)
    ]

    assert _content(documents[0]) == _content(documents[1])


# -- What identifies an assembly ----------------------------------------------


@pytest.mark.parametrize("change", [
    {"title": "Another title"}, {"language": "en-US"}, {"verbosity": "technical"},
    {"source_name": "another.pdf"}, {"audience": ("reader", "auditor")},
])
def test_every_option_goes_in_the_request_that_identifies_the_assembly(canonical_prepare, change):
    """``revision`` covers the structure only; the Toolbox keys its cache by the whole request."""
    for options in (OPTIONS, replace(OPTIONS, **change)):
        deliver_text("A sentence.", options, toolbox=toolbox_config())

    first, second = canonical_prepare.requests
    assert first["source"] == second["source"]
    # In plain text, the added sentences follow the document's language.
    follows = {"texts"} if "language" in change else set()
    assert {key for key in first if first[key] != second[key]} == {"document"} | follows


def test_the_language_of_the_text_goes_in_the_request(canonical_prepare):
    for language in ("pt-BR", "en-US"):
        manifest = build_manifest([build_element("p", "paragraph", text="A paragraph.")], [])
        manifest.language = language
        _assemble(manifest)

    first, second = canonical_prepare.requests
    assert {key for key in first if first[key] != second[key]} == {"texts"}


@pytest.mark.parametrize("text", ["the lines\nas they are", "the lines as they are", "something else"])
def test_a_cached_page_without_blocks_adds_nothing_from_the_text(conversions, canonical_prepare, text):
    """One page with blocks is enough: the text kept beside the pages is not read."""
    payload = copy.deepcopy(RECORDED["payload"])
    expected = deliver_cached(payload, OPTIONS, source_path="/tmp/report.pdf", toolbox=toolbox_config()).document
    changed = copy.deepcopy(RECORDED["payload"])
    changed["pages"].append({"page_number": len(changed["pages"]) + 1, "text": "loose text", "blocks": []})
    changed["text"] = text

    document = deliver_cached(changed, OPTIONS, source_path="/tmp/report.pdf", toolbox=toolbox_config()).document

    assert document["sections"] == expected["sections"] and document["title"] == expected["title"]


@pytest.mark.parametrize("change, why", [
    (lambda document: document.update(title="Another"), "title"),
    (lambda document: document["sections"][0]["blocks"][0].update(text="Another sentence."), "blocks"),
])
def test_the_second_answer_about_plain_text_must_read_the_same(conversions, canonical_prepare, change, why):
    """It brings no pages, so its title and its blocks are what tells."""
    def answer_change(answer):
        if len(canonical_prepare.requests) == 2:
            _signed(answer, lambda result: change(result["document"]))

    canonical_prepare.change = answer_change
    with pytest.raises(ToolboxContractViolation, match=f"second answer: {why}"):
        deliver_text("# Report\n\nA sentence.\n\n$$x=y$$", OPTIONS, toolbox=toolbox_config())
