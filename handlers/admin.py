"""Обработчики админ-панели (доступны только ADMIN_ID)."""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

import config
from database import db
from keyboards.admin_kb import (
    admin_menu_kb,
    cancel_kb,
    confirm_kb,
    skip_button_kb,
    stats_kb,
)
from utils import (
    is_broadcast_running,
    parse_button,
    send_broadcast_message,
    start_broadcast,
)

router = Router()

# Защита: все обработчики этого файла работают только для администратора
router.message.filter(F.chat.type == "private", F.from_user.id == config.ADMIN_ID)
router.callback_query.filter(F.from_user.id == config.ADMIN_ID)

MENU_TEXT = "🛠 <b>Админ-панель</b>\n\nВыберите действие:"

NEW_BROADCAST_TEXT = (
    "✉️ <b>Новая рассылка</b>\n\n"
    "Пришлите <b>текст</b> сообщения или <b>фото с подписью</b>.\n\n"
    "Можно использовать форматирование Telegram (жирный, курсив, ссылки): "
    "оно сохранится."
)

BUTTON_TEXT = (
    "🔗 <b>Кнопка-ссылка</b> (необязательно)\n\n"
    "Пришлите текст кнопки и ссылку через вертикальную черту в таком виде:\n\n"
    "<code>Наш сайт | https://example.com</code>\n\n"
    "Ссылка должна начинаться с https:// или http://\n"
    "Если кнопка не нужна, нажмите «Пропустить»."
)


class BroadcastStates(StatesGroup):
    """Шаги создания рассылки."""

    waiting_content = State()   # ждём текст или фото
    waiting_button = State()    # ждём кнопку-ссылку (или «Пропустить»)
    confirm = State()           # ждём «Отправить» / «Запланировать» / «Отменить»
    waiting_schedule = State()  # ждём дату и время отложенной отправки


def build_stats_text(stats: dict) -> str:
    """Собирает текст статистики."""
    updated = datetime.now(config.TIMEZONE).strftime("%H:%M:%S")
    return (
        "📊 <b>Статистика подписчиков</b>\n\n"
        f"👥 Всего в базе: <b>{stats['total']}</b>\n"
        f"✅ Активных: <b>{stats['active']}</b>\n"
        f"🚪 Отписавшихся: <b>{stats['unsubscribed']}</b>\n"
        f"🚫 Заблокировавших бота: <b>{stats['blocked']}</b>\n"
        f"🆕 Новых за 7 дней: <b>{stats['new_7d']}</b>\n\n"
        f"<i>Обновлено в {updated} ({config.TIMEZONE_NAME})</i>"
    )


def schedule_prompt() -> str:
    """Текст с просьбой прислать дату и время (с текущим временем для ориентира)."""
    now_local = datetime.now(config.TIMEZONE).strftime("%d.%m.%Y %H:%M")
    return (
        "🕒 <b>Отложенная рассылка</b>\n\n"
        "Пришлите дату и время отправки в формате:\n\n"
        "<code>ДД.ММ.ГГГГ ЧЧ:ММ</code>\n\n"
        "Например: <code>15.12.2026 18:30</code>\n\n"
        f"Часовой пояс: <b>{config.TIMEZONE_NAME}</b>\n"
        f"Сейчас по этому поясу: <b>{now_local}</b>"
    )


def parse_local_datetime(raw: str) -> Optional[datetime]:
    """
    Разбирает «ДД.ММ.ГГГГ ЧЧ:ММ» как время в часовом поясе администратора.
    Возвращает время в UTC или None, если формат неправильный.
    """
    raw = raw.strip()
    for fmt in ("%d.%m.%Y %H:%M", "%d.%m.%y %H:%M"):
        try:
            naive = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return naive.replace(tzinfo=config.TIMEZONE).astimezone(timezone.utc)
    return None


# ---------------------------------------------------------------------------
# Главное меню и статистика
# ---------------------------------------------------------------------------

@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext) -> None:
    """Команда /admin: показывает меню (и сбрасывает незавершённую рассылку)."""
    await state.clear()
    await message.answer(MENU_TEXT, reply_markup=admin_menu_kb())


@router.callback_query(F.data == "admin:menu")
async def on_menu(callback: CallbackQuery, state: FSMContext) -> None:
    """Кнопка «В меню»."""
    await state.clear()
    await callback.message.edit_text(MENU_TEXT, reply_markup=admin_menu_kb())
    await callback.answer()


@router.callback_query(F.data == "admin:stats")
async def on_stats(callback: CallbackQuery) -> None:
    """Кнопки «Статистика» и «Обновить»."""
    stats = await db.get_stats()
    try:
        await callback.message.edit_text(build_stats_text(stats), reply_markup=stats_kb())
    except TelegramBadRequest:
        # Telegram ругается, если текст не изменился. Это не ошибка, пропускаем.
        pass
    await callback.answer("Обновлено ✅")


# ---------------------------------------------------------------------------
# Создание рассылки
# ---------------------------------------------------------------------------

