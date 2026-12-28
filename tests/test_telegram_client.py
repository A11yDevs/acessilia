import asyncio
from pathlib import Path

import httpx
import pytest
import respx

from acessilia_core.i18n import (
    get_translations,
    reset_request_locale,
    set_request_locale,
    t,
)
from acessilia_core.i18n.delivery_messages import (
    DELIVERY_NOTICES,
    NOTICE_PDF_UA_MISSING,
)
from acessilia_core.i18n.log_messages import LOG_HTML_TOO_MANY_IMAGES
from backend.config.settings import settings
from backend.services.validators import MSG_FILE_TOO_LARGE, MSG_UNSUPPORTED_FORMAT
from frontend.clients.api_client import ApiClient, ApiError
from frontend.telegram import state_store, user_context
from frontend.telegram.handlers import document as doc_module, start as start_module
from frontend.telegram.messages import (
    MSG_ADMIN_ONLY,
    MSG_BOT_PAUSED,
    MSG_BOT_RESUMED,
    MSG_CACHE_CLEAR_FAILED,
    MSG_CACHE_CLEARED,
    MSG_CONTACT_SERVER_FAILED,
    MSG_FILE_RECEIVED,
    MSG_HELP_TEXT,
    MSG_MODE_BAIXO_ON,
    MSG_MODE_DETAILED_ON,
    MSG_MODE_MEDIO_ON,
    MSG_MODE_NORMAL_ON,
    MSG_MODE_OCR_ON,
    MSG_PACKAGE_CHECK_ORIGINAL,
    MSG_TELEGRAM_FILE_TOO_LARGE,
)
from frontend.telegram.middlewares import pause_middleware

BASE = "http://localhost:8000"


@pytest.fixture(autouse=True)
def _operator_configured(monkeypatch):
    """The command tests act as an operator unless a test overrides the list."""
    monkeypatch.setattr(settings, "telegram_admin_ids", frozenset({456}))


@pytest.fixture(autouse=True)
def _messages_in_pt_br():
    """These tests pin the pt-BR bot replies; the locale switch covers the rest."""
    token = set_request_locale("pt_BR")
    try:
        yield
    finally:
        reset_request_locale(token)


def _fake_pdf_bytes() -> bytes:
    return b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n"


class _FakeFile:
    def __init__(self, file_size=0):
        self.file_path = "doc.pdf"
        self.file_size = file_size


class _FakeSentMsg:
    def __init__(self, message_id):
        self.message_id = message_id


class _FakeBot:
    def __init__(self, content):
        self.content = content
        self.sent = []
        self.edited = []

    async def get_file(self, file_id):
        return _FakeFile(file_size=len(self.content))

    async def download_file(self, file_path, destination):
        Path(destination).write_bytes(self.content)

    async def send_message(self, chat_id, text, message_thread_id=None, parse_mode=None, **kwargs):
        self.sent.append(text)
        return _FakeSentMsg(len(self.sent))

    async def edit_message_text(self, text, chat_id=None, message_id=None, parse_mode=None):
        self.edited.append(text)


class _FakeJobClient:
    def __init__(self):
        self.status_requests = []
        self.cancel_requests = []

    async def get_job_status(self, task_id):
        self.status_requests.append(task_id)
        return _done_status(task_id)

    async def cancel_job(self, task_id):
        self.cancel_requests.append(task_id)
        return {"task_id": task_id, "status": "cancelled"}


class _ConcurrentJobClient:
    def __init__(self):
        self.submissions = {}
        self.all_submitted = asyncio.Event()

    async def submit_job(
        self,
        file_path,
        filename,
        mode="normal",
        custom_prompt=None,
        thinking_mode=False,
        email=None,
        source="api",
    ):
        task_id = f"{Path(filename).stem}-task"
        self.submissions[filename] = {
            "task_id": task_id,
            "mode": mode,
            "email": email,
            "source": source,
        }
        if len(self.submissions) == 2:
            self.all_submitted.set()
        await self.all_submitted.wait()
        return {"task_id": task_id, "position": 1, "message": "ok"}

    async def get_job_status(self, task_id):
        status = _done_status(task_id)
        status["download_url"] = f"{BASE}/api/v1/download/{task_id}"
        return status


class _FakeChat:
    def __init__(self, chat_id=123):
        self.id = chat_id


