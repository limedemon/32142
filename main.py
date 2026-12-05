"""Точка входа для Bothost: FastAPI (Mini App + Админка + API), PostgreSQL и MAX-бот."""

import asyncio
import calendar
import hashlib
import hmac
import logging
import os
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any, Optional

import uvicorn
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import db
from bot import run_bot_polling

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

ADMIN_COOKIE = "lz_admin_session"
MAX_UPLOAD_BYTES = 5 * 1024 * 1024


def _admin_password() -> str:
    return (os.getenv("ADMIN_PASSWORD") or "admin123").strip()


def _is_default_password() -> bool:
    return not bool((os.getenv("ADMIN_PASSWORD") or "").strip())


def _session_token() -> str:
    secret = _admin_password().encode("utf-8")
    return hmac.new(secret, b"lesnaya-zavod-admin-v1", hashlib.sha256).hexdigest()


def _is_admin(request: Request) -> bool:
    cookie_val = request.cookies.get(ADMIN_COOKIE, "")
    return bool(cookie_val) and hmac.compare_digest(cookie_val, _session_token())


def require_admin(request: Request) -> None:
    if not _is_admin(request):
        raise HTTPException(status_code=401, detail="Требуется авторизация администратора")


def require_db() -> None:
    if not db.is_connected():
        raise HTTPException(status_code=503, detail="База данных PostgreSQL не подключена")


def _three_month_bounds(ref: Optional[date] = None) -> tuple[date, date]:
    """Диапазон от 1-го числа текущего месяца до последнего дня месяца +2 (ровно 3 месяца)."""
    today = ref or date.today()
    start = today.replace(day=1)
    end_month = today.month + 2
    end_year = today.year
    while end_month > 12:
        end_month -= 12
        end_year += 1
    last_day = calendar.monthrange(end_year, end_month)[1]
    return start, date(end_year, end_month, last_day)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await db.init_db()
    bot_task = asyncio.create_task(run_bot_polling())
    try:
        yield
    finally:
        bot_task.cancel()
        try:
            await bot_task
        except asyncio.CancelledError:
            pass
        await db.close_db()


app = FastAPI(title="Лесная заводь — Сайт и админка", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# -------------------- SCHEMAS --------------------

class LoginBody(BaseModel):
    password: str


class BookingCreateBody(BaseModel):
    place_id: str
    check_in: str
    qty: int = Field(default=1, ge=1, le=30)
    guest_name: str = ""
    phone: str = ""
    comment: str = ""


class AdminBookingCreateBody(BookingCreateBody):
    status: str = "paid"


class BookingStatusBody(BaseModel):
    status: str


class CategoryCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    sort_order: int = 10


class CategoryUpdateBody(BaseModel):
    name: Optional[str] = None
    sort_order: Optional[int] = None
    is_active: Optional[bool] = None


class PlaceBody(BaseModel):
    id: Optional[str] = None
    category: str
    title: str = Field(min_length=1, max_length=120)
    subtitle: str = ""
    description: str = ""
    price: int = Field(ge=0)
    unit: str = "сут."
    guests: str = "до 4 гостей"
    badge: str = ""
    accent: str = "linear-gradient(135deg, #2d5a3c 0%, #528265 100%)"
    image_url: str = ""
    check_in_info: str = ""
    features: Any = []
    is_active: bool = True
    sort_order: int = 0


class ToggleDateBody(BaseModel):
    place_id: str
    day: str
    reason: str = "Закрыто администратором"


class SettingsBody(BaseModel):
    values: dict[str, str]


# -------------------- PAGES --------------------

@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/admin")
async def admin_page():
    return FileResponse(STATIC_DIR / "admin.html")


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "db": "connected" if db.is_connected() else "fallback",
    }


# -------------------- PUBLIC API --------------------

