"""Сквозной тест с настоящей почтой: письмо уходит по SMTP в Mailpit и читается через его API.

Запускается, только если Mailpit поднят:  docker compose up -d mailpit
(SMTP localhost:1025, веб-интерфейс http://localhost:8025 — там письмо можно посмотреть глазами).
"""
import socket

import httpx
import pytest

from app import tasks
from app.config import settings


def _mailpit_up() -> bool:
    try:
        socket.create_connection(("localhost", 1025), timeout=0.5).close()
        return httpx.get("http://localhost:8025/api/v1/info", timeout=1).status_code == 200
    except OSError:
        return False
    except httpx.HTTPError:
        return False


pytestmark = pytest.mark.skipif(not _mailpit_up(), reason="Mailpit не запущен (docker compose up -d mailpit)")


def test_real_email_via_mailpit(make_alert, prices, clock, monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "localhost")
    monkeypatch.setattr(settings, "smtp_port", 1025)
    monkeypatch.setattr(settings, "min_email_gap_minutes", 0)
    httpx.delete("http://localhost:8025/api/v1/messages")

    make_alert(email="e2e@example.com", notify_freq="change", target_price_usd=300, lang="ru")
    for price in (250, 240, 240, 230):
        prices.price = price
        tasks.check_all_alerts()
        clock.advance(minutes=5)

    msgs = httpx.get("http://localhost:8025/api/v1/messages").json()["messages"]
    subjects = sorted(m["Subject"] for m in msgs)
    assert subjects == sorted(["Билет KUL → IST за $250", "Билет KUL → IST за $240", "Билет KUL → IST за $230"])
