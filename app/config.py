from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://tf:tf@localhost:5432/ticketfinder"


settings = Settings()