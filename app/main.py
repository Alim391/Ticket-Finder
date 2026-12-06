from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.database import Base, engine, get_db
from app.schemas import AlertCreate, AlertOut


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)  # создаёт таблицы, если их нет
    yield


app = FastAPI(title="Ticket Finder", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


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