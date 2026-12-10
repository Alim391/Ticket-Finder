"""Канал WhatsApp через официальный WhatsApp Business Platform (Cloud API от Meta).

Как это устроено и почему так дёшево
------------------------------------
* Привязка БЕЗ ввода номера и БЕЗ платных кодов подтверждения: после создания алерта пользователь жмёт ссылку
  https://wa.me/<наш номер>?text=<код> и отправляет готовое сообщение. Входящие сообщения бесплатны, а номер
  отправителя приходит к нам в webhook — значит, он подтверждён автоматически и никому нельзя «подсунуть» чужой номер.
* Ответы на сообщение пользователя уходят в течение 24 часов обычным текстом (окно обслуживания).
* Уведомления: если окно 24 ч открыто — обычным текстом, иначе одобренным шаблоном (категория UTILITY).
* Расходы ограничены: не больше WHATSAPP_DAILY_CAP сообщений в сутки на алерт.

Первичная настройка описана в WHATSAPP_SETUP.md. Команды:
    python -m app.whatsapp check       # проверить токен и номер
    python -m app.whatsapp templates   # создать шаблоны на 10 языков в Meta
"""
import hashlib
import hmac
import io
import logging
import re
import secrets
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx
import redis
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import verify
from app.config import settings
from app.i18n import DEFAULT_LANG, LANGS, t
from app.mailer import _d
from app.models import Alert
from app.providers.base import Offer
from app.whatsapp_templates import EXAMPLE, META_LANG, TEMPLATES, fill

log = logging.getLogger(__name__)

GRAPH = "https://graph.facebook.com"
LINK_TTL = timedelta(hours=24)      # сколько живёт код привязки
WINDOW = timedelta(hours=24)        # окно обслуживания после последнего сообщения пользователя
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # без похожих символов (0/O, 1/I/L)
CODE_RE = re.compile(r"\bTF-([A-Z0-9]{8})\b", re.IGNORECASE)
STOP_WORDS = {
    "stop", "/stop", "стоп", "unsubscribe", "stopp", "para", "parar", "detener", "arrêter", "arreter",
    "dur", "durdur", "توقف", "إيقاف", "停止", "退订", "henti", "berhenti", "cancelar",
}
# префикс номера → язык ответа, если язык алерта неизвестен (только для приветствия/неверного кода)
COUNTRY_LANG = {
    "60": "ms", "7": "ru", "375": "ru", "998": "ru", "996": "ru", "34": "es", "52": "es", "54": "es", "57": "es",
    "49": "de", "43": "de", "41": "de", "33": "fr", "351": "pt", "55": "pt", "90": "tr", "86": "zh",
    "971": "ar", "966": "ar", "20": "ar", "212": "ar", "962": "ar", "965": "ar", "974": "ar",
}

ERR_UNDELIVERABLE = {131026}   # сообщение не может быть доставлено (номера нет в WhatsApp и т.п.)
ERR_WINDOW_CLOSED = {131047}   # окно 24 ч закрыто, нужен шаблон


class WhatsAppError(Exception):
    def __init__(self, msg: str, code: int | None = None):
        super().__init__(msg)
        self.code = code


class WhatsAppUndeliverable(WhatsAppError):
    """Номер недоступен в WhatsApp: канал отключаем."""


class WindowClosed(WhatsAppError):
    """Окно 24 ч закрыто: надо слать шаблон."""


class WhatsAppCapped(WhatsAppError):
    """Достигнут суточный лимит сообщений на алерт."""


def enabled() -> bool:
    s = settings
    return bool(s.whatsapp_token and s.whatsapp_phone_number_id and s.whatsapp_business_number
                and s.whatsapp_app_secret and s.whatsapp_verify_token)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    return None if dt is None else (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))


def _redis():
    return redis.Redis.from_url(settings.redis_url, socket_timeout=1, socket_connect_timeout=1)


# ---------- привязка ----------

def new_code() -> str:
    return "TF-" + "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))


