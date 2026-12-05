"""Асинхронная работа с PostgreSQL (asyncpg): категории, объекты, календарь, брони, фото, настройки."""

import json
import logging
import os
import re
import uuid
from datetime import date, timedelta
from typing import Any, Optional

import asyncpg

from catalog import CATALOG, CATALOG_BY_ID, DEFAULT_CATEGORIES, DEFAULT_SETTINGS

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


def _slugify(text: str) -> str:
    translit = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
        "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
        "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
        "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
        "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    }
    raw = "".join(translit.get(ch, ch) for ch in text.lower())
    slug = re.sub(r"[^a-z0-9]+", "-", raw).strip("-")
    return slug or f"item-{uuid.uuid4().hex[:6]}"


def _normalize_place(row: Any) -> dict[str, Any]:
    item = dict(row)
    if isinstance(item.get("features"), str):
        item["features"] = json.loads(item["features"])
    item["features"] = item.get("features") or []
    item["description"] = item.get("description") or item.get("subtitle") or ""
    item["image_url"] = item.get("image_url") or ""
    item["check_in_info"] = item.get("check_in_info") or ""
    return item


def _occupied_days(check_in: date, qty: int, unit: str) -> list[date]:
    """Какие календарные дни занимает подтверждённая бронь."""
    if unit == "час":
        return [check_in]
    span = max(1, min(30, int(qty or 1)))
    return [check_in + timedelta(days=i) for i in range(span)]


