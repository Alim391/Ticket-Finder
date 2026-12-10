"""app/main.py: все HTTP-адреса сайта."""
import hashlib
import hmac
import json
import re
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app import main, models
from app.config import settings
from conftest import future


def body(**kw):
    d = dict(email="user@example.com", origin="KUL", destination="IST", depart_date=str(future(20)),
             target_price_usd=300, consent=True)
    d.update(kw)
    return d


# ---------------- страницы ----------------

@pytest.mark.parametrize("path, ctype", [
    ("/", "text/html"), ("/flight-price-alerts", "text/html"), ("/robots.txt", "text/plain"),
    ("/sitemap.xml", "application/xml"), ("/static/i18n/en.json", "application/json"), ("/static/legal.css", "text/css"),
])
def test_pages(client, path, ctype):
    r = client.get(path)
    assert r.status_code == 200 and r.headers["content-type"].startswith(ctype)


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("url, headers, expect_lang, word", [
    ("/privacy?lang=ru", {}, "ru", "Политика конфиденциальности"),
    ("/privacy", {"Accept-Language": "de-DE,de;q=0.9,en;q=0.8"}, "de", "Datenschutzerklärung"),
    ("/terms", {"Accept-Language": "fr;q=0.5, zh-CN;q=0.9"}, "zh", "使用条款"),
    ("/terms?lang=xx", {"Accept-Language": "ja"}, "en", "Terms of Use"),
    ("/privacy?lang=ar", {}, "ar", "سياسة الخصوصية"),
])
def test_legal_pages(client, url, headers, expect_lang, word):
    r = client.get(url, headers=headers)
    assert r.status_code == 200 and f'lang="{expect_lang}"' in r.text and word in r.text
    assert r.headers["vary"] == "Accept-Language"
    if expect_lang == "ar":
        assert 'dir="rtl"' in r.text


def test_legal_query_too_long(client):
    assert client.get("/privacy?lang=" + "x" * 20).status_code == 422


def test_docs_only_in_debug(client):
    assert settings.debug and client.get("/docs").status_code == 200


# ---------------- автокомплит ----------------

def test_places(client, monkeypatch):
    seen = []

    def fake_get(url, params=None, timeout=None):
        seen.append(dict(params))
        return httpx.Response(200, request=httpx.Request("GET", url), json=[
            {"code": "KUL", "type": "city", "name": "Kuala Lumpur", "country_name": "Malaysia"},
            {"code": "KUL", "type": "airport", "name": "KLIA", "city_name": "Kuala Lumpur", "country_name": "Malaysia"},
            {"code": "XXXX", "type": "airport", "name": "bad"},
            {"code": "ABC", "type": "country", "name": "skip"},
        ])

    monkeypatch.setattr(main.httpx, "get", fake_get)
    r = client.get("/api/places", params={"q": "Kual", "lang": "tr"})
    assert [p["type"] for p in r.json()] == ["city", "airport"]
    assert r.json()[1]["city"] == "Kuala Lumpur"
    assert seen[0]["locale"] == "en"                        # tr нет в PLACES_LOCALES
    client.get("/api/places", params={"q": "Москва", "lang": "en"})
    assert seen[1]["locale"] == "ru"                        # кириллица → ru
    client.get("/api/places", params={"q": "kual", "lang": "tr"})
    assert len(seen) == 2                                   # кэш


def test_places_error_and_validation(client, monkeypatch):
    def boom(*a, **k):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(main.httpx, "get", boom)
    assert client.get("/api/places", params={"q": "lon"}).json() == []
    assert client.get("/api/places", params={"q": "l"}).status_code == 422


# ---------------- создание алерта и подтверждение почты ----------------

def code_from(mailbox, i=-1) -> str:
    msg = mailbox.sent[i]
    text = msg.get_body(preferencelist=("plain",)).get_content()
    return re.search(r"^(\d{6})$", text, re.M).group(1)


def create(client, **kw):
    r = client.post("/alerts", json=body(**kw))
    assert r.status_code == 201, r.text
    return r.json()


