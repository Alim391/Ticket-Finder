"""app/providers/*, app/checker.py — окно дат, разбор ответов Aviasales/Kiwi, выбор лучшей цены."""
from datetime import date, timedelta
from types import SimpleNamespace

import httpx
import pytest

from app import checker
from app.config import settings
from app.providers import aviasales, get_providers, kiwi
from app.providers.base import Offer, search_window
from app.providers.fake import FakeProvider
from conftest import future


def A(**kw):
    d = dict(id=1, origin="KUL", destination="IST", depart_date=date(2027, 3, 10), return_date=None, flex_days=0,
             cabin_class="economy", max_stops=None, baggage="any", adults=1, children=0, infants=0,
             target_price_usd=300)
    d.update(kw)
    return SimpleNamespace(**d)


# ---------------- base.search_window ----------------

class TestSearchWindow:
    T = date(2027, 1, 1)

    def test_exact_one_way(self):
        w = search_window(A(), today=self.T)
        assert (w.dep_from, w.dep_to, w.ret_from, w.ret_to) == (date(2027, 3, 10), date(2027, 3, 10), None, None)

    def test_flex_round_trip(self):
        w = search_window(A(flex_days=3, return_date=date(2027, 3, 20)), today=self.T)
        assert (w.dep_from, w.dep_to) == (date(2027, 3, 7), date(2027, 3, 13))
        assert (w.ret_from, w.ret_to) == (date(2027, 3, 17), date(2027, 3, 23))

    def test_flex_never_before_today(self):
        w = search_window(A(depart_date=date(2027, 1, 3), flex_days=7), today=self.T)
        assert w.dep_from == self.T

    def test_return_not_before_departure(self):
        w = search_window(A(flex_days=5, return_date=date(2027, 3, 11)), today=date(2027, 3, 8))
        assert w.dep_from == date(2027, 3, 8) and w.ret_from == w.dep_from


# ---------------- провайдеры: выбор ----------------

def test_get_providers(monkeypatch):
    monkeypatch.setattr(settings, "travelpayouts_token", "")
    monkeypatch.setattr(settings, "kiwi_api_key", "")
    monkeypatch.setattr(settings, "debug", True)
    assert [p.name for p in get_providers()] == ["fake"]
    monkeypatch.setattr(settings, "debug", False)
    assert get_providers() == []
    monkeypatch.setattr(settings, "travelpayouts_token", "t")
    monkeypatch.setattr(settings, "kiwi_api_key", "k")
    assert [p.name for p in get_providers()] == ["aviasales", "kiwi"]


def test_fake_provider():
    offers = FakeProvider().search(A(depart_date=future(10), return_date=future(15), flex_days=2, adults=2))
    assert len(offers) == 3 and {o.stops for o in offers} == {0, 1, 2}
    assert all(o.price_usd > 0 and o.return_date >= o.depart_date for o in offers)


# ---------------- Aviasales ----------------

@pytest.fixture
def avia_api(monkeypatch):
    """Подменяем HTTP Travelpayouts: handler(request) -> dict ответа."""
    state = {"requests": [], "handler": None}

    def transport(request: httpx.Request):
        state["requests"].append(request)
        return httpx.Response(200, json=state["handler"](request))

    real_client = httpx.Client
    monkeypatch.setattr(aviasales.httpx, "Client",
                        lambda **kw: real_client(transport=httpx.MockTransport(transport), **kw))
    monkeypatch.setattr(settings, "travelpayouts_token", "TOKEN")
    monkeypatch.setattr(settings, "travelpayouts_marker", "817713")
    return state


def test_aviasales_economy_one_way(avia_api):
    avia_api["handler"] = lambda r: {"success": True, "currency": "usd", "data": [
        {"price": 100, "departure_at": "2027-03-10T08:00:00+08:00", "transfers": 1, "link": "/search/A?t=1", "airline": "MH"},
        {"price": 50, "departure_at": "2027-03-11T08:00:00+08:00", "transfers": 0, "link": "/search/B"},  # вне окна
    ]}
    offers = aviasales.AviasalesProvider().search(A(adults=2, children=1, infants=1))
    assert len(offers) == 1
    o = offers[0]
    assert o.price_usd == 300.0                                        # 100 × (2 взрослых + 1 ребёнок)
    assert o.stops == 1 and o.airline == "MH" and o.depart_date == date(2027, 3, 10)
    assert o.deeplink == "https://www.aviasales.com/search/A?t=1&marker=817713"
    p = dict(avia_api["requests"][0].url.params)
    assert p["departure_at"] == "2027-03-10" and p["one_way"] == "true" and p["direct"] == "false"
    assert avia_api["requests"][0].headers["X-Access-Token"] == "TOKEN"


