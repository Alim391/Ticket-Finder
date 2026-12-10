"""app/tasks.py: служебные части (истечение, отписка, доставка, очистка, синхронизация бронирований)."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app import models, tasks, whatsapp
from app.providers.base import Offer
from conftest import future


def offer(price=200.0):
    return Offer(provider="aviasales", price_usd=price, stops=0, deeplink="https://www.aviasales.com/x")


def test_expire_old(make_alert, db, clock):
    past = make_alert(depart_date=date.today() - timedelta(days=1))
    flex_alive = make_alert(depart_date=date.today() - timedelta(days=2), flex_days=3)  # окно ещё не закончилось
    alive = make_alert()
    tasks._expire_old(db)
    for a in (past, flex_alive, alive):
        db.refresh(a)
    assert past.status == "expired" and past.closed_at is not None
    assert flex_alive.status == "active" and alive.status == "active"


def test_suppressed_email_stops_alert(make_alert, db, prices, mailbox, clock):
    a = make_alert()
    db.add(models.SuppressedEmail(email=a.email))
    db.commit()
    prices.price = 10
    tasks.check_all_alerts()
    db.refresh(a)
    assert a.status == "stopped" and a.notify_email is False and mailbox.sent == []


def test_price_above_target_resets_last_price(make_alert, db, prices, mailbox, clock):
    a = make_alert(target_price_usd=300, notify_freq="change")
    prices.price = 200
    tasks.check_all_alerts()
    prices.price = 500
    clock.advance(minutes=5)
    tasks.check_all_alerts()
    db.refresh(a)
    assert a.last_notified_price is None and a.last_notified_at is not None


class TestDeliver:
    def test_email_only(self, make_alert, db, mailbox):
        a = make_alert()
        assert tasks._deliver(db, a, offer()) == 1

    def test_email_and_whatsapp(self, make_alert, db, mailbox, monkeypatch):
        monkeypatch.setattr(whatsapp, "send_alert", lambda a, o: None)
        a = make_alert(notify_whatsapp=True, whatsapp_to="60123456789")
        assert tasks._deliver(db, a, offer()) == 2

    def test_whatsapp_cap_is_not_error(self, make_alert, db, mailbox, monkeypatch):
        def capped(a, o):
            raise whatsapp.WhatsAppCapped("cap")
        monkeypatch.setattr(whatsapp, "send_alert", capped)
        a = make_alert(notify_whatsapp=True, whatsapp_to="60123456789")
        assert tasks._deliver(db, a, offer()) == 1

    def test_whatsapp_undeliverable_disables_channel(self, make_alert, db, mailbox, monkeypatch):
        def bad(a, o):
            raise whatsapp.WhatsAppUndeliverable("no wa", 131026)
        monkeypatch.setattr(whatsapp, "send_alert", bad)
        a = make_alert(notify_whatsapp=True, whatsapp_to="60123456789")
        tasks._deliver(db, a, offer())
        db.refresh(a)
        assert a.notify_whatsapp is False and a.whatsapp_to is None

    def test_all_channels_fail_raises(self, make_alert, db, mailbox, monkeypatch):
        mailbox.fail_times = 5

        def boom(a, o):
            raise whatsapp.WhatsAppError("x")
        monkeypatch.setattr(whatsapp, "send_alert", boom)
        a = make_alert(notify_whatsapp=True, whatsapp_to="60123456789")
        with pytest.raises(Exception):
            tasks._deliver(db, a, offer())

    def test_email_fails_but_whatsapp_ok_counts_as_sent(self, make_alert, db, mailbox, monkeypatch):
        """Поведение кода: если письмо упало, а WhatsApp ушёл, повторной попытки письма не будет."""
        mailbox.fail_times = 1
        monkeypatch.setattr(whatsapp, "send_alert", lambda a, o: None)
        a = make_alert(notify_whatsapp=True, whatsapp_to="60123456789")
        assert tasks._deliver(db, a, offer()) == 1


def test_due_conditions_change_mode_sql(make_alert, db, clock, monkeypatch):
    now = clock.now
    a = make_alert(notify_freq="change", last_notified_price=250, last_notified_at=now - timedelta(minutes=20))
    q = select(models.Alert.id).where(tasks._due("change", Decimal("250.00"), now))
    assert db.scalars(q).all() == []                       # та же цена
    q = select(models.Alert.id).where(tasks._due("change", Decimal("240.00"), now))
    assert db.scalars(q).all() == [a.id]                   # другая цена, прошло > 15 мин


def test_due_unknown_freq_falls_back_to_24h(make_alert, db, clock):
    now = clock.now
    make_alert(last_notified_at=now - timedelta(hours=2))
    q = select(models.Alert.id).where(tasks._due("weird", Decimal("1"), now))
    assert db.scalars(q).all() == []


def test_cleanup_old_data(make_alert, db, monkeypatch):
    old = datetime.now(timezone.utc) - timedelta(days=40)
    fresh = datetime.now(timezone.utc) - timedelta(days=5)
    gone = make_alert(status="stopped", closed_at=old)
    kept_closed = make_alert(status="expired", closed_at=fresh)
    active = make_alert()
    db.add_all([
        models.PriceCheck(alert_id=gone.id, provider="x", price_usd=1, stops=0, deeplink="u"),
        models.PriceCheck(alert_id=active.id, provider="x", price_usd=1, stops=0, deeplink="u", checked_at=old),
        models.PriceCheck(alert_id=active.id, provider="x", price_usd=1, stops=0, deeplink="u"),
        models.LinkClick(alert_id=gone.id, channel="e", clicked_at=fresh),
        models.LinkClick(alert_id=active.id, channel="e", clicked_at=old),
        models.Booking(action_id="100:1", alert_id=gone.id, state="paid"),
    ])
    db.commit()
    gone_id, kept_ids = gone.id, {kept_closed.id, active.id}
    tasks.cleanup_old_data()
    db.expire_all()
    assert {r[0] for r in db.query(models.Alert.id)} == kept_ids and gone_id not in kept_ids
    assert db.query(models.PriceCheck).count() == 1
    clicks = db.query(models.LinkClick).all()
    assert len(clicks) == 1 and clicks[0].alert_id is None       # ссылка на удалённый алерт обнулена
    assert db.query(models.Booking).one().alert_id is None       # бронирование осталось, без алерта


def test_sync_bookings_without_token(monkeypatch):
    monkeypatch.setattr(tasks.settings, "travelpayouts_token", "")
    assert tasks.sync_bookings_task() == 0


def test_sync_bookings_with_token(monkeypatch):
    from app import bookings

    monkeypatch.setattr(tasks.settings, "travelpayouts_token", "tok")
    monkeypatch.setattr(bookings, "sync", lambda db: 7)
    assert tasks.sync_bookings_task() == 7


def test_sync_bookings_locked(monkeypatch, fake_redis):
    monkeypatch.setattr(tasks.settings, "travelpayouts_token", "tok")
    lock = fake_redis.lock("lock:sync_bookings", timeout=60)
    lock.acquire(blocking=False)
    assert tasks.sync_bookings_task() == 0
    lock.release()


def test_lock_ttl_value():
    assert tasks.LOCK_TTL >= 900
