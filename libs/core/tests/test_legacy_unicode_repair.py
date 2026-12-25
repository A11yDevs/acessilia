"""Legacy Unicode repair in the PDDL pipeline (phase B).

The obligation is opt-in: ``LEGACY_UNICODE_REPAIR=off`` must keep the manifest
exactly as before, ``detect`` only reports, and ``repair`` emits the
deterministic method that fixes NFD and dotless-i without touching formulas.
"""
from __future__ import annotations

import pytest
import unicode_repair_support
from core_config_support import core_config
from pddl_support import build_element, build_manifest, build_orchestrator

from acessilia_core.manifest.builder import inspect_document_needs
from acessilia_core.manifest.models import BoundingBox, Obligation, Provenance
from acessilia_core.pipeline import payload as pipeline_payload
from acessilia_core.pipeline.handlers import text as text_handlers
from acessilia_core.pipeline.obligations import NON_CRITICAL_OBLIGATION_KINDS
from acessilia_sdk.toolbox.clients import ToolboxUnicodeRepairClient

BRASILIA = "Bras\u0131\u0301lia"
CALCULO = "Ca\u0301lculo"
SPACING_CALCULO = "C\u00b4 alculo"

#: #1118 C-03: the handler now delegates to ``document.text.repair_unicode@1``
#: instead of running docstruct locally. Every test in this module monkeypatches
#: the Toolbox client with ``unicode_repair_support.fake_repair_client``, which
#: reruns the same docstruct functions the retired local handler used to call
#: directly (ADR-0032: the real ``docstruct-text`` provider does exactly that,
#: just as a service) -- so the expected outcomes below are unchanged.
CONFIG = core_config()


@pytest.fixture(autouse=True)
def _fake_toolbox_unicode_repair(monkeypatch):
    monkeypatch.setattr(ToolboxUnicodeRepairClient, "repair", unicode_repair_support.fake_repair_client)


def _element(text: str, element_type: str = "paragraph"):
    return build_element("element-1", element_type, text=text)


def _obligation(target: str | list[str] = "element-1") -> Obligation:
    target_ids = [target] if isinstance(target, str) else target
    return Obligation(
        id="o-unicode",
        kind="repair-legacy-unicode",
        target_ids=target_ids,
        admissible_methods=["unicode-repair", "human-review"],
        method_costs={"unicode-repair": 5, "human-review": 100},
        rationale="Legacy text needs Unicode repair",
    )


def _kinds(obligations) -> set[str]:
    return {item.kind for item in obligations}


