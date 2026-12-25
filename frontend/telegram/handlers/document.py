import asyncio
import html
import sqlite3
import tempfile
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

from aiogram import F, Router
from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import Document, Message, PhotoSize

from acessilia_core.i18n import SUPPORTED_LOCALES, get_translations, t
from acessilia_core.i18n.log_messages import (
    LOG_HTML_TOO_MANY_IMAGES,
    LOG_PDF_UA_GENERATION_FAILED,
    LOG_TELEGRAM_API_CONTACT_FAILED,
    LOG_TELEGRAM_API_JOB_REJECTED,
    LOG_TELEGRAM_FILE_PROCESSING_ERROR,
    LOG_TELEGRAM_JOB_STATUS_QUERY_FAILED,
    LOG_TELEGRAM_RATE_LIMIT_WAIT,
    LOG_TELEGRAM_SEND_FAILED_AFTER_RETRIES,
)
from acessilia_core.logger import logger
from backend.config.settings import settings
from backend.services.validators import validate_file
from frontend.clients import default_client
from frontend.clients.api_client import ApiError
from frontend.telegram import user_context
from frontend.telegram.adapters.file_service import download_file
from frontend.telegram.adapters.status_tracker import StatusTracker
from frontend.telegram.messages import (
    MSG_ACCESSIBLE_PACKAGE_READY,
    MSG_CONTACT_SERVER_FAILED,
    MSG_DOWNLOADING_FILE,
    MSG_FILE_RECEIVED,
    MSG_PACKAGE_CHECK_ORIGINAL,
    MSG_PACKAGE_EMAIL_CONFIGURED,
    MSG_PACKAGE_PDF_UA_MISSING,
    MSG_PHOTO_RECEIVED,
    MSG_PROCESS_FAILED_BASE,
    MSG_PROCESSING_ERROR_GENERIC,
    MSG_PROCESSING_TIMEOUT,
    MSG_QUEUE_POSITION,
    MSG_STATUS_TASK_NOT_FOUND,
    MSG_SUBMIT_FAILED,
    MSG_TASK_CANCELLED,
    MSG_TASK_ENQUEUED,
    MSG_TELEGRAM_FILE_TOO_LARGE,
    MSG_WAITING_IN_QUEUE,
)
from frontend.telegram.state_store import TrackedTask, get_state_store

router = Router()

client = default_client

POLL_INTERVAL_SECONDS = 3.0

#: Keep strong references to resumed pollers; the loop only holds weak ones.
_resumed_tasks: set[asyncio.Task] = set()

#: The public Bot API only serves getFile for files up to this size.
TELEGRAM_MAX_DOWNLOAD_MB = 20


def _telegram_size_error(file_size: int) -> str | None:
    """Localized refusal when a file is above what Telegram lets the bot download.

    The effective limit is the smaller of ``MAX_FILE_SIZE_MB`` and Telegram's
    own 20 MB cap, so a file never passes validation and then fails in
    ``getFile``. The reply points at the web panel, which accepts larger files.
    """
    limit = min(settings.max_file_size_mb, TELEGRAM_MAX_DOWNLOAD_MB)
    if file_size <= limit * 1024 * 1024:
        return None
    return t(MSG_TELEGRAM_FILE_TOO_LARGE).format(
        limit=limit, web_url=settings.web_base_url
    )


async def _send_with_retry(
    bot,
    chat_id: int,
    msg: str,
    message_thread_id: int | None = None,
    reply_to_message_id: int | None = None,
    max_retries: int = 3,
) -> None:
    """Send a Telegram message, retrying on rate-limit backoffs until successful or retries are exhausted.

    Args:
        bot (Bot): Aiogram Bot instance used for sending; no default (required).
        chat_id (int): Numeric id of the target chat; no default (required).
        msg (str): Full message text already localized by the caller via acessilia_core.i18n.t(); no default (required).
        message_thread_id (int|None): Forum-topic thread identifier or None for top-level chats (default: None).
        reply_to_message_id (int|None): Optional message identifier to reply directly to (default: None).
        max_retries (int): Number of send attempts before giving up (default: 3).
    """
    for attempt in range(max_retries):
        try:
            kwargs = {}
            if message_thread_id is not None:
                kwargs["message_thread_id"] = message_thread_id
            if reply_to_message_id is not None:
                kwargs["reply_to_message_id"] = reply_to_message_id
            await bot.send_message(chat_id, msg, **kwargs)
            return
        except TelegramRetryAfter as e:
            wait = e.retry_after + attempt * 5
            logger.warning(
                t(LOG_TELEGRAM_RATE_LIMIT_WAIT).format(
                    wait=wait, preview=msg[:50]
                )
            )
            await asyncio.sleep(wait)
    logger.error(
        t(LOG_TELEGRAM_SEND_FAILED_AFTER_RETRIES).format(attempts=max_retries)
    )


