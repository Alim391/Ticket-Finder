"""Лёгкие миграции без Alembic: создаём недостающие таблицы и добавляем новые колонки.

Идемпотентно и безопасно вызывать из нескольких процессов (api, worker): всё выполняется
под advisory-lock Postgres.
"""
import logging

from sqlalchemy import text

from app.database import Base, engine

log = logging.getLogger(__name__)

STATEMENTS = [
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS return_date DATE",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS flex_days INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS baggage VARCHAR(10) NOT NULL DEFAULT 'any'",
    # старые оповещения были на русском
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS lang VARCHAR(5) NOT NULL DEFAULT 'ru'",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS last_notified_at TIMESTAMPTZ",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS consent_at TIMESTAMPTZ",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS closed_at TIMESTAMPTZ",
    "ALTER TABLE price_checks ADD COLUMN IF NOT EXISTS depart_date DATE",
    "ALTER TABLE price_checks ADD COLUMN IF NOT EXISTS return_date DATE",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS notify_freq VARCHAR(10) NOT NULL DEFAULT '24h'",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS notify_email BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS notify_whatsapp BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS whatsapp_phone VARCHAR(20)",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS whatsapp_to VARCHAR(20)",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS purchased_at TIMESTAMPTZ",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS whatsapp_token VARCHAR(20)",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS whatsapp_verified_at TIMESTAMPTZ",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS whatsapp_window_until TIMESTAMPTZ",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_alerts_whatsapp_token ON alerts (whatsapp_token) WHERE whatsapp_token IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS ix_alerts_whatsapp_to ON alerts (whatsapp_to) WHERE whatsapp_to IS NOT NULL",
    # Подтверждение почты кодом. Почта стала необязательной (можно выбрать только WhatsApp).
    "ALTER TABLE alerts ALTER COLUMN email DROP NOT NULL",
    # Колонка появляется один раз; в тот же момент все алерты, созданные до подтверждения кодом,
    # считаем подтверждёнными (иначе они перестали бы получать письма). Повторный запуск ничего не меняет.
    """DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                       WHERE table_name = 'alerts' AND column_name = 'email_verified_at') THEN
            ALTER TABLE alerts ADD COLUMN email_verified_at TIMESTAMPTZ;
            UPDATE alerts SET email_verified_at = COALESCE(consent_at, created_at) WHERE email IS NOT NULL;
        END IF;
    END $$""",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS setup_token VARCHAR(64)",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS email_code_hash VARCHAR(64)",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS email_code_expires_at TIMESTAMPTZ",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS email_code_sent_at TIMESTAMPTZ",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS email_code_sends INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS email_code_attempts INTEGER NOT NULL DEFAULT 0",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_alerts_setup_token ON alerts (setup_token) WHERE setup_token IS NOT NULL",
    "UPDATE alerts SET status = 'stopped' WHERE status = 'triggered'",
    "UPDATE alerts SET closed_at = now() WHERE status IN ('stopped', 'expired') AND closed_at IS NULL",
]


def ensure_schema() -> None:
    from app import models  # noqa: F401  (регистрирует таблицы в Base.metadata)

    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(727001)"))
        Base.metadata.create_all(bind=conn)
        for stmt in STATEMENTS:
            conn.execute(text(stmt))
    log.info("Схема БД актуальна")
