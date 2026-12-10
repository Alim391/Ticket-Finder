"""app/bookings.py"""
import httpx
import pytest

from app import bookings, models


@pytest.mark.parametrize("sub, expected", [
    ("817713.a123", 123), (".a7", 7), ("a42", 42), ("x_a5", 5), ("817713", None), ("a12b", None), (None, None), ("", None),
])
def test_alert_id_from_sub(sub, expected):
    assert bookings.alert_id_from_sub(sub) == expected


def test_rows_shapes():
    assert bookings._rows([{"a": 1}, 2]) == [{"a": 1}]
    assert bookings._rows({"actions": [{"a": 1}]}) == [{"a": 1}]
    assert bookings._rows({"data": "x"}) == [] and bookings._rows(None) == []


def test_parse_helpers():
    assert str(bookings._num("12.5")) == "12.5" and bookings._num("x") is None and bookings._num("") is None
    assert bookings._parse_dt("2026-12-01T10:00:00Z").tzinfo is not None
    assert bookings._parse_dt("2026-12-01").tzinfo is not None and bookings._parse_dt("bad") is None


def test_apply_row_marks_purchased(make_alert, db):
    a = make_alert()
    b = bookings.apply_row(db, {"action_id": "100:1", "sub_id": f"817713.a{a.id}", "action_state": "processing",
                                "price": "512.30", "profit": "7.1", "created_at": "2026-12-05T08:00:00Z"})
    db.refresh(a)
    assert b.alert_id == a.id and b.state == "processing" and float(b.price_usd) == 512.3
    assert a.status == "purchased" and a.purchased_at is not None and a.closed_at is not None


def test_apply_row_update_and_cancel(make_alert, db):
    a = make_alert()
    bookings.apply_row(db, {"action_id": "100:2", "sub_id": f"a{a.id}", "action_state": "cancelled"})
    db.refresh(a)
    assert a.status == "active"                                    # отмена не закрывает алерт
    bookings.apply_row(db, {"action_id": "100:2", "sub_id": f"a{a.id}", "action_state": "paid"})
    assert db.query(models.Booking).count() == 1 and db.query(models.Booking).one().state == "paid"


def test_apply_row_unknown_alert_and_stopped(make_alert, db):
    b = bookings.apply_row(db, {"id": "100:3", "subid": "a999999"})
    assert b.alert_id is None and b.state == "processing"
    s = make_alert(status="stopped")
    bookings.apply_row(db, {"action_id": "100:4", "sub_id": f"a{s.id}", "action_state": "paid"},
                       {"metadata": {"is_mobile_app": 1}})
    db.refresh(s)
    assert s.status == "stopped" and s.purchased_at is not None
    assert db.query(models.Booking).filter_by(action_id="100:4").one().is_mobile_app is True


def test_sync_paging_and_details(make_alert, db, monkeypatch):
    a = make_alert()
    monkeypatch.setattr(bookings, "PAGE", 2)
    seen = []

    def handler(req: httpx.Request):
        p = dict(req.url.params)
        seen.append((req.url.path, p.get("action_state"), p.get("offset")))
        if req.url.path.endswith("get_action_details"):
            return httpx.Response(200, json={"data": [{"sub_id": f"817713.a{a.id}", "metadata": {"is_mobile_app": False}}]})
        if p["action_state"] == "processing":
            rows = [{"action_id": "1"}, {"action_id": "2"}] if p["offset"] == "0" else [{"action_id": "3"}]
            return httpx.Response(200, json={"data": rows})
        return httpx.Response(200, json={"data": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert bookings.sync(db, client) == 3
    assert ("/finance/v2/get_user_actions_affecting_balance", "processing", "2") in seen
    assert db.query(models.Booking).count() == 3
    db.refresh(a)
    assert a.status == "purchased"


def test_sync_bad_row_skipped(db, monkeypatch):
    def handler(req):
        if "details" in req.url.path:
            return httpx.Response(500)
        if dict(req.url.params)["action_state"] == "paid":
            return httpx.Response(200, json=[{"action_id": "9", "sub_id": "a1"}, {"action_id": "10"}])
        return httpx.Response(200, json=[])

    monkeypatch.setattr(bookings, "apply_row",
                        lambda db, row, details=None: (_ for _ in ()).throw(ValueError()) if row["action_id"] == "9" else None)
    assert bookings.sync(db, httpx.Client(transport=httpx.MockTransport(handler))) == 1
