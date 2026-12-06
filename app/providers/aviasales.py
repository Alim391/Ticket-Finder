import logging

import httpx

from app.config import settings
from app.models import Alert
from app.providers.base import Offer, PriceProvider

log = logging.getLogger(__name__)

API_URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
SITE = "https://www.aviasales.com"


class AviasalesProvider(PriceProvider):
    """Кэш цен Aviasales (Travelpayouts Data API). Только эконом, в одну сторону."""

    name = "aviasales"

    def search(self, alert: Alert) -> list[Offer]:
        if alert.cabin_class != "economy":
            return []

        if alert.max_stops is None:
            direct_values = ["false"]
        elif alert.max_stops == 0:
            direct_values = ["true"]
        else:
            direct_values = ["false", "true"]  # API отдаёт один билет на дату

        passengers = alert.adults + alert.children
        offers: list[Offer] = []

        with httpx.Client(timeout=20) as client:
            for direct in direct_values:
                params = {
                    "origin": alert.origin,
                    "destination": alert.destination,
                    "departure_at": alert.depart_date.isoformat(),
                    "one_way": "true",
                    "direct": direct,
                    "sorting": "price",
                    "currency": "usd",
                    "limit": 30,
                    "page": 1,
                }
                if settings.aviasales_market:
                    params["market"] = settings.aviasales_market

                resp = client.get(
                    API_URL,
                    params=params,
                    headers={"X-Access-Token": settings.travelpayouts_token},
                )
                resp.raise_for_status()
                body = resp.json()

                if not body.get("success"):
                    raise RuntimeError(f"Aviasales error: {body.get('error')}")
                if str(body.get("currency", "usd")).lower() != "usd":
                    raise RuntimeError(f"Неожиданная валюта: {body.get('currency')}")

                for item in body.get("data", []):
                    link = SITE + item["link"]
                    if settings.travelpayouts_marker:
                        sep = "&" if "?" in link else "?"
                        link += f"{sep}marker={settings.travelpayouts_marker}"
                    offers.append(
                        Offer(
                            provider=self.name,
                            price_usd=round(float(item["price"]) * passengers, 2),
                            stops=int(item.get("transfers", 0)),
                            deeplink=link,
                        )
                    )

        log.info("Aviasales: %s→%s %s, найдено %d", alert.origin, alert.destination, alert.depart_date, len(offers))
        return offers