def test_create_alert_is_pending_until_code(client, db, mailbox):
    d = create(client, return_date=str(future(25)), flex_days=3, notify_freq="change", lang="ru")
    assert d["status"] == "pending" and d["email_code_sent"] is True and d["email_verified"] is False
    assert d["whatsapp_link"] is None and len(d["setup_token"]) > 20
    a = db.get(models.Alert, d["id"])
    assert a.consent_at is not None and a.lang == "ru" and a.flex_days == 3
    assert a.email_code_hash and a.email_code_hash != code_from(mailbox)     # в базе хэш, не сам код
    m = mailbox.sent[0]
    assert m["To"] == "user@example.com" and code_from(mailbox) in m["Subject"]
    assert "Ваш код" in m["Subject"]


def test_verify_code_activates(client, db, mailbox):
    d = create(client)
    r = client.post("/api/alerts/verify-email", json={"token": d["setup_token"], "code": code_from(mailbox)})
    assert r.status_code == 200 and r.json() == {"status": "active", "email_verified": True, "whatsapp_linked": False}
    db.expire_all()
    a = db.get(models.Alert, d["id"])
    assert a.status == "active" and a.email_verified_at and a.email_code_hash is None
    # повторный ввод безопасен
    assert client.post("/api/alerts/verify-email", json={"token": d["setup_token"], "code": "000000"}).status_code == 200
    assert client.get(f"/api/alerts/status/{d['setup_token']}").json()["status"] == "active"


def test_code_with_spaces_ok(client, mailbox):
    d = create(client)
    c = code_from(mailbox)
    r = client.post("/api/alerts/verify-email", json={"token": d["setup_token"], "code": f" {c[:3]} {c[3:]} "})
    assert r.status_code == 200


def test_pending_alert_not_checked_and_no_emails(client, mailbox, prices, clock):
    from app import tasks

    create(client)
    prices.price = 10
    assert tasks.check_all_alerts() == 0
    assert prices.calls == 0 and len(mailbox.sent) == 1          # только письмо с кодом


def test_wrong_code_and_attempt_limit(client, mailbox, monkeypatch):
    monkeypatch.setattr(settings, "email_code_max_attempts", 3)
    d = create(client)
    good = code_from(mailbox)
    bad = "000000" if good != "000000" else "111111"
    tok = d["setup_token"]
    assert client.post("/api/alerts/verify-email", json={"token": tok, "code": bad}).json()["detail"] == "bad_code"
    assert client.post("/api/alerts/verify-email", json={"token": tok, "code": bad}).json()["detail"] == "bad_code"
    r = client.post("/api/alerts/verify-email", json={"token": tok, "code": bad})
    assert r.status_code == 429 and r.json()["detail"] == "too_many_attempts"
    # даже верный код больше не принимается — нужен новый
    assert client.post("/api/alerts/verify-email", json={"token": tok, "code": good}).status_code == 429


def test_code_expired(client, db, mailbox):
    from datetime import datetime, timedelta, timezone

    d = create(client)
    a = db.get(models.Alert, d["id"])
    a.email_code_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    r = client.post("/api/alerts/verify-email", json={"token": d["setup_token"], "code": code_from(mailbox)})
    assert r.status_code == 400 and r.json()["detail"] == "code_expired"


def test_resend_code(client, db, mailbox):
    from datetime import datetime, timedelta, timezone

    d = create(client)
    tok = d["setup_token"]
    old = code_from(mailbox)
    r = client.post("/api/alerts/resend-code", json={"token": tok})
    assert r.status_code == 429 and r.json()["detail"] == "resend_too_soon"
    a = db.get(models.Alert, d["id"])
    a.email_code_sent_at = datetime.now(timezone.utc) - timedelta(minutes=2)
    db.commit()
    assert client.post("/api/alerts/resend-code", json={"token": tok}).status_code == 200
    new = code_from(mailbox)
    assert len(mailbox.sent) == 2
    if new != old:
        assert client.post("/api/alerts/verify-email", json={"token": tok, "code": old}).json()["detail"] == "bad_code"
    assert client.post("/api/alerts/verify-email", json={"token": tok, "code": new}).status_code == 200


