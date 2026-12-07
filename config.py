"""Настройки бота: читаем значения из файла .env."""

import os
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

# Папка, в которой лежит этот файл (корень проекта)
BASE_DIR = Path(__file__).resolve().parent

# Загружаем переменные из файла .env
load_dotenv(BASE_DIR / ".env")


def _get_required(name: str) -> str:
    """Берёт обязательную переменную из .env или останавливает запуск с понятной ошибкой."""
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(
            f"В файле .env не заполнена переменная {name}. "
            f"Откройте .env и впишите значение."
        )
    return value


# --- Токен бота ---
BOT_TOKEN: str = _get_required("BOT_TOKEN")
if ":" not in BOT_TOKEN:
    raise RuntimeError(
        "BOT_TOKEN выглядит неправильно. Токен от @BotFather содержит двоеточие, "
        "например 1234567890:AAH... Проверьте файл .env."
    )

# --- ID администратора ---
try:
    ADMIN_ID: int = int(_get_required("ADMIN_ID"))
except ValueError:
    raise RuntimeError(
        "ADMIN_ID должен состоять только из цифр (ваш числовой Telegram ID). "
        "Проверьте файл .env."
    )

# --- Путь к базе данных ---
_db_path = Path(os.getenv("DB_PATH", "database/bot.db"))
if not _db_path.is_absolute():
    _db_path = BASE_DIR / _db_path
DB_PATH: Path = _db_path
DB_PATH.parent.mkdir(parents=True, exist_ok=True)  # создаём папку, если её нет

# --- Пауза между сообщениями при рассылке (секунды) ---
try:
    SEND_DELAY: float = float(os.getenv("SEND_DELAY", "0.05"))
except ValueError:
    raise RuntimeError("SEND_DELAY должен быть числом, например 0.05. Проверьте файл .env.")

# --- Часовой пояс администратора (для отложенных рассылок) ---
TIMEZONE_NAME: str = os.getenv("TIMEZONE", "UTC").strip() or "UTC"
try:
    TIMEZONE = ZoneInfo(TIMEZONE_NAME)
except (ZoneInfoNotFoundError, ValueError):
    raise RuntimeError(
        f"Неизвестный часовой пояс TIMEZONE={TIMEZONE_NAME}. "
        "Укажите название вида Europe/Moscow или Asia/Almaty. "
        "Если название правильное, выполните: pip install tzdata"
    )

# --- Папка для экспорта (CSV) ---
EXPORTS_DIR: Path = BASE_DIR / "exports"
EXPORTS_DIR.mkdir(exist_ok=True)