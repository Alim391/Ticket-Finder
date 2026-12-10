"""Подтверждение каналов: app/verify.py и как оно влияет на задачи, WhatsApp, отписку и миграцию."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app import mailer, models, tasks, verify
from app import whatsapp as wa
from app.i18n import LANGS


def now():
    return datetime.now(timezone.utc)


# ---------------- verify.py ----------------

def test_codes_random_6_digits():
    codes = {verify.new_email_code() for _ in range(500)}
    assert len(codes) > 450 and all(len(c) == 6 and c.isdigit() for c in codes)


def test_issue_and_match(make_alert):
    a = make_alert(setup_token="tok" * 10)
    code = verify.issue_email_code(a)
    assert verify.code_matches(a, code) and not verify.code_matches(a, "x") and not verify.code_matches(a, "")
    assert a.email_code_sends == 1 and a.email_code_attempts == 0 and not verify.code_expired(a)
    a.email_code_attempts = 3
    code2 = verify.issue_email_code(a)
    assert a.email_code_sends == 2 and a.email_code_attempts == 0 and verify.code_matches(a, code2)
    assert verify.code_expired(a, now() + timedelta(minutes=16))


@pytest.mark.parametrize("kw, email_ok, wa_ok", [
    (dict(), True, False),
    (dict(email_verified_at=None), False, False),
    (dict(notify_email=False), False, False),
    (dict(email=None), False, False),
    (dict(notify_whatsapp=True, whatsapp_to="601"), True, True),
    (dict(notify_whatsapp=True, whatsapp_to=None), True, False),
])
def test_channel_checks(make_alert, kw, email_ok, wa_ok):
    a = make_alert(**kw)
    assert verify.email_ok(a) is email_ok and verify.whatsapp_ok(a) is wa_ok
    assert verify.has_channel(a) is (email_ok or wa_ok)


def test_activate_and_close(make_alert):
    a = make_alert(status="pending", email_verified_at=None)
    assert not verify.activate(a) and a.status == "pending"
    a.email_verified_at = now()
    assert verify.activate(a) and a.status == "active"
    a.notify_email = False
    assert verify.close_if_no_channel(a) and a.status == "stopped" and a.closed_at


def test_close_waits_for_pending_email_code(make_alert):
    """WhatsApp отключили, а код из письма ещё не введён — алерт ждёт код, а не закрывается."""
    a = make_alert(email_verified_at=None, notify_whatsapp=True, whatsapp_to="601")
    a.notify_whatsapp, a.whatsapp_to = False, None
    assert not verify.close_if_no_channel(a) and a.status == "pending"


# ---------------- задачи ----------------

def test_unverified_email_gets_no_alerts(make_alert, db, mailbox):
    a = make_alert(email_verified_at=None)
    from app.providers.base import Offer

    assert tasks._deliver(db, a, Offer(provider="x", price_usd=1, stops=0, deeplink="https://x")) == 0
    assert mailbox.sent == []


def test_suppressed_email_keeps_whatsapp_alert(make_alert, db, prices, mailbox, clock, monkeypatch):
    sent = []
    monkeypatch.setattr(wa, "send_alert", lambda a, o: sent.append(o.price_usd))
    a = make_alert(notify_whatsapp=True, whatsapp_to="60123456789")
    db.add(models.SuppressedEmail(email=a.email))
    db.commit()
    prices.price = 100
    tasks.check_all_alerts()
    db.refresh(a)
    assert a.status == "active" and a.notify_email is False and mailbox.sent == [] and sent == [100.0]


def test_undeliverable_whatsapp_only_stops_alert(make_alert, db, mailbox, monkeypatch):
    def bad(a, o):
        raise wa.WhatsAppUndeliverable("x", 131026)
    monkeypatch.setattr(wa, "send_alert", bad)
    from app.providers.base import Offer

    a = make_alert(email=None, notify_email=False, email_verified_at=None, notify_whatsapp=True, whatsapp_to="601")
    tasks._deliver(db, a, Offer(provider="x", price_usd=1, stops=0, deeplink="https://x"))
    db.refresh(a)
    assert a.status == "stopped"


def test_cleanup_removes_stale_pending(make_alert, db, monkeypatch):
    old = make_alert(status="pending", email_verified_at=None, created_at=now() - timedelta(hours=49))
    fresh = make_alert(status="pending", email_verified_at=None, created_at=now() - timedelta(hours=2))
    active = make_alert(created_at=now() - timedelta(days=10))
    old_id = old.id
    tasks.cleanup_old_data()
    db.expire_all()
    ids = {r[0] for r in db.query(models.Alert.id)}
    assert old_id not in ids and {fresh.id, active.id} <= ids


# ---------------- WhatsApp ----------------

@pytest.fixture
def outbox(monkeypatch, wa_on):
    box = []
    monkeypatch.setattr(wa, "_post", lambda payload: box.append(payload) or {})
    return box


def msg(wa_id, text_, mid="m"):
    return {"entry": [{"changes": [{"value": {"messages": [
        {"from": wa_id, "id": mid, "type": "text", "text": {"body": text_}}]}}]}]}


def test_whatsapp_link_activates_pending(make_alert, db, outbox):
    a = make_alert(status="pending", email_verified_at=None, whatsapp_token="TF-ABCDEFGH", whatsapp_phone="60123456789")
    wa.handle_payload(db, msg("60123456789", "TF-ABCDEFGH"))
    db.refresh(a)
    assert a.status == "active" and a.email_verified_at is None   # почта всё ещё не подтверждена — писем не будет


def test_stop_whatsapp_only_alert(make_alert, db, outbox):
    a = make_alert(email=None, notify_email=False, email_verified_at=None, notify_whatsapp=True, whatsapp_to="601234567")
    b = make_alert(notify_whatsapp=True, whatsapp_to="601234567")        # есть подтверждённая почта
    wa.handle_payload(db, msg("601234567", "STOP"))
    db.refresh(a), db.refresh(b)
    assert a.status == "stopped" and b.status == "active" and not b.notify_whatsapp
    assert "Searches that had no other channel" in outbox[-1]["text"]["body"]


def test_stop_with_email_kept_message(make_alert, db, outbox):
    make_alert(notify_whatsapp=True, whatsapp_to="601234567")
    wa.handle_payload(db, msg("601234567", "stop"))
    assert outbox[-1]["text"]["body"] == "Done. WhatsApp notifications are off. Email alerts continue."


# ---------------- отписка от всех писем ----------------

def test_unsubscribe_all_keeps_whatsapp_alerts(client, make_alert, db):
    email_only = make_alert()
    both = make_alert(notify_whatsapp=True, whatsapp_to="60123456789")
    r = client.post(f"/unsubscribe/{email_only.unsubscribe_token}?scope=all")
    assert r.status_code == 200
    db.refresh(email_only), db.refresh(both)
    assert email_only.status == "stopped"
    assert both.status == "active" and both.notify_email is False


def test_unsubscribe_whatsapp_only_alert(client, make_alert, db):
    a = make_alert(email=None, notify_email=False, email_verified_at=None, notify_whatsapp=True, whatsapp_to="601")
    assert client.post(f"/unsubscribe/{a.unsubscribe_token}?scope=all").status_code == 200
    db.refresh(a)
    assert a.status == "stopped" and db.query(models.SuppressedEmail).count() == 0


# ---------------- письмо с кодом ----------------

@pytest.mark.parametrize("lang", LANGS)
def test_code_email_all_languages(make_alert, lang):
    subject, text_, html = mailer.render_code_email(make_alert(lang=lang), "042917")
    assert "042917" in subject and "042917" in text_ and "042917" in html
    assert "KUL → IST" in text_ and "15" in text_ and "{" not in text_ and "mail." not in text_
    assert ('dir="rtl"' in html) is (lang == "ar")


def test_send_code_email(make_alert, mailbox):
    a = make_alert(email="me@example.com")
    mailer.send_code_email(a, "123456")
    m = mailbox.sent[0]
    assert m["To"] == "me@example.com" and "123456" in m["Subject"] and m["List-Unsubscribe"] is None


# ---------------- миграция существующей базы ----------------

def test_migration_marks_existing_alerts_verified(make_alert, db):
    """На сервере колонки email_verified_at ещё нет: все старые алерты с почтой должны остаться рабочими."""
    from app.database import engine
    from app.migrate import ensure_schema

    old = make_alert(email_verified_at=None)
    wa_only = make_alert(email=None, notify_email=False, email_verified_at=None)
    old_id, wa_id = old.id, wa_only.id
    db.rollback()          # отпустить блокировку таблицы перед ALTER TABLE
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE alerts DROP COLUMN email_verified_at"))
    ensure_schema()
    db.expire_all()
    assert db.get(models.Alert, old_id).email_verified_at is not None
    assert db.get(models.Alert, wa_id).email_verified_at is None
    # второй запуск ничего не трогает
    fresh = make_alert(status="pending", email_verified_at=None)
    fresh_id = fresh.id
    db.rollback()
    ensure_schema()
    db.expire_all()
    assert db.get(models.Alert, fresh_id).email_verified_at is None