class _FakeUser:
    def __init__(self, user_id=456):
        self.id = user_id


class _FakeMessage:
    def __init__(
        self,
        bot,
        document=None,
        photo=None,
        *,
        chat_id=123,
        thread_id=None,
        user_id=456,
        text=None,
    ):
        self.bot = bot
        self.document = document
        self.photo = photo
        self.chat = _FakeChat(chat_id)
        self.message_thread_id = thread_id
        self.from_user = _FakeUser(user_id)
        self.message_id = 999
        self.text = text
        self.answers = []

    async def answer(self, text, **kwargs):
        self.answers.append(text)


class _FakeDocument:
    def __init__(self, file_name, file_size, file_id):
        self.file_name = file_name
        self.file_size = file_size
        self.file_id = file_id


class _FakePhoto:
    file_id = "photo1"


@pytest.fixture()
def doc_module_isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "temp_dir", tmp_path)
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    state_store.reset_state_store(tmp_path / "data" / "telegram_state.db")
    pause_middleware.reset_paused_cache()
    monkeypatch.setattr(doc_module, "client", ApiClient(base_url=BASE))
    monkeypatch.setattr(start_module, "client", ApiClient(base_url=BASE))
    monkeypatch.setattr(doc_module, "POLL_INTERVAL_SECONDS", 0.01)
    user_context.user_modes.clear()
    user_context.user_emails.clear()
    user_context.user_task_ids.clear()
    yield doc_module
    user_context.user_modes.clear()
    user_context.user_emails.clear()
    user_context.user_task_ids.clear()
    state_store.reset_state_store()
    pause_middleware.reset_paused_cache()


def _mock_job_api(status_body: dict, task_id: str = "tg12345"):
    respx.post(f"{BASE}/api/v1/jobs").mock(
        return_value=httpx.Response(
            202, json={"task_id": task_id, "position": 1, "message": "ok"}
        )
    )
    respx.get(f"{BASE}/api/v1/jobs/{task_id}").mock(
        return_value=httpx.Response(200, json=status_body)
    )


def _done_status(task_id: str = "tg12345") -> dict:
    return {
        "task_id": task_id,
        "arquivo": "doc.pdf",
        "status": "done",
        "progresso": 1.0,
        "etapa_atual": "Processamento concluido",
        "erros": [],
        "download_url": "http://localhost:8000/api/v1/download/tok123",
    }


@pytest.mark.parametrize("pdf_ua_failed", [False, True])
def test_document_flow_sends_download_link(doc_module_isolated, pdf_ua_failed):
    content = _fake_pdf_bytes()
    status = _done_status()
    if pdf_ua_failed:
        status["erros"] = [t(NOTICE_PDF_UA_MISSING)]
    _mock_job_api(status)
    bot = _FakeBot(content)
    msg = _FakeMessage(bot, document=_FakeDocument("doc.pdf", len(content), "file1"))

    with respx.mock:
        asyncio.run(doc_module_isolated.handle_document(msg))

    assert any("http://localhost:8000/api/v1/download/tok123" in s for s in bot.sent)
    assert any("Não foi possível gerar o PDF/UA" in s for s in bot.sent) == pdf_ua_failed
    assert user_context.user_task_ids[(123, None, 456)] == "tg12345"
    # #396: a finished task stops being resumed on the next startup.
    assert state_store.get_state_store().load_tasks() == []


@pytest.mark.parametrize("server_locale", ["pt_BR", "en"])
def test_the_download_message_says_the_html_is_missing_in_the_user_locale(doc_module_isolated, server_locale):
    status = _done_status()
    token = set_request_locale(server_locale)
    try:
        status["erros"] = [t(LOG_HTML_TOO_MANY_IMAGES)]
    finally:
        reset_request_locale(token)
    token = set_request_locale("en")
    try:
        text = doc_module_isolated._download_message(status, None)
        plain = doc_module_isolated._download_message(_done_status(), None)
    finally:
        reset_request_locale(token)

    assert LOG_HTML_TOO_MANY_IMAGES in text
    assert LOG_HTML_TOO_MANY_IMAGES not in plain


