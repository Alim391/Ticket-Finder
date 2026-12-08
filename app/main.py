import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from functools import lru_cache
from html import escape
from pathlib import Path

import httpx
import redis
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app import models
from app.checker import check_alert
from app.config import settings
from app.database import get_db
from app.i18n import DEFAULT_LANG, LANGS, RTL_LANGS, t
from app.legal import pick_lang, render as render_legal
from app.migrate import ensure_schema
from app.schemas import AlertCreate, AlertOut

STATIC_DIR = Path(__file__).parent / "static"
PLACES_URL = "https://autocomplete.travelpayouts.com/places2"
# языки, для которых автокомплит Travelpayouts отдаёт названия; для остальных — английский
PLACES_LOCALES = {"en", "ru", "de", "es", "fr"}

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


@app.post("/alerts", response_model=AlertOut, status_code=201)
def create_alert(data: AlertCreate, request: Request, db: Session = Depends(get_db)):
    _rate_limit(request)

    if db.get(models.SuppressedEmail, data.email) is not None:
        raise HTTPException(status_code=409, detail="suppressed")

    active = db.scalar(
        select(func.count()).select_from(models.Alert).where(
            models.Alert.email == data.email, models.Alert.status == "active"
        )
    )
    if active >= settings.max_alerts_per_email:
        raise HTTPException(status_code=409, detail="too_many_alerts")

    values = data.model_dump(
        mode="json", exclude={"depart_date", "return_date", "consent", "email_confirmed"}
    )
    alert = models.Alert(
        **values,
        depart_date=data.depart_date,
        return_date=data.return_date,
        consent_at=datetime.now(timezone.utc),
    )
    db.add(alert)
    db.commit()
    db.refresh(alert)
    return alert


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

    if scope == "all":
        db.execute(
            update(models.Alert)
            .where(models.Alert.email == alert.email, models.Alert.status == "active")
            .values(status="stopped", closed_at=now)
        )
        db.execute(
            pg_insert(models.SuppressedEmail)
            .values(email=alert.email, created_at=now)
            .on_conflict_do_nothing()
        )
        title, text = t(lang, "page.d_all"), t(lang, "page.d_all_t")
    else:
        if alert.status == "active":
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