@router.callback_query(F.data == "admin:new_broadcast")
async def on_new_broadcast(callback: CallbackQuery, state: FSMContext) -> None:
    """Кнопка «Создать рассылку»: начинаем с ожидания текста или фото."""
    await state.clear()
    await state.set_state(BroadcastStates.waiting_content)
    await callback.message.edit_text(NEW_BROADCAST_TEXT, reply_markup=cancel_kb())
    await callback.answer()


@router.callback_query(F.data == "bc:cancel")
async def on_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """Кнопки «Отмена» / «Отменить» на любом шаге."""
    await state.clear()
    await callback.message.edit_text(
        "❌ Рассылка отменена.\n\n" + MENU_TEXT, reply_markup=admin_menu_kb()
    )
    await callback.answer("Отменено")


# --- Шаг 1: текст или фото ---

@router.message(BroadcastStates.waiting_content, F.photo)
async def got_photo(message: Message, state: FSMContext) -> None:
    """Пришло фото (подпись необязательна)."""
    await state.update_data(
        content_type="photo",
        photo_file_id=message.photo[-1].file_id,  # берём самый большой размер
        text=message.html_text,  # подпись с сохранением форматирования (или None)
    )
    await ask_button(message, state)


@router.message(BroadcastStates.waiting_content, F.text, ~F.text.startswith("/"))
async def got_text(message: Message, state: FSMContext) -> None:
    """Пришёл текст."""
    await state.update_data(
        content_type="text",
        photo_file_id=None,
        text=message.html_text,
    )
    await ask_button(message, state)


@router.message(BroadcastStates.waiting_content, ~F.text)
async def got_unsupported_content(message: Message) -> None:
    """Пришло что-то другое (стикер, видео, файл и т. д.)."""
    await message.answer(
        "Пока поддерживается только <b>текст</b> или <b>фото</b>. "
        "Пришлите одно из них.",
        reply_markup=cancel_kb(),
    )


async def ask_button(message: Message, state: FSMContext) -> None:
    """Переходим к шагу «кнопка-ссылка»."""
    await state.set_state(BroadcastStates.waiting_button)
    await message.answer(BUTTON_TEXT, reply_markup=skip_button_kb())


# --- Шаг 2: кнопка-ссылка ---

@router.message(BroadcastStates.waiting_button, F.text, ~F.text.startswith("/"))
async def got_button(message: Message, state: FSMContext, bot: Bot) -> None:
    """Пришла строка «Текст | ссылка»."""
    parsed = parse_button(message.text)
    if parsed is None:
        await message.answer(
            "⚠️ Не получилось разобрать кнопку. Нужен такой формат:\n\n"
            "<code>Наш сайт | https://example.com</code>\n\n"
            "Текст кнопки до 64 символов, ссылка начинается с https:// или http://",
            reply_markup=skip_button_kb(),
        )
        return

    button_text, button_url = parsed
    await state.update_data(button_text=button_text, button_url=button_url)

    ok = await show_preview(message, state, bot)
    if not ok:
        # Telegram не принял ссылку: сбрасываем кнопку и просим прислать заново
        await state.update_data(button_text=None, button_url=None)


@router.message(BroadcastStates.waiting_button, ~F.text)
async def got_button_unsupported(message: Message) -> None:
    """На шаге кнопки прислали не текст."""
    await message.answer(
        "Пришлите кнопку текстом или нажмите «Пропустить».",
        reply_markup=skip_button_kb(),
    )


