"""What the bot says with text from the API or the user is always valid HTML for Telegram (#1298)."""

import asyncio
import html
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from frontend.clients.api_client import ApiError
from frontend.telegram import user_context
from frontend.telegram.adapters.status_tracker import StatusTracker
from frontend.telegram.handlers import document, start
from frontend.telegram.literal_text import literal, utf16_length

ERROR = "Cannot open <doc> & its_*fonts*"


def _shown(text: str) -> str:
    """The text a reader sees, once checked that Telegram accepts its HTML."""
    bare = re.sub(r"</?b>", "", text)
    assert "<" not in bare and not re.search(r"&(?!(lt|gt|amp);)", bare)
    return html.unescape(bare)


def _message(text: str = "/status"):
    return SimpleNamespace(
        bot=AsyncMock(),
        chat=SimpleNamespace(id=1),
        message_thread_id=None,
        message_id=2,
        from_user=SimpleNamespace(id=3),
        text=text,
        answer=AsyncMock(),
    )


def _answer(message) -> str:
    return _shown(message.answer.await_args.args[0])


@pytest.fixture(autouse=True)
def _preferences():
    yield
    user_context.user_emails.clear()
    user_context.user_task_ids.clear()


@pytest.mark.parametrize("value", ["<" * 50, "&" * 50, "😀" * 50, "a" + "😀" * 50])
def test_a_cut_never_splits_an_entity_or_an_emoji(value):
    shown = _shown(literal(value, 10))

    assert shown.endswith("…") and utf16_length(shown) <= 10
    assert value.startswith(shown[:-1])


@pytest.mark.parametrize(("limit", "shown"), [(-10, ""), (0, ""), (1, "…")])
def test_without_room_nothing_of_the_value_is_shown(limit, shown):
    assert literal("x" * 5000, limit) == shown


@pytest.mark.parametrize("email", ["&" * 900, "<" * 4000], ids=["ampersands", "angle-brackets"])
def test_a_long_address_leaves_room_for_the_link_and_the_points(email):
    status = {"download_url": "http://x/d", "avisos": ["x" * 9000]}

    shown = _shown(document._download_message(status, email))

    assert utf16_length(shown) <= 4096
    assert "http://x/d" in shown and "x" * 1000 in shown


def test_a_failed_job_delivers_its_error(monkeypatch):
    client = SimpleNamespace(
        get_job_status=AsyncMock(return_value={"status": "error", "erros": ["note", ERROR]})
    )
    monkeypatch.setattr(document, "client", client)
    message = _message()

    assert asyncio.run(document._poll_job(message, AsyncMock(), "task", None)) == "error"

    shown = _shown(message.bot.send_message.await_args.args[1])
    assert ERROR in shown and "note" not in shown


@pytest.mark.parametrize("character", ["<", "&", "😀", "x"])
def test_a_long_error_or_list_of_points_fits_in_one_message(character):
    failed = _shown(document._error_message({"erros": [character * 9000]}))
    done = _shown(
        document._download_message(
            {"download_url": "http://x/d?a=1&b=2", "avisos": [character * 9000]}, "a&b@example.invalid"
        )
    )

    assert utf16_length(failed) <= 4096 and character * 1000 in failed
    assert utf16_length(done) <= 4096 and character * 1000 in done
    assert "http://x/d?a=1&b=2" in done and "a&b@example.invalid" in done


def test_a_rejected_file_says_why(monkeypatch, tmp_path):
    monkeypatch.setattr(document.settings, "temp_dir", tmp_path)
    monkeypatch.setattr(document, "download_file", AsyncMock())
    client = SimpleNamespace(submit_job=AsyncMock(side_effect=ApiError(422, ERROR)))
    monkeypatch.setattr(document, "client", client)
    message = _message()

    asyncio.run(document.process_file(message, "id", "a.pdf"))

    assert ERROR in _answer(message)


def test_the_commands_show_api_and_user_text_as_it_is(monkeypatch):
    refused = ApiError(500, ERROR)
    client = SimpleNamespace(
        get_job_status=AsyncMock(return_value={"arquivo": "a<b>&c.pdf", "etapa_atual": ERROR}),
        cancel_job=AsyncMock(side_effect=refused),
        clear_cache=AsyncMock(side_effect=refused),
        health=AsyncMock(side_effect=[refused, OSError(ERROR), {"model_name": ERROR}]),
    )
    monkeypatch.setattr(start, "client", client)
    monkeypatch.setattr(start.settings, "telegram_admin_ids", frozenset({3}))
    message = _message("/email <me&you@example.invalid>")
    user_context.user_task_ids[user_context.get_user_state_key(message)] = "task"

    asyncio.run(start.cmd_email(message))
    assert "<me&you@example.invalid>" in _answer(message)
    asyncio.run(start.cmd_status(message))
    assert "a<b>&c.pdf" in _answer(message)
    for command in (start.cmd_status, start.cmd_cancel, start.cmd_limpar, *[start.cmd_health] * 3):
        asyncio.run(command(message))
        assert ERROR in _answer(message)


@pytest.mark.parametrize("name", ["my_file.pdf", "a*b.pdf", "a<b>&c.pdf", "[draft.pdf"])
def test_the_live_status_keeps_any_file_name(name):
    bot = AsyncMock()

    async def follow():
        tracker = StatusTracker(bot, 1, name)
        for stage in ("Reading page 1 of 2", "Generating spoken audio 50%", ERROR):
            await tracker(stage)
        await tracker.finish(success=False)

    asyncio.run(follow())

    calls = [*bot.send_message.await_args_list, *bot.edit_message_text.await_args_list]
    texts = [call.args[-1] for call in calls]
    assert len(texts) == 4 and all(call.kwargs["parse_mode"] == "HTML" for call in calls)
    assert all(name in _shown(text) for text in texts)
    assert ERROR in _shown(texts[2])
