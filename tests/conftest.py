"""Общая настройка тестов Ticket Finder.

Нужен только Postgres (docker compose up -d db). Redis подменяется на fakeredis, SMTP и внешние API подменяются
заглушками, поэтому тесты не шлют настоящих писем и не ходят в интернет.

База для тестов отдельная: TEST_DATABASE_URL (по умолчанию ticketfinder_test). Рабочая база ticketfinder не трогается.
"""
import os
import pathlib
import sys
from datetime import date, datetime, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg://tf:tf@localhost:5432/ticketfinder_test")
if "test" not in TEST_DB.rsplit("/", 1)[-1]:
    raise RuntimeError("TEST_DATABASE_URL должна указывать на базу с 'test' в имени: тесты очищают все таблицы")

# Настройки задаются ДО импорта app.*: config.Settings читает окружение при импорте
os.environ.update({
    "DATABASE_URL": TEST_DB,
    "REDIS_URL": "redis://fake-redis:6379/0",
    "DEBUG": "true",
    "TRAVELPAYOUTS_TOKEN": "",
    "TRAVELPAYOUTS_MARKER": "817713",
    "AVIASALES_MARKET": "",
    "KIWI_API_KEY": "",
    "BASE_URL": "https://ticketfinder24.com",
    "SMTP_HOST": "localhost",
    "SMTP_PORT": "1025",
    "SMTP_USER": "",
    "SMTP_PASSWORD": "",
    "SMTP_STARTTLS": "false",
    "MAIL_FROM": "Ticket Finder <alerts@ticketfinder24.com>",
    "CHECK_INTERVAL_SECONDS": "300",
    "MIN_EMAIL_GAP_MINUTES": "15",
    "MAX_ALERTS_PER_EMAIL": "5",
    "MAX_CREATIONS_PER_IP_PER_HOUR": "10",
    "DATA_RETENTION_DAYS": "30",
    "WHATSAPP_TOKEN": "",
    "WHATSAPP_PHONE_NUMBER_ID": "",
    "WHATSAPP_BUSINESS_ACCOUNT_ID": "",
    "WHATSAPP_BUSINESS_NUMBER": "",
    "WHATSAPP_APP_SECRET": "",
    "WHATSAPP_VERIFY_TOKEN": "",
    "WHATSAPP_DAILY_CAP": "6",
})


def _create_test_db() -> None:
    import psycopg

    raw = TEST_DB.replace("postgresql+psycopg://", "postgresql://")
    base, name = raw.rsplit("/", 1)
    with psycopg.connect(base + "/postgres", autocommit=True) as conn:
        if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone() is None:
            conn.execute(f'CREATE DATABASE "{name}"')


_create_test_db()

# ---- Redis → fakeredis (общий «сервер» на все подключения) ----
import fakeredis  # noqa: E402
import redis  # noqa: E402

FAKE_REDIS_SERVER = fakeredis.FakeServer()


def _fake_from_url(url, **kwargs):
    return fakeredis.FakeRedis(server=FAKE_REDIS_SERVER)


redis.Redis.from_url = staticmethod(_fake_from_url)

import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import models  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import SessionLocal, engine  # noqa: E402
from app.migrate import ensure_schema  # noqa: E402
from app.providers.base import Offer, PriceProvider  # noqa: E402

TABLES = ("link_clicks", "bookings", "price_checks", "suppressed_emails", "alerts")


@pytest.fixture(scope="session", autouse=True)
def _schema():
    ensure_schema()
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean():
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
    fakeredis.FakeRedis(server=FAKE_REDIS_SERVER).flushall()
    from app.main import _search_places
    from app.providers import aviasales

    aviasales._cache.clear()
    _search_places.cache_clear()
    yield


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture
def fake_redis():
    return fakeredis.FakeRedis(server=FAKE_REDIS_SERVER)


def future(days: int = 30) -> date:
    return date.today() + timedelta(days=days)


@pytest.fixture
def make_alert(db):
    """Создать алерт напрямую в базе. Любое поле можно переопределить."""

    def _make(**kw) -> models.Alert:
        data = dict(
            email="user@example.com", origin="KUL", destination="IST", depart_date=future(30),
            cabin_class="economy", target_price_usd=300, notify_freq="24h", lang="en", status="active",
            adults=1, children=0, infants=0, flex_days=0, baggage="any",
            notify_email=True, email_verified_at=datetime.now(timezone.utc),   # почта уже подтверждена кодом
        )
        data.update(kw)
        alert = models.Alert(**data)
        db.add(alert)
        db.commit()
        db.refresh(alert)
        return alert

    return _make


# ---- почта: перехватываем smtplib.SMTP ----
class FakeSMTP:
    sent: list = []
    fail_times = 0          # сколько следующих отправок должны упасть
    log: list = []

    def __init__(self, host, port, timeout=None):
        FakeSMTP.log.append(("connect", host, port))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        FakeSMTP.log.append(("starttls",))

    def login(self, user, password):
        FakeSMTP.log.append(("login", user))

    def send_message(self, msg):
        if FakeSMTP.fail_times > 0:
            FakeSMTP.fail_times -= 1
            raise OSError("SMTP down")
        FakeSMTP.sent.append(msg)


@pytest.fixture
def mailbox(monkeypatch):
    import app.mailer

    FakeSMTP.sent = []
    FakeSMTP.log = []
    FakeSMTP.fail_times = 0
    monkeypatch.setattr(app.mailer.smtplib, "SMTP", FakeSMTP)
    return FakeSMTP


# ---- управляемый провайдер цен ----
class StubProvider(PriceProvider):
    name = "stub"

    def __init__(self):
        self.price: float | None = None     # None = данных нет
        self.stops = 0
        self.raise_error = False
        self.calls = 0

    def search(self, alert):
        self.calls += 1
        if self.raise_error:
            raise RuntimeError("provider down")
        if self.price is None:
            return []
        return [Offer(provider="aviasales", price_usd=float(self.price), stops=self.stops,
                      deeplink="https://www.aviasales.com/search/KUL1001IST1?marker=817713",
                      depart_date=alert.depart_date, return_date=alert.return_date)]


@pytest.fixture
def prices(monkeypatch):
    import app.checker

    stub = StubProvider()
    monkeypatch.setattr(app.checker, "get_providers", lambda: [stub])
    return stub


# ---- управляемые часы для задач ----
class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)

    def advance(self, **kw):
        self.now += timedelta(**kw)

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    import app.tasks

    c = Clock()
    monkeypatch.setattr(app.tasks, "_now", c)
    return c


@pytest.fixture
def wa_on(monkeypatch):
    """Включить WhatsApp-настройки (без реальных запросов в Meta)."""
    for k, v in {
        "whatsapp_token": "tok", "whatsapp_phone_number_id": "PNID", "whatsapp_business_number": "+60 12-345 6789",
        "whatsapp_app_secret": "secret", "whatsapp_verify_token": "verify-me", "whatsapp_business_account_id": "WABA",
    }.items():
        monkeypatch.setattr(settings, k, v)
    return settings


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c
