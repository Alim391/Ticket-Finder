import hashlib
import smtplib
from datetime import date
from email.message import EmailMessage
from html import escape
from pathlib import Path

from app.config import settings
from app.i18n import RTL_LANGS, t
from app.models import Alert
from app.providers.base import Offer

# Версия логотипа в адресе картинки: при замене logo.png адрес меняется, и Gmail загружает новую картинку,
# а не берёт старую из своего кэша.
_LOGO_FILE = Path(__file__).parent / "static" / "logo.png"
LOGO_VERSION = hashlib.sha256(_LOGO_FILE.read_bytes()).hexdigest()[:8] if _LOGO_FILE.exists() else "1"

DATE_FORMATS = {"en": "%b %d, %Y", "zh": "%Y-%m-%d"}
PROVIDER_LABELS = {"aviasales": "Aviasales", "kiwi": "Kiwi.com", "fake": "Test"}


def _d(value: date | None, lang: str) -> str:
    return value.strftime(DATE_FORMATS.get(lang, "%d.%m.%Y")) if value else ""


def unsubscribe_url(alert: Alert) -> str:
    return f"{settings.base_url}/unsubscribe/{alert.unsubscribe_token}"


def _rows(alert: Alert, offer: Offer, lang: str) -> list[tuple[str, str]]:
    dep = offer.depart_date or alert.depart_date
    stops = t(lang, "mail.direct") if offer.stops == 0 else str(offer.stops)
    rows = [(t(lang, "mail.depart"), _d(dep, lang))]
    if offer.return_date or alert.return_date:
        rows.append((t(lang, "mail.ret"), _d(offer.return_date or alert.return_date, lang)))
    rows += [
        (t(lang, "mail.stops"), stops),
        (t(lang, "mail.class"), t(lang, f"cls.{alert.cabin_class}")),
        (t(lang, "mail.pax"), str(alert.adults + alert.children + alert.infants)),
        (t(lang, "mail.source"), PROVIDER_LABELS.get(offer.provider, offer.provider)),
    ]
    return rows


def _go_url(alert) -> str:
    """Кнопка «купить» ведёт через наш /go: так считаем переходы, добавляем метку алерта и всегда открываем сайт, а не приложение."""
    return f"{settings.base_url.rstrip('/')}/go/{alert.unsubscribe_token}?c=e"


def _partner_links(lang: str) -> list[tuple[str, str, str]]:
    """[(ссылка, заголовок, описание)] для блока «Полезно в поездке»."""
    items = []
    if settings.klook_url:
        items.append((settings.klook_url, t(lang, "mail.klook_cta"), t(lang, "mail.klook_d")))
    if settings.compensair_url:
        items.append((settings.compensair_url, t(lang, "mail.comp_cta"), t(lang, "mail.comp_d")))
    return items