def test_resend_max_sends(client, db, mailbox, monkeypatch):
    monkeypatch.setattr(settings, "email_code_resend_seconds", 0)
    monkeypatch.setattr(settings, "email_code_max_sends", 2)
    d = create(client)
    assert client.post("/api/alerts/resend-code", json={"token": d["setup_token"]}).status_code == 200
    r = client.post("/api/alerts/resend-code", json={"token": d["setup_token"]})
    assert r.status_code == 429 and r.json()["detail"] == "too_many_codes"


def test_codes_per_email_per_hour(client, mailbox, monkeypatch):
    """Нельзя засыпать чужой ящик письмами с кодами, создавая алерты с его адресом."""
    monkeypatch.setattr(settings, "email_codes_per_hour", 2)
    monkeypatch.setattr(settings, "max_creations_per_ip_per_hour", 100)
    create(client)
    create(client)
    r = client.post("/alerts", json=body())
    assert r.status_code == 429 and r.json()["detail"] == "too_many_codes"
    assert len(mailbox.sent) == 2


@pytest.mark.parametrize("path", ["/api/alerts/verify-email", "/api/alerts/resend-code"])
def test_unknown_token(client, path):
    r = client.post(path, json={"token": "x" * 30, "code": "123456"})
    assert r.status_code == 404 and r.json()["detail"] == "not_found"
    assert client.get("/api/alerts/status/" + "x" * 30).status_code == 404


def test_email_send_failure_removes_alert(client, db, mailbox):
    mailbox.fail_times = 1
    r = client.post("/alerts", json=body())
    assert r.status_code == 502 and r.json()["detail"] == "email_send_failed"
    assert db.query(models.Alert).count() == 0


def test_create_alert_validation_codes(client):
    r = client.post("/alerts", json=body(destination="KUL", consent=False))
    codes = {e["msg"].replace("Value error, ", "") for e in r.json()["detail"]}
    assert r.status_code == 422 and codes & {"same_airports", "need_consent"}
    r = client.post("/alerts", json=body(notify_email=False))
    assert r.json()["detail"][0]["msg"].endswith("need_channel")
    r = client.post("/alerts", json=body(email=None))
    assert r.json()["detail"][0]["msg"].endswith("need_email")


def test_too_many_alerts_counts_pending(client, mailbox, monkeypatch):
    monkeypatch.setattr(settings, "max_creations_per_ip_per_hour", 100)
    monkeypatch.setattr(settings, "email_codes_per_hour", 100)
    for _ in range(5):
        create(client)
    r = client.post("/alerts", json=body())
    assert r.status_code == 409 and r.json()["detail"] == "too_many_alerts"
    create(client, email="other@example.com")


def test_rate_limit_per_ip(client, mailbox, monkeypatch):
    monkeypatch.setattr(settings, "max_creations_per_ip_per_hour", 2)
    h = {"X-Forwarded-For": "1.2.3.4, 10.0.0.1"}
    assert client.post("/alerts", json=body(email="a@x.com"), headers=h).status_code == 201
    assert client.post("/alerts", json=body(email="b@x.com"), headers=h).status_code == 201
    r = client.post("/alerts", json=body(email="c@x.com"), headers=h)
    assert r.status_code == 429 and r.json()["detail"] == "rate_limited"
    assert client.post("/alerts", json=body(email="d@x.com"), headers={"X-Forwarded-For": "5.6.7.8"}).status_code == 201


def test_suppressed_email_needs_code_to_resubscribe(client, db, mailbox, prices, clock):
    """Отписавшийся адрес нельзя снова подписать, просто вписав его в форму: нужен код из его ящика."""
    from app import tasks

    db.add(models.SuppressedEmail(email="user@example.com"))
    db.commit()
    d = create(client)
    db.expire_all()
    assert db.get(models.SuppressedEmail, "user@example.com") is not None      # блокировка на месте
    prices.price = 10
    tasks.check_all_alerts()
    assert len(mailbox.sent) == 1                                              # только код, оповещений нет
    client.post("/api/alerts/verify-email", json={"token": d["setup_token"], "code": code_from(mailbox)})
    db.expire_all()
    assert db.get(models.SuppressedEmail, "user@example.com") is None          # снял сам владелец
    tasks.check_all_alerts()
    assert len(mailbox.sent) == 2 and "$10" in mailbox.sent[-1]["Subject"]


