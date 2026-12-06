from app.config import settings
from app.providers.aviasales import AviasalesProvider
from app.providers.base import PriceProvider
from app.providers.fake import FakeProvider


def get_providers() -> list[PriceProvider]:
    providers: list[PriceProvider] = []
    if settings.travelpayouts_token:
        providers.append(AviasalesProvider())
    # фейковые цены только для локальной отладки, в продакшне их нет
    if not providers and settings.debug:
        providers.append(FakeProvider())
    return providers