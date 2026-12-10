import secrets
from datetime import date, datetime, timezone

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _now():
    return datetime.now(timezone.utc)


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str | None] = mapped_column(String(255), index=True, nullable=True)  # None = только WhatsApp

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

    # Куда слать уведомления. Канал работает, только когда подтверждён:
    # почта — кодом из письма (email_verified_at), WhatsApp — входящим сообщением (whatsapp_to).
    notify_email: Mapped[bool] = mapped_column(Boolean, default=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    setup_token: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)  # браузер подтверждает им код
    email_code_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)           # sha256, сам код не храним
    email_code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    email_code_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    email_code_sends: Mapped[int] = mapped_column(Integer, default=0)
    email_code_attempts: Mapped[int] = mapped_column(Integer, default=0)
    notify_whatsapp: Mapped[bool] = mapped_column(Boolean, default=False)
    whatsapp_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)   # номер, который ввёл пользователь (цифры с кодом страны)
    whatsapp_to: Mapped[str | None] = mapped_column(String(20), nullable=True)      # номер, подтверждённый входящим сообщением (wa_id); на него шлём
    whatsapp_token: Mapped[str | None] = mapped_column(String(20), nullable=True)   # одноразовый код привязки TF-XXXXXXXX
    whatsapp_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    whatsapp_window_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # до какого времени открыто окно 24 ч

    lang: Mapped[str] = mapped_column(String(5), default="en")  # язык писем и страниц
    # pending (ждёт подтверждения канала) / active / stopped / expired / purchased (по алерту оформлено бронирование)
    status: Mapped[str] = mapped_column(String(20), default="active")
    last_notified_price: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    last_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    unsubscribe_token: Mapped[str] = mapped_column(
        String(64), unique=True, default=lambda: secrets.token_urlsafe(32)
    )
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purchased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # когда партнёр сообщил о бронировании
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None

    @property
    def whatsapp_linked(self) -> bool:
        return self.whatsapp_verified_at is not None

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


class LinkClick(Base):
    """Переход по ссылке «купить» из письма или WhatsApp (через /go/<токен>). Нужен для статистики."""

    __tablename__ = "link_clicks"

    id: Mapped[int] = mapped_column(primary_key=True)
    alert_id: Mapped[int | None] = mapped_column(ForeignKey("alerts.id", ondelete="SET NULL"), index=True, nullable=True)
    channel: Mapped[str | None] = mapped_column(String(1), nullable=True)   # e = письмо, w = WhatsApp
    is_mobile: Mapped[bool] = mapped_column(Boolean, default=False)
    clicked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Booking(Base):
    """Бронирование/покупка по партнёрской ссылке (данные Travelpayouts). Личных данных путешественника здесь нет."""

    __tablename__ = "bookings"

    id: Mapped[int] = mapped_column(primary_key=True)
    action_id: Mapped[str] = mapped_column(String(40), unique=True)          # например 100:14358982146
    campaign_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 100 = Aviasales
    alert_id: Mapped[int | None] = mapped_column(ForeignKey("alerts.id", ondelete="SET NULL"), index=True, nullable=True)
    sub_id: Mapped[str | None] = mapped_column(String(80), nullable=True)    # метка нашего алерта (marker.aXXX)
    state: Mapped[str] = mapped_column(String(20))                           # processing (забронировано) / paid (подтверждено) / cancelled
    price_usd: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    profit_usd: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    is_mobile_app: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # оформлено в приложении (тогда метка часто теряется)
    description: Mapped[str | None] = mapped_column(String(300), nullable=True)
    booked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