class TestManifestEmission:
    def test_off_emits_nothing(self, monkeypatch):
        observations, obligations = inspect_document_needs(
            [_element(BRASILIA)],
            legacy_unicode_repair="off",
        )

        assert [item.kind for item in observations] == ["normalize-text-detected"]
        assert _kinds(obligations) == {"normalize-text"}

    def test_detect_emits_an_observation_without_an_obligation(self, monkeypatch):
        elements = [_element(BRASILIA)]
        observations, obligations = inspect_document_needs(
            elements,
            legacy_unicode_repair="detect",
            unicode_repair_evidence=unicode_repair_support.evidence_for(elements),
        )

        assert [item.kind for item in observations] == [
            "normalize-text-detected", "repair-legacy-unicode-detected"
        ]
        assert _kinds(obligations) == {"normalize-text"}
        unicode = next(item for item in observations if item.kind == "repair-legacy-unicode-detected")
        assert unicode.evidence["dotless"] == 1

    def test_repair_emits_the_deterministic_obligation(self, monkeypatch):
        elements = [_element(BRASILIA)]
        observations, obligations = inspect_document_needs(
            elements,
            legacy_unicode_repair="repair",
            unicode_repair_evidence=unicode_repair_support.evidence_for(elements),
        )

        assert _kinds(obligations) == {"normalize-text", "repair-legacy-unicode"}
        obligation = next(item for item in obligations if item.kind == "repair-legacy-unicode")
        assert obligation.kind == "repair-legacy-unicode"
        assert obligation.admissible_methods == ["unicode-repair", "human-review"]
        assert obligation.method_costs["unicode-repair"] == 5
        unicode = next(item for item in observations if item.kind == "repair-legacy-unicode-detected")
        assert unicode.evidence["combining_marks"] == 1

    def test_repair_does_not_change_the_text_while_deriving(self, monkeypatch):
        element = _element(BRASILIA)

        inspect_document_needs([element], legacy_unicode_repair="repair")

        assert element.text == BRASILIA

    def test_spacing_only_emits_and_repairs(self, monkeypatch):
        element = _element(SPACING_CALCULO)
        observations, obligations = inspect_document_needs(
            [element],
            legacy_unicode_repair="repair",
            unicode_repair_evidence=unicode_repair_support.evidence_for([element]),
        )

        assert "repair-legacy-unicode" in _kinds(obligations)
        unicode = next(item for item in observations if item.kind == "repair-legacy-unicode-detected")
        assert unicode.evidence["spacing_diacritics"] == 1
        assert unicode.evidence["spacing_word_internal"] == 1

        manifest = build_manifest([element], obligations)
        result = text_handlers._handle_unicode_repair_method(
            manifest,
            next(item.id for item in obligations if item.kind == "repair-legacy-unicode"),
            config=CONFIG,
        )
        assert result.success is True
        assert element.text == "C\u00e1lculo"

    def test_invalid_mode_falls_back_to_off(self, monkeypatch):
        observations, obligations = inspect_document_needs(
            [_element(BRASILIA)],
            legacy_unicode_repair="banana",
        )

        assert [item.kind for item in observations] == ["normalize-text-detected"]
        assert _kinds(obligations) == {"normalize-text"}

    def test_formula_is_not_a_target(self, monkeypatch):
        observations, obligations = inspect_document_needs(
            [_element(BRASILIA, "formula")],
            legacy_unicode_repair="repair",
        )

        assert "repair-legacy-unicode" not in _kinds(obligations)

    def test_page_header_is_a_target(self, monkeypatch):
        elements = [_element(SPACING_CALCULO, "page_header")]
        observations, obligations = inspect_document_needs(
            elements,
            legacy_unicode_repair="repair",
            unicode_repair_evidence=unicode_repair_support.evidence_for(elements),
        )

        assert "repair-legacy-unicode" in _kinds(obligations)

    def test_table_cells_are_a_target(self, monkeypatch):
        table = build_element(
            "element-table",
            "table",
            metadata={
                "table_ast": {"body": [{"cells": [{"text": SPACING_CALCULO}]}]}
            },
        )
        observations, obligations = inspect_document_needs(
            [table],
            legacy_unicode_repair="repair",
            unicode_repair_evidence=unicode_repair_support.evidence_for([table]),
        )

        assert "repair-legacy-unicode" in _kinds(obligations)
        assert observations[-1].evidence["spacing_word_internal"] == 1


