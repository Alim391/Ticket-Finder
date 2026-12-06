import secrets
from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _now():
    return datetime.now(timezone.utc)


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), index=True)

    origin: Mapped[str] = mapped_column(String(3))        # IATA-код, напр. KUL
    destination: Mapped[str] = mapped_column(String(3))   # напр. IST
    depart_date: Mapped[date] = mapped_column(Date)
    cabin_class: Mapped[str] = mapped_column(String(20))  # economy / premium_economy / business / first
    max_stops: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None = любое, 0 = прямой

    adults: Mapped[int] = mapped_column(Integer, default=1)
    children: Mapped[int] = mapped_column(Integer, default=0)  # 2-11 лет
    infants: Mapped[int] = mapped_column(Integer, default=0)   # до 2 лет

    target_price_usd: Mapped[float] = mapped_column(Numeric(10, 2))

    status: Mapped[str] = mapped_column(String(20), default="active")  # active / triggered / stopped / expired
    last_notified_price: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    unsubscribe_token: Mapped[str] = mapped_column(
        String(64), unique=True, default=lambda: secrets.token_urlsafe(32)
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class PriceCheck(Base):
    __tablename__ = "price_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("alerts.id"), index=True)
    provider: Mapped[str] = mapped_column(String(50))
    price_usd: Mapped[float] = mapped_column(Numeric(10, 2))
    stops: Mapped[int] = mapped_column(Integer)
    deeplink: Mapped[str] = mapped_column(String(1000))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now) 