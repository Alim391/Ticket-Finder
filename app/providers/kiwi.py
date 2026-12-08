"""Kiwi.com (Tequila API v2). ВЫКЛЮЧЕН, пока не задан KIWI_API_KEY.

ВНИМАНИЕ: код написан по публичной документации Tequila v2 и НЕ проверен на живом ключе
(доступ выдаётся Kiwi/Travelpayouts после одобрения). После получения ключа проверьте:
  1. что `price` — итог за всех пассажиров (так считает checker.py);
  2. имена полей ответа (route / local_departure / deep_link);
  3. при необходимости оберните deep_link партнёрской ссылкой Travelpayouts.
Пока ошибок нет, провайдер просто вернёт варианты; любая ошибка ловится в checker.find_best_offer
и не мешает остальным провайдерам.
"""
import logging

import httpx

from app.config import settings
from app.models import Alert
from app.providers.base import Offer, PriceProvider, search_window

log = logging.getLogger(__name__)

SEARCH_URL = "https://api.tequila.kiwi.com/v2/search"
CABIN = {"economy": "M", "premium_economy": "W", "business": "C", "first": "F"}


def _day(value) -> "date | None":
    from datetime import date

    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


class KiwiProvider(PriceProvider):
    name = "kiwi"

    def search(self, alert: Alert) -> list[Offer]:
        if alert.cabin_class == "premium_economy":
            return []
        w = search_window(alert)
        if w.dep_from > w.dep_to:
            return []

        round_trip = w.ret_from is not None
        params = {
            "fly_from": alert.origin,
            "fly_to": alert.destination,
            "date_from": w.dep_from.strftime("%d/%m/%Y"),
            "date_to": w.dep_to.strftime("%d/%m/%Y"),
            "flight_type": "round" if round_trip else "oneway",
            "adults": alert.adults,
            "children": alert.children,
            "infants": alert.infants,
            "selected_cabins": CABIN[alert.cabin_class],
            "curr": "USD",
            "sort": "price",
            "limit": 20,
        }
        if round_trip:
            params["return_from"] = w.ret_from.strftime("%d/%m/%Y")
            params["return_to"] = w.ret_to.strftime("%d/%m/%Y")
        if alert.max_stops is not None:
            params["max_stopovers"] = alert.max_stops

        resp = httpx.get(SEARCH_URL, params=params, headers={"apikey": settings.kiwi_api_key}, timeout=25)
        resp.raise_for_status()

        offers: list[Offer] = []
        for item in resp.json().get("data", []):
            route = item.get("route") or []
            outbound = [r for r in route if not r.get("return")]
            inbound = [r for r in route if r.get("return")]
            stops = max(len(outbound) - 1, len(inbound) - 1 if inbound else 0, 0)
            link = item.get("deep_link")
            if not link or item.get("price") is None:
                continue
            offers.append(
                Offer(
                    provider=self.name,
                    price_usd=round(float(item["price"]), 2),
                    stops=stops,
                    deeplink=link,
                    depart_date=_day(item.get("local_departure")),
                    return_date=_day(inbound[0].get("local_departure")) if inbound else None,
                )
            )
        log.info("Kiwi: %s→%s найдено %d", alert.origin, alert.destination, len(offers))
        return offers
