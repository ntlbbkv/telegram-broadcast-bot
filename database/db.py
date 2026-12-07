"""Работа с базой данных SQLite (через aiosqlite)."""

from datetime import datetime, timedelta, timezone
from typing import Optional

import aiosqlite

from config import DB_PATH

# Статусы подписчика
STATUS_ACTIVE = "active"
STATUS_UNSUBSCRIBED = "unsubscribed"
STATUS_BLOCKED = "blocked"


def now_utc() -> str:
    """Текущее время по UTC в виде строки 'ГГГГ-ММ-ДД ЧЧ:ММ:СС'."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


async def init_db() -> None:
    """Создаёт таблицы, если их ещё нет. Вызывается при запуске бота."""
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id    INTEGER PRIMARY KEY,
                username   TEXT,
                first_name TEXT,
                status     TEXT NOT NULL DEFAULT 'active',
                joined_at  TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS broadcasts (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at    TEXT NOT NULL,
                content_type  TEXT NOT NULL,
                text          TEXT,
                photo_file_id TEXT,
                button_text   TEXT,
                button_url    TEXT,
                status        TEXT NOT NULL,
                scheduled_at  TEXT,
                finished_at   TEXT,
                total         INTEGER NOT NULL DEFAULT 0,
                sent          INTEGER NOT NULL DEFAULT 0,
                failed        INTEGER NOT NULL DEFAULT 0,
                blocked       INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        await conn.commit()


# ---------------------------------------------------------------------------
# Подписчики
# ---------------------------------------------------------------------------

async def add_or_resubscribe(
    user_id: int, username: Optional[str], first_name: Optional[str]
) -> str:
    """
    Обрабатывает /start.
    Возвращает:
      'new'          - пользователь новый, добавлен в базу;
      'resubscribed' - он был отписан или заблокировал бота, теперь снова активен;
      'already'      - он уже был активным подписчиком.
    """
    now = now_utc()
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            "SELECT status FROM users WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()

        if row is None:
            await conn.execute(
                "INSERT INTO users (user_id, username, first_name, status, joined_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, username, first_name, STATUS_ACTIVE, now, now),
            )
            result = "new"
        elif row[0] == STATUS_ACTIVE:
            await conn.execute(
                "UPDATE users SET username = ?, first_name = ?, updated_at = ? WHERE user_id = ?",
                (username, first_name, now, user_id),
            )
            result = "already"
        else:
            await conn.execute(
                "UPDATE users SET username = ?, first_name = ?, status = ?, updated_at = ? "
                "WHERE user_id = ?",
                (username, first_name, STATUS_ACTIVE, now, user_id),
            )
            result = "resubscribed"

        await conn.commit()
        return result


async def unsubscribe(user_id: int) -> bool:
    """
    Обрабатывает /stop.
    Возвращает True, если пользователь был активным и теперь отписан,
    и False, если отписывать было некого (его нет в базе или он уже не активен).
    """
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            "UPDATE users SET status = ?, updated_at = ? WHERE user_id = ? AND status = ?",
            (STATUS_UNSUBSCRIBED, now_utc(), user_id, STATUS_ACTIVE),
        )
        await conn.commit()
        return cursor.rowcount > 0


async def mark_blocked(user_id: int) -> None:
    """Помечает пользователя как заблокировавшего бота."""
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "UPDATE users SET status = ?, updated_at = ? WHERE user_id = ?",
            (STATUS_BLOCKED, now_utc(), user_id),
        )
        await conn.commit()


async def get_user_status(user_id: int) -> Optional[str]:
    """Возвращает статус пользователя или None, если его нет в базе."""
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            "SELECT status FROM users WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()
        return row[0] if row else None


async def get_active_user_ids() -> list[int]:
    """Список ID всех активных подписчиков (им уходит рассылка)."""
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            "SELECT user_id FROM users WHERE status = ? ORDER BY joined_at",
            (STATUS_ACTIVE,),
        )
        rows = await cursor.fetchall()
        return [row[0] for row in rows]


async def get_all_users() -> list[dict]:
    """Все подписчики со всеми полями (для экспорта в CSV)."""
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        cursor = await conn.execute("SELECT * FROM users ORDER BY joined_at")
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def get_stats() -> dict:
    """Статистика для админ-панели."""
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            """
            SELECT
                COUNT(*),
                COALESCE(SUM(status = 'active'), 0),
                COALESCE(SUM(status = 'unsubscribed'), 0),
                COALESCE(SUM(status = 'blocked'), 0),
                COALESCE(SUM(joined_at >= ?), 0)
            FROM users
            """,
            (week_ago,),
        )
        row = await cursor.fetchone()
        return {
            "total": row[0],
            "active": row[1],
            "unsubscribed": row[2],
            "blocked": row[3],
            "new_7d": row[4],
        }


# ---------------------------------------------------------------------------
# Рассылки
# ---------------------------------------------------------------------------

async def create_broadcast(
    content_type: str,
    text: Optional[str],
    photo_file_id: Optional[str],
    button_text: Optional[str],
    button_url: Optional[str],
    scheduled_at: Optional[str] = None,
) -> int:
    """
    Сохраняет рассылку и возвращает её номер (id).
    Если указан scheduled_at (время UTC), рассылка получает статус 'scheduled'
    (ждёт своего времени), иначе 'sending' (отправляется сейчас).
    """
    status = "scheduled" if scheduled_at else "sending"
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            """
            INSERT INTO broadcasts
                (created_at, content_type, text, photo_file_id, button_text, button_url,
                 status, scheduled_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (now_utc(), content_type, text, photo_file_id, button_text, button_url,
             status, scheduled_at),
        )
        await conn.commit()
        return cursor.lastrowid


