from contextlib import asynccontextmanager

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.database import Base, engine, get_db
from app.schemas import AlertCreate, AlertOut

from fastapi import Depends, FastAPI, HTTPException
from app.checker import check_alert
from pathlib import Path
from fastapi.responses import FileResponse, HTMLResponse


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)  # создаёт таблицы, если их нет
    yield


app = FastAPI(title="Ticket Finder", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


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


@app.get("/alerts", response_model=list[AlertOut])
def list_alerts(db: Session = Depends(get_db)):
    # временный эндпоинт для отладки, позже уберём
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

@app.get("/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe(token: str, db: Session = Depends(get_db)):
    alert = db.scalar(select(models.Alert).where(models.Alert.unsubscribe_token == token))
    if alert is None:
        raise HTTPException(status_code=404, detail="Ссылка недействительна")
    alert.status = "stopped"
    db.commit()
    return f"""
    <html><body style="font-family:sans-serif;text-align:center;margin-top:80px">
    <h2>Поиск остановлен</h2>
    <p>Мы больше не ищем билеты {alert.origin} → {alert.destination}.</p>
    </body></html>
    """