async def init_db() -> bool:
    """Создаёт пул соединений, таблицы, мягкие миграции и стартовые данные."""
    global _pool
    dsn = get_dsn()
    if not dsn:
        logger.warning("Переменная окружения 'baza' не задана — используется встроенный каталог.")
        return False

    try:
        _pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=8)
        async with _pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS categories (
                    id SERIAL PRIMARY KEY,
                    slug TEXT UNIQUE NOT NULL,
                    name TEXT UNIQUE NOT NULL,
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE
                );

                CREATE TABLE IF NOT EXISTS places (
                    id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    subtitle TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    price INTEGER NOT NULL,
                    unit TEXT NOT NULL,
                    guests TEXT NOT NULL,
                    badge TEXT NOT NULL DEFAULT '',
                    accent TEXT NOT NULL DEFAULT '',
                    image_url TEXT NOT NULL DEFAULT '',
                    check_in_info TEXT NOT NULL DEFAULT '',
                    features JSONB NOT NULL DEFAULT '[]'::jsonb,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    sort_order INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS bookings (
                    id SERIAL PRIMARY KEY,
                    place_id TEXT NOT NULL REFERENCES places(id) ON DELETE CASCADE,
                    user_id BIGINT,
                    chat_id BIGINT,
                    guest_name TEXT NOT NULL DEFAULT '',
                    phone TEXT NOT NULL DEFAULT '',
                    comment TEXT NOT NULL DEFAULT '',
                    check_in DATE NOT NULL,
                    qty INTEGER NOT NULL DEFAULT 1,
                    total_price INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS blocked_dates (
                    id SERIAL PRIMARY KEY,
                    place_id TEXT NOT NULL REFERENCES places(id) ON DELETE CASCADE,
                    day DATE NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    UNIQUE(place_id, day)
                );

                CREATE TABLE IF NOT EXISTS images (
                    id TEXT PRIMARY KEY,
                    content_type TEXT NOT NULL,
                    data BYTEA NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

            # Мягкие миграции, если таблицы уже создавались на прошлой версии
            await conn.execute(
                """
                ALTER TABLE places ADD COLUMN IF NOT EXISTS description TEXT NOT NULL DEFAULT '';
                ALTER TABLE places ADD COLUMN IF NOT EXISTS image_url TEXT NOT NULL DEFAULT '';
                ALTER TABLE places ADD COLUMN IF NOT EXISTS check_in_info TEXT NOT NULL DEFAULT '';
                ALTER TABLE bookings ADD COLUMN IF NOT EXISTS guest_name TEXT NOT NULL DEFAULT '';
                ALTER TABLE bookings ADD COLUMN IF NOT EXISTS comment TEXT NOT NULL DEFAULT '';
                """
            )

            # Приводим старую категорию «Баня» -> «Бани»
            await conn.execute("UPDATE places SET category = 'Бани' WHERE category = 'Баня'")

            # Сидирование категорий
            cat_count = await conn.fetchval("SELECT COUNT(*) FROM categories")
            if cat_count == 0:
                for cat in DEFAULT_CATEGORIES:
                    await conn.execute(
                        """
                        INSERT INTO categories (slug, name, sort_order)
                        VALUES ($1, $2, $3)
                        ON CONFLICT (slug) DO NOTHING
                        """,
                        cat["slug"],
                        cat["name"],
                        cat["sort_order"],
                    )

            # Сидирование настроек
            for k, v in DEFAULT_SETTINGS.items():
                await conn.execute(
                    """
                    INSERT INTO settings (key, value) VALUES ($1, $2)
                    ON CONFLICT (key) DO NOTHING
                    """,
                    k,
                    v,
                )

            # Сидирование объектов
            places_count = await conn.fetchval("SELECT COUNT(*) FROM places")
            if places_count == 0:
                for idx, item in enumerate(CATALOG):
                    await conn.execute(
                        """
                        INSERT INTO places
                            (id, category, title, subtitle, description, price, unit, guests,
                             badge, accent, image_url, check_in_info, features, sort_order)
                        VALUES
                            ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13::jsonb, $14)
                        ON CONFLICT (id) DO NOTHING
                        """,
                        item["id"],
                        item["category"],
                        item["title"],
                        item["subtitle"],
                        item["description"],
                        item["price"],
                        item["unit"],
                        item["guests"],
                        item["badge"],
                        item["accent"],
                        item["image_url"],
                        item["check_in_info"],
                        json.dumps(item["features"], ensure_ascii=False),
                        idx,
                    )
            else:
                # Дозаполняем подробные описания у стартовых объектов, если они были пустые после 1-й версии
                for item in CATALOG:
                    await conn.execute(
                        """
                        UPDATE places
                        SET description = CASE WHEN description = '' THEN $2 ELSE description END,
                            check_in_info = CASE WHEN check_in_info = '' THEN $3 ELSE check_in_info END
                        WHERE id = $1
                        """,
                        item["id"],
                        item["description"],
                        item["check_in_info"],
                    )

        logger.info("PostgreSQL подключена и мигрирована успешно.")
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


# -------------------- FIRST-USER ADMIN CLAIM --------------------

async def get_admin_info() -> dict[str, Any]:
    """Возвращает данные первого пользователя, получившего права администратора."""
    if _pool is None:
        return {"admin_user_id": None, "admin_chat_id": None, "admin_name": ""}
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT key, value FROM settings WHERE key IN ('admin_user_id', 'admin_chat_id', 'admin_name')"
        )
    data = {r["key"]: r["value"] for r in rows}
    uid = int(data["admin_user_id"]) if data.get("admin_user_id", "").isdigit() else None
    cid = int(data["admin_chat_id"]) if data.get("admin_chat_id", "").lstrip("-").isdigit() else None
    return {
        "admin_user_id": uid,
        "admin_chat_id": cid,
        "admin_name": data.get("admin_name", ""),
    }


async def claim_first_admin(
    user_id: int,
    chat_id: Optional[int] = None,
    name: str = "",
) -> tuple[bool, Optional[int]]:
    """Атомарно выдаёт админку первому пользователю, написавшему боту.

    Возвращает (claimed_now, current_admin_user_id).
    """
    if _pool is None or user_id is None:
        return False, None

    async with _pool.acquire() as conn:
        async with conn.transaction():
            inserted = await conn.fetchval(
                """
                INSERT INTO settings (key, value)
                VALUES ('admin_user_id', $1)
                ON CONFLICT (key) DO NOTHING
                RETURNING value
                """,
                str(user_id),
            )
            if inserted is not None:
                if chat_id is not None:
                    await conn.execute(
                        """
                        INSERT INTO settings (key, value) VALUES ('admin_chat_id', $1)
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                        """,
                        str(chat_id),
                    )
                if name:
                    await conn.execute(
                        """
                        INSERT INTO settings (key, value) VALUES ('admin_name', $1)
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                        """,
                        name.strip(),
                    )
                return True, int(user_id)

            existing_raw = await conn.fetchval(
                "SELECT value FROM settings WHERE key = 'admin_user_id'"
            )
            existing_id = int(existing_raw) if existing_raw and existing_raw.isdigit() else None

            # Если это сам действующий админ — обновим chat_id, чтобы уведомления точно доходили
            if existing_id == int(user_id) and chat_id is not None:
                await conn.execute(
                    """
                    INSERT INTO settings (key, value) VALUES ('admin_chat_id', $1)
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                    """,
                    str(chat_id),
                )
            return False, existing_id


async def reset_admin() -> None:
    """Сбрасывает привязку администратора MAX (следующий написавший боту станет новым админом)."""
    if _pool is None:
        return
    async with _pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM settings WHERE key IN ('admin_user_id', 'admin_chat_id', 'admin_name')"
        )


# -------------------- SETTINGS --------------------

async def get_settings() -> dict[str, str]:
    merged = dict(DEFAULT_SETTINGS)
    if _pool is None:
        return merged
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT key, value FROM settings")
    for row in rows:
        merged[row["key"]] = row["value"]
    return merged


async def update_settings(data: dict[str, str]) -> dict[str, str]:
    if _pool is None:
        return dict(DEFAULT_SETTINGS)
    async with _pool.acquire() as conn:
        for k, v in data.items():
            if k in DEFAULT_SETTINGS:
                await conn.execute(
                    """
                    INSERT INTO settings (key, value) VALUES ($1, $2)
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                    """,
                    k,
                    str(v).strip(),
                )
    return await get_settings()


# -------------------- CATEGORIES --------------------

async def list_categories(*, include_inactive: bool = False) -> list[dict[str, Any]]:
    if _pool is None:
        return [
            {"id": i + 1, "slug": c["slug"], "name": c["name"], "sort_order": c["sort_order"], "is_active": True}
            for i, c in enumerate(DEFAULT_CATEGORIES)
        ]

    where = "" if include_inactive else "WHERE is_active = TRUE"
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT id, slug, name, sort_order, is_active
            FROM categories
            {where}
            ORDER BY sort_order ASC, id ASC
            """
        )
    return [dict(r) for r in rows]


async def create_category(name: str, sort_order: int = 10) -> dict[str, Any]:
    assert _pool is not None
    clean_name = name.strip()
    slug = _slugify(clean_name)
    async with _pool.acquire() as conn:
        # Гарантируем уникальность slug
        existing = await conn.fetchval("SELECT 1 FROM categories WHERE slug = $1", slug)
        if existing:
            slug = f"{slug}-{uuid.uuid4().hex[:4]}"
        row = await conn.fetchrow(
            """
            INSERT INTO categories (slug, name, sort_order, is_active)
            VALUES ($1, $2, $3, TRUE)
            RETURNING id, slug, name, sort_order, is_active
            """,
            slug,
            clean_name,
            sort_order,
        )
    return dict(row)


async def update_category(cat_id: int, *, name: Optional[str] = None, sort_order: Optional[int] = None, is_active: Optional[bool] = None) -> Optional[dict[str, Any]]:
    assert _pool is not None
    async with _pool.acquire() as conn:
        old = await conn.fetchrow("SELECT id, slug, name, sort_order, is_active FROM categories WHERE id = $1", cat_id)
        if not old:
            return None
        new_name = name.strip() if name is not None and name.strip() else old["name"]
        new_order = sort_order if sort_order is not None else old["sort_order"]
        new_active = is_active if is_active is not None else old["is_active"]

        async with conn.transaction():
            row = await conn.fetchrow(
                """
                UPDATE categories
                SET name = $2, sort_order = $3, is_active = $4
                WHERE id = $1
                RETURNING id, slug, name, sort_order, is_active
                """,
                cat_id,
                new_name,
                new_order,
                new_active,
            )
            if new_name != old["name"]:
                await conn.execute("UPDATE places SET category = $1 WHERE category = $2", new_name, old["name"])
    return dict(row)


async def delete_category(cat_id: int) -> bool:
    assert _pool is not None
    async with _pool.acquire() as conn:
        res = await conn.execute("DELETE FROM categories WHERE id = $1", cat_id)
    return res.endswith("1")


# -------------------- PLACES --------------------

async def list_places(*, include_inactive: bool = False) -> list[dict[str, Any]]:
    if _pool is None:
        return [dict(item, is_active=True, sort_order=i) for i, item in enumerate(CATALOG)]

    where = "" if include_inactive else "WHERE is_active = TRUE"
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT id, category, title, subtitle, description, price, unit, guests,
                   badge, accent, image_url, check_in_info, features, is_active, sort_order
            FROM places
            {where}
            ORDER BY sort_order ASC, id ASC
            """
        )
    return [_normalize_place(r) for r in rows]