def render_email(alert: Alert, offer: Offer) -> tuple[str, str, str]:
    """Возвращает (тема, text, html)."""
    lang = alert.lang
    route = f"{alert.origin} → {alert.destination}"
    price = f"{offer.price_usd:,.0f}"
    target = f"{float(alert.target_price_usd):,.0f}"
    rows = _rows(alert, offer, lang)
    manage_url = unsubscribe_url(alert)
    partners = _partner_links(lang)
    bag_note = ""
    if alert.baggage != "any" and offer.baggage is None:
        bag_note = t(lang, "mail.bag_note", bag=t(lang, f"ui.b_{alert.baggage}"))

    subject = t(lang, "mail.subject", route=route, price=price)
    pre = t(lang, "mail.pre", price=price, target=target)

    # ---- plain text ----
    text = "\n".join(
        [t(lang, "mail.found"), "", route]
        + [f"{k}: {v}" for k, v in rows]
        + ["", f"${price}  ({t(lang, 'mail.price_total')})", t(lang, "mail.target", target=target)]
        + ([bag_note] if bag_note else [])
        + ["", f"{t(lang, 'mail.cta')}: {_go_url(alert)}", "", t(lang, "mail.disc")]
        + (
            ["", t(lang, "mail.more_h")]
            + [f"- {title}: {url}" for url, title, _d in partners]
            + [t(lang, "mail.aff")]
            if partners else []
        )
        + ["", t(lang, "mail.why"), f"{t(lang, 'mail.manage')}: {manage_url}"]
    )

    # ---- HTML ----
    direction = "rtl" if lang in RTL_LANGS else "ltr"
    align = "right" if direction == "rtl" else "left"
    rows_html = "".join(
        f'<tr><td class="mu" style="padding:9px 0;color:#64748b;font-size:14px;border-bottom:1px solid #e5eaf3;text-align:{align};">{escape(k)}</td>'
        f'<td class="tx" style="padding:9px 0;color:#0f172a;font-size:14px;font-weight:600;border-bottom:1px solid #e5eaf3;text-align:{"left" if direction == "rtl" else "right"};">{escape(v)}</td></tr>'
        for k, v in rows
    )
    bag_html = (
        f'<p class="mu" style="margin:14px 0 0;padding:10px 12px;background:#fff7e6;color:#7a4b00;border-radius:10px;font-size:13px;line-height:1.5;">{escape(bag_note)}</p>'
        if bag_note else ""
    )
    more_html = ""
    if partners:
        items_html = "".join(
            f'<p style="margin:0 0 10px;font-size:14px;line-height:1.5;">'
            f'<a href="{escape(url, quote=True)}" style="color:#2563eb;font-weight:600;text-decoration:none;">{escape(title)} &rarr;</a><br>'
            f'<span class="mu" style="color:#64748b;font-size:13px;">{escape(desc)}</span></p>'
            for url, title, desc in partners
        )
        more_html = (
            '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:22px;">'
            '<tr><td style="border-top:1px solid #e5eaf3;padding-top:16px;">'
            f'<p class="mu" style="margin:0 0 10px;color:#64748b;font-size:12px;font-weight:700;letter-spacing:.04em;">{escape(t(lang, "mail.more_h"))}</p>'
            f'{items_html}'
            f'<p class="mu" style="margin:4px 0 0;color:#94a3b8;font-size:11px;line-height:1.5;">{escape(t(lang, "mail.aff"))}</p>'
            '</td></tr></table>'
        )
    logo = f"{settings.base_url.rstrip('/')}/static/logo.png?v={LOGO_VERSION}"
    html = f"""<!DOCTYPE html>
<html lang="{lang}" dir="{direction}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<title>{escape(subject)}</title>
<style>
@media (prefers-color-scheme: dark) {{
  .bg {{ background:#0b1020 !important; }}
  .card {{ background:#141a2e !important; }}
  .tx {{ color:#e8ecf5 !important; }}
  .mu {{ color:#9aa6bf !important; }}
  .box {{ background:#1c2440 !important; }}
}}
@media (max-width:520px) {{
  .px {{ padding-left:20px !important; padding-right:20px !important; }}
  .route {{ font-size:26px !important; }}
  .price {{ font-size:42px !important; }}
}}
</style>
</head>
<body class="bg" style="margin:0;padding:0;background:#f4f6fb;">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;">{escape(pre)}</div>
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" class="bg" style="background:#f4f6fb;">
<tr><td align="center" style="padding:24px 12px;">
  <table role="presentation" width="600" cellspacing="0" cellpadding="0" style="width:100%;max-width:600px;">
    <tr><td bgcolor="#2563eb" style="background:#2563eb;background-image:linear-gradient(135deg,#1d4ed8,#6d28d9);border-radius:20px 20px 0 0;padding:22px 28px;" class="px">
      <table role="presentation" cellspacing="0" cellpadding="0"><tr>
        <td style="padding-{"left" if direction == "rtl" else "right"}:12px;"><img src="{logo}" width="44" height="44" alt="" style="display:block;background:#ffffff;border-radius:12px;padding:4px;"></td>
        <td style="font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#ffffff;font-size:20px;font-weight:700;">Ticket Finder <span style="color:#f59e0b;">24</span></td>
      </tr></table>
    </td></tr>
    <tr><td class="card px" style="background:#ffffff;padding:30px 28px 26px;border-radius:0 0 20px 20px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;text-align:{align};">
      <p class="mu" style="margin:0 0 6px;color:#16a34a;font-size:14px;font-weight:700;">&#10003; {escape(t(lang, 'mail.found'))}</p>
      <h1 class="tx route" style="margin:0 0 18px;color:#0f172a;font-size:30px;line-height:1.2;font-weight:800;">{escape(route)}</h1>

      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" class="box" style="background:#eef3ff;border-radius:16px;">
        <tr><td align="center" style="padding:22px 16px;">
          <div class="price" style="color:#2563eb;font-size:48px;line-height:1.1;font-weight:800;">${price}</div>
          <div class="mu" style="margin-top:6px;color:#64748b;font-size:13px;">{escape(t(lang, 'mail.price_total'))} &middot; {escape(t(lang, 'mail.target', target=target))}</div>
        </td></tr>
      </table>

      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:18px;">{rows_html}</table>
      {bag_html}

      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:26px;"><tr><td align="center">
        <a href="{escape(_go_url(alert), quote=True)}" style="display:inline-block;background:#2563eb;background-image:linear-gradient(135deg,#2563eb,#7c3aed);color:#ffffff;text-decoration:none;font-weight:700;font-size:16px;padding:15px 34px;border-radius:14px;">{escape(t(lang, 'mail.cta'))}</a>
      </td></tr></table>

      <p class="mu" style="margin:22px 0 0;color:#64748b;font-size:12px;line-height:1.55;">{escape(t(lang, 'mail.disc'))}</p>
      {more_html}
    </td></tr>
    <tr><td align="center" style="padding:18px 16px 4px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
      <p class="mu" style="margin:0 0 6px;color:#64748b;font-size:12px;line-height:1.55;">{escape(t(lang, 'mail.why'))}</p>
      <p style="margin:0;font-size:12px;"><a href="{escape(manage_url, quote=True)}" style="color:#64748b;">{escape(t(lang, 'mail.manage'))}</a></p>
    </td></tr>
  </table>
</td></tr>
</table>
</body>
</html>"""
    return subject, text, html


