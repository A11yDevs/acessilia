"""One call arranges the structure between the extraction and the manifest (#804).

What the Core still owns around ``document.structure.arrange@1``: the request,
the verification of the answer, the secondary extraction kept for the plan, the
journal of the operation, and failing without a local arrangement.
"""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from core_config_support import core_config
from operations_support import FakeOperations
from structure_arrange_support import fake_structure_arrange_envelope, use_real_client

from acessilia_core.agents.informational_structural import InformationalStructuralAgent
from acessilia_core.logger import logger
from acessilia_core.manifest.toolbox_docstruct_capabilities import (
    digest,
    request_digest,
)
from acessilia_core.manifest.toolbox_extractor import (
    SecondaryExtraction,
    ToolboxExtraction,
)
from acessilia_core.manifest.toolbox_structure_arrange import (
    CAPABILITY,
    SlideArrangement,
    arrange_extraction,
    arrange_request,
    operation_slot,
)
from acessilia_core.ports import operation_fingerprint
from acessilia_sdk.toolbox import PROVIDER_DEFAULTS
from acessilia_sdk.toolbox.errors import (
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
)
from acessilia_sdk.toolbox.operation import (
    AUTHORITY_ID_HEADER,
    EXPECTED_AUTHORITY_ID_HEADER,
    OPERATION_ID_HEADER,
    TASK_ID_HEADER,
)
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired, automatic_recovery

NOW = datetime(2026, 12, 23, tzinfo=UTC)
BASE = "http://toolbox-render.test"
AUTHORITY = "store-arrange"
JOB, OPERATION = FakeOperations.job_id, FakeOperations.operation_id
ENDPOINT = f"{BASE}/v1/capabilities/{CAPABILITY}:execute"
RESULT = f"{BASE}/v1/operations/{OPERATION}/result"
SLIDES = SlideArrangement(visual_coverage=0.4, fold_figure_labels=False)


def _element(
    element_id: str, kind: str, page: int, order: int, top: int, text: str, level: int = 0
) -> dict[str, Any]:
    box = {"left": 60, "top": top, "right": 500, "bottom": top + 40, "coord_origin": "TOPLEFT"}
    return {
        "id": element_id, "type": kind, "raw_label": kind, "reading_order": order,
        "hierarchy_level": level, "text": text, "page_number": page,
        "provenance": [{"page_number": page, "bbox": box}],
    }


def _structure(elements: list[dict[str, Any]], pages: int) -> dict[str, Any]:
    return {
        "pages": [
            {
                "page_number": number, "width": 595, "height": 842,
                "element_ids": [item["id"] for item in elements if item["page_number"] == number],
            }
            for number in range(1, pages + 1)
        ],
        "elements": elements,
    }


def _primary() -> dict[str, Any]:
    """Two pages; the reading order and one heading level are wrong."""
    return _structure(
        [
            _element("p2", "paragraph", 1, 1, 300, "Second."),
            _element("t", "title", 1, 2, 40, "A study", 1),
            _element("h", "heading", 1, 3, 100, "Deep", 3),
            _element("q", "paragraph", 2, 4, 100, "The primary reading."),
        ],
        pages=2,
    )


def _extraction(
    data_dir: Path, *, routes: tuple[str, ...] | None = None, route_pages: bool = True
) -> ToolboxExtraction:
    document: dict[str, Any] = {
        "status": "succeeded", "provider": "docling", "document": {"title": "A", **_primary()},
    }
    secondary = None
    if routes is not None:
        document["fusion_evidence"] = {
            "decisions": {"kept": 1},
            "pages": [
                {"page_number": number, "stats": {"route": route}}
                for number, route in enumerate(routes, start=1)
            ],
        }
        secondary = SecondaryExtraction(
            provider="mineru",
            payload={
                "document": _structure(
                    [_element("q", "paragraph", 2, 1, 100, "The secondary reading.")], pages=2
                )
            },
            data_dir=data_dir,
            route_pages=route_pages,
        )
    return ToolboxExtraction(
        document=document, started_at=NOW, completed_at=NOW, duration_ms=1,
        version="test", configuration={}, secondary=secondary,
    )


def _arrange(tmp_path: Path, extraction=None, *, operations=None, slides=None, toolbox=None):
    return arrange_extraction(
        tmp_path / "lecture.v2.pdf",
        extraction or _extraction(tmp_path),
        toolbox=core_config(toolbox=toolbox or {}).toolbox,
        operations=operations,
        refine_reading_order=True,
        slides=slides,
    )


