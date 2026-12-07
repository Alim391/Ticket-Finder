from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, timedelta

from app.models import Alert


@dataclass
class Offer:
    provider: str
    price_usd: float              # итоговая цена за всех пассажиров
    stops: int
    deeplink: str                 # ссылка на покупку
    depart_date: date | None = None
    return_date: date | None = None
    airline: str | None = None
    baggage: str | None = None    # "with" / "without", если провайдер знает; иначе None


@dataclass
class SearchWindow:
    dep_from: date
    dep_to: date
    ret_from: date | None   # None = в одну сторону
    ret_to: date | None


def search_window(alert: Alert, today: date | None = None) -> SearchWindow:
    """Диапазон дат вылета (и возврата) с учётом «±N дней»."""
    today = today or date.today()
    n = timedelta(days=alert.flex_days)
    dep_from = max(today, alert.depart_date - n)
    dep_to = alert.depart_date + n
    if alert.return_date is None:
        return SearchWindow(dep_from, dep_to, None, None)
    ret_from = max(dep_from, alert.return_date - n)
    return SearchWindow(dep_from, dep_to, ret_from, alert.return_date + n)


class PriceProvider(ABC):
    name: str

    @abstractmethod
    def search(self, alert: Alert) -> list[Offer]:
        """Вернуть список найденных вариантов для алерта."""
