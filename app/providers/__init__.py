from app.providers.base import PriceProvider
from app.providers.fake import FakeProvider


def get_providers() -> list[PriceProvider]:
    # Позже сюда добавим AviasalesProvider и TripProvider
    return [FakeProvider()]