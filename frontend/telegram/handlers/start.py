import shutil
import sqlite3
from collections.abc import Callable
from datetime import datetime

from aiogram import Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message

from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import LOG_TELEGRAM_FEEDBACK_RECEIVED
from acessilia_core.logger import logger
from backend.config.settings import settings
from frontend.clients import default_client
from frontend.clients.api_client import ApiError
from frontend.telegram import user_context
from frontend.telegram.formats import input_formats_text
from frontend.telegram.literal_text import literal
from frontend.telegram.messages import (
    MSG_ADMIN_ONLY,
    MSG_BOT_PAUSED,
    MSG_BOT_RESUMED,
    MSG_CACHE_CLEAR_FAILED,
    MSG_CACHE_CLEARED,
    MSG_CANCEL_NO_TASK,
    MSG_CONTACT_SERVER_FAILED,
    MSG_EMAIL_CONFIGURED,
    MSG_EMAIL_HINT,
    MSG_FEEDBACK_PROMPT,
    MSG_FEEDBACK_THANKS,
    MSG_FORMATS_TEXT,
    MSG_HEALTH_ACTIVE_MODEL,
    MSG_HEALTH_API,
    MSG_HEALTH_API_ERROR,
    MSG_HEALTH_API_OFFLINE,
    MSG_HEALTH_DISK_FREE,
    MSG_HEALTH_PROVIDER,
    MSG_HEALTH_TEMP_MISSING,
    MSG_HEALTH_TEMP_OK,
    MSG_HEALTH_UNKNOWN,
    MSG_HELP_TEXT,
    MSG_MODE_BAIXO_ON,
    MSG_MODE_DETAILED_ON,
    MSG_MODE_MEDIO_ON,
    MSG_MODE_NORMAL_ON,
    MSG_MODE_OCR_ON,
    MSG_NO_TASK_REGISTERED,
    MSG_START_TEXT,
    MSG_STATUS_SUMMARY,
    MSG_STATUS_TASK_NOT_FOUND,
    MSG_TASK_CANCEL_DONE,
    MSG_TASK_CANCEL_FAILED,
)
from frontend.telegram.middlewares.pause_middleware import pause_chat, resume_chat
from frontend.telegram.state_store import get_state_store

router = Router()

client = default_client


class FeedbackStates(StatesGroup):
    waiting_feedback = State()


@router.message(Command("email"))
async def cmd_email(message: Message) -> None:
    """Record the sender's e-mail for their next job in the current chat and topic.

    Args:
        message (Message): Incoming aiogram ``/email`` command carrying the address argument to store, or none when only the bare command was sent; no default (required).
    """
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        await message.answer(t(MSG_EMAIL_HINT))
        return

    email = args[1].strip()
    user_context.user_emails[user_context.get_user_state_key(message)] = email
    await message.answer(t(MSG_EMAIL_CONFIGURED).format(email=literal(email)))


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    """Greet the user and summarize accepted formats via /start using the active locale's start-text string.

    Args:
        message (Message): Incoming aiogram /start command; no default (required).
    """
    await message.answer(
        t(MSG_START_TEXT).format(input_formats=input_formats_text())
    )


@router.message(Command("ajuda"))
@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    """List every bot command available in the active locale via /ajuda or /help.

    Args:
        message (Message): Incoming aiogram help command; no default (required).
    """
    await message.answer(t(MSG_HELP_TEXT))


@router.message(Command("formatos"))
@router.message(Command("formats"))
async def cmd_formats(message: Message) -> None:
    """List accepted input containers and produced output formats via /formatos or its English alias /formats in the active locale.

    Args:
        message (Message): Incoming aiogram /formatos (or /formats) command; no default (required).
    """
    await message.answer(
        t(MSG_FORMATS_TEXT).format(input_formats=input_formats_text())
    )


async def _set_mode(message: Message, mode: str, reply: str) -> None:
    """Store the next-file mode for this chat and topic, then confirm it."""
    user_context.user_modes[user_context.get_user_state_key(message)] = mode
    await message.answer(t(reply))


@router.message(Command("ocr"))
async def cmd_ocr(message: Message) -> None:
    """
    Activate text-only OCR mode for the sender's next file in this chat and topic.

    Args:
        message (Message): Incoming aiogram /ocr command; no default (required).
    """
    await _set_mode(message, "ocr", MSG_MODE_OCR_ON)