async def finish_broadcast(
    broadcast_id: int, total: int, sent: int, failed: int, blocked: int
) -> None:
    """Записывает итоги рассылки и ставит статус 'done'."""
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            """
            UPDATE broadcasts
            SET status = 'done', finished_at = ?, total = ?, sent = ?, failed = ?, blocked = ?
            WHERE id = ?
            """,
            (now_utc(), total, sent, failed, blocked, broadcast_id),
        )
        await conn.commit()


async def set_broadcast_status(broadcast_id: int, status: str) -> None:
    """Меняет статус рассылки (например, 'sending' или 'error')."""
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "UPDATE broadcasts SET status = ? WHERE id = ?", (status, broadcast_id)
        )
        await conn.commit()


async def claim_scheduled_broadcast(broadcast_id: int) -> bool:
    """
    «Забирает» запланированную рассылку в работу: 'scheduled' -> 'sending'.
    Возвращает True, если получилось. Если рассылку уже отменили или забрали,
    возвращает False (так одна рассылка не уйдёт дважды).
    """
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            "UPDATE broadcasts SET status = 'sending' WHERE id = ? AND status = 'scheduled'",
            (broadcast_id,),
        )
        await conn.commit()
        return cursor.rowcount > 0


async def cancel_scheduled_broadcast(broadcast_id: int) -> bool:
    """
    Отменяет запланированную рассылку. Возвращает True, если отменили,
    и False, если рассылка уже не в статусе 'scheduled' (ушла, завершена, уже отменена).
    """
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            "UPDATE broadcasts SET status = 'cancelled', finished_at = ? "
            "WHERE id = ? AND status = 'scheduled'",
            (now_utc(), broadcast_id),
        )
        await conn.commit()
        return cursor.rowcount > 0


async def mark_interrupted_broadcasts() -> int:
    """
    Вызывается при запуске бота. Рассылки со статусом 'sending' остались
    от предыдущего запуска (бота остановили посреди отправки), на самом деле
    они давно не идут. Помечаем их как 'interrupted'. Возвращает их количество.
    """
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            "UPDATE broadcasts SET status = 'interrupted', finished_at = ? "
            "WHERE status = 'sending'",
            (now_utc(),),
        )
        await conn.commit()
        return cursor.rowcount


async def get_broadcast(broadcast_id: int) -> Optional[dict]:
    """Одна рассылка по номеру или None."""
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        cursor = await conn.execute(
            "SELECT * FROM broadcasts WHERE id = ?", (broadcast_id,)
        )
        row = await cursor.fetchone()
        return dict(row) if row else None


async def get_broadcasts(limit: int = 10) -> list[dict]:
    """Последние рассылки, новые сверху (для истории)."""
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        cursor = await conn.execute(
            "SELECT * FROM broadcasts ORDER BY id DESC LIMIT ?", (limit,)
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def get_due_scheduled_broadcasts() -> list[dict]:
    """Запланированные рассылки, время которых уже наступило."""
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        cursor = await conn.execute(
            "SELECT * FROM broadcasts WHERE status = 'scheduled' AND scheduled_at <= ? "
            "ORDER BY scheduled_at",
            (now_utc(),),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]