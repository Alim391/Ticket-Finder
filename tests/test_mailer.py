"""app/mailer.py"""
from datetime import date

import pytest

from app import mailer
from app.config import settings
from app.i18n import LANGS
from app.providers.base import Offer


def offer(**kw):
    d = dict(provider="aviasales", price_usd=1234.4, stops=0, deeplink="https://x",
             depart_date=date(2027, 3, 10), return_date=None)
    d.update(kw)
    return Offer(**d)


def test_date_formats():
    d = date(2027, 3, 5)
    assert mailer._d(d, "en") == "Mar 05, 2027" and mailer._d(d, "zh") == "2027-03-05"
    assert mailer._d(d, "ru") == "05.03.2027" and mailer._d(None, "ru") == ""


def test_render_basic(make_alert):
    a = make_alert(target_price_usd=1500, adults=2, children=1, infants=1)
    subject, text, html = mailer.render_email(a, offer())
    assert subject == "Flight KUL → IST for $1,234"
    assert "Mar 10, 2027" in text and "Direct" in text and "Passengers: 4" in text and "Found on: Aviasales" in text
    assert f"/go/{a.unsubscribe_token}?c=e" in text and f"/unsubscribe/{a.unsubscribe_token}" in text
    assert 'dir="ltr"' in html and "$1,234" in html and "Your target: $1,500" in html


def test_render_round_trip_and_stops(make_alert):
    a = make_alert(return_date=date(2027, 3, 20))
    _, text, _ = mailer.render_email(a, offer(stops=2, return_date=date(2027, 3, 21)))
    assert "Return: Mar 21, 2027" in text and "Stops: 2" in text


def test_bag_note(make_alert):
    _, text, _ = mailer.render_email(make_alert(baggage="with"), offer())
    assert "Baggage preference: With baggage" in text
    _, text, _ = mailer.render_email(make_alert(baggage="with"), offer(baggage="with"))
    assert "Baggage preference" not in text


def test_partner_block(make_alert, monkeypatch):
    a = make_alert()
    _, text, html = mailer.render_email(a, offer())
    assert "Klook" in text and "Compensair" in text and "klook.tpx.gr" in html
    monkeypatch.setattr(settings, "klook_url", "")
    monkeypatch.setattr(settings, "compensair_url", "")
    _, text, html = mailer.render_email(a, offer())
    assert "Klook" not in text and "Handy for your trip" not in html


@pytest.mark.parametrize("lang", LANGS)
def test_all_languages_render(make_alert, lang):
    a = make_alert(lang=lang, cabin_class="business", baggage="without")
    subject, text, html = mailer.render_email(a, offer())
    assert "KUL → IST" in subject and "{" not in subject and "mail." not in text and "ui.b_" not in text
    assert f'lang="{lang}"' in html
    assert ('dir="rtl"' in html) is (lang == "ar")


def test_html_escaping(make_alert, monkeypatch):
    monkeypatch.setattr(settings, "klook_url", 'https://k.example/?a=1&b="2"')
    _, _, html = mailer.render_email(make_alert(), offer())
    assert 'href="https://k.example/?a=1&amp;b=&quot;2&quot;"' in html


def test_send_headers(make_alert, mailbox):
    a = make_alert(email="to@example.com")
    mailer.send_alert_email(a, offer())
    m = mailbox.sent[0]
    assert m["To"] == "to@example.com" and m["From"] == settings.mail_from
    assert m["List-Unsubscribe"] == f"<{settings.base_url}/unsubscribe/{a.unsubscribe_token}?scope=all>"
    assert m["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert [p.get_content_type() for p in m.iter_parts()] == ["text/plain", "text/html"]
    assert ("starttls",) not in mailbox.log and not any(x[0] == "login" for x in mailbox.log)


def test_send_with_tls_and_login(make_alert, mailbox, monkeypatch):
    monkeypatch.setattr(settings, "smtp_starttls", True)
    monkeypatch.setattr(settings, "smtp_user", "u")
    mailer.send_alert_email(make_alert(), offer())
    assert ("starttls",) in mailbox.log and ("login", "u") in mailbox.log


def test_logo_url_has_version(make_alert):
    """Адрес логотипа меняется вместе с файлом, чтобы Gmail не показывал старую картинку из кэша."""
    import hashlib

    expected = hashlib.sha256(mailer._LOGO_FILE.read_bytes()).hexdigest()[:8]
    _, _, html = mailer.render_email(make_alert(), offer())
    assert f"https://ticketfinder24.com/static/logo.png?v={expected}" in html
