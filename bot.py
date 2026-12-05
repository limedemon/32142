"""Логика MAX-бота на базе maxapi."""

import logging
import os
from typing import Optional

from maxapi import Bot, Dispatcher
from maxapi.types import BotStarted, Command, MessageCreated

from catalog import CATALOG_BY_ID

logger = logging.getLogger(__name__)


def parse_booking_payload(payload: Optional[str]) -> Optional[dict]:
    """Разбирает стартовый payload вида: pay_<item_id>_<YYYY-MM-DD>_<qty>."""
    if not payload or not payload.startswith("pay_"):
        return None

    parts = payload.split("_", 3)
    if len(parts) != 4:
        return None

    _, item_id, date_str, qty_str = parts
    item = CATALOG_BY_ID.get(item_id)
    if not item:
        return None

    try:
        qty = max(1, min(30, int(qty_str)))
    except ValueError:
        qty = 1

    return {
        "item": item,
        "date": date_str,
        "qty": qty,
        "total": item["price"] * qty,
    }


def format_booking_text(booking: dict) -> str:
    item = booking["item"]
    total_fmt = f"{booking['total']:,}".replace(",", " ")
    price_fmt = f"{item['price']:,}".replace(",", " ")
    return (
        f"🏕 Заявка на бронирование\n\n"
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
        booking = parse_booking_payload(payload)

        if booking:
            await event.bot.send_message(
                chat_id=event.chat_id,
                text=format_booking_text(booking),
            )
            return

        await event.bot.send_message(
            chat_id=event.chat_id,
            text=(
                "Добро пожаловать на базу отдыха! 🌲\n\n"
                "Откройте мини-приложение кнопкой ниже или в меню бота, "
                "выберите домик/беседку и нажмите «Оплатить» — заявка сразу придёт сюда."
            ),
        )

    @dp.message_created(Command("start"))
    async def on_start_command(event: MessageCreated):
        raw_text = (event.message.body.text or "").strip()
        parts = raw_text.split(maxsplit=1)
        payload = parts[1].strip() if len(parts) > 1 else None
        booking = parse_booking_payload(payload)

        if booking:
            await event.message.answer(format_booking_text(booking))
            return

        await event.message.answer(
            "Привет! Выберите домик или баню в нашем мини-приложении, "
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
