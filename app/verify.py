"""Подтверждение каналов уведомлений.

Правило: алерт ищет цены (status=active), только если подтверждён хотя бы один выбранный канал.
* Почта — 6-значным кодом из письма (email_verified_at).
* WhatsApp — входящим сообщением с кодом привязки (whatsapp_to), см. whatsapp.py.
Пока ни один канал не подтверждён, алерт в статусе pending; через PENDING_TTL_HOURS его удаляет cleanup_old_data.
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from app.config import settings
from app.models import Alert


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_setup_token() -> str:
    return secrets.token_urlsafe(24)


def new_email_code() -> str:
    return f"{secrets.randbelow(10**6):06d}"


def _hash(alert: Alert, code: str) -> str:
    return hashlib.sha256(f"{alert.setup_token}:{code}".encode()).hexdigest()


def issue_email_code(alert: Alert, now: datetime | None = None) -> str:
    """Выдать новый код: старый перестаёт действовать, счётчик ошибок обнуляется. Возвращает сам код (для письма)."""
    now = now or utcnow()
    code = new_email_code()
    alert.email_code_hash = _hash(alert, code)
    alert.email_code_expires_at = now + timedelta(minutes=settings.email_code_ttl_minutes)
    alert.email_code_sent_at = now
    alert.email_code_sends = (alert.email_code_sends or 0) + 1
    alert.email_code_attempts = 0
    return code


def code_matches(alert: Alert, code: str) -> bool:
    if not alert.email_code_hash or not code:
        return False
    return hmac.compare_digest(alert.email_code_hash, _hash(alert, code))


def code_expired(alert: Alert, now: datetime | None = None) -> bool:
    exp = alert.email_code_expires_at
    if exp is None:
        return True
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    return (now or utcnow()) > exp


def email_ok(alert: Alert) -> bool:
    return bool(alert.email and alert.notify_email and alert.email_verified_at)


def whatsapp_ok(alert: Alert) -> bool:
    return bool(alert.notify_whatsapp and alert.whatsapp_to)


def has_channel(alert: Alert) -> bool:
    return email_ok(alert) or whatsapp_ok(alert)


def activate(alert: Alert) -> bool:
    """pending → active, если уже есть подтверждённый канал. True, если алерт стал активным сейчас."""
    if alert.status == "pending" and has_channel(alert):
        alert.status = "active"
        return True
    return False


def close_if_no_channel(alert: Alert, now: datetime | None = None) -> bool:
    """Каналов не осталось (отписка от почты, СТОП в WhatsApp) — останавливаем поиск. True, если остановили."""
    if alert.status in ("active", "pending") and not has_channel(alert):
        if alert.email and alert.notify_email and alert.email_verified_at is None:
            alert.status = "pending"   # почта выбрана, но код ещё не введён: ждём его, а не закрываем
            return False
        alert.status = "stopped"
        alert.closed_at = now or utcnow()
        return True
    return False