@app.get("/api/catalog")
async def get_catalog():
    today = date.today()
    start, end = _three_month_bounds(today)
    categories = await db.list_categories(include_inactive=False)
    items = await db.list_places(include_inactive=False)
    busy = await db.get_busy_map(start, end)
    settings = await db.get_settings()

    return {
        "bot_username": os.getenv("BOT_USERNAME", "your_bot_username").lstrip("@"),
        "db_connected": db.is_connected(),
        "today": today.isoformat(),
        "settings": settings,
        "categories": categories,
        "items": items,
        "busy": busy,
    }


@app.post("/api/bookings")
async def create_public_booking(body: BookingCreateBody):
    place = await db.get_place(body.place_id)
    if not place:
        raise HTTPException(status_code=404, detail="Выбранный объект не найден")

    try:
        check_in_date = date.fromisoformat(body.check_in)
    except ValueError:
        raise HTTPException(status_code=400, detail="Некорректная дата заезда")

    if check_in_date < date.today():
        raise HTTPException(status_code=400, detail="Нельзя выбрать прошедшую дату")

    available = await db.is_range_available(place["id"], check_in_date, body.qty, place["unit"])
    if not available:
        raise HTTPException(
            status_code=409,
            detail="Выбранные даты уже заняты. Выберите свободные (зелёные) даты в календаре.",
        )

    total = int(place["price"]) * body.qty
    booking_id = await db.create_booking(
        place_id=place["id"],
        check_in=check_in_date,
        qty=body.qty,
        total_price=total,
        guest_name=body.guest_name,
        phone=body.phone,
        comment=body.comment,
        status="pending",
    )

    bot_username = os.getenv("BOT_USERNAME", "your_bot_username").lstrip("@")
    payload = (
        f"booking_{booking_id}"
        if booking_id
        else f"pay_{place['id']}_{check_in_date.isoformat()}_{body.qty}"
    )
    settings = await db.get_settings()

    return {
        "booking_id": booking_id,
        "total_price": total,
        "bot_url": f"https://max.ru/{bot_username}?start={payload}",
        "payment_info": settings.get("payment_info", ""),
        "admin_phone": settings.get("admin_phone", ""),
    }


@app.get("/api/images/{img_id}")
async def serve_image(img_id: str):
    img = await db.get_image(img_id)
    if not img:
        raise HTTPException(status_code=404, detail="Изображение не найдено")
    content_type, data = img
    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": "public, max-age=604800"},
    )


# -------------------- ADMIN AUTH --------------------

@app.get("/api/admin/me")
async def admin_me(request: Request):
    return {
        "authenticated": _is_admin(request),
        "is_default_password": _is_default_password(),
        "db_connected": db.is_connected(),
    }


@app.post("/api/admin/login")
async def admin_login(body: LoginBody, response: Response):
    if not hmac.compare_digest(body.password.strip(), _admin_password()):
        raise HTTPException(status_code=401, detail="Неверный пароль")
    response.set_cookie(
        key=ADMIN_COOKIE,
        value=_session_token(),
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
    )
    return {"ok": True}


@app.post("/api/admin/logout")
async def admin_logout(response: Response):
    response.delete_cookie(ADMIN_COOKIE)
    return {"ok": True}


# -------------------- ADMIN API --------------------

@app.get("/api/admin/state", dependencies=[Depends(require_admin)])
async def admin_state():
    today = date.today()
    start, end = _three_month_bounds(today)
    return {
        "today": today.isoformat(),
        "db_connected": db.is_connected(),
        "is_default_password": _is_default_password(),
        "categories": await db.list_categories(include_inactive=True),
        "places": await db.list_places(include_inactive=True),
        "bookings": await db.list_bookings(limit=150),
        "busy": await db.get_busy_map(start, end),
        "settings": await db.get_settings(),
    }


@app.post("/api/admin/categories", dependencies=[Depends(require_admin), Depends(require_db)])
async def admin_create_category(body: CategoryCreateBody):
    try:
        return await db.create_category(body.name, body.sort_order)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Не удалось создать категорию: {exc}")


