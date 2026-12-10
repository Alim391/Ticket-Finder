from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://tf:tf@localhost:5432/ticketfinder"
    redis_url: str = "redis://localhost:6379/0"

    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = False
    mail_from: str = "Ticket Finder <alerts@ticketfinder.local>"

    base_url: str = "http://127.0.0.1:8000"
    check_interval_seconds: int = 300  # раз в 5 минут

    # Безопасное значение по умолчанию: для локальной разработки задайте DEBUG=true в .env
    debug: bool = False

    # Режим «при каждом изменении цены»: между двумя письмами проходит не меньше стольких минут
    # (защита от потока писем, если цена прыгает при каждой проверке; изменение не теряется, письмо уйдёт позже)
    min_email_gap_minutes: int = 15
    # Защита от злоупотреблений
    max_alerts_per_email: int = 5
    max_creations_per_ip_per_hour: int = 10
    # Сколько дней хранить остановленные/истёкшие оповещения (как в политике конфиденциальности)
    data_retention_days: int = 30

    # Подтверждение почты кодом из письма
    email_code_ttl_minutes: int = 15          # сколько живёт код
    email_code_max_attempts: int = 5          # неверных вводов на один код
    email_code_resend_seconds: int = 60       # пауза между повторными отправками
    email_code_max_sends: int = 5             # писем с кодом на один алерт
    email_codes_per_hour: int = 5             # писем с кодом на один адрес в час (защита от спама чужим адресам)
    pending_ttl_hours: int = 48               # неподтверждённые алерты удаляются через столько часов

    travelpayouts_token: str = ""
    travelpayouts_marker: str = ""
    aviasales_market: str = ""   # пусто = Aviasales выберет сам

    # Синхронизация бронирований из статистики Travelpayouts (Aviasales = campaign 100)
    bookings_campaign_id: int = 100
    bookings_lookback_days: int = 45          # за сколько дней назад запрашивать действия при каждой синхронизации

    # Kiwi.com Tequila API. Пусто = провайдер выключен (ключ выдаёт Kiwi/Travelpayouts после одобрения)
    kiwi_api_key: str = ""

    # WhatsApp Business Platform (Cloud API). Пусто = канал выключен и скрыт в форме. См. WHATSAPP_SETUP.md
    whatsapp_token: str = ""                  # постоянный токен доступа (System User) из Meta
    whatsapp_phone_number_id: str = ""        # ID номера из WhatsApp Manager (не сам номер)
    whatsapp_business_account_id: str = ""    # ID аккаунта WhatsApp Business (WABA): нужен только для создания шаблонов
    whatsapp_business_number: str = ""        # номер бизнеса цифрами с кодом страны (для ссылки wa.me), например 60123456789
    whatsapp_app_secret: str = ""             # секрет приложения Meta: проверка подписи webhook
    whatsapp_verify_token: str = ""           # любая строка; её же вводите в настройках webhook в Meta
    whatsapp_api_version: str = "v23.0"       # версия Graph API; при необходимости обновите
    whatsapp_template: str = "price_alert"    # имя шаблона уведомления
    whatsapp_daily_cap: int = 6               # не больше стольких сообщений в сутки на один алерт (0 = без ограничения)

    # Партнёрские ссылки для блока «Полезно в поездке» в письмах. Пустая строка = не показывать.
    klook_url: str = "https://klook.tpx.gr/877lanX9"
    compensair_url: str = "https://compensair.tpx.gr/5zbmW4sI"


settings = Settings()
