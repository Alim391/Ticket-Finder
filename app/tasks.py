import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import redis
from sqlalchemy import and_, delete, or_, select, update

from app.celery_app import celery_app
from app.checker import check_alert
from app.config import settings
from app.database import SessionLocal
from app.mailer import send_alert_email
from app.models import Alert, PriceCheck, SuppressedEmail
from app.providers.base import Offer

log = logging.getLogger(__name__)

# Если процесс упадёт, блокировка сама снимется через это время
LOCK_TTL = max(900, settings.check_interval_seconds * 3)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _expire_old(db) -> None:
    """Закрываем алерты, у которых окно вылета полностью в прошлом."""
    today = date.today()
    for alert in db.scalars(select(Alert).where(Alert.status == "active")):
        if alert.last_search_day < today:
            alert.status = "expired"
            alert.closed_at = _now()
    db.commit()


def _notify_once(db, alert: Alert, best: Offer) -> bool:
    """Отправить письмо не более одного раза на данную цену.

    Сначала атомарно «занимаем» право на отправку одним UPDATE: он сработает, только если алерт
    всё ещё активен и цена упала ниже последней уведомлённой минимум на min_price_drop_usd.
    Если параллельно пришла другая проверка или пользователь успел отписаться — UPDATE не затронет
    ни одной строки, и письма не будет.
    """
    price = Decimal(str(round(best.price_usd, 2)))
    min_drop = Decimal(str(settings.min_price_drop_usd))
    prev_price, prev_at = alert.last_notified_price, alert.last_notified_at
    cooldown_edge = _now() - timedelta(hours=settings.renotify_cooldown_hours)

    claim = db.execute(
        update(Alert)
        .where(
            Alert.id == alert.id,
            Alert.status == "active",
            or_(
                # первое письмо, либо повторное после «перевооружения» (цена вылезала выше цели) — но не чаще кулдауна
                and_(
                    Alert.last_notified_price.is_(None),
                    or_(Alert.last_notified_at.is_(None), Alert.last_notified_at <= cooldown_edge),
                ),
                # цена упала ещё ниже последней, о которой мы писали
                Alert.last_notified_price >= price + min_drop,
            ),
        )
        .values(last_notified_price=price, last_notified_at=_now())
        .execution_options(synchronize_session=False)  # состояние обновим ниже через db.refresh
    )
    db.commit()
    if claim.rowcount != 1:
        return False

    db.refresh(alert)
    try:
        send_alert_email(alert, best)
    except Exception:
        # письмо не ушло: возвращаем прежнее состояние, чтобы попробовать на следующей проверке
        db.execute(
            update(Alert)
            .where(Alert.id == alert.id, Alert.last_notified_price == price)
            .values(last_notified_price=prev_price, last_notified_at=prev_at)
        )
        db.commit()
        raise
    return True


def _process(alert_id: int) -> None:
    with SessionLocal() as db:
        alert = db.get(Alert, alert_id)
        if alert is None or alert.status != "active":
            return

        # адрес отказался от всех писем — закрываем алерт и ничего не отправляем
        if db.get(SuppressedEmail, alert.email) is not None:
            alert.status = "stopped"
            alert.closed_at = _now()
            db.commit()
            return

        best, matched = check_alert(db, alert)
        if best and matched:
            _notify_once(db, alert, best)
        elif best and alert.last_notified_price is not None:
            # Цена снова выше цели: «перевооружаем» оповещение, чтобы следующее снижение до цели
            # снова привело к письму (раньше нужно было опуститься ниже прошлой уведомлённой цены).
            # Если данных нет вовсе (best is None), состояние не трогаем: пропуск кэша — не повод слать повторы.
            db.execute(update(Alert).where(Alert.id == alert.id).values(last_notified_price=None))
            db.commit()


@celery_app.task(name="app.tasks.check_all_alerts")
def check_all_alerts() -> int:
    # Одновременно может идти только одна проверка — иначе были дубли писем
    client = redis.Redis.from_url(settings.redis_url)
    lock = client.lock("lock:check_all_alerts", timeout=LOCK_TTL)
    if not lock.acquire(blocking=False):
        log.warning("Предыдущая проверка ещё идёт, пропускаю запуск")
        return 0

    try:
        with SessionLocal() as db:
            _expire_old(db)
            ids = list(db.scalars(select(Alert.id).where(Alert.status == "active")))

        # каждый алерт — в своей сессии, чтобы всегда видеть свежий статус (в т.ч. отписку)
        for alert_id in ids:
            try:
                _process(alert_id)
            except Exception:
                log.exception("Ошибка при проверке алерта %s", alert_id)
        return len(ids)
    finally:
        try:
            lock.release()
        except redis.exceptions.LockError:
            pass


@celery_app.task(name="app.tasks.cleanup_old_data")
def cleanup_old_data() -> None:
    """Удаляем данные остановленных/истёкших оповещений через N дней (см. политику конфиденциальности)."""
    cutoff = _now() - timedelta(days=settings.data_retention_days)
    with SessionLocal() as db:
        old_ids = select(Alert.id).where(
            Alert.status.in_(("stopped", "expired")), Alert.closed_at < cutoff
        )
        db.execute(delete(PriceCheck).where(PriceCheck.alert_id.in_(old_ids)))
        db.execute(delete(Alert).where(Alert.id.in_(old_ids)))
        db.execute(delete(PriceCheck).where(PriceCheck.checked_at < cutoff))
        db.commit()
