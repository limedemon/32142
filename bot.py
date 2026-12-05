"""Логика MAX-бота на базе maxapi."""

import logging
import os
from datetime import date
from typing import Optional

from maxapi import Bot, Dispatcher
from maxapi.types import BotStarted, Command, MessageCreated

import db

logger = logging.getLogger(__name__)


async def parse_and_save_booking(
    payload: Optional[str],
    *,
    user_id: Optional[int] = None,
    chat_id: Optional[int] = None,
) -> Optional[dict]:
    """Разбирает стартовый payload вида: pay_<item_id>_<YYYY-MM-DD>_<qty> и сохраняет в БД."""
    if not payload or not payload.startswith("pay_"):
        return None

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
        "item": item,
        "date": check_in_date.isoformat(),
        "qty": qty,
        "total": total,
    }


def format_booking_text(booking: dict) -> str:
    item = booking["item"]
    total_fmt = f"{booking['total']:,}".replace(",", " ")
    price_fmt = f"{item['price']:,}".replace(",", " ")
    header = (
        f"🏕 Заявка на бронирование #{booking['id']}"
        if booking.get("id")
        else "🏕 Заявка на бронирование"
    )
    return (
        f"{header}\n\n"
        f"• Объект: {item['title']}\n"
        f"• Дата заезда: {booking['date']}\n"
        f"• Длительность: {booking['qty']} ({item['unit']})\n"
        f"• Тариф: {price_fmt} ₽ / {item['unit']}\n"
        f"• Итого к оплате: {total_fmt} ₽\n\n"
        f"Напишите ваш номер телефона для подтверждения брони "
        f"или подключите онлайн-оплату (ЮKassa / СБП) на этом шаге."
    )


def build_bot_and_dispatcher(token: str) -> tuple[Bot, Dispatcher]:
    bot = Bot(token=token)
    dp = Dispatcher()

    @dp.bot_started()
    async def on_bot_started(event: BotStarted):
        payload = getattr(event, "payload", None)
        user = getattr(event, "user", None)
        user_id = getattr(user, "user_id", None) if user else None

        booking = await parse_and_save_booking(
            payload,
            user_id=user_id,
            chat_id=event.chat_id,
        )

        if booking:
            await event.bot.send_message(
                chat_id=event.chat_id,
                text=format_booking_text(booking),
            )
            return

        await event.bot.send_message(
            chat_id=event.chat_id,
            text=(
                "Добро пожаловать на базу отдыха «Лесная заводь»! 🌲\n\n"
                "Откройте мини-приложение, выберите домик или беседку и нажмите «Оплатить» — "
                "заявка сразу придёт сюда."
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

        booking = await parse_and_save_booking(
            payload,
            user_id=user_id,
            chat_id=chat_id,
        )

        if booking:
            await event.message.answer(format_booking_text(booking))
            return

        await event.message.answer(
            "Привет! Выберите домик или баню в мини-приложении «Лесная заводь», "
            "и я сразу оформлю бронирование."
        )

    return bot, dp


async def run_bot_polling() -> None:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        logger.warning(
            "BOT_TOKEN не задан — веб-сервер Mini App работает, но бот MAX не запущен. "
            "Добавьте BOT_TOKEN в переменные окружения Bothost."
        )
        return

    bot, dp = build_bot_and_dispatcher(token)
    logger.info("Запускаем MAX-бота (Long Polling)...")
    await dp.start_polling(bot)
