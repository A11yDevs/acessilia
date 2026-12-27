"""TXT and HTML come from the Toolbox (AEP-0002, task 12A-2).

The Core's own renderers are gone: what it sends, what it accepts back and what
it leaves on disk when something fails are the contract now.
"""

import ast
import json
from copy import deepcopy
from pathlib import Path

import httpx
import pytest
from canonical_export_support import (
    CanonicalExportRecorder,
    HttpToolbox,
    ast_of,
    rendered,
    use_real_transport,
)
from core_config_support import export_config, toolbox_config
from operations_support import FakeOperations

import acessilia_core
from acessilia_core.export import (
    canonical_export as module,
    delivery_operations as module_operations,
)
from acessilia_core.export.markers import object_marker_words
from acessilia_core.export.pandoc_exporter import export_accessible_document
from acessilia_core.i18n import reset_request_locale, set_request_locale
from acessilia_sdk.toolbox import (
    ToolboxContractViolation,
    ToolboxError,
    ToolboxProviderUnavailable,
)
from acessilia_sdk.toolbox.clients.canonical_export import document_digest
from docstruct.canonical import sanitize_canonical_document
from docstruct.export.html import document_to_html
from docstruct.export.txt import document_to_txt_lines

REFERENCES = json.loads(
    (Path(__file__).parent / "fixtures/canonical_export/local-renderers.json").read_text(encoding="utf-8")
)["cases"]
BASE_URL = "http://toolbox.test"
TOOLBOX = toolbox_config(base_url=BASE_URL, base_urls="", retries=0)


def _document(**fields) -> dict:
    block = {"id": "p", "type": "paragraph", "text": "Hello"}
    section = {"id": "s", "title": "Section", "level": 1, "blocks": [block]}
    return {
        "schema_version": "1.0.0", "id": "doc-1", "title": "Title", "language": "en-US",
        "sections": [section], **fields,
    }


def _export(document, output, format_name="txt", **options):
    return export_accessible_document(
        document, output, format_name=format_name, toolbox=TOOLBOX, **options
    )


@pytest.fixture
def http_toolbox(monkeypatch, respx_mock) -> HttpToolbox:
    use_real_transport(monkeypatch)
    return HttpToolbox(respx_mock, BASE_URL)


@pytest.mark.parametrize("name", REFERENCES)
@pytest.mark.parametrize("format_name", ["txt", "html"])
@pytest.mark.parametrize("markers", [False, True], ids=["plain", "markers"])
@pytest.mark.parametrize("locale", ["pt_BR", "en"])
def test_the_files_are_the_ones_the_local_renderers_wrote(tmp_path, name, format_name, markers, locale):
    case = REFERENCES[name]
    token = set_request_locale(locale)
    try:
        output = _export(
            case["document"], tmp_path / "file", format_name, title="doc",
            object_markers=object_marker_words(markers, export_config()),
        )
    finally:
        reset_request_locale(token)
    expected = case["files"][f"{locale}.{'markers' if markers else 'plain'}.{format_name}"]
    assert output.read_bytes() == expected.encode("utf-8")


@pytest.mark.parametrize("name", REFERENCES)
def test_a_second_normalization_and_the_metadata_change_nothing(name):
    """The Toolbox normalizes again and never sees ``metadata``."""
    document = {**REFERENCES[name]["document"], "metadata": {"page_payload": ["private"]}}
    once = sanitize_canonical_document(document)
    sent = module.outbound_document(once, "html")

    assert sanitize_canonical_document(deepcopy(once)) == once
    assert "metadata" in once and "metadata" not in sent
    assert document_to_txt_lines(sent) == document_to_txt_lines(once)
    assert document_to_html(sent) == document_to_html(once)


@pytest.mark.parametrize("format_name", ["txt", "html"])
def test_the_request_carries_the_unfiltered_document_and_no_metadata(
    canonical_export: CanonicalExportRecorder, tmp_path, format_name
):
    document = _document(metadata={"pages": ["private"]})
    document["sections"][0]["blocks"].append(
        {"id": "t", "type": "paragraph", "text": "Audit", "verbosity": "technical"}
    )
    before = deepcopy(document)

    output = _export(document, tmp_path / "file", format_name)

    [request] = canonical_export.requests
    normalized = sanitize_canonical_document(document)
    del normalized["metadata"]
    normalized["id"] = "document"  # not the one drawn for this delivery
    assert request["document"] == normalized
    assert request["source"] == {
        "document_id": "document",
        "revision": document_digest(normalized),
        "digest": document_digest(normalized),
    }
    authorization = request["authorization"]
    assert (request["format"], authorization["profile"]) == (format_name, format_name)
    assert authorization["recovery"] == "none"
    assert authorization["options"]["lang"] == "en-US"
    assert set(authorization["options"].get("labels", {})) == (
        {"table_of_contents", "image_description", "table_region"} if format_name == "html" else set()
    )
    # The Toolbox applies the profile: only TXT leaves technical blocks out.
    assert ("Audit" in output.read_text(encoding="utf-8")) is (format_name == "html")
    assert document == before


