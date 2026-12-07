"""Клавиатуры для обычных пользователей."""

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def resubscribe_kb() -> InlineKeyboardMarkup:
    """Кнопка «Подписаться снова» (показываем после /stop)."""
    builder = InlineKeyboardBuilder()
    builder.button(text="🔔 Подписаться снова", callback_data="resubscribe")
    return builder.as_markup()