def link(code: str, lang: str) -> str:
    """Ссылка wa.me с готовым сообщением, где зашит код привязки."""
    number = re.sub(r"\D", "", settings.whatsapp_business_number)
    return f"https://wa.me/{number}?text={quote(t(lang, 'wa.prefill', code=code))}"


def qr_svg(url: str) -> bytes | None:
    """QR-код ссылки (для открытия с компьютера). None, если библиотека segno не установлена."""
    try:
        import segno
    except ImportError:
        return None
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="svg", scale=6, border=2, dark="#0f172a", light="#ffffff")
    return buf.getvalue()


def verify_signature(raw: bytes, header: str | None) -> bool:
    """Подпись webhook: X-Hub-Signature-256 = sha256=HMAC(app_secret, тело запроса)."""
    if not header or not header.startswith("sha256=") or not settings.whatsapp_app_secret:
        return False
    digest = hmac.new(settings.whatsapp_app_secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, header[len("sha256="):])


# ---------- низкий уровень: запросы к Cloud API ----------

def _post(payload: dict) -> dict:
    url = f"{GRAPH}/{settings.whatsapp_api_version}/{settings.whatsapp_phone_number_id}/messages"
    resp = httpx.post(url, json={"messaging_product": "whatsapp", **payload},
                      headers={"Authorization": f"Bearer {settings.whatsapp_token}"}, timeout=20)
    if resp.status_code >= 400:
        try:
            err = resp.json().get("error", {})
        except ValueError:
            err = {}
        code = err.get("code")
        msg = f"HTTP {resp.status_code}, code {code}: {str(err.get('message'))[:200]}"
        if code in ERR_UNDELIVERABLE:
            raise WhatsAppUndeliverable(msg, code)
        if code in ERR_WINDOW_CLOSED:
            raise WindowClosed(msg, code)
        raise WhatsAppError(msg, code)
    return resp.json()


def _text(to: str, body: str) -> None:
    _post({"to": to, "type": "text", "text": {"body": body, "preview_url": False}})


def _buttons(to: str, body: str, buttons: list[tuple[str, str]]) -> None:
    """Обычное сообщение с кнопками-ответами (до 3, название ≤ 20 символов). [(id, название), …]"""
    _post({"to": to, "type": "interactive", "interactive": {
        "type": "button", "body": {"text": body},
        "action": {"buttons": [{"type": "reply", "reply": {"id": i, "title": title}} for i, title in buttons]},
    }})


def _cta(to: str, body: str, button: str, url: str, footer: str | None = None) -> None:
    """Обычное сообщение с одной кнопкой-ссылкой: адрес скрыт под текстом кнопки (название ≤ 20 символов)."""
    interactive = {
        "type": "cta_url", "body": {"text": body},
        "action": {"name": "cta_url", "parameters": {"display_text": button, "url": url}},
    }
    if footer:
        interactive["footer"] = {"text": footer}
    _post({"to": to, "type": "interactive", "interactive": interactive})


def _safe(fn, *args) -> None:
    """Ответы пользователю в обработчиках: ошибка отправки не должна ронять webhook."""
    try:
        fn(*args)
    except Exception:
        log.exception("Не удалось ответить в WhatsApp")


# ---------- исходящие уведомления ----------

def _values(alert: Alert, offer: Offer) -> list[str]:
    lang = alert.lang
    dep = _d(offer.depart_date or alert.depart_date, lang)
    ret = offer.return_date or alert.return_date
    return [
        f"{alert.origin} → {alert.destination}",
        f"${offer.price_usd:,.0f}",
        f"${float(alert.target_price_usd):,.0f}",
        f"{dep} – {_d(ret, lang)}" if ret else dep,
    ]


def _go_url(alert: Alert) -> str:
    return f"{settings.base_url.rstrip('/')}/go/{alert.unsubscribe_token}?c=w"


def _tpl(lang: str) -> dict:
    return TEMPLATES.get(lang) or TEMPLATES[DEFAULT_LANG]


def _stop_buttons(alert: Alert) -> list[tuple[str, str]]:
    tpl = _tpl(alert.lang)
    return [(f"one:{alert.unsubscribe_token}", tpl["stop_one"]), (f"all:{alert.unsubscribe_token}", tpl["stop_all"])]


