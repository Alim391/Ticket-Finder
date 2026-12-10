"""Как приложение работает «вживую»: проверки каждые 5 минут, цена меняется, письма уходят по выбранной частоте.

Время подменяется (фикстура clock), письма перехватываются (mailbox), цены задаёт заглушка (prices).
Запускается настоящая задача check_all_alerts — та же, что вызывает Celery beat.
"""
from decimal import Decimal

import pytest

from app import models, tasks
from app.config import settings

STEP_MIN = 5  # шаг проверок, как CHECK_INTERVAL_SECONDS=300


def run_check(clock, minutes=0):
    if minutes:
        clock.advance(minutes=minutes)
    return tasks.check_all_alerts()


def run_timeline(clock, prices, mailbox, timeline):
    """timeline: список цен на каждую проверку (через 5 минут). Возвращает минуты, когда ушли письма."""
    sent_at = []
    for i, price in enumerate(timeline):
        prices.price = price
        before = len(mailbox.sent)
        tasks.check_all_alerts()
        if len(mailbox.sent) > before:
            sent_at.append(i * STEP_MIN)
        clock.advance(minutes=STEP_MIN)
    return sent_at


# ---------------- режим «при каждом изменении цены» ----------------

def test_change_mode_without_gap_sends_on_every_change(make_alert, prices, mailbox, clock, monkeypatch):
    """MIN_EMAIL_GAP_MINUTES=0: письмо на КАЖДОЕ изменение цены и ни одного, если цена та же."""
    monkeypatch.setattr(settings, "min_email_gap_minutes", 0)
    make_alert(notify_freq="change", target_price_usd=300)
    sent = run_timeline(clock, prices, mailbox, [250, 260, 260, 240, 240, 299, 300])
    # 250 (первое), 260 (изменилась), 260 (та же → нет), 240, 240 (нет), 299, 300
    assert sent == [0, 5, 15, 25, 30]
    subjects = [m["Subject"] for m in mailbox.sent]
    assert subjects == ["Flight KUL → IST for $250", "Flight KUL → IST for $260", "Flight KUL → IST for $240",
                        "Flight KUL → IST for $299", "Flight KUL → IST for $300"]


def test_change_mode_default_gap_15_minutes(make_alert, prices, mailbox, clock):
    """С настройкой по умолчанию (15 мин) изменения чаще 15 минут НЕ теряются, а приходят позже одним письмом."""
    assert settings.min_email_gap_minutes == 15
    make_alert(notify_freq="change", target_price_usd=300)
    # цена меняется на каждой проверке
    sent = run_timeline(clock, prices, mailbox, [250, 260, 270, 280, 290, 280, 270])
    assert sent == [0, 15, 30]  # 0 мин: 250; 15 мин: 280 (последняя цена); 30 мин: 270
    assert [m["Subject"] for m in mailbox.sent] == [
        "Flight KUL → IST for $250", "Flight KUL → IST for $280", "Flight KUL → IST for $270"]


def test_change_mode_same_price_never_repeats(make_alert, prices, mailbox, clock):
    make_alert(notify_freq="change", target_price_usd=300)
    sent = run_timeline(clock, prices, mailbox, [250] * 50)  # ~4 часа одна и та же цена
    assert sent == [0]


def test_change_mode_price_back_to_last_value_inside_gap_no_email(make_alert, prices, mailbox, clock):
    """Цена скакнула и вернулась к цене из последнего письма до истечения 15 минут — повторять нечего."""
    make_alert(notify_freq="change", target_price_usd=300)
    sent = run_timeline(clock, prices, mailbox, [250, 260, 250, 250, 250, 250])
    assert sent == [0]


def test_change_mode_rise_above_target_then_back(make_alert, prices, mailbox, clock, monkeypatch):
    """Цена ушла выше цели и вернулась к той же сумме — это снова повод написать."""
    monkeypatch.setattr(settings, "min_email_gap_minutes", 0)
    make_alert(notify_freq="change", target_price_usd=300)
    sent = run_timeline(clock, prices, mailbox, [250, 350, 400, 250])
    assert sent == [0, 15]