def test_whatsapp_unavailable(client):
    r = client.post("/alerts", json=body(notify_whatsapp=True, whatsapp_phone="+60123456789"))
    assert r.status_code == 409 and r.json()["detail"] == "wa_unavailable"


def test_whatsapp_flow_endpoints(client, wa_on, db, mailbox):
    assert client.get("/api/channels").json() == {"whatsapp": True}
    r = client.post("/alerts", json=body(notify_whatsapp=True, whatsapp_phone="+60 12 345 6789", lang="ms"))
    d = r.json()
    assert r.status_code == 201 and d["whatsapp_code"].startswith("TF-")
    assert d["whatsapp_link"].startswith("https://wa.me/60123456789?text=")
    assert d["whatsapp_code"] in d["whatsapp_link"]
    code = d["whatsapp_code"]
    assert client.get(f"/api/whatsapp/status/{code}").json() == {"linked": False}
    qr = client.get(f"/api/whatsapp/qr/{code}.svg")
    assert qr.status_code == 200 and qr.headers["content-type"] == "image/svg+xml" and b"<svg" in qr.content
    assert client.get("/api/whatsapp/qr/TF-NOPE0000.svg").status_code == 404
    a = db.get(models.Alert, d["id"])
    assert a.whatsapp_phone == "60123456789" and a.notify_whatsapp is True and a.whatsapp_to is None
    assert a.status == "pending"


def test_whatsapp_only_alert(client, wa_on, db, mailbox, monkeypatch):
    """Только WhatsApp: письма с кодом нет, поиск начинается после сообщения в WhatsApp."""
    from app import whatsapp as wa

    monkeypatch.setattr(wa, "_post", lambda payload: {})
    d = create(client, email=None, notify_email=False, notify_whatsapp=True, whatsapp_phone="+60123456789")
    assert d["email"] is None and d["email_code_sent"] is False and mailbox.sent == []
    msg = {"entry": [{"changes": [{"value": {"messages": [
        {"from": "60123456789", "id": "w1", "type": "text", "text": {"body": d["whatsapp_code"]}}]}}]}]}
    wa.handle_payload(db, msg)
    st = client.get(f"/api/alerts/status/{d['setup_token']}").json()
    assert st == {"status": "active", "email_verified": False, "whatsapp_linked": True}
    assert client.post("/api/alerts/verify-email", json={"token": d["setup_token"], "code": "1"}).status_code == 404


def test_email_ignored_when_email_channel_off(client, wa_on, mailbox):
    d = create(client, notify_email=False, notify_whatsapp=True, whatsapp_phone="+60123456789")
    assert d["email"] is None and mailbox.sent == []


def test_channels_off(client):
    assert client.get("/api/channels").json() == {"whatsapp": False}


# ---------------- webhook ----------------

