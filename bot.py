"""Логика MAX-бота на базе maxapi: бронирования, выдача админки первому пользователю и уведомления."""

import logging
import os
from datetime import date
from typing import Optional

from maxapi import Bot, Dispatcher
from maxapi.types import BotStarted, Command, MessageCreated

import admin_auth
import db

logger = logging.getLogger(__name__)

_active_bot: Optional[Bot] = None


def _extract_user_name(user_obj) -> str:
    if not user_obj:
        return ""
    first = getattr(user_obj, "first_name", None) or getattr(user_obj, "name", None) or ""
    last = getattr(user_obj, "last_name", None) or ""
    username = getattr(user_obj, "username", None) or ""
    full = f"{first} {last}".strip()
    if full and username:
        return f"{full} (@{username})"
    return full or (f"@{username}" if username else "")


def _admin_magic_url(user_id: int) -> str:
    token = admin_auth.generate_magic_token(user_id)
    return f"{admin_auth.get_public_base_url()}/admin?key={token}"


async def _try_claim_admin(
    user_id: Optional[int],
    chat_id: Optional[int],
    name: str,
) -> tuple[bool, Optional[int]]:
    if user_id is None:
        return False, None
    claimed, admin_id = await db.claim_first_admin(user_id, chat_id, name)
    if claimed:
        logger.info("Права администратора выданы первому пользователю: user_id=%s (%s)", user_id, name)
    return claimed, admin_id


async def notify_admin_new_booking(booking: dict) -> None:
    """Отправляет администратору уведомление в MAX о новой заявке с сайта."""
    if _active_bot is None:
        return
    info = await db.get_admin_info()
    admin_chat_id = info.get("admin_chat_id")
    admin_user_id = info.get("admin_user_id")
    if not admin_chat_id or not admin_user_id:
        return

    total_fmt = f"{int(booking['total_price']):,}".replace(",", " ")
    admin_link = _admin_magic_url(admin_user_id)
    text = (
        f"Новая заявка #{booking['id']}!\n\n"
        f"• Объект: {booking['place_title']}\n"
        f"• Дата заезда: {booking['check_in']}\n"
        f"• Длительность: {booking['qty']} ({booking['place_unit']})\n"
        f"• Сумма: {total_fmt} ₽\n"
        f"• Гость: {booking.get('guest_name') or 'не указано'}\n"
        f"• Телефон: {booking.get('phone') or 'не указан'}\n\n"
        f"Открыть админку для подтверждения:\n{admin_link}"
    )
    try:
        await _active_bot.send_message(chat_id=admin_chat_id, text=text)
    except Exception:
        logger.exception("Не удалось отправить уведомление админу в MAX.")


async def resolve_booking_from_payload(
    payload: Optional[str],
    *,
    user_id: Optional[int] = None,
    chat_id: Optional[int] = None,
) -> Optional[dict]:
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


def _format_first_admin_welcome(user_id: int) -> str:
    link = _admin_magic_url(user_id)
    return (
        "Вы написали боту первым — права администратора «Лесной заводи» закреплены за вами!\n\n"
        f"Ваша прямая ссылка в админку (вход без пароля):\n{link}\n\n"
        "• Все новые заявки с сайта будут приходить прямо сюда.\n"
        "• В самом мини-приложении для вас автоматически появится кнопка «Админка».\n"
        "• В любой момент отправьте /admin, чтобы получить свежую ссылку входа."
    )