@router.message(F.document)
async def handle_document(message: Message) -> None:
    """Incoming document file handler; acknowledges receipt in the active locale then starts processing.

    Args:
        message (Message): Aiogram Message containing the user-sent Document attachment; no default (required).
    """
    document: Document | None = message.document
    if document is None:
        return

    filename = Path((document.file_name or "document").replace("\\", "/")).name
    file_size = document.file_size or 0

    valid, error_msg = validate_file(filename, file_size)
    if not valid:
        # The web panel/API apply the same general limit and extension list, so
        # its error is the accurate one for these cases.
        await message.answer(error_msg)
        return
    telegram_error = _telegram_size_error(file_size)
    if telegram_error:
        # The file is valid for the panel/API but above Telegram's transport cap.
        await message.answer(telegram_error)
        return

    state_key = user_context.get_user_state_key(message)
    mode = user_context.user_modes.pop(state_key, "normal")
    await message.answer(t(MSG_FILE_RECEIVED))
    await process_file(message, document.file_id, filename, mode=mode)


@router.message(F.photo)
async def handle_photo(message: Message) -> None:
    """Incoming photo handler; acknowledges receipt in the active locale then starts processing as image.png.

    Args:
        message (Message): Aiogram Message containing one or more PhotoSize entries; no default (required).
    """
    photo: PhotoSize | None = message.photo[-1] if message.photo else None
    if photo is None:
        return

    state_key = user_context.get_user_state_key(message)
    mode = user_context.user_modes.pop(state_key, "normal")
    await message.answer(t(MSG_PHOTO_RECEIVED))
    await process_file(message, photo.file_id, "image.png", mode=mode)


async def process_file(
    message: Message,
    file_id: str,
    filename: str,
    mode: str = "normal",
) -> None:
    """Download a remote file locally, submit it to the processing API and wait for completion.

    Args:
        message (Message): Aiogram Message triggering the job; provides the sender-scoped state and chat context; no default (required).
        file_id (str): Telegram unique file identifier of the received attachment; no default (required).
        filename (str): Original filename to store and report inside the job; no default (required).
        mode (str): Description-detail preset requested by the user's last /detalhado|/medio|/baixo command (default: "normal").
    """
    filename = Path(filename.replace("\\", "/")).name or "document"
    message_thread_id = message.message_thread_id
    tracker = StatusTracker(
        message.bot, message.chat.id, filename, message_thread_id=message_thread_id
    )
    state_key = user_context.get_user_state_key(message)
    email = user_context.user_emails.get(state_key)

    try:
        settings.temp_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=settings.temp_dir) as tmpdir:
            input_path = Path(tmpdir) / f"{uuid.uuid4().hex}{Path(filename).suffix.lower()}"
            await tracker(t(MSG_DOWNLOADING_FILE))
            await download_file(message.bot, file_id, input_path)

            try:
                result = await client.submit_job(
                    input_path,
                    filename,
                    mode=mode,
                    email=email,
                    source="telegram",
                )
            except ApiError as e:
                logger.warning(
                    t(LOG_TELEGRAM_API_JOB_REJECTED).format(
                        status_code=e.status_code, detail=e.detail
                    )
                )
                await tracker.finish(success=False)
                await message.answer(
                    t(MSG_SUBMIT_FAILED).format(status_code=e.status_code, detail=e.detail)
                )
                return
            except Exception:
                logger.exception(t(LOG_TELEGRAM_API_CONTACT_FAILED))
                await tracker.finish(success=False)
                await message.answer(t(MSG_CONTACT_SERVER_FAILED))
                return

        user_context.user_emails.pop(state_key, None)
        task_id = result["task_id"]
        position = result.get("position", 1)
        user_context.user_task_ids[state_key] = task_id
        try:
            get_state_store().save_task(
                state_key,
                task_id,
                filename=filename,
                job_token=result.get("job_token"),
                email=email,
            )
        except sqlite3.Error as error:
            logger.warning("Telegram state store unavailable: {}", error)

        await tracker(t(MSG_TASK_ENQUEUED).format(task_id=task_id))
        if position > 1:
            await message.answer(
                t(MSG_QUEUE_POSITION).format(position=position)
            )

        if await _poll_job(message, tracker, task_id, email):
            try:
                get_state_store().remove_task(state_key, task_id)
            except sqlite3.Error as error:
                logger.warning("Telegram state store unavailable: {}", error)
    except Exception:
        logger.exception(t(LOG_TELEGRAM_FILE_PROCESSING_ERROR))
        await tracker.finish(success=False)
        await message.answer(t(MSG_PROCESSING_ERROR_GENERIC))


