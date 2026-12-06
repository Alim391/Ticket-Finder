from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.models import Alert


@dataclass
class Offer:
    provider: str
    price_usd: float      # итоговая цена за всех пассажиров
    stops: int
    deeplink: str         # ссылка на покупку


class PriceProvider(ABC):
    name: str

    @abstractmethod
    def search(self, alert: Alert) -> list[Offer]:
        """Вернуть список найденных вариантов для алерта."""