"""Клавиатуры админ-панели."""

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def admin_menu_kb() -> InlineKeyboardMarkup:
    """Главное меню админ-панели."""
    builder = InlineKeyboardBuilder()
    builder.button(text="✉️ Создать рассылку", callback_data="admin:new_broadcast")
    builder.button(text="📊 Статистика", callback_data="admin:stats")
    builder.button(text="📜 История рассылок", callback_data="admin:history")
    builder.button(text="📥 Экспорт подписчиков (CSV)", callback_data="admin:export")
    builder.adjust(1)  # по одной кнопке в строке
    return builder.as_markup()


def stats_kb() -> InlineKeyboardMarkup:
    """Кнопки под статистикой."""
    builder = InlineKeyboardBuilder()
    builder.button(text="🔄 Обновить", callback_data="admin:stats")
    builder.button(text="⬅️ В меню", callback_data="admin:menu")
    builder.adjust(2)  # две кнопки в одной строке
    return builder.as_markup()


def cancel_kb() -> InlineKeyboardMarkup:
    """Одна кнопка «Отмена» (на шаге ввода текста, фото или времени)."""
    builder = InlineKeyboardBuilder()
    builder.button(text="❌ Отмена", callback_data="bc:cancel")
    return builder.as_markup()


def skip_button_kb() -> InlineKeyboardMarkup:
    """Кнопки на шаге добавления ссылки: пропустить или отменить."""
    builder = InlineKeyboardBuilder()
    builder.button(text="⏭ Пропустить", callback_data="bc:skip_button")
    builder.button(text="❌ Отмена", callback_data="bc:cancel")
    builder.adjust(2)
    return builder.as_markup()


def confirm_kb() -> InlineKeyboardMarkup:
    """Подтверждение рассылки после предпросмотра."""
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Отправить сейчас", callback_data="bc:send")
    builder.button(text="🕒 Запланировать", callback_data="bc:schedule")
    builder.button(text="❌ Отменить", callback_data="bc:cancel")
    builder.adjust(1)
    return builder.as_markup()


def history_list_kb(items: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    """Список рассылок: по кнопке на каждую. items = [(номер, подпись кнопки), ...]."""
    builder = InlineKeyboardBuilder()
    for broadcast_id, label in items:
        builder.button(text=label, callback_data=f"hist:{broadcast_id}")
    builder.button(text="⬅️ В меню", callback_data="admin:menu")
    builder.adjust(1)
    return builder.as_markup()


def history_item_kb(broadcast_id: int, cancellable: bool = False) -> InlineKeyboardMarkup:
    """
    Кнопки под подробностями одной рассылки.
    Если рассылка запланирована (cancellable=True), добавляем кнопку отмены.
    """
    builder = InlineKeyboardBuilder()
    if cancellable:
        builder.button(text="🗑 Отменить рассылку", callback_data=f"hist_cancel:{broadcast_id}")
    builder.button(text="⬅️ К списку", callback_data="admin:history")
    builder.button(text="🏠 В меню", callback_data="admin:menu")
    if cancellable:
        builder.adjust(1, 2)  # отмена отдельной строкой, две других рядом
    else:
        builder.adjust(2)
    return builder.as_markup()