@pytest.mark.parametrize("server_locale", ["pt_BR", "en"])
def test_the_download_message_lists_everything_the_package_lacks(doc_module_isolated, server_locale):
    token = set_request_locale(server_locale)
    try:
        status = {**_done_status(), "erros": [t(notice) for notice in DELIVERY_NOTICES]}
    finally:
        reset_request_locale(token)
    token = set_request_locale("en")
    try:
        text = doc_module_isolated._download_message(status, None)
    finally:
        reset_request_locale(token)

    # Each once, in the reader's language and in the same order as the other channels.
    assert [line.removeprefix("⚠️ ") for line in text.splitlines() if line.startswith("⚠️")] == [
        *DELIVERY_NOTICES
    ]


def test_the_download_message_lists_what_to_check_in_the_original(doc_module_isolated):
    status = {**_done_status(), "avisos": ["Check page 7 of the original.", "Check <b> on page 9."]}
    token = set_request_locale("en")
    try:
        text = doc_module_isolated._download_message(status, None)
        plain = doc_module_isolated._download_message(_done_status(), None)
    finally:
        reset_request_locale(token)

    listed = f"{MSG_PACKAGE_CHECK_ORIGINAL}\n- Check page 7 of the original.\n- Check &lt;b&gt; on page 9."  # the bot sends HTML
    assert listed in text
    assert MSG_PACKAGE_CHECK_ORIGINAL not in plain


def test_a_long_list_of_points_to_check_never_costs_the_link(doc_module_isolated):
    pages = ", ".join(map(str, range(1, 2000)))
    status = {**_done_status(), "avisos": [f"Check pages {pages} of the original."]}

    text = doc_module_isolated._download_message(status, "user@example.invalid")

    assert "http://localhost:8000/api/v1/download/tok123" in text
    assert "user@example.invalid" in text
    assert len(text.encode("utf-16-le")) // 2 <= 4096 and text.endswith("…")


def test_document_flow_sends_the_download_link_in_the_user_locale(
    doc_module_isolated,
):
    """The most important reply must follow the user, not the server locale (#394)."""
    content = _fake_pdf_bytes()
    status = _done_status()
    worker_token = set_request_locale("pt_BR")
    try:
        status["erros"] = [t(NOTICE_PDF_UA_MISSING)]
    finally:
        reset_request_locale(worker_token)
    token = set_request_locale("en_US")
    try:
        _mock_job_api(status)
        user_context.user_emails[(123, None, 456)] = "reader@example.com"
        bot = _FakeBot(content)
        msg = _FakeMessage(bot, document=_FakeDocument("doc.pdf", len(content), "file1"))

        with respx.mock:
            asyncio.run(doc_module_isolated.handle_document(msg))
    finally:
        reset_request_locale(token)

    sent = "\n".join(bot.sent)
    assert "✅ Accessible package generated!" in sent
    assert "📥 Download link (valid for 7 days):" in sent
    assert "The PDF/UA could not be generated" in sent
    assert "E-mail configured: reader@example.com" in sent
    assert "Link para download" not in sent


@pytest.mark.parametrize(
    ("worker_locale", "user_locale"),
    [("pt_BR", "en_US"), ("en_US", "pt_BR")],
)
def test_pdf_ua_warning_survives_worker_and_user_locales_differing(
    doc_module_isolated, worker_locale, user_locale
):
    """The warning decision must not depend on the msgid translation (#394 review)."""
    content = _fake_pdf_bytes()
    status = _done_status()
    worker_token = set_request_locale(worker_locale)
    try:
        status["erros"] = [t(NOTICE_PDF_UA_MISSING)]
    finally:
        reset_request_locale(worker_token)
    _mock_job_api(status)
    bot = _FakeBot(content)
    msg = _FakeMessage(bot, document=_FakeDocument("doc.pdf", len(content), "file1"))

    token = set_request_locale(user_locale)
    try:
        with respx.mock:
            asyncio.run(doc_module_isolated.handle_document(msg))
    finally:
        reset_request_locale(token)

    expected = get_translations(user_locale).gettext(NOTICE_PDF_UA_MISSING)
    assert expected in "\n".join(bot.sent)


