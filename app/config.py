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
    check_interval_seconds: int = 60

    debug: bool = True
    
    travelpayouts_token: str = ""
    travelpayouts_marker: str = ""
    aviasales_market: str = ""   # пусто = Aviasales выберет сам


settings = Settings()