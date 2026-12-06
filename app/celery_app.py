from celery import Celery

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
        "schedule": settings.check_interval_seconds,
    }
}