async def get_place(place_id: str, *, include_inactive: bool = False) -> Optional[dict[str, Any]]:
    if _pool is None:
        item = CATALOG_BY_ID.get(place_id)
        return dict(item, is_active=True, sort_order=0) if item else None

    cond = "id = $1" if include_inactive else "id = $1 AND is_active = TRUE"
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            f"""
            SELECT id, category, title, subtitle, description, price, unit, guests,
                   badge, accent, image_url, check_in_info, features, is_active, sort_order
            FROM places
            WHERE {cond}
            """,
            place_id,
        )
    return _normalize_place(row) if row else None


async def save_place(data: dict[str, Any], *, place_id: Optional[str] = None) -> dict[str, Any]:
    assert _pool is not None
    pid = (place_id or data.get("id") or _slugify(data.get("title", "place"))).strip()
    features = data.get("features") or []
    if isinstance(features, str):
        features = [f.strip() for f in features.split(",") if f.strip()]

    async with _pool.acquire() as conn:
        if place_id is None:
            exists = await conn.fetchval("SELECT 1 FROM places WHERE id = $1", pid)
            if exists:
                pid = f"{pid}-{uuid.uuid4().hex[:4]}"

        row = await conn.fetchrow(
            """
            INSERT INTO places
                (id, category, title, subtitle, description, price, unit, guests,
                 badge, accent, image_url, check_in_info, features, is_active, sort_order)
            VALUES
                ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13::jsonb, $14, $15)
            ON CONFLICT (id) DO UPDATE SET
                category = EXCLUDED.category,
                title = EXCLUDED.title,
                subtitle = EXCLUDED.subtitle,
                description = EXCLUDED.description,
                price = EXCLUDED.price,
                unit = EXCLUDED.unit,
                guests = EXCLUDED.guests,
                badge = EXCLUDED.badge,
                accent = EXCLUDED.accent,
                image_url = EXCLUDED.image_url,
                check_in_info = EXCLUDED.check_in_info,
                features = EXCLUDED.features,
                is_active = EXCLUDED.is_active,
                sort_order = EXCLUDED.sort_order
            RETURNING id, category, title, subtitle, description, price, unit, guests,
                      badge, accent, image_url, check_in_info, features, is_active, sort_order
            """,
            pid,
            str(data.get("category", "Домики")).strip(),
            str(data.get("title", "")).strip(),
            str(data.get("subtitle", "")).strip(),
            str(data.get("description", "")).strip(),
            max(0, int(data.get("price", 0))),
            str(data.get("unit", "сут.")).strip() or "сут.",
            str(data.get("guests", "до 4 гостей")).strip(),
            str(data.get("badge", "")).strip(),
            str(data.get("accent", "linear-gradient(135deg, #2d5a3c 0%, #528265 100%)")).strip(),
            str(data.get("image_url", "")).strip(),
            str(data.get("check_in_info", "")).strip(),
            json.dumps(features, ensure_ascii=False),
            bool(data.get("is_active", True)),
            int(data.get("sort_order", 0)),
        )
    return _normalize_place(row)


