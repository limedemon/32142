"""Логика MAX-бота на базе maxapi."""

import logging
import os
from datetime import date
from typing import Optional

from maxapi import Bot, Dispatcher
from maxapi.types import BotStarted, Command, MessageCreated

import db

logger = logging.getLogger(__name__)


async def resolve_booking_from_payload(
    payload: Optional[str],
    *,
    user_id: Optional[int] = None,
    chat_id: Optional[int] = None,
) -> Optional[dict]:
    """Поддерживает два формата payload:
    1) booking_<id> — готовая заявка, созданная на сайте/в Mini App
    2) pay_<item_id>_<YYYY-MM-DD>_<qty> — быстрый переход без формы
    """
    if not payload:
        return None

    if payload.startswith("booking_"):
        raw_id = payload.split("_", 1)[1]
        if raw_id.isdigit():
            saved = await db.get_booking(int(raw_id))
            if saved:
                return {
                    "id": saved["id"],
                    "title": saved["place_title"],
                    "unit": saved["place_unit"],
                    "price": saved["place_price"],
                    "date": saved["check_in"],
                    "qty": saved["qty"],
                    "total": saved["total_price"],
                    "guest_name": saved.get("guest_name", ""),
                    "phone": saved.get("phone", ""),
                }
        return None

    if payload.startswith("pay_"):
        parts = payload.split("_", 3)
        if len(parts) != 4:
            return None

        _, item_id, date_str, qty_str = parts
        item = await db.get_place(item_id)
        if not item:
            return None

        try:
            qty = max(1, min(30, int(qty_str)))
        except ValueError:
            qty = 1

        try:
            check_in_date = date.fromisoformat(date_str)
        except ValueError:
            check_in_date = date.today()

        total = int(item["price"]) * qty
        booking_id = await db.create_booking(
            place_id=item["id"],
            check_in=check_in_date,
            qty=qty,
            total_price=total,
            user_id=user_id,
            chat_id=chat_id,
        )

        return {
            "id": booking_id,
            "title": item["title"],
            "unit": item["unit"],
            "price": item["price"],
            "date": check_in_date.isoformat(),
            "qty": qty,
            "total": total,
            "guest_name": "",
            "phone": "",
        }

    return None


async def format_booking_text(booking: dict) -> str:
    settings = await db.get_settings()
    total_fmt = f"{booking['total']:,}".replace(",", " ")
    price_fmt = f"{booking['price']:,}".replace(",", " ")
    header = (
        f"Заявка на бронирование #{booking['id']}"
        if booking.get("id")
        else "Заявка на бронирование"
    )
    lines = [
        header,
        "",
        f"• Объект: {booking['title']}",
        f"• Дата заезда: {booking['date']}",
        f"• Длительность: {booking['qty']} ({booking['unit']})",
        f"• Тариф: {price_fmt} ₽ / {booking['unit']}",
        f"• Итого: {total_fmt} ₽",
    ]
    if booking.get("guest_name"):
        lines.append(f"• Гость: {booking['guest_name']}")
    if booking.get("phone"):
        lines.append(f"• Телефон: {booking['phone']}")

    payment_info = settings.get("payment_info", "").strip()
    admin_phone = settings.get("admin_phone", "").strip()
    lines.append("")
    if payment_info:
        lines.append(payment_info)
    if admin_phone:
        lines.append(f"Телефон администратора: {admin_phone}")
    return "\n".join(lines)


def build_bot_and_dispatcher(token: str) -> tuple[Bot, Dispatcher]:
    bot = Bot(token=token)
    dp = Dispatcher()

    @dp.bot_started()
    async def on_bot_started(event: BotStarted):
        payload = getattr(event, "payload", None)
        user = getattr(event, "user", None)
        user_id = getattr(user, "user_id", None) if user else None

        booking = await resolve_booking_from_payload(
            payload,
            user_id=user_id,
            chat_id=event.chat_id,
        )

        if booking:
            await event.bot.send_message(
                chat_id=event.chat_id,
                text=await format_booking_text(booking),
            )
            return

        await event.bot.send_message(
            chat_id=event.chat_id,
            text=(
                "Добро пожаловать на базу отдыха «Лесная заводь»!\n\n"
                "Откройте мини-приложение, выберите категорию, свободную дату "
                "в календаре и нажмите «Купить» — заявка сразу появится здесь."
            ),
        )

    @dp.message_created(Command("start"))
    async def on_start_command(event: MessageCreated):
        raw_text = (event.message.body.text or "").strip()
        parts = raw_text.split(maxsplit=1)
        payload = parts[1].strip() if len(parts) > 1 else None

        sender = getattr(event.message, "sender", None)
        user_id = getattr(sender, "user_id", None) if sender else None
        recipient = getattr(event.message, "recipient", None)
        chat_id = getattr(recipient, "chat_id", None) if recipient else None

        booking = await resolve_booking_from_payload(
            payload,
            user_id=user_id,
            chat_id=chat_id,
        )

        if booking:
            await event.message.answer(await format_booking_text(booking))
            return

        await event.message.answer(
            "Здравствуйте! Откройте мини-приложение «Лесная заводь», "
            "чтобы посмотреть домики, беседки, бани и свободные даты."
        )

    return bot, dp


async def run_bot_polling() -> None:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        logger.warning(
            "BOT_TOKEN не задан — веб-сервер и админка работают, бот MAX не запущен."
        )
        return

    bot, dp = build_bot_and_dispatcher(token)
    logger.info("Запускаем MAX-бота (Long Polling)...")
    await dp.start_polling(bot)
