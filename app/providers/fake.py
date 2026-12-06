import random

from app.models import Alert
from app.providers.base import Offer, PriceProvider


class FakeProvider(PriceProvider):
    """Тестовый провайдер: случайные цены, чтобы отладить всю цепочку."""

    name = "fake"

    def search(self, alert: Alert) -> list[Offer]:
        passengers = alert.adults + alert.children
        offers = []
        for stops in (0, 1, 2):
            base = random.uniform(250, 700) - stops * 60  # с пересадками дешевле
            price = round(base * passengers, 2)
            offers.append(
                Offer(
                    provider=self.name,
                    price_usd=price,
                    stops=stops,
                    deeplink=f"https://example.com/buy?from={alert.origin}&to={alert.destination}",
                )
            )
        return offers