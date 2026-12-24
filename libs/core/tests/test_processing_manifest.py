"""The processing manifest built from a Toolbox structural extraction.

The Toolbox is the only extractor (docs/adr/0003). Its elements already carry
callouts, code text and table structure; the core validates them and derives
its own observations and obligations.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import unicode_repair_support
from core_config_support import (
    document_config,
    fusion_config,
    paths_config,
    toolbox_config,
)
from operations_support import FakeOperations
from structure_arrange_support import build_processing_manifest, operation_slot

from acessilia_core.agents.informational_structural import InformationalStructuralAgent
from acessilia_core.agents.model_calls import current_model_calls
from acessilia_core.manifest.schema import processing_manifest_schema, validate_manifest
from acessilia_core.manifest.toolbox_extractor import ToolboxExtraction
from acessilia_core.pipeline.unread_formulas import is_unread_formula
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.clients import ToolboxUnicodeRepairClient
from acessilia_sdk.toolbox.errors import ToolboxInvalidInput


@pytest.fixture(autouse=True)
def _fake_toolbox_unicode_repair(monkeypatch):
    """#1118 C-03: the legacy-Unicode need now needs one live detect-mode call."""
    monkeypatch.setattr(ToolboxUnicodeRepairClient, "repair", unicode_repair_support.fake_repair_client)

SCHEMA_PATH = (
    Path(__file__).resolve().parents[3]
    / "schemas"
    / "processing_manifest.schema.json"
)
TOOLBOX_RESPONSE = Path(__file__).parent / "fixtures" / "toolbox-v2-contract.json"


class FakeExtractor:
    """Returns a recorded Toolbox ``document.structure.extract`` response."""

    def extract(self, _: Path, **_kwargs) -> ToolboxExtraction:
        timestamp = datetime(2026, 7, 27, tzinfo=timezone.utc)
        return ToolboxExtraction(
            document=json.loads(TOOLBOX_RESPONSE.read_text(encoding="utf-8")),
            started_at=timestamp,
            completed_at=timestamp,
            duration_ms=5,
            version="toolbox-test",
            configuration={"ocr": False},
        )


def _manifest(tmp_path: Path):
    source = tmp_path / "sample.pdf"
    source.write_bytes(b"%PDF-test")
    return InformationalStructuralAgent(extractor=FakeExtractor()).process(
        source, document=document_config(), fusion=fusion_config(), toolbox=toolbox_config(),
        paths=paths_config(), operations=None
    )


def test_agent_builds_valid_manifest_and_candidate_obligation(tmp_path: Path):
    manifest = _manifest(tmp_path)
    payload = manifest.model_dump(mode="json", by_alias=True)

    assert payload["$schema"] == "urn:a11y-devs:schema:processing-manifest:1.1.0"
    assert validate_manifest(payload) == []
    assert manifest.summary.page_count == 1
    assert [element.type for element in manifest.elements] == [
        "paragraph",
        "table",
        "picture",
        "paragraph",
        "formula",
    ]
    describe = [o for o in manifest.obligations if o.kind == "describe-image"]
    assert describe and describe[0].selected is False
    # The source is this file, not whatever the Toolbox recorded.
    assert manifest.source.filename == "sample.pdf"


def _build_from_response(tmp_path: Path, response: dict, **options):
    timestamp = datetime(2026, 7, 27, tzinfo=timezone.utc)
    extraction = ToolboxExtraction(
        document=response,
        started_at=timestamp,
        completed_at=timestamp,
        duration_ms=5,
        version="toolbox-test",
        configuration={},
    )
    source = tmp_path / "sample.pdf"
    source.write_bytes(b"%PDF-test")
    return build_processing_manifest(source, extraction, **options)


def test_obligations_come_from_the_core_policy_not_the_payload(tmp_path: Path):
    response = json.loads(TOOLBOX_RESPONSE.read_text(encoding="utf-8"))
    response["document"]["obligations"] = [{"id": "foreign", "kind": "toolbox-only"}]

    manifest = _build_from_response(tmp_path, response)

    assert all(o.kind != "toolbox-only" for o in manifest.obligations)


@pytest.mark.parametrize(
    ("raw_label", "text", "expected", "unread"),
    [
        # Recorded from document.structure.extract@1 on the same PDF: MinerU with
        # formula_enable, then Docling.
        pytest.param("equation", "x = 2", ("x = 2", None), False, id="mineru"),
        pytest.param("equation", r"y = 3\tag{1}", ("y = 3", "1"), False, id="mineru-numbered"),
        pytest.param("equation", None, (None, None), False, id="mineru-without-latex"),
        pytest.param("formula", "x = 2", ("x = 2", None), True, id="docling"),
        pytest.param("formula", "y = 3 (1)", ("y = 3", "1"), True, id="docling-numbered"),
    ],
)
def test_a_formula_the_extractor_read_keeps_that_origin(
    tmp_path: Path, raw_label: str, text: str | None, expected: tuple, unread: bool
) -> None:
    """``x = 2`` has no markup to show who read it (#1068)."""
    response = json.loads(TOOLBOX_RESPONSE.read_text(encoding="utf-8"))
    formula = next(item for item in response["document"]["elements"] if item["type"] == "formula")
    formula.update(raw_label=raw_label, text=text)

    manifest = _build_from_response(tmp_path, response)

    built = next(item for item in manifest.elements if item.type == "formula")
    assert (built.text, built.metadata.get("equation_number")) == expected
    assert is_unread_formula(built, manifest.source.media_type) is unread


