"""app/whatsapp.py, app/whatsapp_templates.py"""
import hashlib
import hmac
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

import httpx
import pytest

from app import whatsapp as wa
from app.i18n import LANGS
from app.providers.base import Offer
from app.whatsapp_templates import EXAMPLE, META_LANG, TEMPLATES, fill


@pytest.fixture
def outbox(monkeypatch, wa_on):
    """Всё, что ушло бы в Meta, складывается сюда."""
    box = []
    monkeypatch.setattr(wa, "_post", lambda payload: box.append(payload) or {"messages": [{"id": "x"}]})
    return box


def msg_text(wa_id, text, mid="m1"):
    return {"entry": [{"changes": [{"value": {"metadata": {"phone_number_id": "PNID"},
                                             "messages": [{"from": wa_id, "id": mid, "type": "text", "text": {"body": text}}]}}]}]}


def msg_button(wa_id, payload, mid="b1", kind="button"):
    m = {"from": wa_id, "id": mid, "type": kind}
    if kind == "button":
        m["button"] = {"payload": payload}
    else:
        m["interactive"] = {"button_reply": {"id": payload}}
    return {"entry": [{"changes": [{"value": {"messages": [m]}}]}]}


def now():
    return datetime.now(timezone.utc)


# ---------------- базовые функции ----------------

def test_enabled(wa_on, monkeypatch):
    assert wa.enabled()
    monkeypatch.setattr(wa.settings, "whatsapp_app_secret", "")
    assert not wa.enabled()


def test_new_code_format():
    codes = {wa.new_code() for _ in range(200)}
    assert len(codes) == 200
    assert all(re.fullmatch(r"TF-[ABCDEFGHJKMNPQRSTUVWXYZ23456789]{8}", c) for c in codes)


def test_link(wa_on):
    url = wa.link("TF-ABCDEFGH", "ru")
    assert url.startswith("https://wa.me/60123456789?text=") and "TF-ABCDEFGH" in unquote(url)
    assert "Здравствуйте" in unquote(url)


def test_qr_svg():
    assert wa.qr_svg("https://wa.me/1").startswith(b"<?xml") or b"<svg" in wa.qr_svg("https://wa.me/1")


def test_verify_signature(wa_on):
    raw = b'{"a":1}'
    good = "sha256=" + hmac.new(b"secret", raw, hashlib.sha256).hexdigest()
    assert wa.verify_signature(raw, good)
    assert not wa.verify_signature(raw, None) and not wa.verify_signature(raw, "md5=x")
    assert not wa.verify_signature(raw + b" ", good)


@pytest.mark.parametrize("entered, wa_id, ok", [
    ("60123456789", "60123456789", True),
    ("5215512345678", "525512345678", True),     # Мексика: wa_id без «1»
    ("+60 12-345 6789", "60123456789", True),
    ("60123456789", "60123456780", False),
    ("1234567", "1234567", False),               # короче 8 цифр
    (None, "60123456789", False),
])
def test_same_number(entered, wa_id, ok):
    assert wa.same_number(entered, wa_id) is ok


def test_lang_for():
    assert wa._lang_for("60123") == "ms" and wa._lang_for("971500") == "ar" and wa._lang_for("79001234567") == "ru"
    assert wa._lang_for("44700") == "en"


# ---------------- исходящие ----------------

def offer(price=250.0):
    return Offer(provider="aviasales", price_usd=price, stops=0, deeplink="https://x")


def test_send_inside_window_uses_cta(make_alert, outbox):
    a = make_alert(whatsapp_to="60123456789", whatsapp_window_until=now() + timedelta(hours=5))
    wa.send_alert(a, offer())
    p = outbox[0]
    assert p["type"] == "interactive" and p["interactive"]["type"] == "cta_url"
    assert p["interactive"]["action"]["parameters"]["url"].endswith(f"/go/{a.unsubscribe_token}?c=w")
    assert "$250" in p["interactive"]["body"]["text"] and "{{" not in p["interactive"]["body"]["text"]


def test_send_outside_window_uses_template(make_alert, outbox):
    a = make_alert(whatsapp_to="60123456789", lang="pt", return_date=None)
    wa.send_alert(a, offer())
    p = outbox[0]
    assert p["type"] == "template" and p["template"]["language"]["code"] == "pt_PT"
    comps = p["template"]["components"]
    assert [c["type"] for c in comps] == ["body", "button", "button", "button"]
    assert comps[1]["parameters"][0]["text"] == a.unsubscribe_token
    assert comps[2]["parameters"][0]["payload"] == f"one:{a.unsubscribe_token}"


def test_window_closed_fallback(make_alert, wa_on, monkeypatch):
    sent = []

    def post(payload):
        sent.append(payload["type"])
        if payload["type"] == "interactive":
            raise wa.WindowClosed("closed", 131047)
        return {}
    monkeypatch.setattr(wa, "_post", post)
    a = make_alert(whatsapp_to="60123456789", whatsapp_window_until=now() + timedelta(hours=1))
    wa.send_alert(a, offer())
    assert sent == ["interactive", "template"]


