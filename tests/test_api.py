"""app/main.py: все HTTP-адреса сайта."""
import hashlib
import hmac
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app import main, models
from app.config import settings
from conftest import future


def body(**kw):
    d = dict(email="user@example.com", origin="KUL", destination="IST", depart_date=str(future(20)),
             target_price_usd=300, consent=True, email_confirmed=True)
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


# ---------------- создание алерта ----------------

def test_create_alert(client, db):
    r = client.post("/alerts", json=body(return_date=str(future(25)), flex_days=3, notify_freq="change", lang="ru"))
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["status"] == "active" and d["notify_freq"] == "change" and d["whatsapp_link"] is None
    a = db.get(models.Alert, d["id"])
    assert a.consent_at is not None and a.lang == "ru" and a.flex_days == 3


def test_create_alert_validation_codes(client):
    r = client.post("/alerts", json=body(destination="KUL", consent=False))
    codes = {e["msg"].replace("Value error, ", "") for e in r.json()["detail"]}
    assert r.status_code == 422 and codes & {"same_airports", "need_consent"}


def test_too_many_alerts(client, monkeypatch):
    monkeypatch.setattr(settings, "max_creations_per_ip_per_hour", 100)
    for _ in range(5):
        assert client.post("/alerts", json=body()).status_code == 201
    r = client.post("/alerts", json=body())
    assert r.status_code == 409 and r.json()["detail"] == "too_many_alerts"
    assert client.post("/alerts", json=body(email="other@example.com")).status_code == 201


def test_rate_limit_per_ip(client, monkeypatch):
    monkeypatch.setattr(settings, "max_creations_per_ip_per_hour", 2)
    h = {"X-Forwarded-For": "1.2.3.4, 10.0.0.1"}
    assert client.post("/alerts", json=body(email="a@x.com"), headers=h).status_code == 201
    assert client.post("/alerts", json=body(email="b@x.com"), headers=h).status_code == 201
    r = client.post("/alerts", json=body(email="c@x.com"), headers=h)
    assert r.status_code == 429 and r.json()["detail"] == "rate_limited"
    assert client.post("/alerts", json=body(email="d@x.com"), headers={"X-Forwarded-For": "5.6.7.8"}).status_code == 201


def test_resubscribe_removes_suppression(client, db):
    db.add(models.SuppressedEmail(email="user@example.com"))
    db.commit()
    assert client.post("/alerts", json=body()).status_code == 201
    db.expire_all()
    assert db.get(models.SuppressedEmail, "user@example.com") is None


def test_whatsapp_unavailable(client):
    r = client.post("/alerts", json=body(notify_whatsapp=True, whatsapp_phone="+60123456789"))
    assert r.status_code == 409 and r.json()["detail"] == "wa_unavailable"


def test_whatsapp_flow_endpoints(client, wa_on, db):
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
