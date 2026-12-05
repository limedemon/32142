"""Асинхронная работа с PostgreSQL (asyncpg) для каталога и бронирований."""

import json
import logging
import os
from datetime import date
from typing import Any, Optional

import asyncpg

from catalog import CATALOG, CATALOG_BY_ID

logger = logging.getLogger(__name__)

_pool: Optional[asyncpg.Pool] = None


def get_dsn() -> str:
    return (
        os.getenv("baza")
        or os.getenv("BAZA")
        or os.getenv("DATABASE_URL")
        or ""
    ).strip()


def is_connected() -> bool:
    return _pool is not None


async def init_db() -> bool:
    """Создаёт пул соединений, таблицы и наполняет стартовый каталог."""
    global _pool
    dsn = get_dsn()
    if not dsn:
        logger.warning("Переменная окружения 'baza' не задана — используется встроенный каталог.")
        return False

    try:
        _pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=5)
        async with _pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS places (
                    id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    subtitle TEXT NOT NULL,
                    price INTEGER NOT NULL,
                    unit TEXT NOT NULL,
                    guests TEXT NOT NULL,
                    badge TEXT NOT NULL DEFAULT '',
                    accent TEXT NOT NULL DEFAULT '',
                    features JSONB NOT NULL DEFAULT '[]'::jsonb,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    sort_order INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS bookings (
                    id SERIAL PRIMARY KEY,
                    place_id TEXT NOT NULL REFERENCES places(id),
                    user_id BIGINT,
                    chat_id BIGINT,
                    check_in DATE NOT NULL,
                    qty INTEGER NOT NULL DEFAULT 1,
                    total_price INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    phone TEXT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                """
            )

            count = await conn.fetchval("SELECT COUNT(*) FROM places")
            if count == 0:
                for idx, item in enumerate(CATALOG):
                    await conn.execute(
                        """
                        INSERT INTO places
                            (id, category, title, subtitle, price, unit, guests, badge, accent, features, sort_order)
                        VALUES
                            ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11)
                        ON CONFLICT (id) DO NOTHING
                        """,
                        item["id"],
                        item["category"],
                        item["title"],
                        item["subtitle"],
                        item["price"],
                        item["unit"],
                        item["guests"],
                        item["badge"],
                        item["accent"],
                        json.dumps(item["features"], ensure_ascii=False),
                        idx,
                    )
                logger.info("Стартовый каталог (%s объектов) загружен в PostgreSQL.", len(CATALOG))

        logger.info("PostgreSQL подключена успешно.")
        return True
    except Exception:
        logger.exception("Не удалось подключиться к PostgreSQL — работаем со встроенным каталогом.")
        _pool = None
        return False


async def close_db() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


async def list_places() -> list[dict[str, Any]]:
    if _pool is None:
        return list(CATALOG)

    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, category, title, subtitle, price, unit, guests, badge, accent, features
            FROM places
            WHERE is_active = TRUE
            ORDER BY sort_order ASC, id ASC
            """
        )

    result: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if isinstance(item["features"], str):
            item["features"] = json.loads(item["features"])
        result.append(item)
    return result


async def get_place(place_id: str) -> Optional[dict[str, Any]]:
    if _pool is None:
        return CATALOG_BY_ID.get(place_id)

    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, category, title, subtitle, price, unit, guests, badge, accent, features
            FROM places
            WHERE id = $1 AND is_active = TRUE
            """,
            place_id,
        )
    if not row:
        return None
    item = dict(row)
    if isinstance(item["features"], str):
        item["features"] = json.loads(item["features"])
    return item


async def create_booking(
    *,
    place_id: str,
    check_in: date,
    qty: int,
    total_price: int,
    user_id: Optional[int] = None,
    chat_id: Optional[int] = None,
) -> Optional[int]:
    if _pool is None:
        return None

    async with _pool.acquire() as conn:
        booking_id = await conn.fetchval(
            """
            INSERT INTO bookings (place_id, user_id, chat_id, check_in, qty, total_price, status)
            VALUES ($1, $2, $3, $4, $5, $6, 'pending')
            RETURNING id
            """,
            place_id,
            user_id,
            chat_id,
            check_in,
            qty,
            total_price,
        )
    return int(booking_id) if booking_id is not None else None