async def delete_place(place_id: str) -> bool:
    assert _pool is not None
    async with _pool.acquire() as conn:
        res = await conn.execute("DELETE FROM places WHERE id = $1", place_id)
    return res.endswith("1")


# -------------------- IMAGES --------------------

async def save_image(content_type: str, data: bytes) -> str:
    assert _pool is not None
    img_id = uuid.uuid4().hex
    async with _pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO images (id, content_type, data) VALUES ($1, $2, $3)",
            img_id,
            content_type,
            data,
        )
    return img_id


async def get_image(img_id: str) -> Optional[tuple[str, bytes]]:
    if _pool is None:
        return None
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT content_type, data FROM images WHERE id = $1", img_id)
    if not row:
        return None
    return row["content_type"], bytes(row["data"])


# -------------------- AVAILABILITY & BLOCKED DATES --------------------

async def get_busy_map(start_day: date, end_day: date) -> dict[str, dict[str, str]]:
    """Возвращает карту занятых дат по каждому объекту: {place_id: {'YYYY-MM-DD': 'booked'|'blocked'}}."""
    busy: dict[str, dict[str, str]] = {}
    if _pool is None:
        return busy

    async with _pool.acquire() as conn:
        # 1) Ручные блокировки дат
        blocked_rows = await conn.fetch(
            """
            SELECT place_id, day
            FROM blocked_dates
            WHERE day >= $1 AND day <= $2
            """,
            start_day,
            end_day,
        )
        for r in blocked_rows:
            busy.setdefault(r["place_id"], {})[r["day"].isoformat()] = "blocked"

        # 2) Подтверждённые / оплаченные бронирования
        lookback_start = start_day - timedelta(days=31)
        booking_rows = await conn.fetch(
            """
            SELECT b.place_id, b.check_in, b.qty, p.unit
            FROM bookings b
            JOIN places p ON p.id = b.place_id
            WHERE b.status = 'paid'
              AND b.check_in >= $1
              AND b.check_in <= $2
            """,
            lookback_start,
            end_day,
        )
        for r in booking_rows:
            for d in _occupied_days(r["check_in"], r["qty"], r["unit"]):
                if start_day <= d <= end_day:
                    busy.setdefault(r["place_id"], {})[d.isoformat()] = "booked"

    return busy