@pytest.mark.parametrize("unusable_id", ["absent", "", None])
def test_an_element_without_a_usable_id_is_normalized_before_validation(
    tmp_path: Path, unusable_id: object
) -> None:
    """#679: single-provider payloads get the routed payload's id normalization."""
    response = json.loads(TOOLBOX_RESPONSE.read_text(encoding="utf-8"))
    element = response["document"]["elements"][3]  # "After picture", a leaf
    if unusable_id == "absent":
        element.pop("id")
    else:
        element["id"] = unusable_id

    manifest = _build_from_response(tmp_path, response)

    normalized = next(
        item for item in manifest.elements if item.text == "After picture"
    )
    assert normalized.id == "element-p1-4"
    page = next(item for item in manifest.pages if item.page_number == 1)
    assert page.element_ids == [
        "element-000001",
        "element-000002",
        "element-000003",
        "element-p1-4",
        "element-000005",
    ]
    assert validate_manifest(manifest.model_dump(mode="json", by_alias=True)) == []
    # The Toolbox response is input; normalization works on a copy.
    assert element.get("id", "absent") == unusable_id
    assert response["document"]["pages"][0]["element_ids"][3] == "element-000004"


def test_a_malformed_pages_value_is_refused(tmp_path: Path) -> None:
    """#679: a malformed envelope is refused, never repaired on the way."""
    response = json.loads(TOOLBOX_RESPONSE.read_text(encoding="utf-8"))
    response["document"]["pages"] = None
    response["document"]["elements"][3].pop("id")

    with pytest.raises(ToolboxInvalidInput):
        _build_from_response(tmp_path, response)


@pytest.mark.parametrize("suffix", [r"\tag{1}", r"\quad(1)", " (1)"])
def test_formula_number_is_preserved_before_planning(tmp_path, suffix):
    from acessilia_core.pipeline.elements import _element_to_block
    from docstruct.canonical import build_canonical_document
    from docstruct.export.markdown import document_to_markdown

    response = json.loads(TOOLBOX_RESPONSE.read_text(encoding="utf-8"))
    formula = next(e for e in response["document"]["elements"] if e["type"] == "formula")
    formula["text"] = r"x=\frac{a}{b}" + suffix
    manifest = _build_from_response(tmp_path, response)
    built = next(e for e in manifest.elements if e.id == formula["id"])
    assert built.text == r"x=\frac{a}{b}"
    assert built.metadata["equation_number"] == "1"
    block = _element_to_block(built)
    document = build_canonical_document({"pages": [{"blocks": [block]}]})
    assert r"x=\frac{a}{b}\tag{1}" in document_to_markdown(document)


def test_callout_metadata_from_the_toolbox_passes_through(tmp_path: Path):
    # The PDDL orchestrator turns these fields into note/warning blocks.
    callout = {
        "callout_id": "callout-1",
        "callout_role": "body",
        "callout_type": "warning",
        "callout_title": "Atenção",
    }
    response = json.loads(TOOLBOX_RESPONSE.read_text(encoding="utf-8"))
    element = next(
        e for e in response["document"]["elements"] if e["id"] == "element-000004"
    )
    element["metadata"].update(callout)

    manifest = _build_from_response(tmp_path, response)

    built = next(e for e in manifest.elements if e.id == "element-000004")
    assert {key: built.metadata.get(key) for key in callout} == callout


def test_generated_schema_is_draft_2020_12():
    schema = processing_manifest_schema()

    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == "urn:a11y-devs:schema:processing-manifest:1.1.0"
    assert schema["title"] == "ProcessingManifest"
    schema_on_disk = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert schema_on_disk == schema


def test_manifest_rejects_unknown_target(tmp_path: Path):
    payload = _manifest(tmp_path).model_dump(mode="json", by_alias=True)
    payload["obligations"][0]["target_ids"] = ["element-inexistente"]

    errors = validate_manifest(payload)

    assert any("unknown targets" in error for error in errors)


def test_a_non_toolbox_extraction_is_refused(tmp_path: Path):
    source = tmp_path / "sample.pdf"
    source.write_bytes(b"%PDF-test")
    extraction = SimpleNamespace(document=object(), configuration={})

    with pytest.raises(TypeError, match="Toolbox JSON extraction"):
        build_processing_manifest(source, extraction)