def _check_cap(alert: Alert) -> None:
    """Не больше WHATSAPP_DAILY_CAP сообщений в сутки на алерт (защита от расходов)."""
    cap = settings.whatsapp_daily_cap
    if cap <= 0:
        return
    key = f"wa:cap:{alert.id}:{_utcnow():%Y%m%d}"
    try:
        r = _redis()
        n = r.incr(key)
        if n == 1:
            r.expire(key, 172800)
    except redis.RedisError:
        return  # Redis недоступен — не блокируем
    if n > cap:
        raise WhatsAppCapped(f"daily cap {cap} reached for alert {alert.id}")


def _send_free(alert: Alert, offer: Offer) -> None:
    """Внутри окна 24 ч: сообщение с кнопкой «Посмотреть билет» (ссылка скрыта); остановка — ответом СТОП."""
    tpl = _tpl(alert.lang)
    body = fill(tpl["body"], _values(alert, offer))
    _cta(alert.whatsapp_to, body, tpl["cta"], _go_url(alert), tpl["footer"])


def _send_template(alert: Alert, offer: Offer) -> None:
    """Вне окна: одобренный шаблон. Кнопка-ссылка ведёт на /go/<токен>, кнопки-ответы возвращают id в webhook."""
    stops = _stop_buttons(alert)
    components = [
        {"type": "body", "parameters": [{"type": "text", "text": v} for v in _values(alert, offer)]},
        {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": alert.unsubscribe_token}]},
        {"type": "button", "sub_type": "quick_reply", "index": "1", "parameters": [{"type": "payload", "payload": stops[0][0]}]},
        {"type": "button", "sub_type": "quick_reply", "index": "2", "parameters": [{"type": "payload", "payload": stops[1][0]}]},
    ]
    _post({"to": alert.whatsapp_to, "type": "template", "template": {
        "name": settings.whatsapp_template,
        "language": {"code": META_LANG.get(alert.lang, "en")},
        "components": components,
    }})


def send_alert(alert: Alert, offer: Offer) -> None:
    """Отправить уведомление о цене. Бросает WhatsAppUndeliverable / WhatsAppCapped / WhatsAppError."""
    _check_cap(alert)
    window = _aware(alert.whatsapp_window_until)
    if window and window > _utcnow() + timedelta(minutes=1):
        try:
            return _send_free(alert, offer)
        except WindowClosed:
            pass  # окно на самом деле закрыто — шлём шаблон
    _send_template(alert, offer)


# ---------- входящие сообщения (webhook) ----------

def handle_payload(db: Session, body: dict) -> None:
    """Обработать тело webhook. Любые ошибки логируем: Meta должна всегда получать 200, иначе будет повторять."""
    for entry in body.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value") or {}
            if (value.get("metadata") or {}).get("phone_number_id") not in (None, settings.whatsapp_phone_number_id):
                continue  # событие чужого номера
            for st in value.get("statuses", []):
                try:
                    _on_status(db, st)
                except Exception:
                    db.rollback()
                    log.exception("WhatsApp: ошибка статуса")
            for msg in value.get("messages", []):
                try:
                    _on_message(db, msg)
                except Exception:
                    db.rollback()
                    log.exception("WhatsApp: ошибка обработки сообщения")


def _seen(message_id: str | None) -> bool:
    """Meta может повторно доставить webhook: одно сообщение обрабатываем один раз."""
    if not message_id:
        return False
    try:
        return _redis().set(f"wa:seen:{message_id}", 1, nx=True, ex=86400) is None
    except redis.RedisError:
        return False


def _lang_for(wa_id: str) -> str:
    for n in (3, 2, 1):
        lang = COUNTRY_LANG.get(wa_id[:n])
        if lang:
            return lang
    return DEFAULT_LANG


def _alert_lang(alert: Alert | None, wa_id: str) -> str:
    return alert.lang if alert is not None and alert.lang in LANGS else _lang_for(wa_id)


def _on_message(db: Session, msg: dict) -> None:
    wa_id = msg.get("from")
    if not wa_id or _seen(msg.get("id")):
        return
    # любое сообщение пользователя открывает окно 24 ч для всех его алертов
    db.execute(update(Alert).where(Alert.whatsapp_to == wa_id, Alert.status.in_(("active", "pending")))
               .values(whatsapp_window_until=_utcnow() + WINDOW).execution_options(synchronize_session=False))
    db.commit()

    kind = msg.get("type")
    if kind == "text":
        text = ((msg.get("text") or {}).get("body") or "").strip()
        if text.lower().strip(" .!") in STOP_WORDS:
            return _stop_all(db, wa_id)
        m = CODE_RE.search(text)
        if m:
            return _link(db, "TF-" + m.group(1).upper(), wa_id)
        return _safe(_text, wa_id, t(_lang_for(wa_id), "wa.hello"))
    if kind == "button":
        return _action(db, wa_id, (msg.get("button") or {}).get("payload") or "")
    if kind == "interactive":
        return _action(db, wa_id, ((msg.get("interactive") or {}).get("button_reply") or {}).get("id") or "")


def same_number(entered: str | None, wa_id: str) -> bool:
    """Совпадает ли номер, который пользователь ввёл в форму, с номером отправителя в WhatsApp.

    Сравниваем последние 8 цифр: у некоторых стран wa_id отличается от «обычного» номера
    (Мексика 521…, Аргентина 549…, Бразилия без девятки), а хвост номера у всех одинаковый.
    """
    a = "".join(ch for ch in (entered or "") if ch.isdigit())
    b = "".join(ch for ch in wa_id if ch.isdigit())
    return len(a) >= 8 and len(b) >= 8 and a[-8:] == b[-8:]


def _link(db: Session, code: str, wa_id: str) -> None:
    alert = db.scalar(select(Alert).where(Alert.whatsapp_token == code))
    lang = _alert_lang(alert, wa_id)
    if alert is None or alert.status not in ("pending", "active"):
        return _safe(_text, wa_id, t(lang, "wa.invalid"))
    if alert.whatsapp_verified_at is not None:
        # тот же код повторно: свой номер — сообщаем, что уже привязано; чужой — отказ
        return _safe(_text, wa_id, t(lang, "wa.already" if alert.whatsapp_to == wa_id else "wa.invalid"))
    if _utcnow() - _aware(alert.created_at) > LINK_TTL:
        return _safe(_text, wa_id, t(lang, "wa.invalid"))

    if alert.whatsapp_phone and not same_number(alert.whatsapp_phone, wa_id):
        # сообщение пришло с другого номера: код не сгорает, пользователь может отправить его с нужного
        return _safe(_text, wa_id, t(lang, "wa.mismatch", number="…" + alert.whatsapp_phone[-4:]))

    alert.whatsapp_to = wa_id
    alert.whatsapp_verified_at = _utcnow()
    alert.whatsapp_window_until = _utcnow() + WINDOW
    alert.notify_whatsapp = True
    verify.activate(alert)          # первый подтверждённый канал запускает поиск
    db.commit()
    _safe(_buttons, wa_id,
          t(lang, "wa.linked", route=f"{alert.origin} → {alert.destination}", price=f"{float(alert.target_price_usd):,.0f}"),
          _stop_buttons(alert))


def _disable_number(db: Session, wa_id: str) -> tuple[list[Alert], int]:
    """Отключить WhatsApp у всех алертов этого номера. Алерты с подтверждённой почтой продолжают работать по почте,
    алерты только с WhatsApp останавливаются. Возвращает (алерты, сколько из них остановлено)."""
    alerts = list(db.scalars(select(Alert).where(Alert.whatsapp_to == wa_id, Alert.status.in_(("active", "pending")))))
    closed = 0
    for a in alerts:
        a.notify_whatsapp = False
        a.whatsapp_to = None
        a.whatsapp_window_until = None
        closed += verify.close_if_no_channel(a, _utcnow())
    db.commit()
    return alerts, closed


def _stop_all(db: Session, wa_id: str) -> None:
    alerts, closed = _disable_number(db, wa_id)
    lang = _alert_lang(alerts[0] if alerts else None, wa_id)
    key = "wa.nothing" if not alerts else ("wa.stopped_all_closed" if closed else "wa.stopped_all")
    _safe(_text, wa_id, t(lang, key))


def _action(db: Session, wa_id: str, payload: str) -> None:
    action, _, token = payload.partition(":")
    if action not in ("one", "all"):
        return
    alert = db.scalar(select(Alert).where(Alert.unsubscribe_token == token))
    if alert is None or alert.whatsapp_to != wa_id:
        return  # нажимать может только номер, получавший это уведомление
    if action == "all":
        return _stop_all(db, wa_id)
    if alert.status in ("active", "pending"):
        alert.status = "stopped"
        alert.closed_at = _utcnow()
        db.commit()
    _safe(_text, wa_id, t(alert.lang, "wa.stopped_one", route=f"{alert.origin} → {alert.destination}"))


def _on_status(db: Session, st: dict) -> None:
    """Статус доставки. Если номера нет в WhatsApp (131026) — перестаём слать на него."""
    if st.get("status") != "failed":
        return
    codes = {e.get("code") for e in st.get("errors", [])}
    if codes & ERR_UNDELIVERABLE and st.get("recipient_id"):
        _disable_number(db, st["recipient_id"])
    else:
        log.warning("WhatsApp: доставка не удалась, коды ошибок %s", sorted(c for c in codes if c))


# ---------- настройка ----------

def _api(method: str, path: str, **kwargs) -> dict:
    resp = httpx.request(method, f"{GRAPH}/{settings.whatsapp_api_version}/{path}",
                         headers={"Authorization": f"Bearer {settings.whatsapp_token}"}, timeout=30, **kwargs)
    try:
        data = resp.json()
    except ValueError:
        data = {"raw": resp.text[:300]}
    if resp.status_code >= 400:
        raise WhatsAppError(f"{path}: HTTP {resp.status_code} {data.get('error', data)}")
    return data


def template_payload(lang: str) -> dict:
    tpl = TEMPLATES[lang]
    return {
        "name": settings.whatsapp_template,
        "language": META_LANG[lang],
        "category": "UTILITY",
        "components": [
            {"type": "BODY", "text": tpl["body"], "example": {"body_text": [EXAMPLE]}},
            {"type": "FOOTER", "text": tpl["footer"]},
            {"type": "BUTTONS", "buttons": [
                {"type": "URL", "text": tpl["view"], "url": settings.base_url.rstrip("/") + "/go/{{1}}", "example": ["Ab3dE6gH9jK2mN5pQ8sT1vW4xZ7"]},
                {"type": "QUICK_REPLY", "text": tpl["stop_one"]},
                {"type": "QUICK_REPLY", "text": tpl["stop_all"]},
            ]},
        ],
    }


def cli_check() -> None:
    info = _api("GET", f"{settings.whatsapp_phone_number_id}?fields=display_phone_number,verified_name,quality_rating,code_verification_status")
    print("Номер WhatsApp:", info)


def cli_templates() -> None:
    if not settings.whatsapp_business_account_id:
        sys.exit("Задайте WHATSAPP_BUSINESS_ACCOUNT_ID (ID аккаунта WhatsApp Business) в .env")
    for lang in TEMPLATES:
        try:
            res = _api("POST", f"{settings.whatsapp_business_account_id}/message_templates", json=template_payload(lang))
            print(f"{lang}: отправлен на согласование → {res.get('status')} / категория {res.get('category')}")
        except WhatsAppError as exc:
            print(f"{lang}: ошибка → {exc}")
    print("Статус шаблонов смотрите в Meta Business Suite → WhatsApp Manager → Message templates.")


if __name__ == "__main__":
    cmd = sys.argv[1:]
    if cmd == ["check"]:
        cli_check()
    elif cmd == ["templates"]:
        cli_templates()
    else:
        sys.exit("Использование: python -m app.whatsapp check | templates")