def _pdf_ua_failure_prefixes() -> tuple[str, ...]:
    """Prefixes of the PDF/UA failure message in every supported locale.

    The worker records the failure in the server locale, while this consumer
    runs under the user's locale. Resolving the msgid with ``t()`` here would
    only recognize a failure recorded in the same language, so the comparison
    uses the catalogs' rendering for every supported locale instead.
    """
    prefixes: list[str] = []
    for locale in SUPPORTED_LOCALES:
        message = get_translations(locale).gettext(LOG_PDF_UA_GENERATION_FAILED)
        prefix = message.split("{error}")[0]
        if prefix not in prefixes:
            prefixes.append(prefix)
    return tuple(prefixes)


async def _finish_job(
    message: Message, tracker: StatusTracker, success: bool, text: str
) -> None:
    """Finish the live status message and send the terminal reply."""
    await tracker.finish(success=success)
    await _send_with_retry(
        message.bot,
        message.chat.id,
        text,
        message_thread_id=message.message_thread_id,
        reply_to_message_id=message.message_id,
    )


#: Telegram refuses a longer message (4,096 UTF-16 units; an emoji takes two).
_MESSAGE_LIMIT = 4000


def _download_message(status: dict, email: str | None) -> str:
    """The success message, including what to check in the original and the notes on a missing PDF/UA or HTML and on the e-mail."""
    url = status.get("download_url")
    msg = t(MSG_ACCESSIBLE_PACKAGE_READY).format(url=url)
    pdf_ua_failed = any(
        erro.startswith(prefix)
        for erro in status.get("erros", [])
        for prefix in _pdf_ua_failure_prefixes()
    )
    if pdf_ua_failed:
        msg += "\n\n" + t(MSG_PACKAGE_PDF_UA_MISSING)
    if any(
        get_translations(locale).gettext(LOG_HTML_TOO_MANY_IMAGES) in status.get("erros", [])
        for locale in SUPPORTED_LOCALES
    ):
        msg += "\n\n⚠️ " + t(LOG_HTML_TOO_MANY_IMAGES)
    if email:
        msg += "\n\n" + t(MSG_PACKAGE_EMAIL_CONFIGURED).format(email=email)
    if avisos := status.get("avisos"):
        msg += "\n\n" + "\n- ".join([t(MSG_PACKAGE_CHECK_ORIGINAL), *(html.escape(aviso, quote=False) for aviso in avisos)])
    # The list comes last, so a cut never takes the link.
    return msg if len(msg) <= _MESSAGE_LIMIT else msg[:_MESSAGE_LIMIT - 1] + "…"


def _error_message(status: dict) -> str:
    """The failure message, naming the fatal error when the worker recorded it."""
    erros = status.get("erros") or []
    msg = t(MSG_PROCESS_FAILED_BASE)
    if erros:
        # The fatal error is the last one; earlier entries are optional export
        # warnings recorded before it.
        msg += f"\n{erros[-1]}"
    return msg