class TestHandler:
    def test_repairs_and_records_provenance(self):
        element = _element(BRASILIA)
        manifest = build_manifest([element], [_obligation()])

        result = text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert result.success is True
        assert element.text == "Bras\u00edlia"
        assert element.metadata["unicode_repair"]["rules"] == ["dotless-base"]
        assert element.metadata["unicode_repair"]["edits"] == 1
        assert element.metadata["unicode_repair"]["edited"] is True
        assert element.metadata["unicode_repair"]["needs_review"] is False
        assert element.metadata["unicode_repair"]["confidence"] is None

    def test_repairs_word_internal_spacing_diacritics(self):
        element = _element("Bras\u00b4 \u0131lia, C\u00b4 alculo e Voc\u02c6 e")
        manifest = build_manifest([element], [_obligation()])

        result = text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert result.success is True
        assert element.text == "Bras\u00edlia, C\u00e1lculo e Voc\u00ea"
        assert "spacing-diacritic" in element.metadata["unicode_repair"]["rules"]

    def test_repairs_page_header(self):
        element = _element(SPACING_CALCULO, "page_header")
        manifest = build_manifest([element], [_obligation()])

        result = text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert result.success is True
        assert element.text == "C\u00e1lculo"

    def test_repairs_table_cells_and_caption(self):
        table = build_element(
            "element-table",
            "table",
            metadata={
                "table_ast": {
                    "caption": "Tabela C\u00b4 alculo",
                    "body": [
                        {
                            "cells": [
                                {"text": "velocidade m\u00b4 edia"},
                                {"text": "n\u00b4 umero"},
                            ]
                        }
                    ],
                }
            },
        )
        manifest = build_manifest([table], [_obligation("element-table")])

        result = text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert result.success is True
        table_ast = table.metadata["table_ast"]
        assert table_ast["caption"] == "Tabela C\u00e1lculo"
        assert [cell["text"] for cell in table_ast["body"][0]["cells"]] == [
            "velocidade m\u00e9dia",
            "n\u00famero",
        ]
        assert table.metadata["unicode_repair"]["edited"] is True

    def test_standalone_accent_is_left_untouched(self):
        text = "o sinal \u00b4 e usado"
        element = _element(text)
        manifest = build_manifest([element], [_obligation()])

        result = text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert result.success is True
        assert element.text == text
        assert element.metadata["unicode_repair"]["rules"] == []
        assert element.metadata["unicode_repair"]["needs_review"] is True

    def test_standalone_accent_is_repaired_with_document_evidence(self):
        text = (
            "C\u00b4 alculo, Matem\u00b4 atica, fun\u00b8 c\u02dc ao, "
            "n\u02dc ao, Voc\u02c6 e, posi\u00b8 c\u02dc ao \u00b4 e"
        )
        element = _element(text)
        manifest = build_manifest([element], [_obligation()])

        result = text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert result.success is True
        assert element.text.endswith("posi\u00e7\u00e3o \u00e9")
        assert "spacing-diacritic" in element.metadata["unicode_repair"]["rules"]

    def test_crase_and_split_ligature_need_document_evidence(self):
        """The rules rest on the document's evidence, not the element's own accents."""
        evidence = _element("C´ alculo Matem´ atica fun¸ c˜ ao n˜ ao")
        plain = build_element(
            "element-2",
            "paragraph",
            text="mais precisa ` a medida que h fi ca perto",
            reading_order=2,
        )
        manifest = build_manifest(
            [evidence, plain], [_obligation(["element-1", "element-2"])]
        )

        text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert plain.text == "mais precisa à medida que h fica perto"
        assert set(plain.metadata["unicode_repair"]["rules"]) == {"grave-crase", "split-ligature"}

    def test_crase_is_kept_without_document_evidence(self):
        text = "mais precisa ` a medida, o sinal ´ e"
        element = _element(text)
        manifest = build_manifest([element], [_obligation()])

        text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert element.text.startswith("mais precisa ` a medida")

    def test_threshold_uses_all_targets_of_the_obligation(self):
        first = _element("C\u00b4 alculo Matem\u00b4 atica fun\u00b8 c\u02dc ao n\u02dc ao")
        second = build_element(
            "element-2",
            "paragraph",
            text="o sinal \u00b4 e usado",
            reading_order=2,
        )
        manifest = build_manifest(
            [first, second], [_obligation(["element-1", "element-2"])]
        )

        text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert second.text == "o sinal \u00e9 usado"

    def test_standalone_threshold_boundary(self):
        for count, expected in (
            (4, "o sinal \u00b4 e usado"),
            (5, "o sinal \u00e9 usado"),
        ):
            first = _element(" ".join(["C\u00b4 alculo"] * count))
            second = build_element(
                "element-2",
                "paragraph",
                text="o sinal \u00b4 e usado",
                reading_order=2,
            )
            manifest = build_manifest(
                [first, second], [_obligation(["element-1", "element-2"])]
            )

            text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

            assert second.text == expected, count

    def test_protected_spans_do_not_reach_the_threshold(self):
        first = _element(" ".join(["`C\u00b4 alculo`"] * 5))
        second = build_element(
            "element-2",
            "paragraph",
            text="o sinal \u00b4 e usado",
            reading_order=2,
        )
        manifest = build_manifest(
            [first, second], [_obligation(["element-1", "element-2"])]
        )

        text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert second.text == "o sinal \u00b4 e usado"

    def test_observation_evidence_sets_the_document_threshold(self):
        """The threshold stays document-wide even when the obligation only
        targets a subset of the manifest's eligible elements. #1118 C-03
        moved this from "read the cached detection observation" (the retired
        local handler's own mechanism, protecting it from a future obligation
        split) to "send the whole manifest to the capability every call" --
        the Toolbox call already covers every eligible element, obligation
        scope or not, so the invariant holds without a cache."""
        first = _element("C\u00b4 alculo")
        second = build_element(
            "element-2",
            "paragraph",
            text="o sinal \u00b4 e usado",
            reading_order=2,
        )
        extra = [
            build_element(
                f"element-extra-{i}", "paragraph", text="C\u00b4 alculo", reading_order=3 + i
            )
            for i in range(4)
        ]
        manifest = build_manifest(
            [first, second, *extra], [_obligation(["element-1", "element-2"])]
        )

        text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert second.text == "o sinal \u00e9 usado"
        for item in extra:
            assert item.text == "C\u00b4 alculo"
            assert "unicode_repair" not in item.metadata

    def test_subset_obligation_scopes_repairs_but_applies_composed_overlays(self):
        target = _element(BRASILIA)
        non_target_prose = build_element(
            "element-other-prose",
            "paragraph",
            text=SPACING_CALCULO,
            reading_order=2,
        )
        non_target_table = build_element(
            "element-other-table",
            "table",
            metadata={
                "table_ast": {
                    "caption": "Tabela C\u00b4 alculo",
                    "body": [{"cells": [{"text": "n\u00b4 umero"}]}],
                }
            },
            reading_order=3,
        )
        non_target_host = _placed(
            "element-other-host", "paragraph", (100, 112, 200, 100), text="h = 0"
        )
        slash = _slash(130, 106, slash_id="slash-non-target")
        manifest = build_manifest(
            [target, non_target_prose, non_target_table, non_target_host, slash],
            [_obligation("element-1")],
        )

        result = text_handlers._handle_unicode_repair_method(
            manifest, "o-unicode", config=CONFIG
        )

        assert result.success is True
        assert "1/1" in (result.message or "")
        assert target.text == "Bras\u00edlia"
        assert target.metadata["unicode_repair"]["edited"] is True
        assert non_target_prose.text == SPACING_CALCULO
        assert "unicode_repair" not in non_target_prose.metadata
        assert non_target_table.metadata["table_ast"] == {
            "caption": "Tabela C\u00b4 alculo",
            "body": [{"cells": [{"text": "n\u00b4 umero"}]}],
        }
        assert "unicode_repair" not in non_target_table.metadata
        assert non_target_host.text == "h \u2260 0"
        assert non_target_host.metadata["negation_overlays"] == 1
        assert "unicode_repair" not in non_target_host.metadata
        assert slash.metadata["negation_overlay"] == {
            "outcome": "composed",
            "host": "element-other-host",
        }
        assert "unicode_repair" not in slash.metadata
        assert pipeline_payload._is_left_out_of_payload(slash)

        [page] = pipeline_payload._manifest_pages_to_payload(manifest)
        blocks_by_id = {block["id"]: block for block in page["blocks"]}
        assert "slash-non-target" not in blocks_by_id
        assert blocks_by_id["element-other-prose"]["text"] == SPACING_CALCULO
        assert blocks_by_id["element-other-host"]["text"] == "h \u2260 0"

    def test_idempotent(self):
        element = _element(f"{BRASILIA} e {CALCULO}")
        manifest = build_manifest([element], [_obligation()])

        first = text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)
        second = text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert first.success is True
        assert second.success is True
        assert element.text == "Bras\u00edlia e C\u00e1lculo"
        assert element.metadata["unicode_repair"]["edits"] == 0

    def test_formula_target_is_not_rewritten(self):
        element = _element(CALCULO, "formula")
        manifest = build_manifest([element], [_obligation()])

        result = text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert result.success is False
        assert element.text == CALCULO

    def test_missing_obligation(self):
        manifest = build_manifest([_element(BRASILIA)], [])

        result = text_handlers._handle_unicode_repair_method(manifest, "o-ausente", config=CONFIG)

        assert result.success is False
        assert "o-ausente" in (result.message or "")


