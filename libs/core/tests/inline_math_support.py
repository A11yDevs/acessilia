"""Test-only stand-in for ``document.math.mark_inline@1`` (#1132, C-09).

The capability's ``docstruct-math`` provider is the docstruct code the Core
used to run in process, so this stand-in reruns it over the wire request's
plain-dict payloads: the same detection, the same splice into prose and table
cells, and the same overlay claiming (a written run overlapping an overlay's
box on its page). A test that wants a failure, or to inspect the request,
installs :class:`InlineMathRecorder`; the differential Toolbox reuses
:func:`fake_inline_math` with the case's text layer.

Every element and overlay carries the caller's ``input_fingerprint``, echoed
verbatim: the capability never recomputes consumer identity, and neither does
this stand-in.
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from acessilia_sdk.toolbox.clients.inline_math import ToolboxInlineMathClient
from docstruct.geometry.boxes import boxes_overlap
from docstruct.tables.ast import TABLE_SECTIONS
from docstruct.text.inline_math import (
    InlineMathDetection,
    InlineMathRun,
    assign_runs_to_cells,
    detect_inline_math_by_page,
    splice_inline_math,
)

CONTRACT = "inline-math@1"
DOCSTRUCT_VERSION = "0.0.0-test"
PYMUPDF_VERSION = "0.0.0-test"
RUNTIME_VERSION = "0.0.0-test"


@dataclass(frozen=True)
class TopLeftBox:
    """A ``Placement`` box in the capability's end-to-end TOPLEFT origin."""

    left: float
    top: float
    right: float
    bottom: float
    coord_origin: str = "TOPLEFT"


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def binding(request: dict, span_source_digest: str) -> dict:
    """The published ``binding``: a request fingerprint and opaque versions."""
    versions = {
        "docstruct": DOCSTRUCT_VERSION,
        "docstruct_math": DOCSTRUCT_VERSION,
        "pymupdf": PYMUPDF_VERSION,
        "runtime": RUNTIME_VERSION,
        "span_source_digest": span_source_digest,
    }
    return {
        "request_fingerprint": digest({"request": request, "versions": versions}),
        "versions": versions,
    }


def _placements(element: dict) -> list[tuple[int, TopLeftBox]]:
    return [
        (placement["page_number"], TopLeftBox(*placement["bbox"]))
        for placement in element.get("placements") or ()
    ]


def _usable_spans(spans: dict[int, dict], pages: tuple[int, ...]) -> bool:
    for page_number in pages:
        page = spans.get(page_number)
        if page is None:
            continue
        if any(line.get("spans") for line in page.get("lines") or ()):
            return True
    return False


def _table_cells(table_ast: dict) -> list[dict]:
    cells: list[dict] = []
    for section_name in TABLE_SECTIONS:
        for row in table_ast.get(section_name) or ():
            if not isinstance(row, dict):
                continue
            for cell in row.get("cells") or ():
                if isinstance(cell, dict) and isinstance(cell.get("text"), str):
                    cells.append(cell)
    return cells


def _splice_prose(element: dict, detection: InlineMathDetection):
    if element.get("text") is None:
        return None, [], len(detection.runs)
    spliced = splice_inline_math(element["text"], detection)
    return spliced.text, list(spliced.marked), len(spliced.unmatched)


def _splice_table(table_ast: dict, detection: InlineMathDetection):
    spliced = copy.deepcopy(table_ast)
    cells = _table_cells(spliced)
    detections, left_out = assign_runs_to_cells(detection, [cell["text"] for cell in cells])
    marked: list[InlineMathRun] = []
    unmatched = len(left_out)
    for cell, cell_detection in zip(cells, detections, strict=True):
        if not cell_detection.runs:
            continue
        result = splice_inline_math(cell["text"], cell_detection)
        cell["text"] = result.text
        marked.extend(result.marked)
        unmatched += len(result.unmatched)
    return spliced, marked, unmatched


def _unchanged(element: dict, status: str) -> dict:
    return {
        "contract": CONTRACT,
        "binding": {},
        "status": status,
        "stats": {"elements": len(element.get("elements") or ()), "marked": 0, "unmatched": 0},
        "results": [
            {
                "id": item["id"],
                "input_fingerprint": item["input_fingerprint"],
                "changed": False,
                "text": item.get("text"),
                "table_ast": item.get("table_ast"),
                "matched_runs": 0,
                "unmatched_runs": 0,
            }
            for item in element.get("elements") or ()
        ],
        "claimed_overlays": [],
    }


def _claimed(overlays: list[dict], written: dict[str, list[InlineMathRun]]) -> list[dict]:
    claims: list[dict] = []
    for overlay in overlays:
        for host_id, runs in written.items():
            if any(
                run.page == overlay["page_number"] and boxes_overlap(overlay["bbox"], run.bbox)
                for run in runs
            ):
                claims.append(
                    {
                        "overlay_id": overlay["id"],
                        "host_id": host_id,
                        "outcome": "inline-math",
                        "input_fingerprint": overlay["input_fingerprint"],
                    }
                )
                break
    return claims