async def is_range_available(place_id: str, check_in: date, qty: int, unit: str) -> bool:
    days = _occupied_days(check_in, qty, unit)
    if not days:
        return True
    busy_map = await get_busy_map(min(days), max(days))
    place_busy = busy_map.get(place_id, {})
    return all(d.isoformat() not in place_busy for d in days)


async def toggle_blocked_date(place_id: str, day: date, reason: str = "Закрыто администратором") -> bool:
    """Переключает ручную блокировку даты. Возвращает True если дата закрыта, False если открыта."""
    assert _pool is not None
    async with _pool.acquire() as conn:
        deleted = await conn.execute(
            "DELETE FROM blocked_dates WHERE place_id = $1 AND day = $2",
            place_id,
            day,
        )
        if deleted.endswith("1"):
            return False
        await conn.execute(
            """
            INSERT INTO blocked_dates (place_id, day, reason)
            VALUES ($1, $2, $3)
            ON CONFLICT (place_id, day) DO NOTHING
            """,
            place_id,
            day,
            reason,
        )
        return True


# -------------------- BOOKINGS --------------------

async def create_booking(
    *,
    place_id: str,
    check_in: date,
    qty: int,
    total_price: int,
    user_id: Optional[int] = None,
    chat_id: Optional[int] = None,
    guest_name: str = "",
    phone: str = "",
    comment: str = "",
    status: str = "pending",
) -> Optional[int]:
    if _pool is None:
        return None

    async with _pool.acquire() as conn:
        booking_id = await conn.fetchval(
            """
            INSERT INTO bookings
                (place_id, user_id, chat_id, guest_name, phone, comment, check_in, qty, total_price, status)
            VALUES
                ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            RETURNING id
            """,
            place_id,
            user_id,
            chat_id,
            guest_name.strip(),
            phone.strip(),
            comment.strip(),
            check_in,
            qty,
            total_price,
            status,
        )
    return int(booking_id) if booking_id is not None else None


async def get_booking(booking_id: int) -> Optional[dict[str, Any]]:
    if _pool is None:
        return None
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT b.id, b.place_id, p.title AS place_title, p.category AS place_category,
                   p.unit AS place_unit, p.price AS place_price,
                   b.user_id, b.chat_id, b.guest_name, b.phone, b.comment,
                   b.check_in, b.qty, b.total_price, b.status, b.created_at
            FROM bookings b
            JOIN places p ON p.id = b.place_id
            WHERE b.id = $1
            """,
            booking_id,
        )
    if not row:
        return None
    d = dict(row)
    d["check_in"] = d["check_in"].isoformat()
    d["created_at"] = d["created_at"].isoformat()
    return d


async def list_bookings(*, status: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
    if _pool is None:
        return []
    async with _pool.acquire() as conn:
        if status and status != "all":
            rows = await conn.fetch(
                """
                SELECT b.id, b.place_id, p.title AS place_title, p.category AS place_category,
                       p.unit AS place_unit, b.guest_name, b.phone, b.comment,
                       b.check_in, b.qty, b.total_price, b.status, b.created_at
                FROM bookings b
                JOIN places p ON p.id = b.place_id
                WHERE b.status = $1
                ORDER BY b.created_at DESC
                LIMIT $2
                """,
                status,
                limit,
            )
        else:
            rows = await conn.fetch(
                """
                SELECT b.id, b.place_id, p.title AS place_title, p.category AS place_category,
                       p.unit AS place_unit, b.guest_name, b.phone, b.comment,
                       b.check_in, b.qty, b.total_price, b.status, b.created_at
                FROM bookings b
                JOIN places p ON p.id = b.place_id
                ORDER BY b.created_at DESC
                LIMIT $1
                """,
                limit,
            )

    out = []
    for r in rows:
        d = dict(r)
        d["check_in"] = d["check_in"].isoformat()
        d["created_at"] = d["created_at"].isoformat()
        out.append(d)
    return out


async def update_booking_status(booking_id: int, status: str) -> Optional[dict[str, Any]]:
    assert _pool is not None
    if status not in ("pending", "paid", "cancelled"):
        raise ValueError("Invalid booking status")
    async with _pool.acquire() as conn:
        updated = await conn.fetchval(
            "UPDATE bookings SET status = $2 WHERE id = $1 RETURNING id",
            booking_id,
            status,
        )
    if updated is None:
        return None
    return await get_booking(booking_id)


async def delete_booking(booking_id: int) -> bool:
    assert _pool is not None
    async with _pool.acquire() as conn:
        res = await conn.execute("DELETE FROM bookings WHERE id = $1", booking_id)
    return res.endswith("1")