class TestDetectModeTechnicalWarning:
    """``detect`` leaves the text as extracted, so the payload must warn."""

    @staticmethod
    def _payload(tmp_path, monkeypatch, *, mode: str):
        elements = [_element(BRASILIA)]
        observations, obligations = inspect_document_needs(
            elements,
            legacy_unicode_repair=mode,
            unicode_repair_evidence=unicode_repair_support.evidence_for(elements),
        )
        manifest = build_manifest([_element(BRASILIA)], obligations)
        manifest.observations = observations
        orchestrator = build_orchestrator()
        plan, _ = orchestrator._build_plan(manifest)
        return pipeline_payload.build_pddl_structured_payload(
            file_path=tmp_path / "legado.pdf", manifest=manifest, plan=plan,
            planner_backend="internal", execution_report=None, comparison=None,
        )

    def test_detect_warns_that_the_text_is_delivered_unrepaired(
        self, tmp_path, monkeypatch
    ):
        warnings = self._payload(tmp_path, monkeypatch, mode="detect")[
            "technical_warnings"
        ]

        assert any("LEGACY_UNICODE_REPAIR=detect" in warning for warning in warnings)

    def test_repair_does_not_warn(self, tmp_path, monkeypatch):
        warnings = self._payload(tmp_path, monkeypatch, mode="repair")[
            "technical_warnings"
        ]

        assert not any("Unicode legado" in warning for warning in warnings)


