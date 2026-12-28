"""What a delivered job lacks or shows wrongly is said on every channel (#1331, #1276).

The status, the web page, the result e-mail and Telegram say the same sentences,
and none of them names an internal address: the cause stays in the log.
"""

from __future__ import annotations

import html
import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from acessilia_core.i18n import n, t
from acessilia_core.i18n.delivery_messages import (
    MSG_PDF_UA_FORMULAS_LEFT_AS_TEXT,
    MSG_PDF_UA_FORMULAS_REFUSED,
    NOTICE_MP3_MISSING,
    NOTICE_PDF_UA_NOT_AUDITED,
)
from acessilia_core.pipeline.assembly_messages import (
    MSG_CHECK_ORIGINAL_PAGES,
    MSG_FORMULA_REGIONS_NOT_CHECKED,
)
from acessilia_sdk.i18n.context import reset_request_locale, set_request_locale
from backend.agents.state_manager import state_manager
from backend.services import email_service
from frontend.telegram.handlers import document as telegram
from frontend.web import app as web_module
from tests.test_canonical_export_delivery import (
    ALL_FILES,
    BASE_URL,
    DOCUMENT,
    _run,
    isolated_runtime,
    toolbox,
)

__all__ = ["isolated_runtime", "toolbox"]  # fixtures

FORMULAS = {
    **DOCUMENT,
    "sections": [
        {
            **DOCUMENT["sections"][0],
            "blocks": [
                {"id": f"f{index}", "type": "math", "text": f"x={index}"}
                for index in range(3)
            ],
        }
    ],
}


@pytest.fixture
def mail(monkeypatch) -> list[str]:
    """The bodies of the result e-mails."""
    bodies: list[str] = []

    async def send(_to_email, _subject, body, attachment_path=None):
        bodies.append(body)
        return True

    monkeypatch.setattr(email_service, "send_email_notification", send)
    return bodies


def _web_page(monkeypatch, status: dict) -> str:
    class Client:
        async def get_job_status(self, _task_id, job_token=None):
            return status

    monkeypatch.setattr(web_module, "client", Client())
    web_module.limiter.enabled = False
    with TestClient(web_module.app, cookies={"acessilia_job": "token"}) as client:
        return html.unescape(client.get("/jobs/web12345").text)


def _processed(document):
    async def process(*_args, on_executed, **_kwargs):
        on_executed()
        return document

    return process


@pytest.mark.asyncio
@pytest.mark.parametrize("email", [None, "reader@example.com"])
async def test_a_missing_mp3_and_audit_are_said_on_every_channel(
    toolbox, monkeypatch, tmp_path, mail, email
):
    def stopped(_capability):
        raise httpx.RemoteProtocolError("Server disconnected without sending a response.")

    monkeypatch.setattr(toolbox, "_file", stopped)

    outcome, status, files = await _run(monkeypatch, tmp_path, recovery=False, email=email)

    assert outcome == "done"
    assert files == ALL_FILES - {"doc.mp3", "doc.pdf_ua.verapdf.json"}
    notices = {t(NOTICE_MP3_MISSING), t(NOTICE_PDF_UA_NOT_AUDITED)}
    assert set(status["erros"]) == notices and len(status["erros"]) == 2
    texts = {"status": json.dumps(status["erros"], ensure_ascii=False)}
    texts["telegram"] = telegram._download_message({**status, "download_url": ""}, email)
    texts["page"] = _web_page(monkeypatch, status)
    assert bool(mail) == bool(email)
    if email:
        texts["email"] = mail[-1]
    for channel, text in texts.items():
        assert all(text.count(notice) == 1 for notice in notices), channel
        assert BASE_URL not in text and "toolbox.test" not in text, channel
        assert "Error" not in text and "disconnected" not in text, channel


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stopped_by", "sentence"),
    [("complete", MSG_PDF_UA_FORMULAS_REFUSED), ("attempts", MSG_PDF_UA_FORMULAS_LEFT_AS_TEXT)],
)
async def test_formulas_the_pdf_ua_shows_as_latex_are_counted_on_every_channel(
    toolbox, monkeypatch, tmp_path, mail, stopped_by, sentence
):
    def refused(answer):
        if answer["document"]["format"] == "pdf_ua":
            answer["document"]["recovery"].update(
                attempts=3, degraded_formulas=[0, 2], stopped_by=stopped_by,
                rejection="undefined_command",
            )

    toolbox.change = refused
    token = set_request_locale("pt_BR")
    try:
        _outcome, status, _files = await _run(
            monkeypatch, tmp_path, recovery=False, email="reader@example.com",
            process=_processed(FORMULAS),
        )
        warning = n(*sentence, 2).format(count=2)
        message = telegram._download_message(status, None)
    finally:
        reset_request_locale(token)

    assert warning != sentence[1].format(count=2)  # translated
    assert status["avisos"] == [warning]
    assert not status.get("erros")
    assert f"- {warning}" in message
    assert f"- {warning}" in mail[-1]
    assert f"<li>{warning}</li>" in _web_page(monkeypatch, status)


@pytest.mark.asyncio
async def test_no_warning_when_the_pdf_ua_renders_every_formula(toolbox, monkeypatch, tmp_path):
    _outcome, status, _files = await _run(
        monkeypatch, tmp_path, recovery=False, process=_processed(FORMULAS)
    )

    assert not status.get("avisos") and not status.get("erros")


@pytest.mark.asyncio
async def test_formula_regions_nobody_checked_are_in_the_status_with_their_pages(
    toolbox, monkeypatch, tmp_path, mail
):
    metadata = {"pddl_unchecked_formulas": {"count": 3, "pages": [21, 36]}}

    _outcome, status, _files = await _run(
        monkeypatch, tmp_path, recovery=False, email="reader@example.com",
        process=_processed({**DOCUMENT, "metadata": metadata}),
    )

    warning = " ".join(
        [
            n(*MSG_FORMULA_REGIONS_NOT_CHECKED, 3).format(count=3),
            n(*MSG_CHECK_ORIGINAL_PAGES, 2).format(pages="21, 36"),
        ]
    )
    assert status["avisos"] == [warning]
    assert warning in mail[-1]
    assert warning in telegram._download_message(status, None)


def test_the_notices_have_no_placeholder():
    from acessilia_core.i18n.delivery_messages import DELIVERY_NOTICES

    assert not [notice for notice in DELIVERY_NOTICES if re.search(r"[{}]", notice)]


def test_a_resumed_job_forgets_what_the_interrupted_delivery_left_out(tmp_path):
    """The delivery runs again: a notice of the first try could be false."""
    task_id = state_manager.criar_tarefa(tmp_path / "a.pdf")
    state_manager.atualizar(task_id, status="processing")

    state_manager.restaurar(task_id, {"progresso": 0.9, "erros": [t(NOTICE_MP3_MISSING)]})

    task = state_manager.obter(task_id)
    assert task is not None
    assert (task["progresso"], task["erros"]) == (0.9, [])