@app.patch("/api/admin/categories/{cat_id}", dependencies=[Depends(require_admin), Depends(require_db)])
async def admin_update_category(cat_id: int, body: CategoryUpdateBody):
    updated = await db.update_category(
        cat_id,
        name=body.name,
        sort_order=body.sort_order,
        is_active=body.is_active,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Категория не найдена")
    return updated


@app.delete("/api/admin/categories/{cat_id}", dependencies=[Depends(require_admin), Depends(require_db)])
async def admin_delete_category(cat_id: int):
    ok = await db.delete_category(cat_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Категория не найдена")
    return {"ok": True}


@app.post("/api/admin/places", dependencies=[Depends(require_admin), Depends(require_db)])
async def admin_create_place(body: PlaceBody):
    return await db.save_place(body.model_dump())


@app.put("/api/admin/places/{place_id}", dependencies=[Depends(require_admin), Depends(require_db)])
async def admin_update_place(place_id: str, body: PlaceBody):
    return await db.save_place(body.model_dump(), place_id=place_id)


@app.delete("/api/admin/places/{place_id}", dependencies=[Depends(require_admin), Depends(require_db)])
async def admin_delete_place(place_id: str):
    ok = await db.delete_place(place_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Объект не найден")
    return {"ok": True}


@app.post("/api/admin/upload", dependencies=[Depends(require_admin), Depends(require_db)])
async def admin_upload_image(file: UploadFile = File(...)):
    content_type = (file.content_type or "").lower()
    if not content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Можно загружать только изображения")
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="Файл слишком большой (максимум 5 МБ)")
    img_id = await db.save_image(content_type, data)
    return {"url": f"/api/images/{img_id}"}


@app.post("/api/admin/calendar/toggle", dependencies=[Depends(require_admin), Depends(require_db)])
async def admin_toggle_date(body: ToggleDateBody):
    try:
        day_obj = date.fromisoformat(body.day)
    except ValueError:
        raise HTTPException(status_code=400, detail="Некорректная дата")
    is_blocked = await db.toggle_blocked_date(body.place_id, day_obj, body.reason)
    start, end = _three_month_bounds()
    return {
        "blocked": is_blocked,
        "busy": await db.get_busy_map(start, end),
    }


@app.post("/api/admin/bookings", dependencies=[Depends(require_admin), Depends(require_db)])
async def admin_create_booking(body: AdminBookingCreateBody):
    place = await db.get_place(body.place_id, include_inactive=True)
    if not place:
        raise HTTPException(status_code=404, detail="Объект не найден")
    try:
        check_in_date = date.fromisoformat(body.check_in)
    except ValueError:
        raise HTTPException(status_code=400, detail="Некорректная дата")
    total = int(place["price"]) * body.qty
    booking_id = await db.create_booking(
        place_id=place["id"],
        check_in=check_in_date,
        qty=body.qty,
        total_price=total,
        guest_name=body.guest_name,
        phone=body.phone,
        comment=body.comment,
        status=body.status if body.status in ("pending", "paid", "cancelled") else "paid",
    )
    return await db.get_booking(booking_id)


@app.patch("/api/admin/bookings/{booking_id}", dependencies=[Depends(require_admin), Depends(require_db)])
async def admin_update_booking(booking_id: int, body: BookingStatusBody):
    try:
        updated = await db.update_booking_status(booking_id, body.status)
    except ValueError:
        raise HTTPException(status_code=400, detail="Неверный статус")
    if not updated:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    return updated


@app.delete("/api/admin/bookings/{booking_id}", dependencies=[Depends(require_admin), Depends(require_db)])
async def admin_delete_booking(booking_id: int):
    ok = await db.delete_booking(booking_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    return {"ok": True}


@app.put("/api/admin/settings", dependencies=[Depends(require_admin), Depends(require_db)])
async def admin_update_settings(body: SettingsBody):
    return await db.update_settings(body.values)


if __name__ == "__main__":
    port = int(os.getenv("PORT", "3000"))
    logger.info("Старт сервера на 0.0.0.0:%s", port)
    uvicorn.run(app, host="0.0.0.0", port=port)