async def _poll_job(
    message: Message,
    tracker: StatusTracker,
    task_id: str,
    email: str | None,
) -> str | None:
    """Poll the API until the task finishes or the request timeout elapses.

    Returns the final status (``done``, ``error``, ``cancelled`` or
    ``missing``), or ``None`` when the deadline elapsed; the caller uses it to
    decide whether the persisted task should be removed.
    """
    deadline = time.time() + max(settings.request_timeout, 60)
    last_etapa = ""
    last_pct = -1

    while time.time() < deadline:
        try:
            status = await client.get_job_status(task_id)
        except ApiError as error:
            if error.status_code == 404:
                await _finish_job(
                    message,
                    tracker,
                    False,
                    t(MSG_STATUS_TASK_NOT_FOUND).format(status_code=404),
                )
                return "missing"
            logger.warning(
                t(LOG_TELEGRAM_JOB_STATUS_QUERY_FAILED).format(
                    task_id=task_id, error=error
                )
            )
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
            continue
        except Exception as error:
            logger.warning(
                t(LOG_TELEGRAM_JOB_STATUS_QUERY_FAILED).format(
                    task_id=task_id, error=error
                )
            )
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
            continue

        st = status.get("status", "queued")
        etapa = status.get("etapa_atual") or ""
        pct = int((status.get("progresso") or 0.0) * 100)

        if etapa != last_etapa or pct != last_pct:
            if st == "queued":
                await tracker(t(MSG_WAITING_IN_QUEUE).format(step=etapa))
            elif etapa:
                await tracker(etapa)
            last_etapa = etapa
            last_pct = pct

        if st == "done":
            if status.get("download_url"):
                await _finish_job(
                    message, tracker, True, _download_message(status, email)
                )
            else:
                await tracker.finish(success=True)
            return st

        if st == "error":
            await _finish_job(message, tracker, False, _error_message(status))
            return st

        if st == "cancelled":
            await _finish_job(message, tracker, False, t(MSG_TASK_CANCELLED))
            return st

        await asyncio.sleep(POLL_INTERVAL_SECONDS)

    await _finish_job(message, tracker, False, t(MSG_PROCESSING_TIMEOUT))
    return None


class _ResumedMessage:
    """The subset of ``Message`` that ``_poll_job`` needs for a resumed task.

    The original message may have been deleted while the bot was down, so the
    resumed delivery starts a new message instead of replying to it.
    """

    def __init__(
        self, bot, chat_id: int, message_thread_id: int | None
    ) -> None:
        self.bot = bot
        self.chat = SimpleNamespace(id=chat_id)
        self.message_thread_id = message_thread_id
        self.message_id = None


async def _resume_task(bot, task: TrackedTask) -> None:
    tracker = StatusTracker(
        bot, task.chat_id, task.filename, message_thread_id=task.message_thread_id
    )
    target = _ResumedMessage(bot, task.chat_id, task.message_thread_id)
    try:
        if await _poll_job(target, tracker, task.task_id, task.email):
            try:
                get_state_store().remove_task(task.state_key, task.task_id)
            except sqlite3.Error as error:
                logger.warning("Telegram state store unavailable: {}", error)
    except Exception:
        logger.exception(t(LOG_TELEGRAM_FILE_PROCESSING_ERROR))


async def resume_tracked_tasks(bot) -> None:
    """Restore followed tasks from SQLite and keep polling the unfinished ones (#396).

    A task that finished while the process was down still receives its final
    message on this startup pass; the persisted row is removed once the API
    reports a final state.
    """
    try:
        tasks = get_state_store().load_tasks()
    except sqlite3.Error as error:
        logger.warning("Telegram state store unavailable: {}", error)
        return
    for task in tasks:
        user_context.user_task_ids[task.state_key] = task.task_id
        if task.job_token:
            client.remember_job_token(task.task_id, task.job_token)
        poller = asyncio.create_task(_resume_task(bot, task))
        _resumed_tasks.add(poller)
        poller.add_done_callback(_resumed_tasks.discard)
