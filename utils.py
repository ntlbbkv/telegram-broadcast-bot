"""Вспомогательные функции: кнопка-ссылка, отправка сообщения и безопасная рассылка."""

import asyncio
import logging
import time
from typing import Optional

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
from database import db
from keyboards.admin_kb import admin_menu_kb

# Результаты отправки одному пользователю
RESULT_SENT = "sent"
RESULT_BLOCKED = "blocked"
RESULT_FAILED = "failed"

# Запущенные рассылки (храним ссылки на задачи, чтобы Python их не удалил)
_tasks: set[asyncio.Task] = set()


# ---------------------------------------------------------------------------
# Кнопка-ссылка и отправка одного сообщения
# ---------------------------------------------------------------------------

def parse_button(raw: str) -> Optional[tuple[str, str]]:
    """
    Разбирает строку вида «Текст кнопки | https://ссылка».
    Возвращает (текст, ссылка) или None, если формат неправильный.
    """
    if "|" not in raw:
        return None
    text, url = raw.split("|", 1)
    text, url = text.strip(), url.strip()

    if not text or len(text) > 64:
        return None
    if not (url.startswith("https://") or url.startswith("http://")):
        return None
    if " " in url or len(url) > 500:
        return None
    return text, url


def build_link_kb(
    button_text: Optional[str], button_url: Optional[str]
) -> Optional[InlineKeyboardMarkup]:
    """Собирает клавиатуру с кнопкой-ссылкой или возвращает None, если кнопки нет."""
    if not button_text or not button_url:
        return None
    builder = InlineKeyboardBuilder()
    builder.button(text=button_text, url=button_url)
    return builder.as_markup()


async def send_broadcast_message(bot: Bot, chat_id: int, data: dict) -> Message:
    """
    Отправляет одно сообщение рассылки в указанный чат.
    Используется и для предпросмотра, и для настоящей рассылки.

    data содержит ключи: content_type ('text' или 'photo'), text,
    photo_file_id, button_text, button_url.
    """
    markup = build_link_kb(data.get("button_text"), data.get("button_url"))

    if data["content_type"] == "photo":
        return await bot.send_photo(
            chat_id,
            photo=data["photo_file_id"],
            caption=data.get("text"),
            reply_markup=markup,
        )
    return await bot.send_message(chat_id, data["text"], reply_markup=markup)


# ---------------------------------------------------------------------------
# Безопасная рассылка
# ---------------------------------------------------------------------------

async def _send_one(bot: Bot, user_id: int, data: dict) -> str:
    """
    Отправляет сообщение одному пользователю с обработкой ошибок.
    Возвращает RESULT_SENT, RESULT_BLOCKED или RESULT_FAILED.
    """
    for attempt in range(1, 4):  # до 3 попыток
        try:
            await send_broadcast_message(bot, user_id, data)
            return RESULT_SENT

        except TelegramRetryAfter as e:
            # Telegram просит подождать (слишком много сообщений)
            logging.warning("Лимит Telegram: ждём %s сек.", e.retry_after)
            await asyncio.sleep(e.retry_after + 1)

        except TelegramForbiddenError:
            # Пользователь заблокировал бота или удалил аккаунт
            await db.mark_blocked(user_id)
            return RESULT_BLOCKED

        except TelegramBadRequest as e:
            message = str(e).lower()
            if "chat not found" in message or "user is deactivated" in message:
                # Чата не существует: считаем пользователя недоступным
                await db.mark_blocked(user_id)
                return RESULT_BLOCKED
            logging.warning("Ошибка отправки пользователю %s: %s", user_id, e)
            return RESULT_FAILED

        except (TelegramNetworkError, TelegramServerError) as e:
            # Временный сбой сети или сервера Telegram: подождём и повторим
            logging.warning(
                "Временная ошибка (попытка %s из 3) для %s: %s", attempt, user_id, e
            )
            await asyncio.sleep(2)

        except TelegramAPIError as e:
            logging.warning("Ошибка Telegram для пользователя %s: %s", user_id, e)
            return RESULT_FAILED

        except Exception:
            logging.exception("Неожиданная ошибка при отправке пользователю %s", user_id)
            return RESULT_FAILED

    return RESULT_FAILED


