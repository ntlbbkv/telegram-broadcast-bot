"""История рассылок и экспорт подписчиков в CSV (только для ADMIN_ID)."""

import csv
import html
import logging
import re
from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardMarkup

import config
from database import db
from keyboards.admin_kb import history_item_kb, history_list_kb

router = Router()

# Защита: кнопки этого файла работают только для администратора
router.callback_query.filter(F.from_user.id == config.ADMIN_ID)

# Статус рассылки -> (значок, название)
BROADCAST_STATUSES = {
    "done": ("✅", "Завершена"),
    "sending": ("⏳", "Отправляется"),
    "scheduled": ("🕒", "Запланирована"),
    "cancelled": ("❌", "Отменена"),
    "interrupted": ("⚠️", "Прервана (бот был остановлен)"),
    "error": ("⚠️", "Прервана из-за ошибки"),
}

# Статус подписчика -> текст для CSV
USER_STATUSES = {
    "active": "активен",
    "unsubscribed": "отписался",
    "blocked": "заблокировал бота",
}


def fmt_dt(value: str | None, short: bool = False) -> str:
    """
    Время из базы (UTC) -> время в часовом поясе администратора.
    '2026-12-03 07:20:05' -> '03.12.2026 14:20' (или '03.12 14:20' для кнопок).
    """
    if not value:
        return "—"
    try:
        dt = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return value
    dt = dt.astimezone(config.TIMEZONE)
    return dt.strftime("%d.%m %H:%M" if short else "%d.%m.%Y %H:%M")


def status_label(status: str) -> tuple[str, str]:
    return BROADCAST_STATUSES.get(status, ("❔", status))


def short_label(b: dict) -> str:
    """Подпись кнопки в списке: «✅ №5 · 03.12 14:20 · 8/10» или «🕒 №6 · на 05.12 18:30»."""
    icon, _ = status_label(b["status"])
    if b["status"] == "scheduled":
        return f"{icon} №{b['id']} · на {fmt_dt(b['scheduled_at'], short=True)}"
    label = f"{icon} №{b['id']} · {fmt_dt(b['created_at'], short=True)}"
    if b["status"] == "done":
        label += f" · {b['sent']}/{b['total']}"
    return label


def text_preview(text: str | None, limit: int = 200) -> str:
    """
    Текст рассылки хранится с HTML-тегами. Убираем теги, обрезаем и экранируем,
    чтобы в Telegram ничего не сломалось.
    """
    if not text:
        return "без текста"
    plain = html.unescape(re.sub(r"<[^>]+>", "", text)).strip()
    if len(plain) > limit:
        plain = plain[:limit].rstrip() + "…"
    return html.escape(plain)


async def safe_edit(callback: CallbackQuery, text: str, markup: InlineKeyboardMarkup) -> None:
    """Меняет текст сообщения. Если текст не изменился, Telegram ругается: это не ошибка."""
    try:
        await callback.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest:
        pass


async def render_item(broadcast_id: int) -> tuple[str, InlineKeyboardMarkup] | None:
    """Собирает текст и кнопки с подробностями одной рассылки (или None, если её нет)."""
    b = await db.get_broadcast(broadcast_id)
    if b is None:
        return None

    icon, status_name = status_label(b["status"])
    kind = "🖼 Фото" if b["content_type"] == "photo" else "📝 Текст"
    if b["button_text"]:
        button = f"{html.escape(b['button_text'])} → {html.escape(b['button_url'] or '')}"
    else:
        button = "нет"

    lines = [
        f"📨 <b>Рассылка №{b['id']}</b>",
        "",
        f"Статус: {icon} {status_name}",
        f"Создана: {fmt_dt(b['created_at'])}",
        f"Тип: {kind}",
        f"Кнопка-ссылка: {button}",
        f"Текст: {text_preview(b['text'])}",
        "",
    ]

    if b["scheduled_at"] and b["status"] != "scheduled":
        lines.insert(4, f"Было запланировано на: {fmt_dt(b['scheduled_at'])}")

    if b["status"] in ("done", "error"):
        not_delivered = b["blocked"] + b["failed"]
        lines += [
            f"Завершена: {fmt_dt(b['finished_at'])}",
            f"👥 Получателей: <b>{b['total']}</b>",
            f"✅ Отправлено: <b>{b['sent']}</b>",
            f"❌ Не доставлено: <b>{not_delivered}</b>",
            f"   🚫 заблокировали бота: {b['blocked']}",
            f"   ⚠️ другие ошибки: {b['failed']}",
        ]
    elif b["status"] == "interrupted":
        lines.append("<i>Итоги не сохранены: бота остановили во время отправки.</i>")
    elif b["status"] == "sending":
        lines.append("<i>Рассылка идёт прямо сейчас.</i>")
    elif b["status"] == "scheduled":
        lines.append(f"🕒 Отправка запланирована на <b>{fmt_dt(b['scheduled_at'])}</b>")
        lines.append("<i>Получатели определяются в момент отправки.</i>")
    elif b["status"] == "cancelled":
        lines.append(f"Отменена: {fmt_dt(b['finished_at'])}")

    markup = history_item_kb(b["id"], cancellable=(b["status"] == "scheduled"))
    return "\n".join(lines), markup