def send_alert_email(alert: Alert, offer: Offer) -> None:
    subject, text, html = render_email(alert, offer)

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.mail_from
    msg["To"] = alert.email
    # Кнопка «Отписаться» в Gmail/Apple Mail: отписка от всех писем одним нажатием (RFC 8058)
    msg["List-Unsubscribe"] = f"<{unsubscribe_url(alert)}?scope=all>"
    msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    _send(msg)


def _send(msg: EmailMessage) -> None:
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as smtp:
        if settings.smtp_starttls:
            smtp.starttls()
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(msg)


def render_code_email(alert: Alert, code: str) -> tuple[str, str, str]:
    """Письмо с кодом подтверждения адреса. Возвращает (тема, text, html)."""
    lang = alert.lang
    route = f"{alert.origin} → {alert.destination}"
    ttl = settings.email_code_ttl_minutes
    subject = t(lang, "mail.code_subject", code=code)
    intro = t(lang, "mail.code_text", route=route)
    note = t(lang, "mail.code_ttl", minutes=ttl)
    text = "\n".join([intro, "", code, "", note])
    direction = "rtl" if lang in RTL_LANGS else "ltr"
    font = "-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
    html = f"""<!DOCTYPE html>
<html lang="{lang}" dir="{direction}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{escape(subject)}</title></head>
<body style="margin:0;padding:0;background:#f4f6fb;">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f4f6fb;"><tr><td align="center" style="padding:24px 12px;">
<table role="presentation" width="480" cellspacing="0" cellpadding="0" style="width:100%;max-width:480px;background:#ffffff;border-radius:20px;">
<tr><td style="padding:28px 26px;font-family:{font};color:#0f172a;text-align:center;">
<p style="margin:0 0 6px;font-size:18px;font-weight:700;">Ticket Finder <span style="color:#f59e0b;">24</span></p>
<p style="margin:0 0 18px;color:#64748b;font-size:14px;line-height:1.5;">{escape(intro)}</p>
<p style="margin:0 0 18px;font-size:36px;font-weight:800;letter-spacing:8px;color:#2563eb;" dir="ltr">{escape(code)}</p>
<p style="margin:0;color:#94a3b8;font-size:12px;line-height:1.5;">{escape(note)}</p>
</td></tr></table></td></tr></table></body></html>"""
    return subject, text, html


def send_code_email(alert: Alert, code: str) -> None:
    subject, text, html = render_code_email(alert, code)
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.mail_from
    msg["To"] = alert.email
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    _send(msg)
