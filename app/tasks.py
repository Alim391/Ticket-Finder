import logging
from datetime import date

from sqlalchemy import select, update

from app.celery_app import celery_app
from app.checker import check_alert
from app.database import SessionLocal
from app.mailer import send_alert_email
from app.models import Alert

log = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.check_all_alerts")
def check_all_alerts() -> int:
    with SessionLocal() as db:
        # алерты с прошедшей датой вылета закрываем
        db.execute(
            update(Alert)
            .where(Alert.status == "active", Alert.depart_date < date.today())
            .values(status="expired")
        )
        db.commit()

        alerts = db.scalars(select(Alert).where(Alert.status == "active")).all()
        for alert in alerts:
            try:
                best, matched = check_alert(db, alert)
                if not (best and matched):
                    continue

                last = alert.last_notified_price
                # пишем снова только если цена ниже, чем в прошлом письме
                if last is None or best.price_usd < float(last):
                    send_alert_email(alert, best)
                    alert.last_notified_price = best.price_usd
                    db.commit()
            except Exception:
                db.rollback()
                log.exception("Ошибка при проверке алерта %s", alert.id)

        return len(alerts)