def _progress_text(done: int, total: int, sent: int, blocked: int, failed: int) -> str:
    percent = int(done / total * 100) if total else 100
    return (
        "📤 <b>Рассылка идёт…</b>\n\n"
        f"Прогресс: {done} из {total} ({percent}%)\n"
        f"✅ Доставлено: {sent}\n"
        f"🚫 Заблокировали бота: {blocked}\n"
        f"⚠️ Другие ошибки: {failed}\n\n"
        "<i>Не останавливайте бота до конца рассылки.</i>"
    )


def _report_text(
    broadcast_id: int, total: int, sent: int, blocked: int, failed: int, crashed: bool
) -> str:
    not_delivered = blocked + failed
    title = (
        f"⚠️ <b>Рассылка №{broadcast_id} прервана из-за ошибки</b>"
        if crashed
        else f"✅ <b>Рассылка №{broadcast_id} завершена</b>"
    )
    text = (
        f"{title}\n\n"
        f"👥 Получателей: <b>{total}</b>\n"
        f"✅ Отправлено: <b>{sent}</b>\n"
        f"❌ Не доставлено: <b>{not_delivered}</b>\n"
        f"   🚫 заблокировали бота: {blocked}\n"
        f"   ⚠️ другие ошибки: {failed}"
    )
    if blocked:
        text += "\n\n<i>Заблокировавшие бота помечены в базе и не получат следующие рассылки.</i>"
    return text


async def _update_progress(
    bot: Bot, chat_id: int, message_id: int, text: str
) -> None:
    """Обновляет сообщение с прогрессом. Ошибки здесь не важны, пропускаем."""
    try:
        await bot.edit_message_text(text=text, chat_id=chat_id, message_id=message_id)
    except TelegramAPIError:
        pass


async def _run_broadcast(
    bot: Bot,
    admin_chat_id: int,
    progress_message_id: int,
    broadcast_id: int,
    data: dict,
    user_ids: list[int],
) -> None:
    """Рассылка в фоне: отправка, пауза, прогресс, запись итогов и отчёт."""
    total = len(user_ids)
    sent = blocked = failed = done = 0
    crashed = False
    last_update = time.monotonic()

    try:
        for user_id in user_ids:
            result = await _send_one(bot, user_id, data)
            if result == RESULT_SENT:
                sent += 1
            elif result == RESULT_BLOCKED:
                blocked += 1
            else:
                failed += 1
            done += 1

            # Пауза между сообщениями, чтобы не превысить лимиты Telegram
            await asyncio.sleep(config.SEND_DELAY)

            # Обновляем прогресс не чаще одного раза в 3 секунды
            if done < total and time.monotonic() - last_update >= 3:
                last_update = time.monotonic()
                await _update_progress(
                    bot, admin_chat_id, progress_message_id,
                    _progress_text(done, total, sent, blocked, failed),
                )
    except Exception:
        crashed = True
        logging.exception("Рассылка №%s прервана из-за ошибки", broadcast_id)

    # Записываем итоги в базу
    await db.finish_broadcast(broadcast_id, total, sent, failed, blocked)
    if crashed:
        await db.set_broadcast_status(broadcast_id, "error")

    # Отчёт администратору (новым сообщением, чтобы пришло уведомление)
    await _update_progress(
        bot, admin_chat_id, progress_message_id,
        f"📤 Рассылка №{broadcast_id}: отправка закончена.",
    )
    try:
        await bot.send_message(
            admin_chat_id,
            _report_text(broadcast_id, total, sent, blocked, failed, crashed),
            reply_markup=admin_menu_kb(),
        )
    except TelegramAPIError:
        logging.exception("Не удалось отправить отчёт администратору")


def is_broadcast_running() -> bool:
    """True, если сейчас идёт какая-то рассылка."""
    return bool(_tasks)


def start_broadcast(
    bot: Bot,
    admin_chat_id: int,
    progress_message_id: int,
    broadcast_id: int,
    data: dict,
    user_ids: list[int],
) -> None:
    """Запускает рассылку в фоне и сразу возвращает управление."""
    task = asyncio.create_task(
        _run_broadcast(
            bot, admin_chat_id, progress_message_id, broadcast_id, data, user_ids
        )
    )
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)