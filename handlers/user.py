"""Обработчики для обычных пользователей: /start, /stop, повторная подписка."""

import html
import logging

from aiogram import F, Router
from aiogram.filters import KICKED, ChatMemberUpdatedFilter, Command, CommandStart
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message

from database import db
from keyboards.user_kb import resubscribe_kb

router = Router()

# Все обработчики этого файла работают только в личных сообщениях с ботом
router.message.filter(F.chat.type == "private")


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    """Пользователь нажал /start: добавляем в базу подписчиков."""
    user = message.from_user
    result = await db.add_or_resubscribe(user.id, user.username, user.first_name)
    name = html.escape(user.first_name or "друг")

    if result == "new":
        text = (
            f"👋 Привет, {name}!\n\n"
            "Вы подписались на наши рассылки. Мы будем присылать только "
            "полезные новости и не будем спамить.\n\n"
            "Чтобы отписаться, отправьте /stop."
        )
    elif result == "resubscribed":
        text = (
            f"🎉 С возвращением, {name}! Вы снова подписаны на рассылки.\n\n"
            "Чтобы отписаться, отправьте /stop."
        )
    else:
        text = (
            f"{name}, вы уже подписаны на рассылки ✅\n\n"
            "Чтобы отписаться, отправьте /stop."
        )
    await message.answer(text)


@router.message(Command("stop"))
async def cmd_stop(message: Message) -> None:
    """Пользователь нажал /stop: отписываем."""
    user_id = message.from_user.id
    done = await db.unsubscribe(user_id)

    if done:
        await message.answer(
            "😔 Вы отписались от рассылок. Больше сообщений от нас не придёт.\n\n"
            "Передумали? Нажмите кнопку ниже или отправьте /start.",
            reply_markup=resubscribe_kb(),
        )
        return

    status = await db.get_user_status(user_id)
    if status is None:
        await message.answer("Вы ещё не были подписаны. Отправьте /start, чтобы подписаться.")
    else:
        await message.answer(
            "Вы уже отписаны от рассылок.",
            reply_markup=resubscribe_kb(),
        )


@router.callback_query(F.data == "resubscribe")
async def on_resubscribe(callback: CallbackQuery) -> None:
    """Нажата кнопка «Подписаться снова»."""
    user = callback.from_user
    await db.add_or_resubscribe(user.id, user.username, user.first_name)
    await callback.message.edit_text("🔔 Готово! Вы снова подписаны на рассылки.")
    await callback.answer("Вы подписаны ✅")


@router.my_chat_member(ChatMemberUpdatedFilter(KICKED))
async def on_bot_blocked(event: ChatMemberUpdated) -> None:
    """Пользователь заблокировал бота: помечаем его в базе."""
    user_id = event.from_user.id
    if await db.get_user_status(user_id) is not None:
        await db.mark_blocked(user_id)
        logging.info("Пользователь %s заблокировал бота", user_id)