def test_aviasales_round_trip_stops_and_window(avia_api):
    avia_api["handler"] = lambda r: {"success": True, "currency": "usd", "data": [
        {"price": 200, "departure_at": "2027-03-10", "return_at": "2027-03-20", "transfers": 0, "return_transfers": 2, "link": "/a"},
        {"price": 150, "departure_at": "2027-03-10", "return_at": "2027-03-25", "transfers": 0, "link": "/b"},  # возврат вне окна
    ]}
    offers = aviasales.AviasalesProvider().search(A(return_date=date(2027, 3, 20)))
    assert [(o.price_usd, o.stops, o.return_date) for o in offers] == [(200.0, 2, date(2027, 3, 20))]
    assert dict(avia_api["requests"][0].url.params)["one_way"] == "false"


@pytest.mark.parametrize("max_stops, directs", [(None, ["false"]), (0, ["true"]), (1, ["false", "true"])])
def test_aviasales_direct_param(avia_api, max_stops, directs):
    avia_api["handler"] = lambda r: {"success": True, "currency": "usd", "data": []}
    aviasales.AviasalesProvider().search(A(max_stops=max_stops))
    assert [dict(r.url.params)["direct"] for r in avia_api["requests"]] == directs


def test_aviasales_flex_uses_months_and_cap(avia_api, monkeypatch):
    avia_api["handler"] = lambda r: {"success": True, "currency": "usd", "data": []}
    monkeypatch.setattr(aviasales, "MAX_CALLS", 3)
    aviasales.AviasalesProvider().search(A(depart_date=date(2027, 3, 1), flex_days=30, return_date=date(2027, 4, 1)))
    assert len(avia_api["requests"]) == 3                          # 3 мес. × 3 мес. = 9 запросов, обрезано до 3
    assert dict(avia_api["requests"][0].url.params)["departure_at"] == "2027-01"


def test_aviasales_cache(avia_api):
    avia_api["handler"] = lambda r: {"success": True, "currency": "usd", "data": []}
    p = aviasales.AviasalesProvider()
    p.search(A())
    p.search(A())
    assert len(avia_api["requests"]) == 1


@pytest.mark.parametrize("body", [{"success": False, "error": "bad"}, {"success": True, "currency": "rub", "data": []}])
def test_aviasales_errors(avia_api, body):
    avia_api["handler"] = lambda r: body
    with pytest.raises(RuntimeError):
        aviasales.AviasalesProvider().search(A())


def test_aviasales_business_uses_latest(avia_api):
    avia_api["handler"] = lambda r: {"success": True, "currency": "usd", "data": [
        {"value": 900, "depart_date": "2027-03-10", "number_of_changes": 1, "trip_class": 1},
        {"value": 100, "depart_date": "2027-03-10", "number_of_changes": 0, "trip_class": 0},  # чужой класс
    ]}
    offers = aviasales.AviasalesProvider().search(A(cabin_class="business", adults=2, children=1, infants=1))
    assert len(offers) == 1 and offers[0].price_usd == 2700.0
    assert offers[0].deeplink == "https://www.aviasales.com/search/KUL1003IST211?trip_class=C&marker=817713"
    assert "prices/latest" in str(avia_api["requests"][0].url)


def test_aviasales_comfort_and_past_window(avia_api):
    avia_api["handler"] = lambda r: pytest.fail("не должно быть запросов")
    assert aviasales.AviasalesProvider().search(A(cabin_class="premium_economy")) == []
    assert aviasales.AviasalesProvider().search(A(depart_date=date(2020, 1, 1))) == []