def test_webhook_verify(client, wa_on):
    q = {"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "12345"}
    r = client.get("/whatsapp/webhook", params=q)
    assert r.status_code == 200 and r.text == "12345"
    assert client.get("/whatsapp/webhook", params={**q, "hub.verify_token": "wrong"}).status_code == 403


def test_webhook_verify_disabled(client):
    q = {"hub.mode": "subscribe", "hub.verify_token": "", "hub.challenge": "1"}
    assert client.get("/whatsapp/webhook", params=q).status_code == 403


def sign(raw: bytes) -> str:
    return "sha256=" + hmac.new(b"secret", raw, hashlib.sha256).hexdigest()


def test_webhook_post_signature(client, wa_on, monkeypatch):
    got = []
    monkeypatch.setattr(main.whatsapp, "handle_payload", lambda db, b: got.append(b))
    raw = json.dumps({"entry": []}).encode()
    assert client.post("/whatsapp/webhook", content=raw, headers={"X-Hub-Signature-256": "sha256=bad"}).status_code == 403
    assert client.post("/whatsapp/webhook", content=raw).status_code == 403
    r = client.post("/whatsapp/webhook", content=raw, headers={"X-Hub-Signature-256": sign(raw)})
    assert r.status_code == 200 and got == [{"entry": []}]
    bad = b"{not json"
    assert client.post("/whatsapp/webhook", content=bad, headers={"X-Hub-Signature-256": sign(bad)}).status_code == 400


# ---------------- /go ----------------

def test_go_redirect_and_click(client, make_alert, db):
    a = make_alert()
    db.add(models.PriceCheck(alert_id=a.id, provider="aviasales", price_usd=1, stops=0,
                             deeplink="https://www.aviasales.com/search/KUL1001IST1?marker=817713&x=1"))
    db.commit()
    r = client.get(f"/go/{a.unsubscribe_token}?c=w", follow_redirects=False,
                   headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0)"})
    assert r.status_code == 302
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["marker"] == [f"817713.a{a.id}"] and q["x"] == ["1"]
    assert r.headers["x-robots-tag"] == "noindex" and r.headers["cache-control"] == "no-store"
    click = db.query(models.LinkClick).one()
    assert (click.alert_id, click.channel, click.is_mobile) == (a.id, "w", True)


def test_go_uses_latest_price_check(client, make_alert, db):
    a = make_alert()
    for link in ("https://old.example/?marker=1", "https://new.example/?marker=1"):
        db.add(models.PriceCheck(alert_id=a.id, provider="aviasales", price_usd=1, stops=0, deeplink=link))
        db.commit()
    r = client.get(f"/go/{a.unsubscribe_token}?c=zz", follow_redirects=False)
    assert r.headers["location"].startswith("https://new.example/")
    assert db.query(models.LinkClick).one().channel is None and db.query(models.LinkClick).one().is_mobile is False


@pytest.mark.parametrize("setup", ["no_alert", "no_checks", "bad_scheme"])
def test_go_fallback_home(client, make_alert, db, setup):
    token = "nope"
    if setup != "no_alert":
        a = make_alert()
        token = a.unsubscribe_token
        if setup == "bad_scheme":
            db.add(models.PriceCheck(alert_id=a.id, provider="x", price_usd=1, stops=0, deeplink="javascript:alert(1)"))
            db.commit()
    r = client.get(f"/go/{token}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/"
    assert db.query(models.LinkClick).count() == 0


@pytest.mark.parametrize("url, expected", [
    ("https://a.com/?marker=817713", "marker=817713.a5"),
    ("https://a.com/?marker=817713.a9", "marker=817713.a9"),   # уже помечено — не трогаем
    ("https://a.com/?x=1", None),                              # маркера нет — ссылка как есть
])
def test_tag_marker(url, expected):
    out = main._tag_marker(url, 5)
    assert (expected in out) if expected else out == url


# ---------------- отписка ----------------

def test_unsubscribe_page_does_not_change(client, make_alert, db):
    a = make_alert(lang="es")
    r = client.get(f"/unsubscribe/{a.unsubscribe_token}")
    assert r.status_code == 200 and "noindex" in r.text and "Solo esta búsqueda" in r.text
    db.refresh(a)
    assert a.status == "active"


def test_unsubscribe_invalid(client):
    assert client.get("/unsubscribe/bad").status_code == 404
    assert client.post("/unsubscribe/bad").status_code == 404


def test_unsubscribe_one(client, make_alert, db):
    a = make_alert()
    b = make_alert()
    r = client.post(f"/unsubscribe/{a.unsubscribe_token}?scope=one")
    assert r.status_code == 200 and "Search stopped" in r.text
    db.refresh(a), db.refresh(b)
    assert a.status == "stopped" and a.closed_at is not None and b.status == "active"
    assert db.query(models.SuppressedEmail).count() == 0


def test_unsubscribe_all_and_one_click(client, make_alert, db):
    a = make_alert()
    b = make_alert()
    other = make_alert(email="other@example.com")
    assert client.post(f"/unsubscribe/{a.unsubscribe_token}?scope=all").status_code == 200
    assert client.post(f"/unsubscribe/{a.unsubscribe_token}?scope=all").status_code == 200   # повтор безопасен
    for x in (a, b, other):
        db.refresh(x)
    assert a.status == b.status == "stopped" and other.status == "active"
    assert db.get(models.SuppressedEmail, "user@example.com") is not None


# ---------------- отладочные адреса (DEBUG=true) ----------------

def test_debug_endpoints(client, make_alert, prices):
    a = make_alert(target_price_usd=300)
    assert client.get("/alerts").json()[0]["id"] == a.id
    prices.price = 250
    r = client.post(f"/alerts/{a.id}/check").json()
    assert r["found"] is True and r["target_reached"] is True and r["price_usd"] == 250
    prices.price = None
    assert client.post(f"/alerts/{a.id}/check").json() == {"found": False}
    assert client.post("/alerts/999999/check").status_code == 404


# ---------------- повторные трекинги: код только один раз ----------------

def verify_first(client, mailbox, **kw):
    d = create(client, **kw)
    r = client.post("/api/alerts/verify-email", json={"token": d["setup_token"], "code": code_from(mailbox)})
    assert r.status_code == 200
    return d


def test_second_alert_no_code_when_email_verified(client, mailbox, prices, clock):
    from app import tasks

    verify_first(client, mailbox)
    sent_before = len(mailbox.sent)
    for dest in ("SIN", "BKK", "DXB"):                       # 2-й, 3-й, 4-й трекинг
        d = create(client, destination=dest)
        assert d["status"] == "active" and d["email_verified"] is True and d["email_code_sent"] is False
    assert len(mailbox.sent) == sent_before                    # ни одного нового письма с кодом
    prices.price = 10
    tasks.check_all_alerts()
    assert len(mailbox.sent) == sent_before + 4                # оповещения по всем четырём


def test_email_case_and_spaces_same_address(client, mailbox):
    verify_first(client, mailbox)
    d = create(client, email="  USER@Example.com ", destination="SIN")
    assert d["status"] == "active" and d["email_code_sent"] is False


def test_unverified_first_alert_does_not_count(client, mailbox):
    create(client)                                             # код не введён
    d = create(client, destination="SIN")
    assert d["status"] == "pending" and d["email_code_sent"] is True


def test_stop_one_search_keeps_verification(client, db, mailbox):
    d = verify_first(client, mailbox)
    a = db.get(models.Alert, d["id"])
    client.post(f"/unsubscribe/{a.unsubscribe_token}?scope=one")
    d2 = create(client, destination="SIN")
    assert d2["status"] == "active" and d2["email_code_sent"] is False


def test_unsubscribe_all_requires_code_again(client, db, mailbox):
    d = verify_first(client, mailbox)
    a = db.get(models.Alert, d["id"])
    client.post(f"/unsubscribe/{a.unsubscribe_token}?scope=all")
    d2 = create(client, destination="SIN")
    assert d2["status"] == "pending" and d2["email_code_sent"] is True
    # после нового кода — снова без кода
    client.post("/api/alerts/verify-email", json={"token": d2["setup_token"], "code": code_from(mailbox)})
    d3 = create(client, destination="BKK")
    assert d3["status"] == "active" and d3["email_code_sent"] is False


def test_other_email_still_needs_code(client, mailbox):
    verify_first(client, mailbox)
    d = create(client, email="someone.else@example.com")
    assert d["status"] == "pending" and d["email_code_sent"] is True


def test_preverified_does_not_use_code_limit(client, mailbox, monkeypatch):
    monkeypatch.setattr(settings, "email_codes_per_hour", 1)
    verify_first(client, mailbox)
    for dest in ("SIN", "BKK"):
        assert create(client, destination=dest)["status"] == "active"


def test_preverified_plus_whatsapp(client, wa_on, mailbox):
    verify_first(client, mailbox)
    d = create(client, destination="SIN", notify_whatsapp=True, whatsapp_phone="+60123456789")
    assert d["status"] == "active" and d["whatsapp_link"] and d["whatsapp_linked"] is False
