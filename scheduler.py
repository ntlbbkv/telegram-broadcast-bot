"""Планировщик: следит за запланированными рассылками и запускает их вовремя."""

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

import config
from database import db
from keyboards.admin_kb import admin_menu_kb
from utils import is_broadcast_running, start_broadcast

CHECK_INTERVAL = 15  # как часто проверяем базу, в секундах


async def _launch(bot: Bot, broadcast: dict) -> None:
    """Запускает одну запланированную рассылку."""
    broadcast_id = broadcast["id"]

    # Забираем рассылку в работу. Если её только что отменили, выходим.
    if not await db.claim_scheduled_broadcast(broadcast_id):
        return

    user_ids = await db.get_active_user_ids()
    if not user_ids:
        await db.finish_broadcast(broadcast_id, 0, 0, 0, 0)
        try:
            await bot.send_message(
                config.ADMIN_ID,
                f"⚠️ Запланированная рассылка №{broadcast_id} не отправлена: "
                "нет активных подписчиков.",
                reply_markup=admin_menu_kb(),
            )
        except TelegramAPIError:
            logging.exception("Не удалось уведомить администратора")
        return

    # Сообщение, в котором будет обновляться прогресс
    progress_message_id = 0
    try:
        message = await bot.send_message(
            config.ADMIN_ID,
            f"⏰ <b>Запускаю запланированную рассылку №{broadcast_id}</b>\n\n"
            f"Получателей: {len(user_ids)}",
        )
        progress_message_id = message.message_id
    except TelegramAPIError:
        logging.exception("Не удалось написать администратору, рассылка всё равно пойдёт")

    data = {
        "content_type": broadcast["content_type"],
        "text": broadcast["text"],
        "photo_file_id": broadcast["photo_file_id"],
        "button_text": broadcast["button_text"],
        "button_url": broadcast["button_url"],
    }
    logging.info("Запускаю запланированную рассылку №%s", broadcast_id)
    start_broadcast(
        bot=bot,
        admin_chat_id=config.ADMIN_ID,
        progress_message_id=progress_message_id,
        broadcast_id=broadcast_id,
        data=data,
        user_ids=user_ids,
    )


async def scheduler_loop(bot: Bot) -> None:
    """Бесконечный цикл проверки. Запускается один раз при старте бота."""
    logging.info("Планировщик запущен (проверка каждые %s сек.)", CHECK_INTERVAL)
    while True:
        try:
            # Две рассылки одновременно не запускаем: ждём, пока закончится текущая
            if not is_broadcast_running():
                due = await db.get_due_scheduled_broadcasts()
                if due:
                    await _launch(bot, due[0])
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception("Ошибка в планировщике")
        await asyncio.sleep(CHECK_INTERVAL)