def test_only_html_carries_the_embedded_pictures(canonical_export: CanonicalExportRecorder, tmp_path):
    """TXT shows no picture: without them its request is small and its text is the same."""
    source = "data:image/png;base64,iVBORw0KGgo="
    document = _document()
    picture = {"id": "i", "type": "image", "alt_text": "A chart", "metadata": {"src": source, "page": 1}}
    formula = {"id": "m", "type": "math", "text": "x=1", "metadata": {"src": source}}
    document["sections"][0]["blocks"] += [picture, formula]
    child = {"id": "c", "title": "Child", "level": 2, "blocks": [{**picture, "id": "i2"}]}
    document["sections"][0]["children"] = [child]
    before = deepcopy(document)

    text = _export(document, tmp_path / "file.txt").read_text(encoding="utf-8")
    html = _export(document, tmp_path / "file.html", "html").read_text(encoding="utf-8")

    txt_request, html_request = canonical_export.requests
    assert source not in json.dumps(txt_request)
    assert txt_request["document"]["sections"][0]["blocks"][1]["metadata"]["page"] == 1
    normalized = sanitize_canonical_document(document)
    assert text == "\n".join(document_to_txt_lines(normalized)).strip()
    assert "A chart" in text
    assert json.dumps(html_request).count(source) == 3
    assert html.count(source) == 2
    assert txt_request["source"]["digest"] != html_request["source"]["digest"]
    assert document == before


def test_the_receipt_is_reported_and_not_downloaded(http_toolbox, tmp_path):
    receipts = []
    _export(_document(), tmp_path / "file", on_receipt=receipts.append)

    [answer] = http_toolbox.answers
    assert receipts == [answer["document"]["receipt"]["artifact_id"]]
    assert http_toolbox.downloads == [answer["document"]["artifact"]["artifact_id"]]


def _set(path, value):
    def change(answer):
        target = answer
        for key in path[:-1]:
            target = target[key]
        if value is None:
            del target[path[-1]]
        else:
            target[path[-1]] = value

    return change


@pytest.mark.parametrize("change", [
    pytest.param(_set(("provenance", "provider_version"), "1.0.1"), id="provider"),
    pytest.param(_set(("provenance", "provider_version"), None), id="no-provider"),
    pytest.param(_set(("provenance", "model_versions", "provider"), "9.9.9"), id="provider-disagrees"),
    pytest.param(_set(("provenance", "model_versions", "composition"), "canonical-export/1.2.0"), id="composition"),
    pytest.param(_set(("provenance", "model_versions", "composition"), None), id="no-composition"),
    pytest.param(_set(("provenance", "model_versions", "docstruct"), "0.6.9"), id="docstruct"),
    pytest.param(_set(("provenance", "model_versions", "docstruct"), None), id="no-docstruct"),
    pytest.param(_set(("provenance", "model_versions"), None), id="no-versions"),
    pytest.param(_set(("provenance", "input_fingerprints"), ["sha256:" + "0" * 64]), id="request"),
    pytest.param(_set(("document", "source", "document_id"), "other"), id="source"),
    pytest.param(_set(("document", "source", "revision"), "other"), id="revision"),
    pytest.param(_set(("document", "source", "digest"), "sha256:" + "0" * 64), id="hash"),
    pytest.param(_set(("document", "format"), "html"), id="format"),
    pytest.param(_set(("document", "profile"), "html"), id="profile"),
])
@pytest.mark.parametrize("existing", [False, True], ids=["new", "existing"])
def test_an_answer_the_core_does_not_accept_leaves_no_file(http_toolbox, tmp_path, change, existing):
    http_toolbox.change = change
    output = tmp_path / "file.txt"
    if existing:
        output.write_bytes(b"previous")

    with pytest.raises(ToolboxContractViolation):
        _export(_document(), output)

    _assert_untouched(tmp_path, output, existing)


@pytest.mark.parametrize("existing", [False, True], ids=["new", "existing"])
def test_swapped_bytes_leave_no_file(http_toolbox, tmp_path, existing):
    http_toolbox.swap = lambda content: b"X" * len(content)
    output = tmp_path / "file.txt"
    if existing:
        output.write_bytes(b"previous")

    with pytest.raises(ToolboxContractViolation):
        _export(_document(), output)

    _assert_untouched(tmp_path, output, existing)


@pytest.mark.parametrize("failure", [httpx.ConnectError("offline"), httpx.Response(503, json={"code": "unavailable", "message": "down"})])
def test_an_unavailable_toolbox_has_no_local_fallback(http_toolbox, tmp_path, failure):
    http_toolbox.failure = failure
    with pytest.raises(ToolboxProviderUnavailable):
        _export(_document(), tmp_path / "file.txt")
    assert not list(tmp_path.iterdir())


