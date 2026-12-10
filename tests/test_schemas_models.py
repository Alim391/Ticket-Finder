"""app/schemas.py, app/models.py, app/config.py, app/migrate.py, app/celery_app.py, app/database.py"""
from datetime import date, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import inspect, text

from app import models
from app.schemas import AlertCreate, AlertCreated, AlertOut
from conftest import future


def payload(**kw):
    d = dict(email=" User@Example.COM ", origin="kul", destination="ist", depart_date=future(10),
             target_price_usd=300, consent=True)
    d.update(kw)
    return d


def err_codes(exc: ValidationError) -> set[str]:
    return {str(e["msg"]).replace("Value error, ", "") for e in exc.errors()}


class TestAlertCreate:
    def test_normalization(self):
        a = AlertCreate(**payload())
        assert a.email == "user@example.com" and a.origin == "KUL" and a.destination == "IST"
        assert a.notify_freq == "24h" and a.cabin_class.value == "economy" and a.lang == "en"

    @pytest.mark.parametrize("kw, code", [
        (dict(origin="K1L"), "bad_iata"),
        (dict(origin="КУЛ"), "bad_iata"),
        (dict(depart_date=date.today() - timedelta(days=1)), "past_date"),
        (dict(destination="KUL"), "same_airports"),
        (dict(return_date=future(5)), "return_before_depart"),
        (dict(adults=5, children=5), "too_many_pax"),
        (dict(adults=1, infants=2), "infants_gt_adults"),
        (dict(cabin_class="premium_economy"), "comfort_unavailable"),
        (dict(notify_whatsapp=True), "need_phone"),
        (dict(notify_whatsapp=True, whatsapp_phone="+60 123"), "bad_phone"),
        (dict(notify_whatsapp=True, whatsapp_phone="1" * 16), "bad_phone"),
        (dict(consent=False), "need_consent"),
        (dict(notify_email=False), "need_channel"),
        (dict(email=None), "need_email"),
    ])
    def test_errors(self, kw, code):
        with pytest.raises(ValidationError) as e:
            AlertCreate(**payload(**kw))
        assert code in err_codes(e.value)

    @pytest.mark.parametrize("kw", [
        dict(target_price_usd=0), dict(target_price_usd=50001), dict(flex_days=31), dict(max_stops=3),
        dict(adults=0), dict(notify_freq="5m"), dict(lang="xx"), dict(baggage="maybe"), dict(email="not-an-email"),
    ])
    def test_field_limits(self, kw):
        with pytest.raises(ValidationError):
            AlertCreate(**payload(**kw))

    def test_today_is_allowed(self):
        assert AlertCreate(**payload(depart_date=date.today())).depart_date == date.today()

    def test_whatsapp_phone_cleaned(self):
        a = AlertCreate(**payload(notify_whatsapp=True, whatsapp_phone="+60 12-345 6789"))
        assert a.whatsapp_phone == "60123456789"

    def test_phone_dropped_when_whatsapp_off(self):
        assert AlertCreate(**payload(whatsapp_phone="60123456789")).whatsapp_phone is None

    def test_whatsapp_only_drops_email(self):
        a = AlertCreate(**payload(notify_email=False, notify_whatsapp=True, whatsapp_phone="+60123456789"))
        assert a.email is None

    def test_old_clients_extra_field_ignored(self):
        assert AlertCreate(**payload(email_confirmed=True)).notify_email is True

    def test_same_day_return_ok(self):
        assert AlertCreate(**payload(return_date=future(10))).return_date == future(10)


def test_alert_out_from_model(make_alert):
    a = make_alert()
    out = AlertOut.model_validate(a)
    assert out.id == a.id and out.status == "active" and out.notify_email is True
    assert out.email_verified is True and out.whatsapp_linked is False
    a.setup_token = "t" * 32
    assert AlertCreated.model_validate(a).whatsapp_link is None


def test_model_defaults(make_alert):
    a = make_alert()
    assert len(a.unsubscribe_token) >= 40
    assert a.created_at is not None and a.notify_whatsapp is False
    assert a.last_search_day == a.depart_date
    b = make_alert(flex_days=3)
    assert b.last_search_day == b.depart_date + timedelta(days=3)
    assert a.unsubscribe_token != b.unsubscribe_token


def test_config_defaults():
    from app.config import Settings

    s = Settings(_env_file=None)
    assert s.check_interval_seconds > 0 and s.min_email_gap_minutes >= 0
    assert s.whatsapp_template == "price_alert" and s.bookings_campaign_id == 100


def test_migrate_idempotent_and_columns(db):
    from app.database import engine
    from app.migrate import ensure_schema

    ensure_schema()
    ensure_schema()
    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("alerts")}
    for c in ("whatsapp_phone", "whatsapp_to", "whatsapp_token", "whatsapp_verified_at", "whatsapp_window_until",
              "purchased_at", "notify_freq", "notify_email", "lang", "flex_days", "baggage", "return_date"):
        assert c in cols
    assert {"link_clicks", "bookings", "price_checks", "suppressed_emails", "alerts"} <= set(insp.get_table_names())
    idx = {i["name"] for i in insp.get_indexes("alerts")}
    assert "ix_alerts_whatsapp_token" in idx and "ix_alerts_whatsapp_to" in idx


def test_whatsapp_token_unique(make_alert):
    from sqlalchemy.exc import IntegrityError

    make_alert(whatsapp_token="TF-AAAAAAAA")
    with pytest.raises(IntegrityError):
        make_alert(whatsapp_token="TF-AAAAAAAA")


def test_get_db_closes():
    from app.database import get_db

    gen = get_db()
    s = next(gen)
    assert s.execute(text("SELECT 1")).scalar() == 1
    with pytest.raises(StopIteration):
        next(gen)


def test_celery_schedule_points_to_registered_tasks():
    from app import tasks  # noqa: F401  (регистрирует задачи)
    from app.celery_app import celery_app

    names = {v["task"] for v in celery_app.conf.beat_schedule.values()}
    assert names == {"app.tasks.check_all_alerts", "app.tasks.cleanup_old_data", "app.tasks.sync_bookings"}
    assert names <= set(celery_app.tasks.keys())
    assert celery_app.conf.timezone == "UTC"