def test_an_extraction_without_a_document_is_refused(tmp_path: Path):
    source = tmp_path / "sample.pdf"
    source.write_bytes(b"%PDF-test")

    with pytest.raises(TypeError, match="Toolbox JSON extraction"):
        build_processing_manifest(source, SimpleNamespace(configuration={}))


#: A dotless i with a combining acute: legacy TeX output the repair targets.
LEGACY_TEXT = "Bras\u0131\u0301lia"


@pytest.mark.parametrize(("mode", "obligation"), [("repair", True), ("detect", False), ("off", False)])
def test_the_legacy_unicode_mode_reaches_the_needs(tmp_path, mode, obligation):
    """``build_processing_manifest`` carries the run's mode down to the needs it derives."""
    response = json.loads(TOOLBOX_RESPONSE.read_text(encoding="utf-8"))
    paragraph = next(e for e in response["document"]["elements"] if e["type"] == "paragraph")
    paragraph["text"] = LEGACY_TEXT

    manifest = _build_from_response(
        tmp_path, response, legacy_unicode_repair=mode, toolbox=toolbox_config()
    )

    kinds = {o.kind for o in manifest.obligations}
    assert ("repair-legacy-unicode" in kinds) is obligation


def test_process_passes_the_run_document_config_on(tmp_path, monkeypatch, structure_arrange):
    """Each of the three fields arrives under its own name."""
    from acessilia_core.agents import informational_structural

    received: dict = {}

    def record(source_path, extraction, **options):
        received.update(options)
        return "manifest"

    monkeypatch.setattr(informational_structural, "build_processing_manifest", record)
    source = tmp_path / "sample.pdf"
    source.write_bytes(b"%PDF-test")
    document = document_config(
        slide_visual_coverage=0.25, slide_fold_figure_labels=False, legacy_unicode_repair="detect"
    )

    InformationalStructuralAgent(extractor=FakeExtractor()).process(
        source, document=document, fusion=fusion_config(), toolbox=toolbox_config(),
        paths=paths_config(), operations=None, presentation=True
    )

    [sent] = structure_arrange.requests
    assert sent["presentation"]["visual_coverage"] == 0.25
    assert sent["presentation"]["fold_figure_labels"] is False
    assert received["legacy_unicode_repair"] == "detect"


@pytest.mark.asyncio
async def test_a_run_passes_its_document_config_to_the_extraction(tmp_path, monkeypatch):
    """``execute`` hands ``config.document`` to ``process``; the run stops there."""
    from core_config_support import core_config
    from pddl_support import build_orchestrator

    from acessilia_core.pipeline import preflight

    class Stop(Exception):
        pass

    received: list = []

    def process(source_path, **options):
        received.append((options["document"], options["fusion"]))
        raise Stop

    async def no_inspection(*_args, **_kwargs):
        return None

    monkeypatch.setattr(preflight, "inspect_source_media", no_inspection)
    orchestrator = build_orchestrator()
    orchestrator.information_structural = SimpleNamespace(process=process)
    run_config = core_config(document={"legacy_unicode_repair": "repair"})

    with pytest.raises(Stop):
        await orchestrator.execute(tmp_path / "doc.pdf", tmp_path, config=run_config, model_calls=current_model_calls(), ports=RunPorts.none())

    assert received == [(run_config.document, run_config.fusion)]


def test_process_passes_the_run_fusion_config_to_the_extractor_and_the_builder(
    tmp_path, monkeypatch, structure_arrange
):
    from acessilia_core.agents import informational_structural

    built: dict = {}
    operations = FakeOperations()  # the job's registry, passed through
    extracted: dict = {}

    class RecordingExtractor(FakeExtractor):
        def extract(self, path, **options):
            extracted.update(options)
            return super().extract(path)

    def record(source_path, extraction, **options):
        built.update(options)
        return "manifest"

    monkeypatch.setattr(informational_structural, "build_processing_manifest", record)
    source = tmp_path / "sample.pdf"
    source.write_bytes(b"%PDF-test")
    fusion = fusion_config(mode="dual", secondary_provider="mineru", judge_max_pages=3)
    toolbox = toolbox_config(use_artifact_store=False)
    paths = paths_config(data_dir=tmp_path / "run-data")

    InformationalStructuralAgent(extractor=RecordingExtractor()).process(
        source, document=document_config(), fusion=fusion, toolbox=toolbox, presentation=True,
        paths=paths, operations=operations
    )

    assert extracted == {
        "fusion": fusion, "toolbox": toolbox, "paths": paths, "operations": operations,
        "dual_fusion": False,
    }
    assert extracted["operations"] is operations
    assert [begin["kind"] for begin in operations.begins] == [operation_slot(structure_arrange.requests[0])]
    assert built["fusion_judge_max_pages"] == 3