def test_document_over_the_telegram_limit_is_refused_with_the_web_panel(
    monkeypatch, doc_module_isolated
):
    monkeypatch.setattr(settings, "max_file_size_mb", 50)
    monkeypatch.setattr(settings, "web_base_url", "https://panel.test")
    bot = _FakeBot(b"")
    message = _FakeMessage(
        bot,
        document=_FakeDocument("big.pdf", 21 * 1024 * 1024, "file1"),
    )

    asyncio.run(doc_module_isolated.handle_document(message))

    assert message.answers == [
        t(MSG_TELEGRAM_FILE_TOO_LARGE).format(
            limit=20, web_url="https://panel.test"
        )
    ]
    assert "File received" not in message.answers


def test_document_at_the_telegram_limit_is_processed(
    monkeypatch, doc_module_isolated
):
    calls: list[tuple[str, str, str]] = []

    async def fake_process(message, file_id, filename, mode="normal"):
        calls.append((file_id, filename, mode))

    monkeypatch.setattr(settings, "max_file_size_mb", 50)
    monkeypatch.setattr(doc_module_isolated, "process_file", fake_process)
    message = _FakeMessage(
        _FakeBot(b""),
        document=_FakeDocument("limit.pdf", 20 * 1024 * 1024, "file1"),
    )

    asyncio.run(doc_module_isolated.handle_document(message))

    assert calls == [("file1", "limit.pdf", "normal")]
    assert message.answers == [t(MSG_FILE_RECEIVED)]


def test_a_file_over_the_general_limit_keeps_the_common_error(
    monkeypatch, doc_module_isolated
):
    """The panel applies the same limit, so recommending it here would be false."""
    monkeypatch.setattr(settings, "max_file_size_mb", 5)
    monkeypatch.setattr(settings, "web_base_url", "https://panel.test")
    message = _FakeMessage(
        _FakeBot(b""),
        document=_FakeDocument("big.pdf", 6 * 1024 * 1024, "file1"),
    )

    asyncio.run(doc_module_isolated.handle_document(message))

    assert message.answers == [t(MSG_FILE_TOO_LARGE).format(limit=5)]
    assert not any("panel" in answer for answer in message.answers)


def test_a_file_over_the_general_limit_keeps_the_common_error_at_default(
    monkeypatch, doc_module_isolated
):
    monkeypatch.setattr(settings, "max_file_size_mb", 50)
    message = _FakeMessage(
        _FakeBot(b""),
        document=_FakeDocument("big.pdf", 60 * 1024 * 1024, "file1"),
    )

    asyncio.run(doc_module_isolated.handle_document(message))

    assert message.answers == [t(MSG_FILE_TOO_LARGE).format(limit=50)]
    assert not any("panel" in answer for answer in message.answers)


def test_an_oversized_invalid_type_keeps_the_extension_error(
    monkeypatch, doc_module_isolated
):
    monkeypatch.setattr(settings, "web_base_url", "https://panel.test")
    message = _FakeMessage(
        _FakeBot(b""),
        document=_FakeDocument("program.exe", 21 * 1024 * 1024, "file1"),
    )

    asyncio.run(doc_module_isolated.handle_document(message))

    assert message.answers == [t(MSG_UNSUPPORTED_FORMAT)]
    assert not any("panel" in answer for answer in message.answers)


def test_document_submits_with_mode_and_source(doc_module_isolated):
    content = _fake_pdf_bytes()
    route = respx.post(f"{BASE}/api/v1/jobs").mock(
        return_value=httpx.Response(
            202, json={"task_id": "tg12345", "position": 1, "message": "ok"}
        )
    )
    respx.get(f"{BASE}/api/v1/jobs/tg12345").mock(
        return_value=httpx.Response(200, json=_done_status())
    )

    user_context.user_modes[(123, None, 456)] = "detalhado"
    bot = _FakeBot(content)
    msg = _FakeMessage(bot, document=_FakeDocument("doc.pdf", len(content), "file1"))

    with respx.mock:
        asyncio.run(doc_module_isolated.handle_document(msg))
        body = route.calls[0].request.read()

    assert b'name="mode"' in body and b"detalhado" in body
    assert b'name="source"' in body and b"telegram" in body