def _process(tmp_path: Path, extraction: ToolboxExtraction, **options: Any):
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.4 arrange")
    config = core_config(paths={"data_dir": tmp_path})
    agent = InformationalStructuralAgent(
        extractor=SimpleNamespace(extract=lambda *_args, **_kwargs: extraction)
    )
    return agent.process(
        source, document=config.document, fusion=config.fusion, toolbox=config.toolbox,
        paths=config.paths, operations=None, **options,
    )


# --- the request ---------------------------------------------------------------


def test_the_request_carries_the_extraction_and_the_run_options(tmp_path):
    extraction = _extraction(tmp_path, routes=("docling", "mineru"))

    request = arrange_request(
        tmp_path / "lecture.v2.pdf", extraction, refine_reading_order=True, slides=SLIDES
    )

    assert request["contract"] == "structure-arrange@1"
    assert request["structure"] == _primary()
    assert request["refine_reading_order"] is True
    assert request["page_routing"] == {
        "secondary_provider": "mineru",
        "secondary": extraction.secondary.payload["document"],
        "page_evidence": extraction.document["fusion_evidence"]["pages"],
    }
    presentation = request["presentation"]
    assert (presentation["visual_coverage"], presentation["fold_figure_labels"]) == (0.4, False)
    assert presentation["file_stem"] == "lecture.v2"
    assert "{number}" in presentation["texts"]["heading"]
    assert "{number}" in presentation["texts"]["heading_with_title"]
    assert "{title}" in presentation["texts"]["heading_with_title"]


@pytest.mark.parametrize("name", [".pdf", "  .pdf"])
def test_a_file_named_only_by_its_extension_still_titles_the_deck(tmp_path, name):
    request = arrange_request(
        tmp_path / name, _extraction(tmp_path), refine_reading_order=True, slides=SLIDES
    )

    assert request["presentation"]["file_stem"] == name


def test_an_unrouted_extraction_asks_for_no_routing(tmp_path):
    single = _extraction(tmp_path)
    disabled = _extraction(tmp_path, routes=("docling", "mineru"), route_pages=False)

    for extraction in (single, disabled):
        request = arrange_request(
            tmp_path / "a.pdf", extraction, refine_reading_order=True, slides=None
        )
        assert request["page_routing"] is None
        assert request["presentation"] is None


def test_only_a_toolbox_extraction_is_arranged(tmp_path, structure_arrange):
    extraction = SimpleNamespace(document=object(), secondary=None)

    with pytest.raises(TypeError, match="Toolbox JSON extraction"):
        _arrange(tmp_path, extraction)
    assert structure_arrange.requests == []


# --- the manifest --------------------------------------------------------------


@pytest.mark.parametrize("presentation", [False, True])
def test_the_manifest_is_built_from_one_call_and_its_facts(
    tmp_path, structure_arrange, structure_repair, presentation
):
    manifest = _process(tmp_path, _extraction(tmp_path), presentation=presentation)

    assert len(structure_arrange.requests) == 1
    assert (structure_arrange.requests[0]["presentation"] is not None) is presentation
    # The heading facts came with the arrangement: nobody asks for them again.
    assert structure_repair.operations("detect_heading_gaps") == []
    if not presentation:
        assert [item.id for item in manifest.elements] == ["t", "h", "p2", "q"]
        assert [item.reading_order for item in manifest.elements] == [1, 2, 3, 4]
        assert "obligation-repair-heading-h" in {item.id for item in manifest.obligations}


