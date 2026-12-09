from celery import Celery
from celery.schedules import crontab
from celery.signals import worker_init

from app.config import settings

celery_app = Celery(
    "ticket_finder",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.tasks"],
)

celery_app.conf.timezone = "UTC"
celery_app.conf.beat_schedule = {
    "check-all-alerts": {
        "task": "app.tasks.check_all_alerts",
        "schedule": settings.check_interval_seconds,  # по умолчанию 300 с = 5 минут
    },
    "cleanup-old-data": {
        "task": "app.tasks.cleanup_old_data",
        "schedule": crontab(hour=3, minute=15),
    },
    "sync-bookings": {
        "task": "app.tasks.sync_bookings",
        "schedule": 1800,  # раз в 30 минут: бронирования из статистики Travelpayouts
    },
}


@worker_init.connect
def _prepare_db(**_kwargs):
    # worker может стартовать раньше api: гарантируем актуальную схему БД
    from app.migrate import ensure_schema

    ensure_schema()