def test_a_document_the_toolbox_refuses_leaves_no_file(http_toolbox, tmp_path):
    http_toolbox.failure = httpx.Response(422, json={"code": "invalid_input", "message": "refused"})
    with pytest.raises(ToolboxError):
        _export(_document(), tmp_path / "file.txt")
    assert not list(tmp_path.iterdir())


def test_an_invalid_document_is_refused_before_the_call(canonical_export, tmp_path):
    document = _document()
    document["sections"][0]["blocks"][0]["type"] = "not-a-type"
    with pytest.raises(ValueError):
        _export(document, tmp_path / "file.txt")
    assert canonical_export.requests == [] and not list(tmp_path.iterdir())


def test_a_profile_other_than_the_format_is_refused(canonical_export, tmp_path):
    with pytest.raises(ValueError, match="txt/html"):
        _export(_document(), tmp_path / "file.txt", profile_name="html")
    assert canonical_export.requests == []


class _Cancelled(Exception):
    pass


@pytest.mark.parametrize("checks_that_pass", [0, 1], ids=["before-the-call", "during-the-call"])
@pytest.mark.parametrize("existing", [False, True], ids=["new", "existing"])
def test_a_cancelled_export_leaves_no_file(canonical_export, tmp_path, checks_that_pass, existing):
    checks = []

    def check():
        checks.append(None)
        if len(checks) > checks_that_pass:
            raise _Cancelled

    receipts = []
    output = tmp_path / "file.txt"
    if existing:
        output.write_bytes(b"previous")

    with pytest.raises(_Cancelled):
        _export(_document(), output, check_cancelled=check, on_receipt=receipts.append)

    assert len(canonical_export.requests) == checks_that_pass
    assert receipts == []
    _assert_untouched(tmp_path, output, existing)


def _assert_untouched(directory, output, existing):
    assert [path.name for path in directory.iterdir()] == ([output.name] if existing else [])
    if existing:
        assert output.read_bytes() == b"previous"


def test_the_core_does_not_import_the_renderers():
    """TXT and HTML have one renderer, the Toolbox's: no local path comes back."""
    root = Path(acessilia_core.__file__).parent
    forbidden = {"docstruct.export.txt", "docstruct.export.html"}
    found = []
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = set()
            if isinstance(node, ast.Import):
                names = {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = {node.module} | {f"{node.module}.{alias.name}" for alias in node.names}
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                names = {node.value}  # importlib and patch paths
            if names & forbidden:
                found.append(f"{path.relative_to(root)}:{node.lineno}")
    assert not found
    assert not list((root / "export" / "renderers").glob("*.py"))


@pytest.mark.parametrize("format_name", ["txt", "html", "docx", "pdf_ua"])
def test_two_deliveries_of_a_document_ask_for_the_same_file(format_name):
    """The document's ``id`` is drawn at each delivery; a resumed job must not see it (ADR-0020)."""
    document = {"language": "en", "title": "T", "sections": [], "metadata": {}}

    first, second = (
        module.outbound_document({**document, "id": drawn}, format_name)
        for drawn in ("doc-1", "doc-2")
    )

    assert first == second


@pytest.mark.parametrize("format_name", ["txt", "html", "docx", "pdf_ua"])
def test_no_file_depends_on_the_id_of_the_document(format_name):
    """The Toolbox gets a technical ``id``; a renderer that used it would show the wrong one."""
    def file(drawn):
        content = rendered({
            "document": _document(id=drawn), "format": format_name,
            "authorization": {"profile": format_name, "options": {}},
        })
        if format_name in ("txt", "html"):
            return content
        # The Toolbox takes this copy of the input out before it calls the renderer.
        return {key: value for key, value in ast_of(content).items() if key != "source_document"}

    assert file("doc-1") == file("document")


def test_whatever_changes_the_file_changes_the_operation(canonical_export, tmp_path):
    """Equal documents share an operation only when the file asked for is the same."""
    operations = FakeOperations()

    def identity(document=None, *, format_name="html", locale="en", **options):
        token = set_request_locale(locale)
        reset = module_operations.DELIVERY_OPERATIONS.set(operations)
        try:
            module.export_canonical(
                document or _document(), tmp_path / "file", format_name=format_name,
                toolbox=TOOLBOX, **options,
            )
        finally:
            module_operations.DELIVERY_OPERATIONS.reset(reset)
            reset_request_locale(token)
        return operations.begins[-1]["request_fingerprint"]

    asked = [
        identity(),
        identity(_document(title="Other")),
        identity(_document(language="pt-BR")),
        identity(_document(source={"name": "other.pdf"})),
        identity(locale="pt_BR"),  # the labels of the page
        *(identity(format_name=name) for name in ("txt", "docx", "pdf_ua")),
        identity(format_name="pdf_ua", recovery_attempts=3),
    ]

    assert len(set(asked)) == len(asked)
    assert identity(_document(id="doc-2")) == asked[0]
