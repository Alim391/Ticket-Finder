"""Бронирования по нашим ссылкам: данные берём из статистики Travelpayouts.

Мы сами не видим, что человек купил билет: оплата идёт на стороне Aviasales. О покупке узнаём только из партнёрской
статистики Travelpayouts (обычно с задержкой от нескольких часов до нескольких дней). Каждому переходу мы добавляем
метку `marker.a<id алерта>` (см. main.go в /go), и она возвращается в статистике как sub_id.

Состояния Travelpayouts: processing — забронировано (ждёт подтверждения), paid — подтверждено, cancelled — отменено.
Личных данных пассажиров в статистике нет, в базе их тоже нет.
"""
import logging
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Alert, Booking

log = logging.getLogger(__name__)

API = "https://api.travelpayouts.com/finance/v2"
STATES = ("processing", "paid", "cancelled")
PAGE = 300
SUBID_RE = re.compile(r"(?:^|[.\-_])a(\d+)$")


def alert_id_from_sub(sub_id: str | None) -> int | None:
    """sub_id приходит как '.a123', 'a123' или '817713.a123' — достаём номер алерта."""
    if not sub_id:
        return None
    m = SUBID_RE.search(str(sub_id).strip())
    return int(m.group(1)) if m else None


def _num(value) -> Decimal | None:
    try:
        return None if value in (None, "") else Decimal(str(value))
    except InvalidOperation:
        return None


def _rows(payload) -> list[dict]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("data", "actions", "results", "items"):
            if isinstance(payload.get(key), list):
                return [x for x in payload[key] if isinstance(x, dict)]
    return []


def _fetch(client: httpx.Client, state: str, since: datetime, until: datetime) -> list[dict]:
    out, offset = [], 0
    while True:
        resp = client.get(
            f"{API}/get_user_actions_affecting_balance",
            params={
                "currency": "usd", "campaign_id": settings.bookings_campaign_id, "action_state": state,
                "from": since.strftime("%Y-%m-%d"), "until": until.strftime("%Y-%m-%d"),
                "offset": offset, "limit": PAGE,
            },
        )
        resp.raise_for_status()
        rows = _rows(resp.json())
        out += rows
        if len(rows) < PAGE:
            return out
        offset += PAGE


def _details(client: httpx.Client, action_id) -> dict:
    try:
        resp = client.get(f"{API}/get_action_details", params={"action_id": action_id})
        resp.raise_for_status()
        data = resp.json()
        rows = _rows(data)
        return rows[0] if rows else (data if isinstance(data, dict) else {})
    except (httpx.HTTPError, ValueError):
        log.warning("Travelpayouts: нет деталей действия %s", action_id)
        return {}


def _first(d: dict, *keys):
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return None


def _parse_dt(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def apply_row(db: Session, row: dict, details: dict | None = None) -> Booking:
    """Записать или обновить бронирование; при первом подтверждённом/забронированном — закрыть алерт как «купил»."""
    details = details or {}
    action_id = str(_first(row, "action_id", "id"))
    sub_id = _first(row, "sub_id", "subid") or _first(details, "sub_id", "subid")
    meta = details.get("metadata") if isinstance(details.get("metadata"), dict) else {}
    is_app = _first(meta, "is_mobile_app")
    state = str(_first(row, "action_state", "state") or "processing").lower()
    alert_id = alert_id_from_sub(sub_id)
    if alert_id is not None and db.get(Alert, alert_id) is None:
        alert_id = None

    booking = db.scalar(select(Booking).where(Booking.action_id == action_id))
    if booking is None:
        booking = Booking(action_id=action_id)
        db.add(booking)
    booking.campaign_id = _first(row, "campaign_id") or settings.bookings_campaign_id
    booking.sub_id = str(sub_id)[:80] if sub_id else None
    booking.alert_id = alert_id
    booking.state = state[:20]
    booking.price_usd = _num(_first(row, "price", "price_usd", "order_price"))
    booking.profit_usd = _num(_first(row, "profit", "profit_usd", "reward"))
    booking.is_mobile_app = None if is_app is None else bool(is_app)
    desc = _first(row, "description", "name") or _first(details, "description", "name")
    booking.description = str(desc)[:300] if desc else None
    booking.booked_at = _parse_dt(_first(row, "created_at", "action_date", "date", "booked_at")) or booking.booked_at
    booking.synced_at = datetime.now(timezone.utc)

    if alert_id is not None and state in ("processing", "paid"):
        alert = db.get(Alert, alert_id)
        if alert is not None and alert.purchased_at is None:
            alert.purchased_at = booking.booked_at or datetime.now(timezone.utc)
            if alert.status == "active":
                alert.status = "purchased"      # билет куплен: больше не беспокоим
                alert.closed_at = datetime.now(timezone.utc)
    db.commit()
    return booking


def sync(db: Session, client: httpx.Client | None = None) -> int:
    """Забрать действия за последние N дней и обновить таблицу bookings. Возвращает число обработанных записей."""
    own = client is None
    client = client or httpx.Client(headers={"X-Access-Token": settings.travelpayouts_token}, timeout=30)
    until = datetime.now(timezone.utc) + timedelta(days=1)
    since = until - timedelta(days=settings.bookings_lookback_days)
    n = 0
    try:
        for state in STATES:
            for row in _fetch(client, state, since, until):
                try:
                    has_sub = _first(row, "sub_id", "subid")
                    details = {} if has_sub else _details(client, _first(row, "action_id", "id"))
                    apply_row(db, {**row, "action_state": row.get("action_state") or state}, details)
                    n += 1
                except Exception:
                    db.rollback()
                    log.exception("Бронирование не обработано: %s", row)
    finally:
        if own:
            client.close()
    return n