def test_kind_is_not_critical():
    assert "repair-legacy-unicode" in NON_CRITICAL_OBLIGATION_KINDS



# ── Detached negation slashes (U+0338 extracted as its own element) ─────────


def _placed(element_id, element_type, box, *, text=None, metadata=None, page=1):
    element = build_element(element_id, element_type, text=text, metadata=metadata)
    left, top, right, bottom = box
    element.provenance = [
        Provenance(
            page_number=page,
            bbox=BoundingBox(left=left, top=top, right=right, bottom=bottom, coord_origin="BOTTOMLEFT"),
        )
    ]
    return element


def _slash(x, y, *, slash_id="slash-1", page=1):
    return _placed(slash_id, "paragraph", (x, y + 6, x, y - 6), text="\u0338", page=page)


def _repair(*elements):
    manifest = build_manifest(list(elements), [_obligation([e.id for e in elements])])
    text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)
    return manifest


class TestNegationOverlays:
    PARAGRAPH = (
        "para cada valor h = 0, a velocidade entre o instante inicial t = 2 e o "
        "instante final t = 2 + h e mais texto para a segunda linha do paragrafo"
    )

    def test_slash_is_composed_into_its_relation_and_left_out(self):
        host = _placed("element-1", "paragraph", (65, 488, 533, 442), text=self.PARAGRAPH)
        slash = _slash(205, 480)  # first line, where "h = 0" is

        _repair(host, slash)

        assert host.text.startswith("para cada valor h ≠ 0,")
        assert "t = 2 e" in host.text and "t = 2 + h" in host.text
        assert host.metadata["negation_overlays"] == 1
        assert slash.metadata["negation_overlay"] == {"outcome": "composed", "host": "element-1"}
        assert pipeline_payload._is_left_out_of_payload(slash)

    def test_table_header_cell_is_composed(self):
        table = _placed("element-1", "table", (188, 430, 409, 286), metadata={"table_ast": {"body": [
            {"cells": [{"text": "h = 0"}, {"text": "t = 2+ h"}, {"text": "media"}]},
            {"cells": [{"text": "2"}, {"text": "4"}, {"text": "28"}]},
        ]}})
        slash = _slash(205, 419)

        _repair(table, slash)

        cells = table.metadata["table_ast"]["body"][0]["cells"]
        assert [cell["text"] for cell in cells] == ["h ≠ 0", "t = 2+ h", "media"]

    def test_a_recognized_formula_is_not_touched(self):
        formula = _placed("element-1", "formula", (144, 675, 453, 663), text=r"h \neq 0")
        slash = _slash(425, 669)

        _repair(formula, slash)

        assert formula.text == r"h \neq 0"
        assert slash.metadata["negation_overlay"]["outcome"] == "host-is-latex"
        assert pipeline_payload._is_left_out_of_payload(slash)

    def test_an_ambiguous_slash_changes_nothing(self):
        host = _placed("element-1", "paragraph", (100, 112, 200, 100), text="a = b = c")
        slash = _slash(150, 106)  # midway between the two "="

        _repair(host, slash)

        assert host.text == "a = b = c"
        assert slash.metadata["negation_overlay"]["outcome"] == "ambiguous"
        assert pipeline_payload._is_left_out_of_payload(slash)

    def test_a_slash_outside_any_element_is_only_left_out(self):
        host = _placed("element-1", "paragraph", (100, 112, 200, 100), text="h = 0")
        slash = _slash(400, 300)

        _repair(host, slash)

        assert host.text == "h = 0"
        assert slash.metadata["negation_overlay"] == {"outcome": "no-host", "host": None}


    # Review of #274: outcomes and boundaries not covered above.

    def test_a_slash_in_two_overlapping_elements_is_ambiguous(self):
        first = _placed("element-1", "paragraph", (100, 112, 300, 100), text="h = 0")
        second = _placed("element-2", "paragraph", (150, 115, 350, 98), text="x = 1")
        slash = _slash(200, 106)

        _repair(first, second, slash)

        assert first.text == "h = 0" and second.text == "x = 1"
        assert slash.metadata["negation_overlay"] == {"outcome": "ambiguous-host", "host": None}

    def test_two_slashes_on_one_host_are_both_composed(self):
        text = "a = 1 e mais um bom trecho de texto para separar b = 2"
        host = _placed("element-1", "paragraph", (100, 112, 100 + len(text) * 5, 100), text=text)
        first = _slash(100 + text.index("=") * 5, 106, slash_id="slash-1")
        second = _slash(100 + text.rindex("=") * 5, 106, slash_id="slash-2")

        _repair(host, first, second)

        assert host.text == text.replace("=", "≠")
        assert host.metadata["negation_overlays"] == 2

    def test_a_host_on_another_page_is_not_a_host(self):
        host = _placed("element-1", "paragraph", (100, 112, 200, 100), text="h = 0", page=2)
        slash = _slash(130, 106, page=1)

        _repair(host, slash)

        assert host.text == "h = 0"
        assert slash.metadata["negation_overlay"] == {"outcome": "no-host", "host": None}

    def test_detached_slash_on_later_page_of_multipage_table_is_no_host(self):
        """``unicode-repair-request@1`` carries a single ``(page_number, bbox)``
        per element id (``provenance[0]``), so a detached slash lying inside a
        multi-page table's second-page box resolves to ``no-host`` (#1118 RV-04)."""
        from acessilia_core.manifest.toolbox_unicode_repair import build_request

        table = build_element(
            "element-table",
            "table",
            metadata={
                "table_ast": {
                    "body": [
                        {"cells": [{"text": "h = 0"}, {"text": "x = 1"}]},
                    ]
                }
            },
        )
        table.provenance = [
            Provenance(
                page_number=1,
                bbox=BoundingBox(
                    left=100, top=400, right=300, bottom=200, coord_origin="BOTTOMLEFT"
                ),
            ),
            Provenance(
                page_number=2,
                bbox=BoundingBox(
                    left=100, top=400, right=300, bottom=200, coord_origin="BOTTOMLEFT"
                ),
            ),
        ]
        slash_page_2 = _slash(130, 300, slash_id="slash-p2", page=2)

        wire_request = build_request(
            [table, slash_page_2], mode="repair", language="pt-BR"
        )
        assert wire_request["elements"][0]["page_number"] == 1

        _repair(table, slash_page_2)

        cells = table.metadata["table_ast"]["body"][0]["cells"]
        assert [cell["text"] for cell in cells] == ["h = 0", "x = 1"]
        assert "negation_overlays" not in table.metadata
        assert slash_page_2.metadata["negation_overlay"] == {
            "outcome": "no-host",
            "host": None,
        }
        assert "unicode_repair" not in slash_page_2.metadata

    def test_a_host_without_a_relation_is_no_candidate(self):
        host = _placed("element-1", "paragraph", (100, 112, 200, 100), text="sem relacao aqui")
        slash = _slash(150, 106)

        _repair(host, slash)

        assert slash.metadata["negation_overlay"] == {"outcome": "no-candidate", "host": "element-1"}

    def test_a_cell_with_two_relations_is_refused_even_with_a_neighbour(self):
        table = _placed("element-1", "table", (100, 120, 300, 100), metadata={"table_ast": {"body": [
            {"cells": [{"text": "a = b = c"}, {"text": "x = 1"}]},
        ]}})
        slash = _slash(130, 110)  # over the first, two-relation cell

        _repair(table, slash)

        cells = table.metadata["table_ast"]["body"][0]["cells"]
        assert [cell["text"] for cell in cells] == ["a = b = c", "x = 1"]
        assert slash.metadata["negation_overlay"]["outcome"] == "ambiguous"

    def test_a_spanning_cell_keeps_the_columns_aligned(self):
        """A colspan=2 cell takes two column slots, so the slash over the third
        column finds the cell drawn there, not the one at AST index 2."""
        table = _placed("element-1", "table", (100, 140, 400, 100), metadata={"table_ast": {"body": [
            {"cells": [{"text": "titulo", "colspan": 2}, {"text": "h = 0"}]},
            {"cells": [{"text": "1"}, {"text": "2"}, {"text": "t = 3"}]},
        ]}})
        slash = _slash(350, 130)  # row 0, third column

        _repair(table, slash)

        rows = table.metadata["table_ast"]["body"]
        assert rows[0]["cells"][1]["text"] == "h ≠ 0"
        assert rows[1]["cells"][2]["text"] == "t = 3"

    def test_running_the_repair_again_keeps_the_first_outcome(self):
        host = _placed("element-1", "paragraph", (65, 488, 533, 442), text=self.PARAGRAPH)
        slash = _slash(205, 480)
        manifest = build_manifest([host, slash], [_obligation(["element-1", "slash-1"])])

        text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)
        text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert host.text.count("≠") == 1
        assert host.metadata["negation_overlays"] == 1
        assert slash.metadata["negation_overlay"] == {"outcome": "composed", "host": "element-1"}

    def test_a_slash_over_a_spanning_cell_does_not_pick_its_neighbour(self):
        """Over the second column of a colspan=2 cell. Counting AST cells as
        columns would put the neighbour's centre right under the slash and
        negate it with confidence; on the visual grid the call is close, so it
        is refused."""
        table = _placed("element-1", "table", (100, 140, 400, 100), metadata={"table_ast": {"body": [
            {"cells": [{"text": "x = 1", "colspan": 2}, {"text": "y = 2"}]},
            {"cells": [{"text": "1"}, {"text": "2"}, {"text": "3"}]},
        ]}})
        slash = _slash(240, 130)  # row 0, visual column 1.4

        _repair(table, slash)

        cells = table.metadata["table_ast"]["body"][0]["cells"]
        assert [cell["text"] for cell in cells] == ["x = 1", "y = 2"]


