import random
from datetime import timedelta

from app.models import Alert
from app.providers.base import Offer, PriceProvider, search_window

CLASS_FACTOR = {"economy": 1.0, "premium_economy": 1.6, "business": 3.0, "first": 5.0}


class FakeProvider(PriceProvider):
    """Тестовый провайдер: случайные цены, чтобы отладить всю цепочку."""

    name = "fake"

    def search(self, alert: Alert) -> list[Offer]:
        passengers = alert.adults + alert.children
        w = search_window(alert)
        factor = CLASS_FACTOR.get(alert.cabin_class, 1.0)
        offers = []
        for stops in (0, 1, 2):
            base = (random.uniform(250, 700) - stops * 60) * factor  # с пересадками дешевле
            span = (w.dep_to - w.dep_from).days
            dep = w.dep_from + timedelta(days=random.randint(0, max(span, 0)))
            ret = None
            if w.ret_from and w.ret_to:
                ret = max(dep, w.ret_from) + timedelta(days=random.randint(0, max((w.ret_to - w.ret_from).days, 0)))
                base *= 1.8
            offers.append(
                Offer(
                    provider=self.name,
                    price_usd=round(base * passengers, 2),
                    stops=stops,
                    deeplink=f"https://example.com/buy?from={alert.origin}&to={alert.destination}",
                    depart_date=dep,
                    return_date=ret,
                )
            )
        return offers
