import tempfile
from pathlib import Path

from canonical_document_support import plain_document
from core_config_support import export_config, toolbox_config

from acessilia_core.export.exporters.docx_exporter import export_docx
from acessilia_core.export.exporters.pdf_exporter import export_pdf_ua
from acessilia_core.export.exporters.txt_exporter import export_txt


def test_export_txt():
    with tempfile.TemporaryDirectory() as tmpdir:
        out = Path(tmpdir) / "test.txt"
        result = export_txt(plain_document("Hello world"), out, toolbox=toolbox_config())
        assert result.exists()
        assert result.read_text(encoding="utf-8") == "Hello world"


def test_export_docx_renders_on_the_toolbox(canonical_export, tmp_path):
    receipts = []
    result = export_docx(
        plain_document("# Titulo\n\nParagrafo."), tmp_path / "test.docx", "test.docx",
        export=export_config(), toolbox=toolbox_config(), on_receipt=receipts.append,
    )
    assert result.read_bytes().startswith(b"PK\x03\x04")
    [request] = canonical_export.requests
    assert request["format"] == "docx"
    assert request["authorization"]["options"] == {"lang": "pt-BR"}
    assert [receipt.split(":")[0] for receipt in receipts] == ["sha256"]


def test_export_txt_empty():
    with tempfile.TemporaryDirectory() as tmpdir:
        out = Path(tmpdir) / "empty.txt"
        result = export_txt(plain_document("Conteudo minimo"), out, toolbox=toolbox_config())
        assert result.exists()


def test_export_pdf_ua_calls_accessible_exporter(monkeypatch):
    called = {}

    def _fake_export_accessible_document(text, output_path, **kwargs):
        called["format_name"] = kwargs.get("format_name")
        called["profile_name"] = kwargs.get("profile_name")
        output_path.write_text("ok", encoding="utf-8")
        return output_path

    monkeypatch.setattr(
        "acessilia_core.export.exporters.rendered.export_accessible_document",
        _fake_export_accessible_document,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        out = Path(tmpdir) / "test.pdf_ua.pdf"
        result = export_pdf_ua(plain_document("Texto exemplo"), out, "test.pdf", export=export_config(), toolbox=toolbox_config())
        assert result.exists()
        assert called["format_name"] == "pdf_ua"
        assert called["profile_name"] == "pdf_ua"