def build_bot_and_dispatcher(token: str) -> tuple[Bot, Dispatcher]:
    bot = Bot(token=token)
    dp = Dispatcher()

    @dp.bot_started()
    async def on_bot_started(event: BotStarted):
        user = getattr(event, "user", None)
        user_id = getattr(user, "user_id", None) if user else None
        claimed, _ = await _try_claim_admin(user_id, event.chat_id, _extract_user_name(user))

        if claimed and user_id is not None:
            await event.bot.send_message(
                chat_id=event.chat_id,
                text=_format_first_admin_welcome(user_id),
            )

        payload = getattr(event, "payload", None)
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

        if not claimed:
            await event.bot.send_message(
                chat_id=event.chat_id,
                text=(
                    "Добро пожаловать на базу отдыха «Лесная заводь»!\n\n"
                    "Откройте мини-приложение, выберите категорию, свободную дату "
                    "в календаре и нажмите «Купить» — заявка сразу появится здесь."
                ),
            )

    @dp.message_created(Command("admin"))
    async def on_admin_command(event: MessageCreated):
        sender = getattr(event.message, "sender", None)
        user_id = getattr(sender, "user_id", None) if sender else None
        recipient = getattr(event.message, "recipient", None)
        chat_id = getattr(recipient, "chat_id", None) if recipient else None

        claimed, admin_id = await _try_claim_admin(user_id, chat_id, _extract_user_name(sender))
        if claimed and user_id is not None:
            await event.message.answer(_format_first_admin_welcome(user_id))
            return

        if user_id is not None and admin_id == user_id:
            pending = await db.list_bookings(status="pending", limit=50)
            link = _admin_magic_url(user_id)
            await event.message.answer(
                f"Панель администратора «Лесной заводи»\n"
                f"Ожидают подтверждения: {len(pending)}\n\n"
                f"Войти без пароля:\n{link}"
            )
        else:
            await event.message.answer("Доступ к админке есть только у администратора базы отдыха.")

    @dp.message_created(Command("start"))
    async def on_start_command(event: MessageCreated):
        sender = getattr(event.message, "sender", None)
        user_id = getattr(sender, "user_id", None) if sender else None
        recipient = getattr(event.message, "recipient", None)
        chat_id = getattr(recipient, "chat_id", None) if recipient else None

        claimed, _ = await _try_claim_admin(user_id, chat_id, _extract_user_name(sender))
        if claimed and user_id is not None:
            await event.message.answer(_format_first_admin_welcome(user_id))

        raw_text = (event.message.body.text or "").strip()
        parts = raw_text.split(maxsplit=1)
        payload = parts[1].strip() if len(parts) > 1 else None

        booking = await resolve_booking_from_payload(
            payload,
            user_id=user_id,
            chat_id=chat_id,
        )

        if booking:
            await event.message.answer(await format_booking_text(booking))
            return

        if not claimed:
            await event.message.answer(
                "Здравствуйте! Откройте мини-приложение «Лесная заводь», "
                "чтобы посмотреть домики, беседки, бани и свободные даты."
            )

    @dp.message_created()
    async def on_any_message(event: MessageCreated):
        sender = getattr(event.message, "sender", None)
        user_id = getattr(sender, "user_id", None) if sender else None
        recipient = getattr(event.message, "recipient", None)
        chat_id = getattr(recipient, "chat_id", None) if recipient else None

        claimed, admin_id = await _try_claim_admin(user_id, chat_id, _extract_user_name(sender))
        if claimed and user_id is not None:
            await event.message.answer(_format_first_admin_welcome(user_id))
            return

        if user_id is not None and admin_id == user_id:
            await event.message.answer(
                f"Чтобы открыть админку без пароля, отправьте /admin или перейдите по ссылке:\n"
                f"{_admin_magic_url(user_id)}"
            )
            return

        await event.message.answer(
            "Выберите домик, беседку или баню в мини-приложении «Лесная заводь» — "
            "там указаны все цены и свободные даты."
        )

    return bot, dp


async def run_bot_polling() -> None:
    global _active_bot
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        logger.warning(
            "BOT_TOKEN не задан — веб-сервер и админка работают, бот MAX не запущен."
        )
        return

    bot, dp = build_bot_and_dispatcher(token)
    _active_bot = bot
    logger.info("Запускаем MAX-бота (Long Polling)...")
    try:
        await dp.start_polling(bot)
    finally:
        _active_bot = None
