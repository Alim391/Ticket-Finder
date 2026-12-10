import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import redis
from sqlalchemy import and_, delete, or_, select, update

from app import verify, whatsapp
from app.celery_app import celery_app
from app.checker import check_alert
from app.config import settings
from app.database import SessionLocal
from app.mailer import send_alert_email
from app.models import Alert, LinkClick, PriceCheck, SuppressedEmail
from app.providers.base import Offer

log = logging.getLogger(__name__)

# Интервалы для режимов «раз в час / 3 часа / сутки»
FREQ_INTERVALS = {"1h": timedelta(hours=1), "3h": timedelta(hours=3), "24h": timedelta(hours=24)}

# Если процесс упадёт, блокировка сама снимется через это время
LOCK_TTL = max(900, settings.check_interval_seconds * 3)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _expire_old(db) -> None:
    """Закрываем алерты, у которых окно вылета в прошлом."""
    today = date.today()
    for alert in db.scalars(select(Alert).where(Alert.status == "active")):
        if alert.last_search_day < today:
            alert.status = "expired"
            alert.closed_at = _now()
    db.commit()


def _deliver(db, alert: Alert, best: Offer) -> int:
    """Отправить уведомление во все выбранные каналы. Возвращает число успешных отправок.

    Если не удалось ни одно (и была ошибка), пробрасываем её наверх: вызывающий код вернёт состояние
    и повторит на следующей проверке. Если часть каналов сработала — дублей не делаем.
    """
    sent, error = 0, None
    if verify.email_ok(alert):  # только подтверждённый кодом адрес
        try:
            send_alert_email(alert, best)
            sent += 1
        except Exception as exc:
            log.exception("Письмо по алерту %s не отправлено", alert.id)
            error = exc
    if alert.notify_whatsapp and alert.whatsapp_to:
        try:
            whatsapp.send_alert(alert, best)
            sent += 1
        except whatsapp.WhatsAppCapped as exc:
            log.info("WhatsApp: %s", exc)  # суточный лимит: не ошибка и не повод откатывать состояние
        except whatsapp.WhatsAppUndeliverable:
            # номера нет в WhatsApp: считаем это отпиской от канала
            alert.notify_whatsapp = False
            alert.whatsapp_to = None
            alert.whatsapp_window_until = None
            verify.close_if_no_channel(alert, _now())
            db.commit()
        except Exception as exc:
            log.exception("WhatsApp по алерту %s не отправлен", alert.id)
            error = exc
    if sent == 0 and error is not None:
        raise error
    return sent


def _due(freq: str, price: Decimal, now: datetime):
    """SQL-условие «пора отправить письмо» для выбранной пользователем частоты.

    Письма уходят только пока цена не выше целевой (это проверяет вызывающий код), и цена
    может как падать, так и расти — главное, что она остаётся не выше цели.
    """
    never = Alert.last_notified_at.is_(None)
    if freq == "change":
        # при каждом изменении цены, но не чаще, чем раз в min_email_gap_minutes
        gap = timedelta(minutes=settings.min_email_gap_minutes)
        changed = or_(Alert.last_notified_price.is_(None), Alert.last_notified_price != price)
        return or_(never, and_(changed, Alert.last_notified_at <= now - gap))
    interval = FREQ_INTERVALS.get(freq, FREQ_INTERVALS["24h"])
    # небольшой допуск, чтобы шаг проверок (5 минут) не растягивал интервал
    tolerance = timedelta(seconds=settings.check_interval_seconds // 2)
    return or_(never, Alert.last_notified_at <= now - interval + tolerance)


def _notify_once(db, alert: Alert, best: Offer) -> bool:
    """Отправить письмо не чаще, чем разрешает выбранная частота.

    Сначала атомарно «занимаем» право на отправку одним UPDATE: он сработает, только если алерт
    всё ещё активен и по частоте пора писать. Если параллельно пришла другая проверка или
    пользователь успел отписаться — UPDATE не затронет ни одной строки, и письма не будет.
    """
    price = Decimal(str(round(best.price_usd, 2)))
    now = _now()
    prev_price, prev_at = alert.last_notified_price, alert.last_notified_at

    claim = db.execute(
        update(Alert)
        .where(Alert.id == alert.id, Alert.status == "active", _due(alert.notify_freq, price, now))
        .values(last_notified_price=price, last_notified_at=now)
        .execution_options(synchronize_session=False)  # состояние обновим ниже через db.refresh
    )
    db.commit()
    if claim.rowcount != 1:
        return False

    db.refresh(alert)
    try:
        _deliver(db, alert, best)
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

        # адрес отказался от всех писем: письма отключаем; если других каналов нет — закрываем алерт
        if alert.email and alert.notify_email and db.get(SuppressedEmail, alert.email) is not None:
            alert.notify_email = False
            verify.close_if_no_channel(alert, _now())
            db.commit()
            if alert.status != "active":
                return

        best, matched = check_alert(db, alert)
        if best and matched:
            _notify_once(db, alert, best)
        elif best and alert.last_notified_price is not None:
            # Цена вышла выше цели: забываем прошлую цену, чтобы возвращение к цели в режиме
            # «при каждом изменении» снова привело к письму, даже если цена та же, что в прошлом письме.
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
    """Удаляем данные остановленных/истёкших оповещений через N дней (см. политику конфиденциальности)
    и неподтверждённые алерты через PENDING_TTL_HOURS."""
    cutoff = _now() - timedelta(days=settings.data_retention_days)
    with SessionLocal() as db:
        # так и не подтверждённые алерты (ни кода из письма, ни сообщения в WhatsApp)
        stale = select(Alert.id).where(
            Alert.status == "pending", Alert.created_at < _now() - timedelta(hours=settings.pending_ttl_hours)
        )
        db.execute(delete(PriceCheck).where(PriceCheck.alert_id.in_(stale)))
        db.execute(delete(Alert).where(Alert.id.in_(stale)))

        old_ids = select(Alert.id).where(
            Alert.status.in_(("stopped", "expired", "purchased")), Alert.closed_at < cutoff
        )
        db.execute(delete(PriceCheck).where(PriceCheck.alert_id.in_(old_ids)))
        db.execute(delete(Alert).where(Alert.id.in_(old_ids)))
        db.execute(delete(PriceCheck).where(PriceCheck.checked_at < cutoff))
        db.execute(delete(LinkClick).where(LinkClick.clicked_at < cutoff))
        db.commit()


@celery_app.task(name="app.tasks.sync_bookings")
def sync_bookings_task() -> int:
    """Раз в полчаса забираем бронирования из статистики Travelpayouts (см. bookings.py)."""
    from app import bookings

    if not settings.travelpayouts_token:
        return 0
    client = redis.Redis.from_url(settings.redis_url)
    lock = client.lock("lock:sync_bookings", timeout=600)
    if not lock.acquire(blocking=False):
        return 0
    try:
        with SessionLocal() as db:
            return bookings.sync(db)
    finally:
        try:
            lock.release()
        except redis.exceptions.LockError:
            pass
