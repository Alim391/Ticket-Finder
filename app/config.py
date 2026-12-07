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

    # Защита от повторных писем: новое письмо только если цена упала минимум на столько
    min_price_drop_usd: float = 1.0
    # Защита от злоупотреблений
    max_alerts_per_email: int = 5
    max_creations_per_ip_per_hour: int = 10
    # Сколько дней хранить остановленные/истёкшие оповещения (как в политике конфиденциальности)
    data_retention_days: int = 30

    travelpayouts_token: str = ""
    travelpayouts_marker: str = ""
    aviasales_market: str = ""   # пусто = Aviasales выберет сам


settings = Settings()