class TestNegationOverlayChain:
    """The ``negation_overlay`` key across steps (orchestrator inventory, shared
    state): written here, skipped on a second run, read by the payload.
    Characterized before the overlay geometry moved to docstruct (#402)."""

    PARAGRAPH = TestNegationOverlays.PARAGRAPH

    def _composed(self):
        host = _placed("element-1", "paragraph", (65, 488, 533, 442), text=self.PARAGRAPH)
        slash = _slash(205, 480)
        manifest = _repair(host, slash)
        return manifest, host, slash

    def test_a_second_run_keeps_the_first_outcome_and_the_host_text(self):
        manifest, host, slash = self._composed()
        text_after_first_run = host.text

        text_handlers._handle_unicode_repair_method(manifest, "o-unicode", config=CONFIG)

        assert host.text == text_after_first_run
        assert host.metadata["negation_overlays"] == 1
        assert slash.metadata["negation_overlay"] == {"outcome": "composed", "host": "element-1"}

    def test_the_payload_delivers_the_negated_relation_without_the_slash(self):
        manifest, host, slash = self._composed()

        [page] = pipeline_payload._manifest_pages_to_payload(manifest)

        assert [block["id"] for block in page["blocks"]] == ["element-1"]
        assert page["blocks"][0]["text"].startswith("para cada valor h ≠ 0,")

    def test_non_target_formula_host_delivers_composed_relation_to_payload(self):
        """A detached slash over a non-target plain formula must apply its
        composed relation to the formula host and reach the payload without
        writing ``unicode_repair`` metadata or counting the formula as inspected
        (#1118 RV-07)."""
        target = _element(BRASILIA)
        formula = _placed(
            "formula-1",
            "formula",
            (100, 112, 200, 100),
            text="h = 0",
            metadata={"mathml": "<math><mi>h</mi><mo>=</mo><mn>0</mn></math>"},
        )
        formula.reading_order = 2
        slash = _slash(130, 106, slash_id="slash-formula")
        slash.reading_order = 3
        manifest = build_manifest(
            [target, formula, slash], [_obligation("element-1")]
        )

        first = text_handlers._handle_unicode_repair_method(
            manifest, "o-unicode", config=CONFIG
        )

        assert first.success is True
        assert "1/1" in (first.message or "")
        assert target.text == "Bras\u00edlia"
        assert formula.text == "h \u2260 0"
        assert formula.metadata["negation_overlays"] == 1
        assert "unicode_repair" not in formula.metadata
        assert "mathml" not in formula.metadata
        assert slash.metadata["negation_overlay"] == {
            "outcome": "composed",
            "host": "formula-1",
        }
        assert pipeline_payload._is_left_out_of_payload(slash)

        [page] = pipeline_payload._manifest_pages_to_payload(manifest)
        assert [block["id"] for block in page["blocks"]] == ["element-1", "formula-1"]
        assert page["blocks"][1]["text"].endswith(": h \u2260 0")

        second = text_handlers._handle_unicode_repair_method(
            manifest, "o-unicode", config=CONFIG
        )
        assert second.success is True
        assert formula.text == "h \u2260 0"
        assert formula.metadata["negation_overlays"] == 1
        assert "unicode_repair" not in formula.metadata
        assert slash.metadata["negation_overlay"] == {
            "outcome": "composed",
            "host": "formula-1",
        }

    def test_non_target_table_host_delivers_composed_cell_to_payload(self):
        """A detached slash over a non-target table host must apply the composed
        ``table_ast`` and drop stale derived metadata without recording
        ``unicode_repair`` metadata (#1118 RV-07)."""
        target = _element(BRASILIA)
        table = _placed(
            "table-1",
            "table",
            (188, 430, 409, 286),
            metadata={
                "inline_math_detection": {"spans": []},
                "table_ast": {
                    "body": [
                        {"cells": [{"text": "h = 0"}, {"text": "t = 2"}, {"text": "media"}]},
                        {"cells": [{"text": "2"}, {"text": "4"}, {"text": "28"}]},
                    ]
                },
            },
        )
        table.reading_order = 2
        slash = _slash(205, 419, slash_id="slash-table")
        slash.reading_order = 3
        manifest = build_manifest([target, table, slash], [_obligation("element-1")])

        result = text_handlers._handle_unicode_repair_method(
            manifest, "o-unicode", config=CONFIG
        )

        assert result.success is True
        assert "1/1" in (result.message or "")
        cells = table.metadata["table_ast"]["body"][0]["cells"]
        assert [cell["text"] for cell in cells] == ["h \u2260 0", "t = 2", "media"]
        assert table.metadata["negation_overlays"] == 1
        assert "unicode_repair" not in table.metadata
        assert "inline_math_detection" not in table.metadata
        assert slash.metadata["negation_overlay"] == {
            "outcome": "composed",
            "host": "table-1",
        }
        assert pipeline_payload._is_left_out_of_payload(slash)

        [page] = pipeline_payload._manifest_pages_to_payload(manifest)
        assert [block["id"] for block in page["blocks"]] == ["element-1", "table-1"]
        assert page["blocks"][1]["table_ast"]["body"][0]["cells"][0]["text"] == "h \u2260 0"
        assert page["blocks"][1]["rows"][0][0] == "h \u2260 0"
