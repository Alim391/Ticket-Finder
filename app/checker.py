import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Alert, PriceCheck
from app.providers import get_providers
from app.providers.base import Offer

log = logging.getLogger(__name__)

# Пишем в историю цен, только если цена/даты изменились или прошло достаточно времени
HISTORY_MIN_INTERVAL = timedelta(hours=6)


def find_best_offer(alert: Alert) -> Offer | None:
    offers: list[Offer] = []
    for provider in get_providers():
        try:
            offers.extend(provider.search(alert))
        except Exception:
            # падение одного провайдера не должно ломать остальные
            log.exception("Провайдер %s упал", provider.name)

    if alert.max_stops is not None:
        offers = [o for o in offers if o.stops <= alert.max_stops]

    # Если провайдер точно знает про багаж — уважаем выбор пользователя
    if alert.baggage != "any":
        offers = [o for o in offers if o.baggage in (None, alert.baggage)]

    return min(offers, key=lambda o: o.price_usd) if offers else None


def _record_history(db: Session, alert: Alert, best: Offer) -> None:
    last = db.scalar(
        select(PriceCheck).where(PriceCheck.alert_id == alert.id).order_by(PriceCheck.id.desc()).limit(1)
    )
    if last is not None:
        same = (
            round(float(last.price_usd), 2) == round(best.price_usd, 2)
            and last.depart_date == best.depart_date
            and last.return_date == best.return_date
        )
        fresh = datetime.now(timezone.utc) - last.checked_at < HISTORY_MIN_INTERVAL
        if same and fresh:
            return

    db.add(
        PriceCheck(
            alert_id=alert.id,
            provider=best.provider,
            price_usd=best.price_usd,
            stops=best.stops,
            deeplink=best.deeplink,
            depart_date=best.depart_date,
            return_date=best.return_date,
        )
    )
    db.commit()


def check_alert(db: Session, alert: Alert) -> tuple[Offer | None, bool]:
    """Проверить алерт. Возвращает (лучший вариант, достигнута ли целевая цена)."""
    best = find_best_offer(alert)
    if best is None:
        return None, False

    _record_history(db, alert, best)

    matched = best.price_usd <= float(alert.target_price_usd)
    return best, matched