def test_document_passes_email_and_notifies(doc_module_isolated):
    content = _fake_pdf_bytes()
    route = respx.post(f"{BASE}/api/v1/jobs").mock(
        return_value=httpx.Response(
            202, json={"task_id": "tg12345", "position": 1, "message": "ok"}
        )
    )
    respx.get(f"{BASE}/api/v1/jobs/tg12345").mock(
        return_value=httpx.Response(200, json=_done_status())
    )

    user_context.user_emails[(123, None, 456)] = "test@example.com"
    bot = _FakeBot(content)
    msg = _FakeMessage(bot, document=_FakeDocument("doc.pdf", len(content), "file1"))

    with respx.mock:
        asyncio.run(doc_module_isolated.handle_document(msg))
        body = route.calls[0].request.read()

    assert b"test@example.com" in body
    assert any("test@example.com" in s for s in bot.sent)
    assert any("http://localhost:8000/api/v1/download/tok123" in s for s in bot.sent)
    assert not any("Link de download enviado" in a for a in msg.answers)


def test_user_preferences_are_stored_per_sender(doc_module_isolated):
    bot = _FakeBot(b"")
    first_user = _FakeMessage(
        bot,
        user_id=101,
        text="/email first@example.com",
    )
    second_user = _FakeMessage(
        bot,
        user_id=202,
        text="/email second@example.com",
    )

    asyncio.run(start_module.cmd_email(first_user))
    asyncio.run(start_module.cmd_email(second_user))
    asyncio.run(start_module.cmd_detailed(first_user))
    asyncio.run(start_module.cmd_low(second_user))

    assert user_context.user_emails[(123, None, 101)] == "first@example.com"
    assert user_context.user_emails[(123, None, 202)] == "second@example.com"
    assert user_context.user_modes[(123, None, 101)] == "detalhado"
    assert user_context.user_modes[(123, None, 202)] == "baixo"


@pytest.mark.parametrize(
    ("handler", "mode", "reply"),
    [
        ("cmd_ocr", "ocr", MSG_MODE_OCR_ON),
        ("cmd_detailed", "detalhado", MSG_MODE_DETAILED_ON),
        ("cmd_medium", "medio", MSG_MODE_MEDIO_ON),
        ("cmd_low", "baixo", MSG_MODE_BAIXO_ON),
        ("cmd_normal", "medio", MSG_MODE_NORMAL_ON),
    ],
)
def test_mode_commands_store_the_mode_and_reply(
    handler, mode, reply, doc_module_isolated
):
    bot = _FakeBot(b"")
    message = _FakeMessage(bot)

    asyncio.run(getattr(start_module, handler)(message))

    assert user_context.user_modes[(123, None, 456)] == mode
    assert message.answers == [t(reply)]


@pytest.mark.parametrize(
    ("handler", "action", "reply"),
    [
        ("cmd_desativar", "pause", MSG_BOT_PAUSED),
        ("cmd_ativar", "resume", MSG_BOT_RESUMED),
    ],
)
def test_pause_commands_apply_the_action_and_reply(
    handler, action, reply, monkeypatch, doc_module_isolated
):
    calls = []
    monkeypatch.setattr(
        start_module, "pause_chat", lambda chat_id: calls.append(("pause", chat_id))
    )
    monkeypatch.setattr(
        start_module, "resume_chat", lambda chat_id: calls.append(("resume", chat_id))
    )
    bot = _FakeBot(b"")
    message = _FakeMessage(bot, chat_id=-100123)

    asyncio.run(getattr(start_module, handler)(message))

    assert calls == [(action, -100123)]
    assert message.answers == [t(reply)]


def test_document_does_not_consume_another_senders_preferences(doc_module_isolated):
    content = _fake_pdf_bytes()
    group_id = -100123
    user_context.user_modes[(group_id, None, 101)] = "detalhado"
    user_context.user_emails[(group_id, None, 101)] = "first@example.com"
    route = respx.post(f"{BASE}/api/v1/jobs").mock(
        return_value=httpx.Response(
            202, json={"task_id": "second-task", "position": 1, "message": "ok"}
        )
    )
    respx.get(f"{BASE}/api/v1/jobs/second-task").mock(
        return_value=httpx.Response(200, json=_done_status("second-task"))
    )
    bot = _FakeBot(content)
    second_user = _FakeMessage(
        bot,
        document=_FakeDocument("doc.pdf", len(content), "file1"),
        chat_id=group_id,
        user_id=202,
    )

    with respx.mock:
        asyncio.run(doc_module_isolated.handle_document(second_user))
        body = route.calls[0].request.read()

    assert b'name="mode"' in body and b"normal" in body
    assert b"first@example.com" not in body
    assert user_context.user_modes[(group_id, None, 101)] == "detalhado"
    assert user_context.user_emails[(group_id, None, 101)] == "first@example.com"
    assert user_context.user_task_ids[(group_id, None, 202)] == "second-task"


