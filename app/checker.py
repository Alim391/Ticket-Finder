import logging

from sqlalchemy.orm import Session

from app.models import Alert, PriceCheck
from app.providers import get_providers
from app.providers.base import Offer

log = logging.getLogger(__name__)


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

    return min(offers, key=lambda o: o.price_usd) if offers else None


def check_alert(db: Session, alert: Alert) -> tuple[Offer | None, bool]:
    """Проверить алерт. Возвращает (лучший вариант, достигнута ли целевая цена)."""
    best = find_best_offer(alert)
    if best is None:
        return None, False

    db.add(
        PriceCheck(
            alert_id=alert.id,
            provider=best.provider,
            price_usd=best.price_usd,
            stops=best.stops,
            deeplink=best.deeplink,
        )
    )
    db.commit()

    matched = best.price_usd <= float(alert.target_price_usd)
    return best, matched