# ---------------------------------------------------------------------------
# История рассылок
# ---------------------------------------------------------------------------

@router.callback_query(F.data == "admin:history")
async def on_history(callback: CallbackQuery) -> None:
    """Список последних 10 рассылок."""
    broadcasts = await db.get_broadcasts(limit=10)
    if broadcasts:
        text = (
            "📜 <b>История рассылок</b>\n\n"
            "Последние 10 рассылок. Нажмите на рассылку, чтобы увидеть подробности.\n"
            f"<i>Время указано в часовом поясе {config.TIMEZONE_NAME}. "
            "В скобках: доставлено / получателей.</i>"
        )
    else:
        text = "📜 <b>История рассылок</b>\n\nПока не было ни одной рассылки."

    items = [(b["id"], short_label(b)) for b in broadcasts]
    await safe_edit(callback, text, history_list_kb(items))
    await callback.answer()


@router.callback_query(F.data.startswith("hist:"))
async def on_history_item(callback: CallbackQuery) -> None:
    """Подробности одной рассылки."""
    try:
        broadcast_id = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer()
        return

    rendered = await render_item(broadcast_id)
    if rendered is None:
        await callback.answer("Рассылка не найдена", show_alert=True)
        return

    await safe_edit(callback, *rendered)
    await callback.answer()


@router.callback_query(F.data.startswith("hist_cancel:"))
async def on_history_cancel(callback: CallbackQuery) -> None:
    """Кнопка «Отменить рассылку» у запланированной рассылки."""
    try:
        broadcast_id = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer()
        return

    cancelled = await db.cancel_scheduled_broadcast(broadcast_id)
    if cancelled:
        await callback.answer("Рассылка отменена ✅")
    else:
        await callback.answer(
            "Не удалось отменить: рассылка уже отправляется или завершена.",
            show_alert=True,
        )

    rendered = await render_item(broadcast_id)
    if rendered is not None:
        await safe_edit(callback, *rendered)


# ---------------------------------------------------------------------------
# Экспорт подписчиков в CSV
# ---------------------------------------------------------------------------

def safe_cell(value: str | None) -> str:
    """
    Защита таблицы: если имя начинается с = + - @, Excel может принять его за формулу.
    Ставим перед ним апостроф, и Excel показывает такой текст как обычный.
    """
    value = value or ""
    if value and value[0] in "=+-@":
        return "'" + value
    return value


def write_csv(path, users: list[dict]) -> None:
    """Записывает подписчиков в CSV-файл."""
    # utf-8-sig: Excel правильно читает кириллицу; delimiter ';': так Excel
    # в русской Windows сам разносит данные по колонкам
    with open(path, "w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file, delimiter=";")
        writer.writerow(
            ["Telegram ID", "Username", "Имя", "Статус",
             "Дата подписки (UTC)", "Обновлено (UTC)"]
        )
        for u in users:
            writer.writerow(
                [
                    u["user_id"],
                    f"@{u['username']}" if u["username"] else "",
                    safe_cell(u["first_name"]),
                    USER_STATUSES.get(u["status"], u["status"]),
                    u["joined_at"],
                    u["updated_at"],
                ]
            )


@router.callback_query(F.data == "admin:export")
async def on_export(callback: CallbackQuery) -> None:
    """Кнопка «Экспорт подписчиков»: создаём CSV, присылаем файлом и удаляем с диска."""
    users = await db.get_all_users()
    if not users:
        await callback.answer("Список подписчиков пока пуст.", show_alert=True)
        return

    await callback.answer("Готовлю файл…")

    filename = f"subscribers_{datetime.now().strftime('%Y-%m-%d_%H-%M')}.csv"
    path = config.EXPORTS_DIR / filename
    try:
        write_csv(path, users)
        await callback.message.answer_document(
            FSInputFile(path, filename=filename),
            caption=f"📥 Экспорт подписчиков: {len(users)} чел.",
        )
    except TelegramAPIError:
        logging.exception("Не удалось отправить файл экспорта")
        await callback.message.answer("❌ Не получилось отправить файл. Попробуйте ещё раз.")
    finally:
        # Файл с личными данными подписчиков не должен лежать на диске
        path.unlink(missing_ok=True)