@pytest.mark.parametrize(
    "error",
    [
        ToolboxProviderUnavailable("down"),
        ToolboxInvalidInput("refused"),
        ToolboxOperationCancelled("cancelled"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_a_failed_call_ends_the_manifest_without_a_local_arrangement(
    tmp_path, structure_arrange, error
):
    structure_arrange.fail_with = error

    with pytest.raises(type(error)) as raised:
        _process(tmp_path, _extraction(tmp_path, routes=("docling", "mineru")))

    assert raised.value is error
    assert raised.value.capability == CAPABILITY
    assert len(structure_arrange.requests) == 1
    assert not (tmp_path / "artifacts").exists()


def test_a_cancelled_run_is_not_swallowed(tmp_path, structure_arrange):
    structure_arrange.fail_with = asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        _process(tmp_path, _extraction(tmp_path))


# --- the answer ----------------------------------------------------------------


def _redigest(answer: dict[str, Any]) -> None:
    """Sign the changed document, so only the check under test can refuse it."""
    answer["binding"]["document_digest"] = digest(answer["document"])


def _set(*path: Any, value: Any, sign: bool = False):
    def mutate(answer: dict[str, Any]) -> None:
        target: Any = answer
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        if sign:
            _redigest(answer)

    return mutate


def _drop_last_element(answer: dict[str, Any]) -> None:
    answer["document"]["elements"].pop()
    _redigest(answer)


def _repeat(*path: str):
    def mutate(answer: dict[str, Any]) -> None:
        items = answer[path[0]][path[1]]
        items.append(deepcopy(items[0]))

    return mutate


def _routing_not_done(answer: dict[str, Any]) -> None:
    """The primary document, reported as if no page had been sent elsewhere."""
    _document_not_routed(answer)
    routing = answer["page_routing"]
    routing.update(routed_pages=[], missing_pages=[], replaced_primary_pages=[])
    del routing["page_evidence"][1]["stats"]["applied"]


def _routed_page_reported_missing(answer: dict[str, Any]) -> None:
    _routing_not_done(answer)
    answer["page_routing"]["missing_pages"] = [2]


def _document_not_routed(answer: dict[str, Any]) -> None:
    """The primary reading left on the routed page, under a correct report."""
    [element] = [e for e in answer["document"]["elements"] if e["page_number"] == 2]
    element.update(text="The primary reading.", metadata={})
    _redigest(answer)


INVALID = {
    "contract": _set("contract", value="structure-arrange@2"),
    "another-request": _set("binding", "input_digest", value="0" * 64),
    "another-composition": _set("binding", "versions", "composition", value="structure-arrange/9"),
    "no-binding": _set("binding", value=None),
    "document-changed": _set("document", "elements", 0, "text", value="Changed."),
    "no-document": _set("document", value=None),
    "outside-the-model": _set("document", "elements", 0, "type", value="nonsense", sign=True),
    "unknown-parent": _set("document", "elements", 0, "parent_id", value="ghost", sign=True),
    "page-lists-an-absent-element": _drop_last_element,
    "page-omits-its-element": _set("document", "pages", 0, "element_ids", value=[], sign=True),
    "counts": _set("counts", "element_count", value=99),
    "reading-order": _set("facts", "reading_order", value=["t"]),
    "no-facts": _set("facts", value=None),
    "gap-of-an-absent-element": _set("facts", "heading_gaps", 0, "element_id", value="ghost"),
    "gap-at-another-level": _set("facts", "heading_gaps", 0, "current_level", value=5),
    "gap-after-another-level": _set("facts", "heading_gaps", 0, "previous_level", value=9),
    "gap-with-a-text-level": _set("facts", "heading_gaps", 0, "previous_level", value="1"),
    "gap-with-a-boolean-level": _set("facts", "heading_gaps", 0, "previous_level", value=True),
    "repeated-gap": _repeat("facts", "heading_gaps"),
    "malformed-gap": _set("facts", "heading_gaps", value=[{}]),
    "no-routing": _set("page_routing", value=None),
    "routing-for-another-provider": _set("page_routing", "secondary_provider", value="docling"),
    "routing-of-an-unknown-page": _set("page_routing", "routed_pages", value=[2, 7]),
    "replaced-page-not-routed": _set("page_routing", "routed_pages", value=[]),
    "page-routed-and-missing": _set("page_routing", "missing_pages", value=[2]),
    "another-evidence": _set(
        "page_routing", "page_evidence", 0, "stats", value={"route": "mineru"}
    ),
    "routing-not-done": _routing_not_done,
    "routed-page-reported-missing": _routed_page_reported_missing,
    "document-not-routed": _document_not_routed,
    "applied-by-another-provider": _set(
        "page_routing", "page_evidence", 1, "stats", "applied", value="docling"
    ),
    "applied-omitted": _set(
        "page_routing", "page_evidence", 1, "stats", value={"route": "mineru"}
    ),
    "applied-on-a-page-not-routed": _set(
        "page_routing", "page_evidence", 0, "stats", "applied", value="mineru"
    ),
    "replaced-elements-changed": _set(
        "page_routing", "replaced_primary_pages", 0, "elements", 0, "text", value="Invented."
    ),
    "replaced-elements-omitted": _set(
        "page_routing", "replaced_primary_pages", 0, "elements", value=[]
    ),
    "replaced-page-omitted": _set("page_routing", "replaced_primary_pages", value=[]),
    "replaced-page-repeated": _repeat("page_routing", "replaced_primary_pages"),
    "routed-page-repeated": _repeat("page_routing", "routed_pages"),
    "malformed-routing": _set("page_routing", "replaced_primary_pages", value=[{}]),
}


@pytest.mark.parametrize("mutate", INVALID.values(), ids=INVALID.keys())
def test_an_invalid_answer_is_refused_before_anything_is_written(
    tmp_path, structure_arrange, mutate
):
    structure_arrange.mutate = mutate
    extraction = _extraction(tmp_path, routes=("docling", "mineru"))
    before = deepcopy(extraction.document)

    with pytest.raises(ToolboxProviderOutputInvalid) as raised:
        _arrange(tmp_path, extraction)

    assert raised.value.capability == CAPABILITY
    assert extraction.document == before
    assert not (tmp_path / "artifacts").exists()


ROUTING_CASES = [
    name for name in INVALID
    if name.startswith(("rout", "replaced", "applied", "page-routed", "another-evidence"))
]


@pytest.mark.parametrize("name", ROUTING_CASES)
def test_a_contradictory_routing_is_what_refuses_the_answer(tmp_path, structure_arrange, name):
    structure_arrange.mutate = INVALID[name]

    with pytest.raises(ToolboxProviderOutputInvalid, match="page routing|routed page"):
        _arrange(tmp_path, _extraction(tmp_path, routes=("docling", "mineru")))


@pytest.mark.parametrize(
    "mutate",
    [
        _set("page_routing", "missing_pages", value=[]),
        _set("page_routing", "routed_pages", value=[1]),
        _set("page_routing", "page_evidence", 0, "stats", "applied", value="mineru"),
    ],
    ids=["not-reported", "reported-as-routed", "marked-as-applied"],
)
def test_a_page_the_secondary_misses_must_be_reported_as_missing(
    tmp_path, structure_arrange, mutate
):
    structure_arrange.mutate = mutate

    with pytest.raises(ToolboxProviderOutputInvalid, match="page routing"):
        _arrange(tmp_path, _extraction(tmp_path, routes=("mineru", "docling")))


def test_a_routing_nobody_asked_for_is_refused(tmp_path, structure_arrange):
    structure_arrange.mutate = _set("page_routing", value={"secondary_provider": "mineru"})

    with pytest.raises(ToolboxProviderOutputInvalid, match="nobody asked for"):
        _arrange(tmp_path)


# --- the page routing ----------------------------------------------------------


def _record(arranged) -> dict[str, Any]:
    kept = arranged.extraction.document["secondary_extraction"]
    return json.loads(Path(kept["path"]).read_text(encoding="utf-8"))


def test_a_routed_page_keeps_its_evidence_and_the_replaced_elements(tmp_path, structure_arrange):
    extraction = _extraction(tmp_path, routes=("docling", "mineru"))
    secondary = deepcopy(extraction.secondary.payload)

    arranged = _arrange(tmp_path, extraction)

    document = arranged.extraction.document
    texts = {item["text"] for item in document["document"]["elements"]}
    assert "The secondary reading." in texts and "The primary reading." not in texts
    evidence = document["fusion_evidence"]
    assert evidence["decisions"] == {"kept": 1}
    assert [page["stats"].get("applied") for page in evidence["pages"]] == [None, "mineru"]
    record = _record(arranged)
    assert (record["provider"], record["document"]) == ("mineru", secondary)
    assert list(record["replaced_primary_pages"]) == ["2"]
    [replaced] = record["replaced_primary_pages"]["2"]
    assert replaced["text"] == "The primary reading."
    assert arranged.extraction.secondary is None


def test_without_routing_only_the_secondary_extraction_is_kept(tmp_path, structure_arrange):
    arranged = _arrange(
        tmp_path, _extraction(tmp_path, routes=("docling", "mineru"), route_pages=False)
    )

    assert set(_record(arranged)) == {"provider", "document"}
    assert arranged.extraction.document["fusion_evidence"]["pages"][1]["stats"] == {
        "route": "mineru"
    }


def test_a_page_the_secondary_misses_stays_and_is_reported(tmp_path, structure_arrange):
    warnings: list[str] = []
    sink = logger.add(lambda message: warnings.append(str(message)), level="WARNING")
    try:
        arranged = _arrange(tmp_path, _extraction(tmp_path, routes=("mineru", "docling")))
    finally:
        logger.remove(sink)

    assert any("has no elements on pages [1]" in message for message in warnings)
    assert "t" in {item["id"] for item in arranged.extraction.document["document"]["elements"]}
    assert "replaced_primary_pages" not in _record(arranged)


def test_an_unwritable_secondary_file_does_not_fail_the_manifest(tmp_path, structure_arrange):
    (tmp_path / "artifacts").write_text("not a directory", encoding="utf-8")

    arranged = _arrange(tmp_path, _extraction(tmp_path, routes=("docling", "mineru")))

    assert arranged.extraction.document["secondary_extraction"] == {}


# --- the journal ---------------------------------------------------------------


@pytest.fixture
def wire(monkeypatch):
    use_real_client(monkeypatch)


def _request(tmp_path: Path) -> dict[str, Any]:
    return arrange_request(
        tmp_path / "lecture.v2.pdf", _extraction(tmp_path), refine_reading_order=True, slides=None
    )


def test_the_call_is_journaled_under_the_slot_of_its_request(tmp_path, respx_mock, wire):
    operations = FakeOperations()
    respx_mock.get(f"{BASE}/v1/operations/authority").respond(
        200, headers={AUTHORITY_ID_HEADER: AUTHORITY}, json={"authority_id": AUTHORITY}
    )
    execute = respx_mock.post(ENDPOINT).respond(
        200, headers={AUTHORITY_ID_HEADER: AUTHORITY},
        json=fake_structure_arrange_envelope(_request(tmp_path)),
    )

    _arrange(tmp_path, operations=operations, toolbox={"verify_authority": True})

    assert operations.begins == [{
        "kind": operation_slot(_request(tmp_path)),
        "authority": None,
        "capability": CAPABILITY,
        "request_fingerprint": operation_fingerprint(
            CAPABILITY, input_digest=request_digest(_request(tmp_path)), use_remote_cache=False
        ),
        "verify_authority": True,
    }]
    assert execute.call_count == 1
    sent = execute.calls.last.request
    assert sent.headers[TASK_ID_HEADER] == JOB
    assert sent.headers[OPERATION_ID_HEADER] == OPERATION
    assert sent.headers[EXPECTED_AUTHORITY_ID_HEADER] == AUTHORITY
    assert operations.submitted[0]["authority"] == AUTHORITY
    assert operations.finished == [(OPERATION, "finished", True)]


def test_a_call_without_an_answer_leaves_the_row_unresolved(tmp_path, respx_mock, wire):
    """The Toolbox may still finish it, so a recovery can read its result."""
    operations = FakeOperations()
    respx_mock.post(ENDPOINT).mock(side_effect=httpx.ReadTimeout("no answer"))

    with pytest.raises(Exception) as raised:
        _arrange(tmp_path, operations=operations)

    assert raised.value.capability == CAPABILITY
    assert len(operations.submitted) == 1
    assert operations.finished == [(OPERATION, "unresolved", True)]


def test_automatic_recovery_reads_the_retained_answer(tmp_path, respx_mock, wire):
    operations = FakeOperations(authority=AUTHORITY, verify_authority=True)
    read = respx_mock.get(RESULT).respond(
        200, headers={AUTHORITY_ID_HEADER: AUTHORITY},
        json={
            **fake_structure_arrange_envelope(_request(tmp_path)),
            "operation_id": OPERATION, "authority_id": AUTHORITY,
            "contract_version": "operations.v1-candidate", "capability": f"{CAPABILITY}@1",
            "capability_version": 1, "task_id": JOB,
            "provider": PROVIDER_DEFAULTS["toolbox_structure_arrange_provider"],
        },
    )
    execute = respx_mock.post(ENDPOINT)

    with automatic_recovery():
        arranged = _arrange(tmp_path, operations=operations, toolbox={"verify_authority": True})

    assert (read.call_count, execute.call_count) == (1, 0)
    assert [gap.element_id for gap in arranged.heading_gaps] == ["h"]


def test_automatic_recovery_admits_no_new_arrangement(tmp_path, respx_mock, wire):
    """No row to recover: the job suspends, and nothing is arranged locally."""
    execute = respx_mock.post(ENDPOINT)

    with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired) as raised:
        _arrange(
            tmp_path,
            operations=FakeOperations(journaled=False),
            toolbox={"verify_authority": True},
        )

    assert raised.value.reason == "journal_correlation_unavailable"
    assert execute.call_count == 0