def fake_inline_math(
    request: dict,
    spans: dict[int, dict] | None = None,
    *,
    span_source_digest: str = "sha256:" + "a" * 64,
) -> dict:
    """One ``inline-math@1`` result document, computed by the docstruct stand-in.

    ``spans`` is the text layer per page, in ``text-spans@1`` shape (TOPLEFT).
    """
    elements = request["elements"]
    overlays = request.get("overlay_candidates") or []
    pages = tuple(sorted(set(request.get("pages") or ())))
    bound = binding(request, span_source_digest)
    if request.get("policy", "fonts") == "off":
        document = _unchanged(request, "marked")
        document["binding"] = bound
        return document
    spans = spans or {}
    if not _usable_spans(spans, pages):
        document = _unchanged(request, "spans_unavailable")
        document["binding"] = bound
        return document
    results: list[dict] = []
    written: dict[str, list[InlineMathRun]] = {}
    for element in elements:
        if not element.get("placements"):
            results.append(
                {
                    "id": element["id"],
                    "input_fingerprint": element["input_fingerprint"],
                    "changed": False,
                    "text": element.get("text"),
                    "table_ast": element.get("table_ast"),
                    "matched_runs": 0,
                    "unmatched_runs": 0,
                }
            )
            continue
        detection = detect_inline_math_by_page(_placements(element), spans, {})
        table_ast = element.get("table_ast")
        if element["type"] == "table" and table_ast is not None:
            table_ast, marked, unmatched = _splice_table(table_ast, detection)
            text = element.get("text")
            changed = table_ast != element["table_ast"]
        else:
            text, marked, unmatched = _splice_prose(element, detection)
            changed = text != element.get("text")
        if marked:
            written[element["id"]] = marked
        results.append(
            {
                "id": element["id"],
                "input_fingerprint": element["input_fingerprint"],
                "changed": changed,
                "text": text,
                "table_ast": table_ast,
                "matched_runs": len(marked),
                "unmatched_runs": unmatched,
            }
        )
    return {
        "contract": CONTRACT,
        "binding": bound,
        "status": "marked",
        "stats": {
            "elements": len(results),
            "marked": sum(result["matched_runs"] for result in results),
            "unmatched": sum(result["unmatched_runs"] for result in results),
        },
        "results": results,
        "claimed_overlays": _claimed(overlays, written),
    }


@dataclass
class InlineMathRecorder:
    """Records the requests the Core sends, and answers them as the Toolbox would."""

    #: The text layer per page the stand-in reads, in ``text-spans@1`` shape.
    spans: dict[int, dict] = field(default_factory=dict)
    #: The canonical source digest the binding must report; the tests'
    #: manifests hash to ``"a" * 64``.
    span_source_digest: str = "sha256:" + "a" * 64
    #: Every request sent, in order.
    requests: list[dict] = field(default_factory=list)
    #: An error the stand-in raises instead of answering, once set.
    error: BaseException | None = None
    #: Overrides the answer document, for a contract-violation test.
    answer: dict | None = None
    #: Called inside the call, before the answer is computed: a test uses it to
    #: change the manifest between the request and its answer (a stale item).
    on_call: Any = None
    #: Applied to the computed answer document, to make it violate its contract.
    mutate_answer: Any = None
    #: The artifact ids and file paths each call was given.
    artifact_ids: list[str | None] = field(default_factory=list)
    file_paths: list[Any] = field(default_factory=list)

    @property
    def pages_seen(self) -> list[list[int]]:
        """The ``pages`` of every request sent, in order."""
        return [request["pages"] for request in self.requests]

    async def call(self, parameters: dict, *, file_path=None, artifact_id=None, use_remote_cache=None):
        self.requests.append(parameters)
        self.artifact_ids.append(artifact_id)
        self.file_paths.append(file_path)
        if self.on_call is not None:
            self.on_call()
        if self.error is not None:
            raise self.error
        if self.answer is not None:
            return {"status": "succeeded", "document": self.answer}
        # The Core sends the source artifact id when it has one whose digest
        # is the manifest's source; the binding must report that same digest.
        digest = (
            artifact_id
            if isinstance(artifact_id, str) and artifact_id.startswith("sha256:")
            else self.span_source_digest
        )
        document = fake_inline_math(parameters, self.spans, span_source_digest=digest)
        if self.mutate_answer is not None:
            document = self.mutate_answer(document)
        return {"status": "succeeded", "document": document}

    def install(self, monkeypatch) -> InlineMathRecorder:
        monkeypatch.setattr(ToolboxInlineMathClient, "mark_inline_math", self.call)
        return self


__all__ = [
    "CONTRACT",
    "InlineMathRecorder",
    "TopLeftBox",
    "binding",
    "canonical_json",
    "digest",
    "fake_inline_math",
]