def test_concurrent_group_users_keep_preferences_and_tasks_isolated(
    doc_module_isolated,
    monkeypatch,
):
    async def run_concurrent_flows():
        group_id = -100123
        first_key = (group_id, None, 101)
        second_key = (group_id, None, 202)
        bot = _FakeBot(_fake_pdf_bytes())
        concurrent_client = _ConcurrentJobClient()
        monkeypatch.setattr(doc_module, "client", concurrent_client)

        first_preferences = _FakeMessage(
            bot,
            chat_id=group_id,
            user_id=101,
            text="/email first@example.com",
        )
        second_preferences = _FakeMessage(
            bot,
            chat_id=group_id,
            user_id=202,
            text="/email second@example.com",
        )
        await asyncio.gather(
            start_module.cmd_email(first_preferences),
            start_module.cmd_email(second_preferences),
            start_module.cmd_detailed(first_preferences),
            start_module.cmd_low(second_preferences),
        )

        first_upload = _FakeMessage(
            bot,
            document=_FakeDocument("first.pdf", len(bot.content), "file1"),
            chat_id=group_id,
            user_id=101,
        )
        second_upload = _FakeMessage(
            bot,
            document=_FakeDocument("second.pdf", len(bot.content), "file2"),
            chat_id=group_id,
            user_id=202,
        )
        await asyncio.wait_for(
            asyncio.gather(
                doc_module.handle_document(first_upload),
                doc_module.handle_document(second_upload),
            ),
            timeout=2,
        )

        assert concurrent_client.submissions == {
            "first.pdf": {
                "task_id": "first-task",
                "mode": "detalhado",
                "email": "first@example.com",
                "source": "telegram",
            },
            "second.pdf": {
                "task_id": "second-task",
                "mode": "baixo",
                "email": "second@example.com",
                "source": "telegram",
            },
        }
        assert user_context.user_task_ids[first_key] == "first-task"
        assert user_context.user_task_ids[second_key] == "second-task"
        assert first_key not in user_context.user_emails
        assert second_key not in user_context.user_emails
        assert first_key not in user_context.user_modes
        assert second_key not in user_context.user_modes

        command_client = _FakeJobClient()
        monkeypatch.setattr(start_module, "client", command_client)
        first_status = _FakeMessage(bot, chat_id=group_id, user_id=101)
        second_cancel = _FakeMessage(bot, chat_id=group_id, user_id=202)
        await asyncio.gather(
            start_module.cmd_status(first_status),
            start_module.cmd_cancel(second_cancel),
        )

        assert command_client.status_requests == ["first-task"]
        assert command_client.cancel_requests == ["second-task"]
        assert user_context.user_task_ids[first_key] == "first-task"
        assert second_key not in user_context.user_task_ids

    asyncio.run(run_concurrent_flows())


def test_status_reads_only_the_senders_task(doc_module_isolated, monkeypatch):
    group_id = -100123
    user_context.user_task_ids[(group_id, None, 101)] = "first-task"
    user_context.user_task_ids[(group_id, None, 202)] = "second-task"
    client = _FakeJobClient()
    monkeypatch.setattr(start_module, "client", client)
    message = _FakeMessage(_FakeBot(b""), chat_id=group_id, user_id=101)

    asyncio.run(start_module.cmd_status(message))

    assert client.status_requests == ["first-task"]
    assert any("first-task" in answer for answer in message.answers)


def test_cancel_removes_only_the_senders_task(doc_module_isolated, monkeypatch):
    group_id = -100123
    user_context.user_task_ids[(group_id, None, 101)] = "first-task"
    user_context.user_task_ids[(group_id, None, 202)] = "second-task"
    client = _FakeJobClient()
    monkeypatch.setattr(start_module, "client", client)
    message = _FakeMessage(_FakeBot(b""), chat_id=group_id, user_id=101)

    asyncio.run(start_module.cmd_cancel(message))

    assert client.cancel_requests == ["first-task"]
    assert (group_id, None, 101) not in user_context.user_task_ids
    assert user_context.user_task_ids[(group_id, None, 202)] == "second-task"


