import json
import logging
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from functools import lru_cache
from html import escape
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
import redis
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app import models, verify, whatsapp
from app.checker import check_alert
from app.config import settings
from app.database import get_db
from app.i18n import DEFAULT_LANG, LANGS, RTL_LANGS, t
from app.legal import pick_lang, render as render_legal
from app.migrate import ensure_schema
from app.mailer import send_code_email
from app.schemas import AlertCreate, AlertCreated, AlertOut, CodeIn, SetupStatus, TokenIn

STATIC_DIR = Path(__file__).parent / "static"
PLACES_URL = "https://autocomplete.travelpayouts.com/places2"
# языки, для которых автокомплит Travelpayouts отдаёт названия; для остальных — английский
PLACES_LOCALES = {"en", "ru", "de", "es", "fr"}

log = logging.getLogger(__name__)

_redis = redis.Redis.from_url(settings.redis_url, socket_timeout=1, socket_connect_timeout=1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_schema()
    yield


app = FastAPI(
    title="Ticket Finder",
    lifespan=lifespan,
    docs_url="/docs" if settings.debug else None,
    redoc_url=None,
    openapi_url="/openapi.json" if settings.debug else None,
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")


def _legal_page(doc: str, request: Request, lang: str | None) -> HTMLResponse:
    code = pick_lang(lang, request.headers.get("accept-language"))
    return HTMLResponse(render_legal(doc, code), headers={"Vary": "Accept-Language"})


@app.get("/privacy", include_in_schema=False)
def privacy(request: Request, lang: str | None = Query(default=None, max_length=8)):
    return _legal_page("privacy", request, lang)


@app.get("/terms", include_in_schema=False)
def terms(request: Request, lang: str | None = Query(default=None, max_length=8)):
    return _legal_page("terms", request, lang)


@app.get("/robots.txt", include_in_schema=False)
def robots():
    return FileResponse(
        STATIC_DIR / "robots.txt",
        media_type="text/plain"
    )


@app.get("/sitemap.xml", include_in_schema=False)
def sitemap():
    return FileResponse(
        STATIC_DIR / "sitemap.xml",
        media_type="application/xml"
    )


@app.get("/flight-price-alerts", include_in_schema=False)
def flight_price_alerts():
    return FileResponse(STATIC_DIR / "flight-price-alerts.html")


@lru_cache(maxsize=2048)
def _search_places(term: str, locale: str) -> list[dict]:
    resp = httpx.get(
        PLACES_URL,
        params=[
            ("term", term),
            ("locale", locale),
            ("types[]", "city"),
            ("types[]", "airport"),
        ],
        timeout=10,
    )
    resp.raise_for_status()
    result = []
    for p in resp.json()[:10]:
        code = p.get("code") or ""
        if p.get("type") not in ("city", "airport") or len(code) != 3:
            continue
        result.append(
            {
                "code": code,
                "type": p["type"],
                "name": p.get("name") or code,
                "city": p.get("city_name") or "",
                "country": p.get("country_name") or "",
            }
        )
    return result


@app.get("/api/places")
def places(q: str = Query(min_length=2, max_length=40), lang: str = Query(default=DEFAULT_LANG, max_length=5)):
    term = q.strip().lower()
    if re.search(r"[а-яё]", term):
        locale = "ru"
    else:
        locale = lang if lang in PLACES_LOCALES else "en"
    try:
        return _search_places(term, locale)
    except httpx.HTTPError:
        return []


def _client_ip(request: Request) -> str:
    # API наружу не опубликован, до него доходит только Caddy, который выставляет X-Forwarded-For
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() or (request.client.host if request.client else "unknown")


def _rate_limit(request: Request) -> None:
    key = f"rl:create:{_client_ip(request)}"
    try:
        count = _redis.incr(key)
        if count == 1:
            _redis.expire(key, 3600)
        if count > settings.max_creations_per_ip_per_hour:
            raise HTTPException(status_code=429, detail="rate_limited")
    except redis.RedisError:
        pass  # если Redis недоступен — не блокируем пользователей


@app.get("/api/channels")
def channels():
    """Какие каналы уведомлений включены на сервере (форма скрывает недоступные)."""
    return {"whatsapp": whatsapp.enabled()}


@app.get("/api/whatsapp/status/{code}")
def whatsapp_status(code: str, db: Session = Depends(get_db)):
    """Сайт опрашивает этот адрес после создания алерта, пока пользователь не отправит сообщение в WhatsApp."""
    alert = db.scalar(select(models.Alert).where(models.Alert.whatsapp_token == code))
    return {"linked": bool(alert and alert.whatsapp_verified_at)}


@app.get("/api/whatsapp/qr/{code}.svg", include_in_schema=False)
def whatsapp_qr(code: str, db: Session = Depends(get_db)):
    """QR-код ссылки wa.me, чтобы с компьютера можно было открыть WhatsApp на телефоне."""
    alert = db.scalar(select(models.Alert).where(models.Alert.whatsapp_token == code))
    svg = whatsapp.qr_svg(whatsapp.link(code, alert.lang)) if alert is not None and whatsapp.enabled() else None
    if svg is None:
        raise HTTPException(status_code=404, detail="not_found")
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/whatsapp/webhook", include_in_schema=False)
def whatsapp_verify(
    mode: str | None = Query(default=None, alias="hub.mode"),
    token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
):
    """Проверка адреса webhook при настройке в Meta."""
    if mode == "subscribe" and whatsapp.enabled() and token == settings.whatsapp_verify_token and challenge:
        return PlainTextResponse(challenge)
    raise HTTPException(status_code=403, detail="forbidden")


@app.post("/whatsapp/webhook", include_in_schema=False)
async def whatsapp_webhook(request: Request, db: Session = Depends(get_db)):
    raw = await request.body()
    if not whatsapp.enabled() or not whatsapp.verify_signature(raw, request.headers.get("x-hub-signature-256")):
        raise HTTPException(status_code=403, detail="forbidden")
    try:
        body = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="bad_json")
    await run_in_threadpool(whatsapp.handle_payload, db, body)  # ошибки внутри логируются; Meta всегда получает 200
    return {"ok": True}


MOBILE_RE = re.compile(r"android|iphone|ipad|ipod|mobile", re.IGNORECASE)


def _tag_marker(url: str, alert_id: int) -> str:
    """marker=817713 -> marker=817713.a<id>: Travelpayouts вернёт метку (sub_id) в статистике бронирований."""
    parts = urlsplit(url)
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    out, tagged = [], False
    for k, v in pairs:
        if k == "marker" and v and "." not in v:
            v, tagged = f"{v}.a{alert_id}", True
        out.append((k, v))
    return urlunsplit(parts._replace(query=urlencode(out))) if tagged else url


@app.get("/go/{token}", include_in_schema=False)
def go(token: str, request: Request, c: str | None = None, db: Session = Depends(get_db)):
    """Ссылка «купить» из писем и WhatsApp: считает переход и ведёт на последнее найденное предложение.

    Это обычный серверный редирект 302 со страницы нашего домена. Мы специально НЕ показываем промежуточную
    страницу с кнопкой: нажатие на кнопку — это «жест пользователя», по которому iOS/Android охотно открывают
    приложение Aviasales (universal link). Редирект без нажатия открывает сайт в браузере.
    """
    alert = db.scalar(select(models.Alert).where(models.Alert.unsubscribe_token == token))
    url = None
    if alert is not None:
        url = db.scalar(
            select(models.PriceCheck.deeplink).where(models.PriceCheck.alert_id == alert.id)
            .order_by(models.PriceCheck.id.desc()).limit(1)
        )
    if not url or not url.startswith(("https://", "http://")):
        return RedirectResponse("/", status_code=302)
    try:
        db.add(models.LinkClick(
            alert_id=alert.id, channel=c if c in ("e", "w") else None,
            is_mobile=bool(MOBILE_RE.search(request.headers.get("user-agent", ""))),
        ))
        db.commit()
    except Exception:  # статистика не должна ломать переход
        db.rollback()
    return RedirectResponse(
        _tag_marker(url, alert.id), status_code=302,
        headers={"X-Robots-Tag": "noindex", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"},
    )


def _limit_codes_per_email(email: str) -> None:
    """Не больше EMAIL_CODES_PER_HOUR писем с кодом на один адрес в час: сайт нельзя использовать, чтобы засыпать чужой ящик."""
    key = f"rl:code:{email}"
    try:
        count = _redis.incr(key)
        if count == 1:
            _redis.expire(key, 3600)
    except redis.RedisError:
        return
    if count > settings.email_codes_per_hour:
        raise HTTPException(status_code=429, detail="too_many_codes")


def _email_already_verified(db: Session, email: str) -> bool:
    """Адрес уже подтверждён кодом в другом трекинге и не отписан от всех писем — повторный код не нужен.

    Остановка одного поиска подтверждение не сбрасывает; отписка «от всех писем» сбрасывает (адрес попадает
    в suppressed_emails, а у его алертов снимается email_verified_at). Признак берётся из самих алертов,
    поэтому живёт не дольше их (см. срок хранения в политике конфиденциальности).
    """
    if db.get(models.SuppressedEmail, email) is not None:
        return False
    return db.scalar(
        select(func.count()).select_from(models.Alert).where(
            models.Alert.email == email,
            models.Alert.notify_email.is_(True),
            models.Alert.email_verified_at.is_not(None),
        )
    ) > 0


def _send_code(db: Session, alert: models.Alert) -> None:
    code = verify.issue_email_code(alert)
    db.commit()
    try:
        send_code_email(alert, code)
    except Exception:
        log.exception("Письмо с кодом для алерта %s не отправлено", alert.id)
        raise HTTPException(status_code=502, detail="email_send_failed")


def _created(alert: models.Alert, wa_code: str | None, code_sent: bool) -> AlertCreated:
    out = AlertCreated.model_validate(alert)
    out.email_code_sent = code_sent
    if wa_code:
        out.whatsapp_link = whatsapp.link(wa_code, alert.lang)
        out.whatsapp_code = wa_code
    return out


@app.post("/alerts", response_model=AlertCreated, status_code=201)
def create_alert(data: AlertCreate, request: Request, db: Session = Depends(get_db)):
    """Алерт создаётся в статусе pending. Поиск начинается после подтверждения хотя бы одного канала:
    почты — кодом из письма (/api/alerts/verify-email), WhatsApp — сообщением с кодом привязки.

    Если адрес уже подтверждён в другом трекинге и не отписан от всех писем, код не запрашивается.
    Отписавшийся от всех писем адрес снова начинает получать письма только после ввода кода:
    так подписаться может лишь владелец ящика, а не кто угодно, вписавший чужой адрес.
    """
    _rate_limit(request)

    if data.notify_whatsapp and not whatsapp.enabled():
        raise HTTPException(status_code=409, detail="wa_unavailable")

    if data.email:
        busy = db.scalar(
            select(func.count()).select_from(models.Alert).where(
                models.Alert.email == data.email, models.Alert.status.in_(("active", "pending"))
            )
        )
        if busy >= settings.max_alerts_per_email:
            raise HTTPException(status_code=409, detail="too_many_alerts")

    pre_verified = bool(data.notify_email and data.email and _email_already_verified(db, data.email))
    if data.notify_email and not pre_verified:
        _limit_codes_per_email(data.email)

    values = data.model_dump(mode="json", exclude={"depart_date", "return_date", "consent"})
    wa_code = whatsapp.new_code() if data.notify_whatsapp else None
    alert = models.Alert(
        **values,
        depart_date=data.depart_date,
        return_date=data.return_date,
        consent_at=datetime.now(timezone.utc),
        whatsapp_token=wa_code,
        setup_token=verify.new_setup_token(),
        status="pending",
        email_verified_at=datetime.now(timezone.utc) if pre_verified else None,
    )
    verify.activate(alert)          # почта уже подтверждена раньше → поиск стартует сразу
    db.add(alert)
    db.commit()
    db.refresh(alert)

    if data.notify_email and not pre_verified:
        try:
            _send_code(db, alert)
        except HTTPException:
            db.delete(alert)       # письмо не ушло — алерт без шанса на подтверждение не оставляем
            db.commit()
            raise
    return _created(alert, wa_code, data.notify_email and not pre_verified)


def _by_setup_token(db: Session, token: str) -> models.Alert:
    alert = db.scalar(select(models.Alert).where(models.Alert.setup_token == token))
    if alert is None or alert.status not in ("pending", "active"):
        raise HTTPException(status_code=404, detail="not_found")
    return alert


@app.post("/api/alerts/verify-email", response_model=SetupStatus)
def verify_email(data: CodeIn, db: Session = Depends(get_db)):
    alert = _by_setup_token(db, data.token)
    if not alert.notify_email or not alert.email:
        raise HTTPException(status_code=404, detail="not_found")
    if alert.email_verified_at is None:
        # попытку «занимаем» атомарно: параллельными запросами лимит не обойти
        claimed = db.execute(
            update(models.Alert)
            .where(models.Alert.id == alert.id, models.Alert.email_code_attempts < settings.email_code_max_attempts)
            .values(email_code_attempts=models.Alert.email_code_attempts + 1)
            .execution_options(synchronize_session=False)
        ).rowcount
        db.commit()
        db.refresh(alert)
        if not claimed:
            raise HTTPException(status_code=429, detail="too_many_attempts")
        if verify.code_expired(alert):
            raise HTTPException(status_code=400, detail="code_expired")
        if not verify.code_matches(alert, re.sub(r"\D", "", data.code)):
            if alert.email_code_attempts >= settings.email_code_max_attempts:
                raise HTTPException(status_code=429, detail="too_many_attempts")
            raise HTTPException(status_code=400, detail="bad_code")

        busy = db.scalar(
            select(func.count()).select_from(models.Alert).where(
                models.Alert.email == alert.email, models.Alert.status == "active", models.Alert.id != alert.id
            )
        )
        if alert.status == "pending" and busy >= settings.max_alerts_per_email:
            raise HTTPException(status_code=409, detail="too_many_alerts")

        alert.email_verified_at = datetime.now(timezone.utc)
        alert.email_code_hash = None
        # владелец ящика подтвердил, что хочет письма, — снимаем отписку «от всех писем»
        suppressed = db.get(models.SuppressedEmail, alert.email)
        if suppressed is not None:
            db.delete(suppressed)
        verify.activate(alert)
        db.commit()
    return SetupStatus(status=alert.status, email_verified=True, whatsapp_linked=alert.whatsapp_linked)


@app.post("/api/alerts/resend-code", response_model=SetupStatus)
def resend_code(data: TokenIn, db: Session = Depends(get_db)):
    alert = _by_setup_token(db, data.token)
    if not alert.notify_email or not alert.email:
        raise HTTPException(status_code=404, detail="not_found")
    if alert.email_verified_at is None:
        sent = alert.email_code_sent_at
        if sent is not None and sent.tzinfo is None:
            sent = sent.replace(tzinfo=timezone.utc)
        if sent and (datetime.now(timezone.utc) - sent).total_seconds() < settings.email_code_resend_seconds:
            raise HTTPException(status_code=429, detail="resend_too_soon")
        if (alert.email_code_sends or 0) >= settings.email_code_max_sends:
            raise HTTPException(status_code=429, detail="too_many_codes")
        _limit_codes_per_email(alert.email)
        _send_code(db, alert)
    return SetupStatus(status=alert.status, email_verified=alert.email_verified, whatsapp_linked=alert.whatsapp_linked)


@app.get("/api/alerts/status/{token}", response_model=SetupStatus)
def setup_status(token: str, db: Session = Depends(get_db)):
    alert = db.scalar(select(models.Alert).where(models.Alert.setup_token == token))
    if alert is None:
        raise HTTPException(status_code=404, detail="not_found")
    return SetupStatus(status=alert.status, email_verified=alert.email_verified, whatsapp_linked=alert.whatsapp_linked)


# ---------- отписка ----------

def _page(lang: str, title: str, body: str, status_code: int = 200) -> HTMLResponse:
    direction = "rtl" if lang in RTL_LANGS else "ltr"
    html = f"""<!DOCTYPE html>
<html lang="{lang}" dir="{direction}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{escape(title)} — Ticket Finder 24</title>
<link rel="icon" type="image/png" href="/static/logo.png">
<style>
:root{{--bg:#f4f6fb;--card:#fff;--text:#0f172a;--muted:#64748b;--line:#dbe2ee;--brand:#2563eb}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0b1020;--card:#141a2e;--text:#e8ecf5;--muted:#9aa6bf;--line:#26304a}}}}
body{{margin:0;background:var(--bg);color:var(--text);font-family:-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;line-height:1.55}}
main{{max-width:480px;margin:60px auto;padding:0 20px;text-align:center}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:20px;padding:30px 24px}}
img{{width:56px;height:56px;margin-bottom:8px}}
h1{{font-size:22px;margin:6px 0 10px}} p{{color:var(--muted);margin:0 0 18px}}
button,.btn{{display:block;width:100%;box-sizing:border-box;margin:10px 0 0;padding:14px;border-radius:14px;border:1px solid var(--line);font-size:15px;font-weight:700;cursor:pointer;text-decoration:none;font-family:inherit}}
.primary{{background:linear-gradient(135deg,#2563eb,#7c3aed);color:#fff;border:0}}
.secondary{{background:var(--card);color:var(--text)}}
a.home{{display:inline-block;margin-top:18px;color:var(--brand)}}
</style></head>
<body><main><div class="card"><img src="/static/logo.png" alt="">{body}</div></main></body></html>"""
    return HTMLResponse(html, status_code=status_code)


def _by_token(db: Session, token: str) -> models.Alert | None:
    return db.scalar(select(models.Alert).where(models.Alert.unsubscribe_token == token))


@app.get("/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe_page(token: str, db: Session = Depends(get_db)):
    """Страница с подтверждением. Сам GET ничего не меняет — чтобы почтовые сканеры не отписывали случайно."""
    alert = _by_token(db, token)
    if alert is None:
        return _page(DEFAULT_LANG, t(DEFAULT_LANG, "page.invalid"),
                     f"<h1>{escape(t(DEFAULT_LANG, 'page.invalid'))}</h1>"
                     f'<a class="home" href="/">{escape(t(DEFAULT_LANG, "page.home"))}</a>', 404)
    lang = alert.lang if alert.lang in LANGS else DEFAULT_LANG
    route = f"{alert.origin} → {alert.destination}"
    body = (
        f"<h1>{escape(t(lang, 'page.u_title'))}</h1>"
        f"<p>{escape(t(lang, 'page.u_text', route=route))}</p>"
        f'<form method="post" action="/unsubscribe/{escape(token)}?scope=one">'
        f'<button class="primary" type="submit">{escape(t(lang, "page.u_one"))}</button></form>'
        f'<form method="post" action="/unsubscribe/{escape(token)}?scope=all">'
        f'<button class="secondary" type="submit">{escape(t(lang, "page.u_all"))}</button></form>'
        f'<a class="home" href="/">{escape(t(lang, "page.home"))}</a>'
    )
    return _page(lang, t(lang, "page.u_title"), body)


@app.post("/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe(token: str, scope: str = Query(default="one"), db: Session = Depends(get_db)):
    """scope=one — остановить этот поиск; scope=all — отказаться от всех писем на этот адрес.

    Этот же URL используется для one-click отписки из почтовых клиентов (заголовок List-Unsubscribe-Post).
    """
    alert = _by_token(db, token)
    if alert is None:
        raise HTTPException(status_code=404, detail="invalid_link")
    lang = alert.lang if alert.lang in LANGS else DEFAULT_LANG
    now = datetime.now(timezone.utc)

    if scope == "all" and alert.email:
        # письма отключаем у всех алертов адреса; алерты с подтверждённым WhatsApp продолжают работать там
        for a in db.scalars(select(models.Alert).where(
            models.Alert.email == alert.email, models.Alert.status.in_(("active", "pending"))
        )):
            a.notify_email = False
            a.email_verified_at = None
            verify.close_if_no_channel(a, now)
        db.execute(
            pg_insert(models.SuppressedEmail)
            .values(email=alert.email, created_at=now)
            .on_conflict_do_nothing()
        )
        title, text = t(lang, "page.d_all"), t(lang, "page.d_all_t")
    else:
        if alert.status in ("active", "pending"):
            alert.status = "stopped"
            alert.closed_at = now
        title = t(lang, "page.d_one")
        text = t(lang, "page.d_one_t", route=f"{alert.origin} → {alert.destination}")
    db.commit()

    body = f"<h1>{escape(title)}</h1><p>{escape(text)}</p><a class=\"home\" href=\"/\">{escape(t(lang, 'page.home'))}</a>"
    return _page(lang, title, body)


# Отладочные эндпоинты: только локально (DEBUG=true)
if settings.debug:

    @app.get("/alerts", response_model=list[AlertOut])
    def list_alerts(db: Session = Depends(get_db)):
        return db.scalars(select(models.Alert).order_by(models.Alert.id.desc())).all()

    @app.post("/alerts/{alert_id}/check")
    def check_alert_now(alert_id: int, db: Session = Depends(get_db)):
        alert = db.get(models.Alert, alert_id)
        if alert is None:
            raise HTTPException(status_code=404, detail="Алерт не найден")
        best, matched = check_alert(db, alert)
        if best is None:
            return {"found": False}
        return {
            "found": True,
            "price_usd": best.price_usd,
            "stops": best.stops,
            "provider": best.provider,
            "deeplink": best.deeplink,
            "depart_date": best.depart_date,
            "return_date": best.return_date,
            "target_price_usd": float(alert.target_price_usd),
            "target_reached": matched,
        }