@router.message(Command("detalhado"))
@router.message(Command("detailed"))
async def cmd_detailed(message: Message) -> None:
    """
    Activate maximum-detail mode for the sender's next file in this chat and topic.

    Args:
        message (Message): Incoming aiogram /detalhado (or /detailed) command; no default (required).
    """
    await _set_mode(message, "detalhado", MSG_MODE_DETAILED_ON)


@router.message(Command("medio"))
@router.message(Command("medium"))
async def cmd_medium(message: Message) -> None:
    """
    Activate medium-detail mode for the sender's next file in this chat and topic.

    Args:
        message (Message): Incoming aiogram /medio (or /medium) command; no default (required).
    """
    await _set_mode(message, "medio", MSG_MODE_MEDIO_ON)


@router.message(Command("baixo"))
@router.message(Command("low"))
async def cmd_low(message: Message) -> None:
    """
    Activate low-detail mode for the sender's next file in this chat and topic.

    Args:
        message (Message): Incoming aiogram /baixo (or /low) command; no default (required).
    """
    await _set_mode(message, "baixo", MSG_MODE_BAIXO_ON)


@router.message(Command("normal"))
async def cmd_normal(message: Message) -> None:
    """Activate medium detail under the historical /normal alias.

    Args:
        message (Message): Incoming aiogram /normal command; no default (required).
    """
    await _set_mode(message, "medio", MSG_MODE_NORMAL_ON)


@router.message(Command("status"))
async def cmd_status(message: Message) -> None:
    """
    Show the processing task recorded for the sender in this chat and topic.

    Args:
        message (Message): Incoming aiogram /status command; no default (required).
    """
    task_id = user_context.user_task_ids.get(user_context.get_user_state_key(message))
    if not task_id:
        await message.answer(t(MSG_NO_TASK_REGISTERED))
        return
    try:
        status = await client.get_job_status(task_id)
    except ApiError as e:
        await message.answer(t(MSG_STATUS_TASK_NOT_FOUND).format(status_code=e.status_code))
        return
    pct = int((status.get("progresso") or 0.0) * 100)
    status_icon = {
        "queued": "⏳",
        "processing": "⏳",
        "done": "✅",
        "error": "❌",
        "cancelled": "🚫",
    }.get(status.get("status", ""), "❓")
    await message.answer(
        t(MSG_STATUS_SUMMARY).format(
            icon=status_icon,
            task_id=task_id,
            filename=literal(status.get('arquivo', '?')),
            pct=pct,
            stage=literal(status.get('etapa_atual') or '')
        )
    )


def _is_operator(message: Message) -> bool:
    """Whether the sender is listed in TELEGRAM_ADMIN_IDS (empty denies all)."""
    user = message.from_user
    return bool(user and user.id in settings.telegram_admin_ids)


@router.message(Command("health"))
async def cmd_health(message: Message) -> None:
    """Report API, model and disk health to an operator."""
    if not _is_operator(message):
        await message.answer(t(MSG_ADMIN_ONLY))
        return
    checks = []

    try:
        health = await client.health()
        api_icon = "✅" if health.get("status") == "ok" else "⚠️"
        model_icon = "✅" if health.get("model_reachable") else "❌"
        unknown = t(MSG_HEALTH_UNKNOWN)
        checks.append(
            t(MSG_HEALTH_API).format(
                icon=api_icon, status=literal(health.get("status", unknown))
            )
        )
        checks.append(
            t(MSG_HEALTH_PROVIDER).format(
                icon=model_icon, provider=literal(health.get("model_client", unknown))
            )
        )
        checks.append(
            t(MSG_HEALTH_ACTIVE_MODEL).format(
                model=literal(health.get("model_name", unknown))
            )
        )
    except ApiError as e:
        checks.append(
            t(MSG_HEALTH_API_ERROR).format(
                status_code=e.status_code, detail=literal(e.detail)
            )
        )
    except Exception as e:
        checks.append(t(MSG_HEALTH_API_OFFLINE).format(error=literal(e)))

    temp_dir = settings.temp_dir
    if temp_dir.exists():
        checks.append(t(MSG_HEALTH_TEMP_OK))
    else:
        checks.append(t(MSG_HEALTH_TEMP_MISSING))

    try:
        usage = shutil.disk_usage(temp_dir.anchor or "/")
        free_gb = usage.free / (1024**3)
        checks.append(t(MSG_HEALTH_DISK_FREE).format(free_gb=free_gb))
    except Exception:
        pass

    await message.answer("\n".join(checks))