def test_document_api_error_sends_message(doc_module_isolated):
    content = _fake_pdf_bytes()
    respx.post(f"{BASE}/api/v1/jobs").mock(
        return_value=httpx.Response(400, json={"detail": "Formato não suportado"})
    )
    bot = _FakeBot(content)
    msg = _FakeMessage(bot, document=_FakeDocument("doc.pdf", len(content), "file1"))

    with respx.mock:
        asyncio.run(doc_module_isolated.handle_document(msg))

    assert any("Formato não suportado" in a for a in msg.answers)


def test_photo_flow(doc_module_isolated):
    content = _fake_pdf_bytes()
    _mock_job_api(_done_status())
    bot = _FakeBot(content)
    msg = _FakeMessage(bot, photo=[_FakePhoto()])

    with respx.mock:
        asyncio.run(doc_module_isolated.handle_photo(msg))

    assert any("http://localhost:8000/api/v1/download/tok123" in s for s in bot.sent)


def test_start_formats_and_help_match_the_validator(monkeypatch):
    start = _FakeMessage(_FakeBot(b""), user_id=456)
    formats = _FakeMessage(_FakeBot(b""), user_id=456)
    help_message = _FakeMessage(_FakeBot(b""), user_id=456)

    token = set_request_locale("en_US")
    try:
        asyncio.run(start_module.cmd_start(start))
        asyncio.run(start_module.cmd_formats(formats))
        asyncio.run(start_module.cmd_help(help_message))
    finally:
        reset_request_locale(token)

    start_text = start.answers[0]
    formats_text = formats.answers[0]
    help_text = help_message.answers[0]
    for label in ("PDF", "PNG", "JPG", "JPEG", "TIFF", "TIF", "DOCX", "HTML"):
        assert label in start_text
        assert label in formats_text
    assert "BMP" not in start_text and "WEBP" not in start_text
    assert "BMP" not in formats_text and "WEBP" not in formats_text
    assert "PDF/UA" in formats_text
    assert "Audio description (MP3)" in formats_text
    assert "Markdown" not in formats_text
    assert "Searchable PDF" not in formats_text
    assert "/email" in help_text
    assert "&lt;address&gt;" in help_text
    assert "<" not in help_text and ">" not in help_text


@pytest.mark.parametrize("locale", ["en_US", "pt_BR"])
def test_help_text_is_safe_for_the_html_parse_mode(locale):
    token = set_request_locale(locale)
    try:
        text = t(MSG_HELP_TEXT)
    finally:
        reset_request_locale(token)

    # aiogram sends commands with ParseMode.HTML; literal angle brackets in
    # "/email <address>" would be parsed as an unsupported tag and drop the reply.
    assert "<" not in text and ">" not in text
    assert "&lt;" in text and "&gt;" in text


def test_formats_follow_a_changed_validator_configuration(monkeypatch):
    monkeypatch.setattr(settings, "allowed_extensions", {".pdf", ".epub"})
    message = _FakeMessage(_FakeBot(b""), user_id=456)

    token = set_request_locale("en_US")
    try:
        asyncio.run(start_module.cmd_formats(message))
    finally:
        reset_request_locale(token)

    answer = message.answers[0]
    inputs = answer.split("Output formats", 1)[0]
    assert "PDF" in inputs
    assert "EPUB" in inputs
    assert "DOCX" not in inputs and "HTML" not in inputs


def test_operator_commands_reject_non_admins(monkeypatch):
    monkeypatch.setattr(settings, "telegram_admin_ids", frozenset({999}))
    message = _FakeMessage(_FakeBot(b""), user_id=456)

    asyncio.run(start_module.cmd_limpar(message))
    asyncio.run(start_module.cmd_health(message))

    assert message.answers == [t(MSG_ADMIN_ONLY), t(MSG_ADMIN_ONLY)]


def test_operator_commands_are_disabled_without_configured_ids(monkeypatch):
    monkeypatch.setattr(settings, "telegram_admin_ids", frozenset())
    message = _FakeMessage(_FakeBot(b""), user_id=456)

    asyncio.run(start_module.cmd_limpar(message))

    assert message.answers == [t(MSG_ADMIN_ONLY)]