@router.callback_query(F.data == "bc:skip_button", BroadcastStates.waiting_button)
async def on_skip_button(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    """Кнопка «Пропустить»: рассылка будет без кнопки-ссылки."""
    await state.update_data(button_text=None, button_url=None)
    await callback.message.edit_reply_markup(reply_markup=None)  # убираем кнопки у вопроса
    await callback.answer()
    await show_preview(callback.message, state, bot)


# --- Шаг 3: предпросмотр и подтверждение ---

async def show_preview(message: Message, state: FSMContext, bot: Bot) -> bool:
    """
    Показывает предпросмотр рассылки и кнопки «Отправить / Запланировать / Отменить».
    Возвращает True, если всё получилось, и False, если Telegram не принял сообщение.
    """
    data = await state.get_data()

    try:
        await message.answer("👀 <b>Предпросмотр.</b> Так сообщение увидят подписчики:")
        await send_broadcast_message(bot, message.chat.id, data)
    except TelegramBadRequest as e:
        logging.warning("Не удалось показать предпросмотр: %s", e)
        await message.answer(
            "❌ Telegram не принял это сообщение. Чаще всего причина в ссылке на кнопке. "
            "Пришлите кнопку ещё раз в формате <code>Текст | https://ссылка</code> "
            "или нажмите «Пропустить».",
            reply_markup=skip_button_kb(),
        )
        return False

    stats = await db.get_stats()
    await state.set_state(BroadcastStates.confirm)
    await message.answer(
        f"Сейчас активных подписчиков: <b>{stats['active']}</b>.\n"
        "Отправить рассылку сейчас или запланировать на другое время?",
        reply_markup=confirm_kb(),
    )
    return True


@router.callback_query(F.data == "bc:send", BroadcastStates.confirm)
async def on_send(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    """Кнопка «Отправить сейчас»: сохраняем рассылку в базу и запускаем отправку в фоне."""
    # Две рассылки одновременно не запускаем (черновик при этом сохраняется)
    if is_broadcast_running():
        await callback.answer(
            "Другая рассылка ещё идёт. Дождитесь её окончания.", show_alert=True
        )
        return

    data = await state.get_data()
    await state.clear()  # сразу очищаем, чтобы двойное нажатие не запустило вторую рассылку

    user_ids = await db.get_active_user_ids()
    if not user_ids:
        await callback.message.edit_text(
            "⚠️ Нет активных подписчиков. Рассылка не отправлена.\n\n" + MENU_TEXT,
            reply_markup=admin_menu_kb(),
        )
        await callback.answer()
        return

    broadcast_id = await db.create_broadcast(
        content_type=data["content_type"],
        text=data.get("text"),
        photo_file_id=data.get("photo_file_id"),
        button_text=data.get("button_text"),
        button_url=data.get("button_url"),
    )

    await callback.message.edit_text(
        f"📤 <b>Рассылка №{broadcast_id} запущена</b>\n\n"
        f"Получателей: {len(user_ids)}\n"
        "Прогресс будет обновляться в этом сообщении."
    )
    await callback.answer("Запускаю рассылку")

    start_broadcast(
        bot=bot,
        admin_chat_id=callback.message.chat.id,
        progress_message_id=callback.message.message_id,
        broadcast_id=broadcast_id,
        data=data,
        user_ids=user_ids,
    )


# --- Шаг 4 (по желанию): отложенная отправка ---

@router.callback_query(F.data == "bc:schedule", BroadcastStates.confirm)
async def on_schedule_start(callback: CallbackQuery, state: FSMContext) -> None:
    """Кнопка «Запланировать»: просим прислать дату и время."""
    await state.set_state(BroadcastStates.waiting_schedule)
    await callback.message.edit_text(schedule_prompt(), reply_markup=cancel_kb())
    await callback.answer()


@router.message(BroadcastStates.waiting_schedule, F.text, ~F.text.startswith("/"))
async def got_schedule(message: Message, state: FSMContext) -> None:
    """Пришли дата и время: проверяем и сохраняем запланированную рассылку."""
    send_at = parse_local_datetime(message.text)
    if send_at is None:
        await message.answer(
            "⚠️ Не получилось разобрать дату. Нужен такой формат:\n\n"
            "<code>ДД.ММ.ГГГГ ЧЧ:ММ</code>\n\n"
            "Например: <code>15.12.2026 18:30</code>",
            reply_markup=cancel_kb(),
        )
        return

    now = datetime.now(timezone.utc)
    if send_at < now + timedelta(minutes=1):
        await message.answer(
            "⚠️ Это время уже прошло или слишком близко. "
            "Укажите время минимум через 1 минуту от текущего.\n\n"
            + schedule_prompt(),
            reply_markup=cancel_kb(),
        )
        return
    if send_at > now + timedelta(days=365):
        await message.answer(
            "⚠️ Слишком далёкая дата. Можно планировать не дальше чем на год вперёд.",
            reply_markup=cancel_kb(),
        )
        return

    data = await state.get_data()
    await state.clear()

    broadcast_id = await db.create_broadcast(
        content_type=data["content_type"],
        text=data.get("text"),
        photo_file_id=data.get("photo_file_id"),
        button_text=data.get("button_text"),
        button_url=data.get("button_url"),
        scheduled_at=send_at.strftime("%Y-%m-%d %H:%M:%S"),  # в базе храним UTC
    )

    local_text = send_at.astimezone(config.TIMEZONE).strftime("%d.%m.%Y %H:%M")
    await message.answer(
        f"🕒 <b>Рассылка №{broadcast_id} запланирована</b>\n\n"
        f"Отправка: <b>{local_text}</b> ({config.TIMEZONE_NAME})\n\n"
        "Получатели определяются в момент отправки. Бот должен быть запущен: "
        "если он будет выключен, рассылка уйдёт после следующего запуска.\n"
        "Отменить её можно в разделе «История рассылок».",
        reply_markup=admin_menu_kb(),
    )


@router.message(BroadcastStates.waiting_schedule, ~F.text)
async def got_schedule_unsupported(message: Message) -> None:
    """На шаге времени прислали не текст."""
    await message.answer(
        "Пришлите дату и время текстом, например: <code>15.12.2026 18:30</code>",
        reply_markup=cancel_kb(),
    )


@router.callback_query(F.data.startswith("bc:"))
async def on_stale_button(callback: CallbackQuery) -> None:
    """
    Нажата кнопка от старого сообщения (например, бота перезапускали
    и он забыл, на каком шаге вы были).
    """
    await callback.answer(
        "Этот шаг уже неактуален. Откройте /admin и создайте рассылку заново.",
        show_alert=True,
    )