def test_daily_cap(make_alert, outbox, monkeypatch):
    monkeypatch.setattr(wa.settings, "whatsapp_daily_cap", 2)
    a = make_alert(whatsapp_to="60123456789")
    wa.send_alert(a, offer())
    wa.send_alert(a, offer())
    with pytest.raises(wa.WhatsAppCapped):
        wa.send_alert(a, offer())
    assert len(outbox) == 2
    monkeypatch.setattr(wa.settings, "whatsapp_daily_cap", 0)
    wa.send_alert(a, offer())
    assert len(outbox) == 3


@pytest.mark.parametrize("code, exc", [(131026, wa.WhatsAppUndeliverable), (131047, wa.WindowClosed), (100, wa.WhatsAppError)])
def test_post_error_mapping(wa_on, monkeypatch, code, exc):
    def fake_post(url, json=None, headers=None, timeout=None):
        assert url.endswith("/PNID/messages") and headers["Authorization"] == "Bearer tok"
        return httpx.Response(400, json={"error": {"code": code, "message": "err"}})
    monkeypatch.setattr(wa.httpx, "post", fake_post)
    with pytest.raises(exc) as e:
        wa._post({"to": "1"})
    assert e.value.code == code


def test_post_ok(wa_on, monkeypatch):
    monkeypatch.setattr(wa.httpx, "post", lambda *a, **k: httpx.Response(200, json={"messages": []}))
    assert wa._post({"to": "1"}) == {"messages": []}


# ---------------- входящие (webhook) ----------------

def test_link_success(make_alert, outbox, db):
    a = make_alert(whatsapp_token="TF-ABCDEFGH", whatsapp_phone="60123456789", lang="de")
    wa.handle_payload(db, msg_text("60123456789", "Hallo! ... Code: tf-abcdefgh"))
    db.refresh(a)
    assert a.whatsapp_to == "60123456789" and a.whatsapp_verified_at and a.notify_whatsapp is True
    assert a.whatsapp_window_until > now()
    assert outbox[-1]["type"] == "interactive" and "Verbunden" in outbox[-1]["interactive"]["body"]["text"]


def test_link_from_other_number(make_alert, outbox, db):
    a = make_alert(whatsapp_token="TF-ABCDEFGH", whatsapp_phone="60123456789")
    wa.handle_payload(db, msg_text("60199999999", "TF-ABCDEFGH"))
    db.refresh(a)
    assert a.whatsapp_to is None and "…6789" in outbox[-1]["text"]["body"]


def test_link_already_and_foreign_reuse(make_alert, outbox, db):
    make_alert(whatsapp_token="TF-ABCDEFGH", whatsapp_phone="60123456789")
    wa.handle_payload(db, msg_text("60123456789", "TF-ABCDEFGH", mid="1"))
    wa.handle_payload(db, msg_text("60123456789", "TF-ABCDEFGH", mid="2"))
    assert "already" in outbox[-1]["text"]["body"]
    wa.handle_payload(db, msg_text("60111111111", "TF-ABCDEFGH", mid="3"))
    assert "invalid" in outbox[-1]["text"]["body"]


def test_link_expired_or_unknown(make_alert, outbox, db):
    make_alert(whatsapp_token="TF-OLDOLDOL", whatsapp_phone="60123456789", created_at=now() - timedelta(hours=25))
    wa.handle_payload(db, msg_text("60123456789", "TF-OLDOLDOL", mid="1"))
    assert "expired" in outbox[-1]["text"]["body"]
    wa.handle_payload(db, msg_text("60123456789", "TF-ZZZZZZZZ", mid="2"))
    assert "tidak sah" in outbox[-1]["text"]["body"]     # код неизвестен → язык по префиксу номера (+60 → малайский)


def test_duplicate_message_ignored(make_alert, outbox, db):
    wa.handle_payload(db, msg_text("44700", "hello", mid="same"))
    wa.handle_payload(db, msg_text("44700", "hello", mid="same"))
    assert len(outbox) == 1 and "I send flight price alerts" in outbox[0]["text"]["body"]


def test_foreign_phone_number_id_ignored(outbox, db):
    p = msg_text("44700", "hi")
    p["entry"][0]["changes"][0]["value"]["metadata"]["phone_number_id"] = "OTHER"
    wa.handle_payload(db, p)
    assert outbox == []


@pytest.mark.parametrize("word", ["STOP", "стоп", "Stop!", "berhenti.", "停止"])
def test_stop_words(make_alert, outbox, db, word):
    a = make_alert(whatsapp_to="60123456789", notify_whatsapp=True)
    wa.handle_payload(db, msg_text("60123456789", word))
    db.refresh(a)
    assert a.notify_whatsapp is False and a.whatsapp_to is None and a.status == "active"   # почта продолжает работать


def test_stop_with_nothing(outbox, db):
    wa.handle_payload(db, msg_text("60123456789", "stop"))
    assert "no active alerts" in outbox[-1]["text"]["body"] or "Tiada" in outbox[-1]["text"]["body"]