def test_operator_clears_the_cache_through_the_api(monkeypatch):
    calls: list[bool] = []

    class _Client:
        async def clear_cache(self):
            calls.append(True)
            return 4

    monkeypatch.setattr(start_module, "client", _Client())
    message = _FakeMessage(_FakeBot(b""), user_id=456)

    asyncio.run(start_module.cmd_limpar(message))

    assert calls == [True]
    assert message.answers == [t(MSG_CACHE_CLEARED).format(count=4)]


@pytest.mark.parametrize("status_code", [401, 503, 429])
def test_operator_clear_reports_api_errors(monkeypatch, status_code):
    class _Client:
        async def clear_cache(self):
            raise ApiError(status_code, "nope")

    monkeypatch.setattr(start_module, "client", _Client())
    message = _FakeMessage(_FakeBot(b""), user_id=456)

    asyncio.run(start_module.cmd_limpar(message))

    assert message.answers == [
        t(MSG_CACHE_CLEAR_FAILED).format(status_code=status_code, detail="nope")
    ]
    assert not any("Cache limpo" in answer for answer in message.answers)


def test_operator_clear_reports_a_transport_failure(monkeypatch):
    class _Client:
        async def clear_cache(self):
            raise RuntimeError("connection refused")

    monkeypatch.setattr(start_module, "client", _Client())
    message = _FakeMessage(_FakeBot(b""), user_id=456)

    asyncio.run(start_module.cmd_limpar(message))

    assert message.answers == [t(MSG_CONTACT_SERVER_FAILED)]
    assert not any("Cache limpo" in answer for answer in message.answers)


def test_health_uses_provider_reported_by_api(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "temp_dir", tmp_path)
    monkeypatch.setattr(start_module, "client", ApiClient(base_url=BASE))
    message = _FakeMessage(_FakeBot(b""))
    health = {
        "status": "ok",
        "model_client": "openrouter",
        "model_name": "openai/gpt-4.1-mini",
        "model_reachable": True,
        "queue_size": 0,
    }

    with respx.mock:
        route = respx.get(f"{BASE}/api/v1/health").mock(
            return_value=httpx.Response(200, json=health)
        )
        asyncio.run(start_module.cmd_health(message))

    assert route.called
    assert "✅ Provedor: openrouter" in message.answers[0]
    assert "🤖 Modelo: openai/gpt-4.1-mini" in message.answers[0]
    assert "Ollama" not in message.answers[0]


def test_health_reports_api_error(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "temp_dir", tmp_path)
    monkeypatch.setattr(start_module, "client", ApiClient(base_url=BASE))
    message = _FakeMessage(_FakeBot(b""))

    with respx.mock:
        respx.get(f"{BASE}/api/v1/health").mock(
            return_value=httpx.Response(503, json={"detail": "indisponível"})
        )
        asyncio.run(start_module.cmd_health(message))

    assert "❌ API: erro 503 (indisponível)" in message.answers[0]


def test_health_labels_follow_the_user_locale(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "temp_dir", tmp_path)
    monkeypatch.setattr(start_module, "client", ApiClient(base_url=BASE))
    message = _FakeMessage(_FakeBot(b""))
    health = {
        "status": "ok",
        "model_client": "openrouter",
        "model_name": "openai/gpt-4.1-mini",
        "model_reachable": True,
        "queue_size": 0,
    }
    token = set_request_locale("en_US")
    try:
        with respx.mock:
            respx.get(f"{BASE}/api/v1/health").mock(
                return_value=httpx.Response(200, json=health)
            )
            asyncio.run(start_module.cmd_health(message))
    finally:
        reset_request_locale(token)

    answer = message.answers[0]
    assert "✅ API: ok" in answer
    assert "✅ Provider: openrouter" in answer
    assert "🤖 Model: openai/gpt-4.1-mini" in answer
    assert "Provedor" not in answer and "Modelo" not in answer


def test_health_error_labels_follow_the_user_locale(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "temp_dir", tmp_path)
    monkeypatch.setattr(start_module, "client", ApiClient(base_url=BASE))
    message = _FakeMessage(_FakeBot(b""))
    token = set_request_locale("en_US")
    try:
        with respx.mock:
            respx.get(f"{BASE}/api/v1/health").mock(
                return_value=httpx.Response(503, json={"detail": "unavailable"})
            )
            asyncio.run(start_module.cmd_health(message))
    finally:
        reset_request_locale(token)

    assert "❌ API: error 503 (unavailable)" in message.answers[0]
