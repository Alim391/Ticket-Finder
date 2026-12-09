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
    return_date: Mapped[date | None] = mapped_column(Date, nullable=True)  # None = в одну сторону
    flex_days: Mapped[int] = mapped_column(Integer, default=0)  # искать ±N дней вокруг дат
    cabin_class: Mapped[str] = mapped_column(String(20))  # economy / premium_economy / business / first
    max_stops: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None = любое, 0 = прямой
    baggage: Mapped[str] = mapped_column(String(10), default="any")  # any / with / without

    adults: Mapped[int] = mapped_column(Integer, default=1)
    children: Mapped[int] = mapped_column(Integer, default=0)  # 2-11 лет
    infants: Mapped[int] = mapped_column(Integer, default=0)   # до 2 лет

    target_price_usd: Mapped[float] = mapped_column(Numeric(10, 2))
    # как часто слать письма, пока цена не выше целевой: change / 1h / 3h / 24h
    notify_freq: Mapped[str] = mapped_column(String(10), default="24h")

    lang: Mapped[str] = mapped_column(String(5), default="en")  # язык писем и страниц
    status: Mapped[str] = mapped_column(String(20), default="active")  # active / stopped / expired
    last_notified_price: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    last_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    unsubscribe_token: Mapped[str] = mapped_column(
        String(64), unique=True, default=lambda: secrets.token_urlsafe(32)
    )
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    @property
    def last_search_day(self) -> date:
        """Последний день, в который ещё имеет смысл искать вылет."""
        from datetime import timedelta
        return self.depart_date + timedelta(days=self.flex_days)


class PriceCheck(Base):
    __tablename__ = "price_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("alerts.id"), index=True)
    provider: Mapped[str] = mapped_column(String(50))
    price_usd: Mapped[float] = mapped_column(Numeric(10, 2))
    stops: Mapped[int] = mapped_column(Integer)
    deeplink: Mapped[str] = mapped_column(String(1000))
    depart_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    return_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SuppressedEmail(Base):
    """Адреса, которые отказались от всех писем. Им ничего не отправляем."""

    __tablename__ = "suppressed_emails"

    email: Mapped[str] = mapped_column(String(255), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)