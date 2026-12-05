"""Общая логика авторизации администратора (cookie, magic-ссылка из бота, MAX initData)."""

import hashlib
import hmac
import json
import os
import time
from typing import Optional
from urllib.parse import parse_qsl, unquote


def get_public_base_url() -> str:
    return (os.getenv("PUBLIC_URL") or "https://lz-baza.bothost.tech").rstrip("/")


def admin_password() -> str:
    return (os.getenv("ADMIN_PASSWORD") or "admin123").strip()


def is_default_password() -> bool:
    return not bool((os.getenv("ADMIN_PASSWORD") or "").strip())


def _signing_secret() -> bytes:
    raw = (os.getenv("BOT_TOKEN") or "").strip() or admin_password()
    return raw.encode("utf-8")


def session_cookie_token() -> str:
    return hmac.new(_signing_secret(), b"lz-admin-session-v2", hashlib.sha256).hexdigest()


def verify_session_cookie(cookie_val: str) -> bool:
    if not cookie_val:
        return False
    return hmac.compare_digest(cookie_val, session_cookie_token())


def generate_magic_token(user_id: int) -> str:
    """Подписанный токен для входа в /admin прямо по ссылке из MAX-бота."""
    ts = str(int(time.time()))
    msg = f"{user_id}:{ts}".encode("utf-8")
    sig = hmac.new(_signing_secret(), msg, hashlib.sha256).hexdigest()[:32]
    return f"{user_id}.{ts}.{sig}"


def verify_magic_token(token: str, expected_admin_id: Optional[int], max_age_sec: int = 60 * 60 * 24 * 30) -> bool:
    if not token or expected_admin_id is None:
        return False
    parts = token.strip().split(".")
    if len(parts) != 3:
        return False
    uid_str, ts_str, sig = parts
    if not uid_str.isdigit() or not ts_str.isdigit():
        return False
    if int(uid_str) != int(expected_admin_id):
        return False
    if time.time() - int(ts_str) > max_age_sec:
        return False
    expected_sig = hmac.new(_signing_secret(), f"{uid_str}:{ts_str}".encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(sig, expected_sig)


def verify_max_init_data(init_data: str, max_age_sec: int = 86400) -> Optional[int]:
    """Проверяет подпись MAX Bridge initData (HMAC-SHA256) и возвращает user_id."""
    bot_token = (os.getenv("BOT_TOKEN") or "").strip()
    if not init_data or not bot_token:
        return None
    try:
        parsed = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", None)
        if not received_hash:
            return None

        auth_date_str = parsed.get("auth_date", "")
        if auth_date_str.isdigit() and (time.time() - int(auth_date_str) > max_age_sec):
            return None

        data_check_string = "\n".join(
            f"{k}={unquote(v)}" for k, v in sorted(parsed.items())
        )
        secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
        calculated = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

        if not hmac.compare_digest(calculated, received_hash):
            return None

        raw_user = parsed.get("user")
        if not raw_user:
            return None
        user_obj = json.loads(unquote(raw_user))
        uid = user_obj.get("id") or user_obj.get("user_id")
        return int(uid) if uid is not None else None
    except Exception:
        return None
