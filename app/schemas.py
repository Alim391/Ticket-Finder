from datetime import date, datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


class CabinClass(str, Enum):
    economy = "economy"
    premium_economy = "premium_economy"
    business = "business"
    first = "first"


class AlertCreate(BaseModel):
    email: EmailStr
    origin: str = Field(min_length=3, max_length=3, description="IATA-код, например KUL")
    destination: str = Field(min_length=3, max_length=3, description="например IST")
    depart_date: date
    cabin_class: CabinClass = CabinClass.economy
    max_stops: int | None = Field(default=None, ge=0, le=2, description="None = любое, 0 = без пересадок")
    adults: int = Field(default=1, ge=1, le=9)
    children: int = Field(default=0, ge=0, le=8)
    infants: int = Field(default=0, ge=0, le=4)
    target_price_usd: float = Field(gt=0, le=50000)

    @field_validator("origin", "destination")
    @classmethod
    def upper_letters(cls, v: str) -> str:
        v = v.upper()
        if not v.isalpha():
            raise ValueError("код аэропорта должен состоять из 3 букв")
        return v

    @field_validator("depart_date")
    @classmethod
    def not_in_past(cls, v: date) -> date:
        if v < date.today():
            raise ValueError("дата вылета уже прошла")
        return v

    @model_validator(mode="after")
    def check_passengers(self):
        if self.origin == self.destination:
            raise ValueError("аэропорты вылета и прилёта совпадают")
        if self.adults + self.children > 9:
            raise ValueError("не больше 9 пассажиров (взрослые + дети)")
        if self.infants > self.adults:
            raise ValueError("младенцев не может быть больше, чем взрослых")
        if self.cabin_class != CabinClass.economy:
            raise ValueError("Пока поиск работает только для эконом-класса")
        return self


class AlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    origin: str
    destination: str
    depart_date: date
    cabin_class: str
    max_stops: int | None
    adults: int
    children: int
    infants: int
    target_price_usd: float
    status: str
    created_at: datetime