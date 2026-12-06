import re
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.checker import check_alert
from app.config import settings
from app.database import Base, engine, get_db
from app.schemas import AlertCreate, AlertOut

STATIC_DIR = Path(__file__).parent / "static"
PLACES_URL = "https://autocomplete.travelpayouts.com/places2"


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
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


@app.get("/privacy", include_in_schema=False)
def privacy():
    return FileResponse(STATIC_DIR / "privacy.html")


@app.get("/terms", include_in_schema=False)
def terms():
    return FileResponse(STATIC_DIR / "terms.html")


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
def places(q: str = Query(min_length=2, max_length=40)):
    term = q.strip().lower()
    locale = "ru" if re.search(r"[а-яё]", term) else "en"
    try:
        return _search_places(term, locale)
    except httpx.HTTPError:
        return []


@app.post("/alerts", response_model=AlertOut, status_code=201)
def create_alert(data: AlertCreate, db: Session = Depends(get_db)):
    alert = models.Alert(
        **data.model_dump(mode="json", exclude={"depart_date"}),
        depart_date=data.depart_date,
    )
    db.add(alert)
    db.commit()
    db.refresh(alert)
    return alert


@app.get("/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe(token: str, db: Session = Depends(get_db)):
    alert = db.scalar(select(models.Alert).where(models.Alert.unsubscribe_token == token))
    if alert is None:
        raise HTTPException(status_code=404, detail="Ссылка недействительна")
    alert.status = "stopped"
    db.commit()
    return f"""
    <html><head><meta charset="utf-8"><link rel="icon" href="/static/logo.svg"></head>
    <body style="font-family:sans-serif;text-align:center;margin-top:80px">
    <h2>Поиск остановлен</h2>
    <p>Мы больше не ищем билеты {alert.origin} → {alert.destination}.</p>
    <p><a href="/">На главную</a></p>
    </body></html>
    """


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
            "target_price_usd": float(alert.target_price_usd),
            "target_reached": matched,
        }