def test_aviasales_helpers():
    assert aviasales._month_list(date(2026, 11, 20), date(2027, 2, 1)) == ["2026-11", "2026-12", "2027-01", "2027-02"]
    assert aviasales._to_date("2027-03-10T08:00:00Z") == date(2027, 3, 10) and aviasales._to_date(None) is None
    assert aviasales._in(date(2027, 1, 2), date(2027, 1, 1), date(2027, 1, 3)) and not aviasales._in(None, None, None)


def test_with_marker_empty(monkeypatch):
    monkeypatch.setattr(settings, "travelpayouts_marker", "")
    assert aviasales._with_marker("https://x/y") == "https://x/y"


# ---------------- Kiwi ----------------

def test_kiwi_parse(monkeypatch):
    calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(params)
        return httpx.Response(200, request=httpx.Request("GET", url), json={"data": [
            {"price": 321.456, "deep_link": "https://kiwi/x", "local_departure": "2027-03-10T10:00:00.000Z",
             "route": [{"return": 0}, {"return": 0}, {"return": 1, "local_departure": "2027-03-20T10:00:00.000Z"}]},
            {"price": None, "deep_link": "https://kiwi/y", "route": []},
        ]})

    monkeypatch.setattr(kiwi.httpx, "get", fake_get)
    offers = kiwi.KiwiProvider().search(A(return_date=date(2027, 3, 20), max_stops=1, cabin_class="business"))
    assert len(offers) == 1
    o = offers[0]
    assert (o.price_usd, o.stops, o.depart_date, o.return_date) == (321.46, 1, date(2027, 3, 10), date(2027, 3, 20))
    assert calls[0]["flight_type"] == "round" and calls[0]["selected_cabins"] == "C" and calls[0]["max_stopovers"] == 1
    assert kiwi.KiwiProvider().search(A(cabin_class="premium_economy")) == []


# ---------------- checker ----------------

class P:
    def __init__(self, name, offers=None, fail=False):
        self.name, self.offers, self.fail = name, offers or [], fail

    def search(self, alert):
        if self.fail:
            raise RuntimeError("x")
        return self.offers


def O(price, stops=0, baggage=None, provider="p"):
    return Offer(provider=provider, price_usd=price, stops=stops, deeplink="https://x", baggage=baggage)


def test_best_offer_min_across_providers_and_failures(monkeypatch):
    monkeypatch.setattr(checker, "get_providers",
                        lambda: [P("a", [O(300), O(250)]), P("b", fail=True), P("c", [O(260, provider="c")])])
    assert checker.find_best_offer(A()).price_usd == 250


@pytest.mark.parametrize("max_stops, expected", [(None, 100), (0, 300), (1, 200), (2, 100)])
def test_best_offer_max_stops(monkeypatch, max_stops, expected):
    monkeypatch.setattr(checker, "get_providers", lambda: [P("a", [O(100, 2), O(200, 1), O(300, 0)])])
    assert checker.find_best_offer(A(max_stops=max_stops)).price_usd == expected


@pytest.mark.parametrize("baggage, expected", [("any", 100), ("with", 200), ("without", 100)])
def test_best_offer_baggage(monkeypatch, baggage, expected):
    monkeypatch.setattr(checker, "get_providers",
                        lambda: [P("a", [O(100, baggage="without"), O(200, baggage="with"), O(300)])])
    assert checker.find_best_offer(A(baggage=baggage)).price_usd == expected


def test_best_offer_none(monkeypatch):
    monkeypatch.setattr(checker, "get_providers", lambda: [P("a", [O(100, 2)])])
    assert checker.find_best_offer(A(max_stops=0)) is None


@pytest.mark.parametrize("price, matched", [(299.99, True), (300, True), (300.01, False)])
def test_check_alert_boundaries(make_alert, db, monkeypatch, price, matched):
    a = make_alert(target_price_usd=300)
    monkeypatch.setattr(checker, "get_providers", lambda: [P("a", [O(price)])])
    best, m = checker.check_alert(db, a)
    assert best.price_usd == price and m is matched


def test_check_alert_no_offers(make_alert, db, monkeypatch):
    a = make_alert()
    monkeypatch.setattr(checker, "get_providers", lambda: [])
    assert checker.check_alert(db, a) == (None, False)