@router.message(Command("limpar"))
@router.message(Command("clear"))
async def cmd_limpar(message: Message) -> None:
    """Clear the server's processing cache through the operations API.

    Args:
        message (Message): Incoming aiogram /limpar (or its English alias /clear)
            command; only senders in TELEGRAM_ADMIN_IDS may run it.
    """
    if not _is_operator(message):
        await message.answer(t(MSG_ADMIN_ONLY))
        return
    try:
        count = await client.clear_cache()
    except ApiError as e:
        await message.answer(
            t(MSG_CACHE_CLEAR_FAILED).format(
                status_code=e.status_code, detail=literal(e.detail)
            )
        )
        return
    except Exception:
        logger.exception("Telegram /limpar could not reach the operations API")
        await message.answer(t(MSG_CONTACT_SERVER_FAILED))
        return
    await message.answer(t(MSG_CACHE_CLEARED).format(count=count))


@router.message(Command("cancelar"))
@router.message(Command("cancel"))
async def cmd_cancel(message: Message) -> None:
    """
    Cancel the job tracked for the sender in this chat and topic.

    Args:
        message (Message): Incoming aiogram /cancelar (or its English alias /cancel) command; no default (required).
    """
    state_key = user_context.get_user_state_key(message)
    task_id = user_context.user_task_ids.get(state_key)
    if not task_id:
        await message.answer(t(MSG_CANCEL_NO_TASK))
        return
    try:
        result = await client.cancel_job(task_id)
    except ApiError as e:
        await message.answer(
            t(MSG_TASK_CANCEL_FAILED).format(status_code=e.status_code, detail=literal(e.detail))
        )
        return
    user_context.user_task_ids.pop(state_key, None)
    try:
        get_state_store().remove_task(state_key, task_id)
    except sqlite3.Error as error:
        logger.warning("Telegram state store unavailable: {}", error)
    cancelled_id = result.get('task_id', task_id)
    await message.answer(t(MSG_TASK_CANCEL_DONE).format(task_id=cancelled_id))


async def _set_pause(
    message: Message, action: Callable[[int], None], reply: str
) -> None:
    """Apply the pause/resume action to this chat, then confirm it."""
    action(message.chat.id)
    await message.answer(t(reply))


@router.message(Command("desativar"))
@router.message(Command("deactivate"))
async def cmd_desativar(message: Message) -> None:
    """
    Pause bot processing for this chat until /ativar or /activate is used again.

    Args:
        message (Message): Incoming aiogram /desativar (or its English alias /deactivate) command; no default (required).
    """
    await _set_pause(message, pause_chat, MSG_BOT_PAUSED)


@router.message(Command("ativar"))
@router.message(Command("activate"))
async def cmd_ativar(message: Message) -> None:
    """
    Resume bot processing for this chat after a prior /desativar or /deactivate pause.

    Args:
        message (Message): Incoming aiogram /ativar (or its English alias /activate) command; no default (required).
    """
    await _set_pause(message, resume_chat, MSG_BOT_RESUMED)


@router.message(Command("feedback"))
async def cmd_feedback(message: Message, state: FSMContext) -> None:
    """
    Prompt the user to type their opinion of processing quality before entering a wait-for-text input state.

    Args:
        message (Message): Incoming aiogram /feedback command; no default (required).
        state (FSMContext): AIAGram FSM context used to transition into FeedbackStates.waiting_feedback after showing the prompt (no default, required aiogram-injected argument).
    """
    await state.set_state(FeedbackStates.waiting_feedback)
    await message.answer(t(MSG_FEEDBACK_PROMPT))


@router.message(StateFilter(FeedbackStates.waiting_feedback))
async def handle_feedback_text(message: Message, state: FSMContext) -> None:
    """Persist the user's free-text feedback to a local log file and acknowledge it.

    Args:
        message (Message): Aiogram Message holding the user's feedback text; no default (required).
        state (FSMContext): AIAGram FSM context that is cleared after the feedback is recorded (no default, aiogram-injected argument).
    """
    feedback = message.text or ""
    user = message.from_user
    user_info = f"{user.username or user.id}" if user else "unknown"

    logger.info(t(LOG_TELEGRAM_FEEDBACK_RECEIVED).format(
        user_info=user_info, feedback=feedback
    ))

    feedback_file = settings.temp_dir / "feedback.txt"
    feedback_file.parent.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().isoformat()
    with open(feedback_file, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] {user_info}: {feedback}\n")

    await state.clear()
    await message.answer(t(MSG_FEEDBACK_THANKS))
