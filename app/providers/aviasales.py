import itertools
import logging
import time
from datetime import date

import httpx

from app.config import settings
from app.models import Alert
from app.providers.base import Offer, PriceProvider, SearchWindow, search_window

log = logging.getLogger(__name__)

DATES_URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
LATEST_URL = "https://api.travelpayouts.com/v2/prices/latest"
SITE = "https://www.aviasales.com"

# Data API: 0 — эконом, 1 — бизнес, 2 — первый. «Комфорта» в Data API нет.
LATEST_CLASS = {"business": 1, "first": 2}
# Буква класса в ссылке на поиск Aviasales (Y/W/C/F) — проверьте на реальной ссылке
LINK_CLASS = {"business": "C", "first": "F"}

MAX_CALLS = 20
CACHE_TTL = 240  # секунд; одинаковые запросы разных пользователей и повторы не бьют по API
_cache: dict[tuple, tuple[float, list]] = {}


def _month_list(start: date, end: date) -> list[str]:
    months, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        months.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return months


def _to_date(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _in(d: date | None, lo: date | None, hi: date | None) -> bool:
    return d is not None and lo is not None and hi is not None and lo <= d <= hi


def _get(client: httpx.Client, url: str, params: dict) -> list[dict]:
    key = (url, tuple(sorted(params.items())))
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]

    resp = client.get(url, params=params, headers={"X-Access-Token": settings.travelpayouts_token})
    resp.raise_for_status()
    body = resp.json()
    if not body.get("success"):
        raise RuntimeError(f"Aviasales error: {body.get('error')}")
    if str(body.get("currency", "usd")).lower() != "usd":
        raise RuntimeError(f"Неожиданная валюта: {body.get('currency')}")
    data = body.get("data", [])
    _cache[key] = (time.time(), data)
    if len(_cache) > 500:  # простая защита от разрастания
        _cache.pop(next(iter(_cache)))
    return data


def _with_marker(link: str) -> str:
    if settings.travelpayouts_marker:
        link += ("&" if "?" in link else "?") + f"marker={settings.travelpayouts_marker}"
    return link


def _search_link(alert: Alert, dep: date, ret: date | None) -> str:
    """Ссылка на поиск Aviasales для вариантов из v2/prices/latest (там готовой ссылки нет)."""
    link = f"{SITE}/search/{alert.origin}{dep:%d%m}{alert.destination}"
    if ret:
        link += f"{ret:%d%m}"
    pax = str(alert.adults)
    if alert.children or alert.infants:
        pax += f"{alert.children}{alert.infants}"
    link += pax
    if alert.cabin_class in LINK_CLASS:
        link += f"?trip_class={LINK_CLASS[alert.cabin_class]}"
    return _with_marker(link)


class AviasalesProvider(PriceProvider):
    """Кэш цен Aviasales (Travelpayouts Data API).

    Эконом — v3/prices_for_dates (есть готовая ссылка на покупку).
    Бизнес/первый — v2/prices/latest с trip_class.
    Комфорт Data API не поддерживает, багаж в данных отсутствует.
    """

    name = "aviasales"

    def search(self, alert: Alert) -> list[Offer]:
        if alert.cabin_class == "premium_economy":
            return []
        w = search_window(alert)
        if w.dep_from > w.dep_to:
            return []

        with httpx.Client(timeout=20) as client:
            if alert.cabin_class == "economy":
                offers = self._search_economy(client, alert, w)
            else:
                offers = self._search_latest(client, alert, w)

        log.info(
            "Aviasales: %s→%s %s..%s, класс %s, найдено %d",
            alert.origin, alert.destination, w.dep_from, w.dep_to, alert.cabin_class, len(offers),
        )
        return offers

    # ---------- эконом ----------
    def _search_economy(self, client, alert: Alert, w: SearchWindow) -> list[Offer]:
        if alert.max_stops is None:
            direct_values = ["false"]
        elif alert.max_stops == 0:
            direct_values = ["true"]
        else:
            direct_values = ["false", "true"]  # API отдаёт один билет на дату

        exact = alert.flex_days == 0
        dep_values = [w.dep_from.isoformat()] if exact else _month_list(w.dep_from, w.dep_to)
        round_trip = w.ret_from is not None
        if round_trip:
            ret_values = [w.ret_from.isoformat()] if exact else _month_list(w.ret_from, w.ret_to)
        else:
            ret_values = [None]

        combos = list(itertools.product(direct_values, dep_values, ret_values))
        if len(combos) > MAX_CALLS:
            log.warning(
                "Aviasales: %s→%s, %d запросов вместо %d (лимит MAX_CALLS), часть дат не проверена",
                alert.origin, alert.destination, MAX_CALLS, len(combos),
            )
            combos = combos[:MAX_CALLS]

        passengers = alert.adults + alert.children
        offers: list[Offer] = []
        for direct, dep_at, ret_at in combos:
            params = {
                "origin": alert.origin,
                "destination": alert.destination,
                "departure_at": dep_at,
                "one_way": "false" if round_trip else "true",
                "direct": direct,
                "sorting": "price",
                "currency": "usd",
                "limit": 30 if exact else 1000,
                "page": 1,
            }
            if ret_at:
                params["return_at"] = ret_at
            if settings.aviasales_market:
                params["market"] = settings.aviasales_market

            for item in _get(client, DATES_URL, params):
                dep, ret = _to_date(item.get("departure_at")), _to_date(item.get("return_at"))
                if not _in(dep, w.dep_from, w.dep_to):
                    continue
                if round_trip and (not _in(ret, w.ret_from, w.ret_to) or ret < dep):
                    continue
                stops = int(item.get("transfers", 0))
                if round_trip:
                    stops = max(stops, int(item.get("return_transfers", 0)))
                offers.append(
                    Offer(
                        provider=self.name,
                        price_usd=round(float(item["price"]) * passengers, 2),
                        stops=stops,
                        deeplink=_with_marker(SITE + item["link"]),
                        depart_date=dep,
                        return_date=ret if round_trip else None,
                        airline=item.get("airline"),
                    )
                )
        return offers

    # ---------- бизнес / первый ----------
    def _search_latest(self, client, alert: Alert, w: SearchWindow) -> list[Offer]:
        code = LATEST_CLASS[alert.cabin_class]
        round_trip = w.ret_from is not None
        passengers = alert.adults + alert.children
        offers: list[Offer] = []

        for month in _month_list(w.dep_from, w.dep_to)[:MAX_CALLS]:
            params = {
                "origin": alert.origin,
                "destination": alert.destination,
                "currency": "usd",
                "period_type": "month",
                "beginning_of_period": f"{month}-01",
                "one_way": "false" if round_trip else "true",
                "trip_class": code,
                "show_to_affiliates": "false",
                "sorting": "price",
                "limit": 1000,
                "page": 1,
            }
            for item in _get(client, LATEST_URL, params):
                if int(item.get("trip_class", code)) != code:
                    continue
                dep, ret = _to_date(item.get("depart_date")), _to_date(item.get("return_date"))
                if not _in(dep, w.dep_from, w.dep_to):
                    continue
                if round_trip and (not _in(ret, w.ret_from, w.ret_to) or ret < dep):
                    continue
                offers.append(
                    Offer(
                        provider=self.name,
                        price_usd=round(float(item["value"]) * passengers, 2),
                        stops=int(item.get("number_of_changes", 0)),
                        deeplink=_search_link(alert, dep, ret if round_trip else None),
                        depart_date=dep,
                        return_date=ret if round_trip else None,
                    )
                )
        return offers
