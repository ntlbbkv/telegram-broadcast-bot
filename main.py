"""Точка входа: запуск бота."""

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, BotCommandScopeChat

import config
from database import db
from handlers import admin, history, user
from scheduler import scheduler_loop


async def set_commands(bot: Bot) -> None:
    """Меню команд: общее для всех и расширенное для администратора."""
    user_commands = [
        BotCommand(command="start", description="Подписаться на рассылки"),
        BotCommand(command="stop", description="Отписаться от рассылок"),
    ]
    await bot.set_my_commands(user_commands)

    # Администратору добавляем команду /admin (видна только ему)
    admin_commands = user_commands + [
        BotCommand(command="admin", description="Админ-панель"),
    ]
    try:
        await bot.set_my_commands(
            admin_commands, scope=BotCommandScopeChat(chat_id=config.ADMIN_ID)
        )
    except Exception as e:
        # Если вы ещё ни разу не писали боту, Telegram может вернуть ошибку. Не страшно.
        logging.warning("Не удалось задать меню команд для админа: %s", e)


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    # Создаём таблицы в базе данных, если их ещё нет
    await db.init_db()

    # Рассылки, которые остались «отправляющимися» после остановки бота, помечаем прерванными
    interrupted = await db.mark_interrupted_broadcasts()
    if interrupted:
        logging.warning("Найдено прерванных рассылок: %s", interrupted)

    bot = Bot(
        token=config.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()

    # Порядок важен: сначала админ-панель, потом обычные пользователи
    dp.include_router(admin.router)
    dp.include_router(history.router)
    dp.include_router(user.router)

    await set_commands(bot)
    await bot.delete_webhook(drop_pending_updates=True)

    # Планировщик отложенных рассылок работает в фоне рядом с ботом
    scheduler_task = asyncio.create_task(scheduler_loop(bot))

    logging.info("Бот запущен. Для остановки нажмите Ctrl+C.")
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logging.info("Бот остановлен.")