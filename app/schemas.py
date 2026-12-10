from datetime import date, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

Lang = Literal["en", "ru", "es", "de", "fr", "pt", "tr", "ar", "zh", "ms"]
Baggage = Literal["any", "with", "without"]
# change = при каждом изменении цены, 1h/3h/24h = не чаще, чем раз в час / 3 часа / сутки (пока цена не выше целевой)
NotifyFreq = Literal["change", "1h", "3h", "24h"]


class CabinClass(str, Enum):
    economy = "economy"
    premium_economy = "premium_economy"  # «Комфорт»
    business = "business"
    first = "first"


# Тексты ошибок валидации — это КОДЫ (err.<код> в переводах), сайт показывает их на нужном языке.
class AlertCreate(BaseModel):
    email: EmailStr | None = None   # нужен, если выбрана почта
    origin: str = Field(min_length=3, max_length=3, description="IATA-код, например KUL")
    destination: str = Field(min_length=3, max_length=3, description="например IST")
    depart_date: date
    return_date: date | None = Field(default=None, description="None = в одну сторону")
    flex_days: int = Field(default=0, ge=0, le=30, description="искать ±N дней вокруг дат")
    cabin_class: CabinClass = CabinClass.economy
    max_stops: int | None = Field(default=None, ge=0, le=2, description="None = любое, 0 = без пересадок")
    baggage: Baggage = "any"
    adults: int = Field(default=1, ge=1, le=9)
    children: int = Field(default=0, ge=0, le=8)
    infants: int = Field(default=0, ge=0, le=4)
    target_price_usd: float = Field(gt=0, le=50000)
    notify_freq: NotifyFreq = "24h"
    notify_email: bool = True       # слать письма (после подтверждения адреса кодом)
    notify_whatsapp: bool = False   # слать в WhatsApp (после подтверждения номера)
    whatsapp_phone: str | None = None  # номер с кодом страны; допускаются +, пробелы и дефисы
    lang: Lang = "en"
    consent: bool = False           # согласие с условиями и политикой

    @field_validator("whatsapp_phone")
    @classmethod
    def digits_only(cls, v: str | None) -> str | None:
        if v is None:
            return None
        digits = "".join(ch for ch in v if ch.isdigit())
        return digits or None

    @field_validator("email")
    @classmethod
    def lower_email(cls, v: str | None) -> str | None:
        return v.strip().lower() if v else None

    @field_validator("origin", "destination")
    @classmethod
    def upper_letters(cls, v: str) -> str:
        v = v.upper()
        if not (v.isascii() and v.isalpha()):
            raise ValueError("bad_iata")
        return v

    @field_validator("depart_date")
    @classmethod
    def not_in_past(cls, v: date) -> date:
        if v < date.today():
            raise ValueError("past_date")
        return v

    @model_validator(mode="after")
    def check_all(self):
        if self.origin == self.destination:
            raise ValueError("same_airports")
        if self.return_date is not None and self.return_date < self.depart_date:
            raise ValueError("return_before_depart")
        if self.adults + self.children > 9:
            raise ValueError("too_many_pax")
        if self.infants > self.adults:
            raise ValueError("infants_gt_adults")
        if self.cabin_class == CabinClass.premium_economy:
            raise ValueError("comfort_unavailable")
        if not self.notify_email and not self.notify_whatsapp:
            raise ValueError("need_channel")
        if self.notify_email and not self.email:
            raise ValueError("need_email")
        if not self.notify_email:
            self.email = None
        if self.notify_whatsapp:
            if not self.whatsapp_phone:
                raise ValueError("need_phone")
            if not (8 <= len(self.whatsapp_phone) <= 15):
                raise ValueError("bad_phone")
        else:
            self.whatsapp_phone = None
        if not self.consent:
            raise ValueError("need_consent")
        return self


class AlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str | None
    origin: str
    destination: str
    depart_date: date
    return_date: date | None
    flex_days: int
    cabin_class: str
    max_stops: int | None
    baggage: str
    adults: int
    children: int
    infants: int
    target_price_usd: float
    notify_freq: str
    notify_email: bool
    notify_whatsapp: bool
    email_verified: bool
    whatsapp_linked: bool
    lang: str
    status: str
    created_at: datetime


class AlertCreated(AlertOut):
    """Ответ на создание алерта. setup_token нужен сайту, чтобы подтвердить код из письма и спросить статус."""

    setup_token: str
    email_code_sent: bool = False
    whatsapp_link: str | None = None
    whatsapp_code: str | None = None  # по нему сайт спрашивает, привязан ли уже WhatsApp


class CodeIn(BaseModel):
    token: str = Field(min_length=10, max_length=64)
    code: str = Field(max_length=20)


class TokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=64)


class SetupStatus(BaseModel):
    status: str
    email_verified: bool
    whatsapp_linked: bool