@pytest.mark.parametrize("freq, expected", [("change", 1), ("1h", 24), ("3h", 8), ("24h", 1)])
def test_emails_per_day_with_constant_price(freq, expected, make_alert, prices, mailbox, clock):
    """Сутки проверок каждые 5 минут, цена ниже цели и не меняется."""
    make_alert(notify_freq=freq, target_price_usd=300)
    sent = run_timeline(clock, prices, mailbox, [200] * (24 * 60 // STEP_MIN))
    assert len(sent) == expected


@pytest.mark.parametrize("freq, minutes", [
    ("1h", [0, 60, 120, 180]),
    ("3h", [0, 180]),
])
def test_interval_modes_exact_times(freq, minutes, make_alert, prices, mailbox, clock):
    make_alert(notify_freq=freq, target_price_usd=300)
    sent = run_timeline(clock, prices, mailbox, [200] * (4 * 60 // STEP_MIN))
    assert sent == minutes


def test_24h_mode_next_day(make_alert, prices, mailbox, clock):
    make_alert(notify_freq="24h", target_price_usd=300)
    sent = run_timeline(clock, prices, mailbox, [200] * (25 * 60 // STEP_MIN))
    assert sent == [0, 24 * 60]


@pytest.mark.parametrize("freq", ["change", "1h", "3h", "24h"])
def test_no_emails_while_price_above_target(freq, make_alert, prices, mailbox, clock):
    make_alert(notify_freq=freq, target_price_usd=300)
    sent = run_timeline(clock, prices, mailbox, [301, 350, 300.01, 1000] * 10)
    assert sent == []


@pytest.mark.parametrize("freq", ["change", "1h", "3h", "24h"])
def test_no_data_does_not_email_and_keeps_state(freq, make_alert, prices, mailbox, clock, db):
    a = make_alert(notify_freq=freq, target_price_usd=300)
    run_timeline(clock, prices, mailbox, [250])
    run_timeline(clock, prices, mailbox, [None] * 5)   # провайдер ничего не нашёл
    db.refresh(a)
    assert len(mailbox.sent) == 1
    assert a.last_notified_price == Decimal("250.00")


def test_1h_mode_price_changes_do_not_speed_up(make_alert, prices, mailbox, clock):
    """В режиме «раз в час» изменения цены не дают лишних писем."""
    make_alert(notify_freq="1h", target_price_usd=300)
    sent = run_timeline(clock, prices, mailbox, [250, 240, 230, 220, 210, 200] * 4)  # 2 часа
    assert sent == [0, 60]


# ---------------- диапазоны цен ----------------

@pytest.mark.parametrize("price, should_email", [
    (1, True), (150, True), (299.99, True), (300, True),        # ниже или равно цели → письмо
    (300.01, False), (301, False), (450, False), (10000, False),  # выше цели → нет
])
def test_price_ranges_against_target_300(price, should_email, make_alert, prices, mailbox, clock):
    make_alert(notify_freq="24h", target_price_usd=300)
    prices.price = price
    run_check(clock)
    assert (len(mailbox.sent) == 1) is should_email


@pytest.mark.parametrize("target, price, should_email", [
    (50, 49, True), (50, 51, False),
    (1000, 999.5, True), (1000, 1000.5, False),
    (49999.99, 49999.99, True),
])
def test_price_ranges_various_targets(target, price, should_email, make_alert, prices, mailbox, clock):
    make_alert(notify_freq="24h", target_price_usd=target)
    prices.price = price
    run_check(clock)
    assert (len(mailbox.sent) == 1) is should_email


def test_several_alerts_independent(make_alert, prices, mailbox, clock):
    make_alert(email="a@example.com", target_price_usd=100)
    make_alert(email="b@example.com", target_price_usd=200)
    make_alert(email="c@example.com", target_price_usd=300)
    prices.price = 150
    assert run_check(clock) == 3
    assert sorted(m["To"] for m in mailbox.sent) == ["b@example.com", "c@example.com"]


# ---------------- надёжность ----------------

def test_smtp_failure_rolls_back_and_retries_next_check(make_alert, prices, mailbox, clock, db):
    a = make_alert(notify_freq="24h", target_price_usd=300)
    prices.price = 250
    mailbox.fail_times = 1
    run_check(clock)
    db.refresh(a)
    assert mailbox.sent == [] and a.last_notified_at is None
    run_check(clock, minutes=5)
    assert len(mailbox.sent) == 1


def test_notify_once_claim_prevents_duplicates(make_alert, prices, mailbox, clock, db):
    """Две проверки одновременно (одно и то же время) — письмо одно."""
    a = make_alert(notify_freq="1h", target_price_usd=300)
    prices.price = 250
    from app.checker import check_alert

    best, matched = check_alert(db, a)
    assert tasks._notify_once(db, a, best) is True
    assert tasks._notify_once(db, a, best) is False
    assert len(mailbox.sent) == 1


def test_stopped_alert_is_not_checked(make_alert, prices, mailbox, clock):
    make_alert(status="stopped")
    prices.price = 10
    assert run_check(clock) == 0
    assert prices.calls == 0 and mailbox.sent == []


def test_lock_prevents_parallel_runs(make_alert, prices, mailbox, clock, fake_redis):
    make_alert()
    prices.price = 10
    lock = fake_redis.lock("lock:check_all_alerts", timeout=60)
    assert lock.acquire(blocking=False)
    assert tasks.check_all_alerts() == 0
    lock.release()
    assert tasks.check_all_alerts() == 1


def test_provider_error_does_not_break_run(make_alert, prices, mailbox, clock):
    make_alert()
    prices.raise_error = True
    assert run_check(clock) == 1
    assert mailbox.sent == []


def test_purchased_alert_stops_emails(make_alert, prices, mailbox, clock, db):
    a = make_alert(notify_freq="1h")
    prices.price = 100
    run_check(clock)
    a.status = "purchased"
    db.commit()
    run_check(clock, minutes=120)
    assert len(mailbox.sent) == 1


def test_whatsapp_and_email_both_sent(make_alert, prices, mailbox, clock, monkeypatch):
    sent_wa = []
    monkeypatch.setattr(tasks.whatsapp, "send_alert", lambda alert, offer: sent_wa.append(offer.price_usd))
    make_alert(notify_whatsapp=True, whatsapp_to="60123456789")
    prices.price = 120
    run_check(clock)
    assert len(mailbox.sent) == 1 and sent_wa == [120.0]


def test_price_check_history_recorded(make_alert, prices, mailbox, clock, db):
    a = make_alert()
    prices.price = 250
    run_check(clock)
    run_check(clock, minutes=5)          # та же цена в течение 6 часов не дублируется
    prices.price = 260
    run_check(clock, minutes=5)
    rows = db.query(models.PriceCheck).filter_by(alert_id=a.id).all()
    assert [float(r.price_usd) for r in rows] == [250.0, 260.0]
