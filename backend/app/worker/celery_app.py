from celery import Celery
from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "securegen_worker",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=["app.worker.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_track_started=True,
    worker_send_task_events=True,
    task_send_sent_event=True,
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "reconcile-stale-video-jobs": {
            "task": "app.worker.tasks.reconcile_stale_jobs_task",
            "schedule": 120.0,
        },
    },
)