def test_any_message_opens_window(make_alert, outbox, db):
    a = make_alert(whatsapp_to="60123456789", notify_whatsapp=True)
    wa.handle_payload(db, msg_text("60123456789", "hi"))
    db.refresh(a)
    assert a.whatsapp_window_until > now() + timedelta(hours=23)


@pytest.mark.parametrize("kind", ["button", "interactive"])
def test_button_stop_one(make_alert, outbox, db, kind):
    a = make_alert(whatsapp_to="60123456789", notify_whatsapp=True)
    wa.handle_payload(db, msg_button("60123456789", f"one:{a.unsubscribe_token}", kind=kind))
    db.refresh(a)
    assert a.status == "stopped" and a.closed_at is not None


def test_button_stop_all(make_alert, outbox, db):
    a = make_alert(whatsapp_to="60123456789", notify_whatsapp=True)
    b = make_alert(whatsapp_to="60123456789", notify_whatsapp=True)
    wa.handle_payload(db, msg_button("60123456789", f"all:{a.unsubscribe_token}"))
    db.refresh(a), db.refresh(b)
    assert not a.notify_whatsapp and not b.notify_whatsapp and a.status == "active"


def test_button_from_other_number_ignored(make_alert, outbox, db):
    a = make_alert(whatsapp_to="60123456789", notify_whatsapp=True)
    wa.handle_payload(db, msg_button("60999999999", f"one:{a.unsubscribe_token}"))
    wa.handle_payload(db, msg_button("60123456789", "weird:payload", mid="b2"))
    db.refresh(a)
    assert a.status == "active"


def test_status_undeliverable(make_alert, outbox, db):
    a = make_alert(whatsapp_to="60123456789", notify_whatsapp=True)
    wa.handle_payload(db, {"entry": [{"changes": [{"value": {"statuses": [
        {"status": "failed", "recipient_id": "60123456789", "errors": [{"code": 131026}]}]}}]}]})
    db.refresh(a)
    assert a.notify_whatsapp is False


def test_status_other_failure_keeps(make_alert, outbox, db):
    a = make_alert(whatsapp_to="60123456789", notify_whatsapp=True)
    wa.handle_payload(db, {"entry": [{"changes": [{"value": {"statuses": [
        {"status": "failed", "recipient_id": "60123456789", "errors": [{"code": 130472}]}, {"status": "delivered"}]}}]}]})
    db.refresh(a)
    assert a.notify_whatsapp is True


def test_handler_error_does_not_raise(outbox, db, monkeypatch):
    monkeypatch.setattr(wa, "_on_message", lambda db, m: 1 / 0)
    wa.handle_payload(db, msg_text("1", "x"))   # не падает: Meta всегда получает 200


def test_reply_send_failure_is_swallowed(make_alert, wa_on, db, monkeypatch):
    def boom(payload):
        raise wa.WhatsAppError("down")
    monkeypatch.setattr(wa, "_post", boom)
    a = make_alert(whatsapp_token="TF-ABCDEFGH", whatsapp_phone="60123456789")
    wa.handle_payload(db, msg_text("60123456789", "TF-ABCDEFGH"))
    db.refresh(a)
    assert a.whatsapp_to == "60123456789"


# ---------------- настройка и шаблоны ----------------

def test_template_payload(wa_on):
    for lang in TEMPLATES:
        p = wa.template_payload(lang)
        assert p["category"] == "UTILITY" and p["language"] == META_LANG[lang]
        btn = p["components"][2]["buttons"][0]
        assert btn["url"] == "https://ticketfinder24.com/go/{{1}}"


def test_cli(wa_on, monkeypatch, capsys):
    calls = []

    def fake_api(method, path, **kw):
        calls.append((method, path))
        return {"status": "PENDING", "category": "UTILITY"}
    monkeypatch.setattr(wa, "_api", fake_api)
    wa.cli_check()
    wa.cli_templates()
    assert calls[0][0] == "GET" and sum(1 for c in calls if c[1] == "WABA/message_templates") == len(TEMPLATES)
    monkeypatch.setattr(wa.settings, "whatsapp_business_account_id", "")
    with pytest.raises(SystemExit):
        wa.cli_templates()


def test_templates_cover_all_languages():
    assert set(TEMPLATES) == set(LANGS) == set(META_LANG)


@pytest.mark.parametrize("lang", list(TEMPLATES))
def test_template_meta_limits(lang):
    t = TEMPLATES[lang]
    body = t["body"]
    assert len(body) <= 1024 and len(t["footer"]) <= 60
    assert len(t["view"]) <= 25 and len(t["stop_one"]) <= 20 and len(t["stop_all"]) <= 20 and len(t["cta"]) <= 20
    assert sorted(set(re.findall(r"\{\{(\d)\}\}", body))) == ["1", "2", "3", "4"]
    assert not body.startswith("{{") and not body.rstrip().endswith("}}")


def test_fill():
    assert fill("a {{1}} b {{2}}", ["X", "Y"]) == "a X b Y"
    assert "{{" not in fill(TEMPLATES["en"]["body"], EXAMPLE)
