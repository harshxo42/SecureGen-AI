import os
import socket
import threading
import time
import uuid
import redis
import structlog
from celery.signals import worker_ready, worker_shutting_down
from sqlalchemy import select

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.models import Product, VideoJob, utcnow
from app.db.session import SessionLocal
from app.services.credit_service import (
    capture_credits_for_job,
    reconcile_stale_jobs,
    release_credits_for_job,
)
from app.services.prompt_service import build_synthetic_ad_output
from app.worker.celery_app import celery_app

configure_logging()
logger = get_logger(__name__)

_HEARTBEAT_STOP = threading.Event()


def _worker_heartbeat_key() -> str:
    hostname = os.environ.get("HOSTNAME") or socket.gethostname()
    return f"securegen:worker:heartbeat:{hostname}"


def _heartbeat_loop() -> None:
    settings = get_settings()
    key = _worker_heartbeat_key()
    client = redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
    while not _HEARTBEAT_STOP.is_set():
        try:
            client.setex(key, 25, str(int(time.time())))
        except Exception:
            logger.warning("worker_heartbeat_write_failed")
        _HEARTBEAT_STOP.wait(10)


@worker_ready.connect
def on_worker_ready(**_kwargs) -> None:
    """Start periodic Redis heartbeat thread once the Celery worker is ready."""
    _HEARTBEAT_STOP.clear()
    thread = threading.Thread(target=_heartbeat_loop, daemon=True, name="worker-heartbeat")
    thread.start()
    logger.info("worker_heartbeat_started", key=_worker_heartbeat_key())


@worker_shutting_down.connect
def on_worker_shutdown(**_kwargs) -> None:
    """Remove worker heartbeat key immediately during graceful shutdown."""
    _HEARTBEAT_STOP.set()
    try:
        settings = get_settings()
        client = redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
        client.delete(_worker_heartbeat_key())
    except Exception:
        pass
    logger.info("worker_heartbeat_stopped", key=_worker_heartbeat_key())


def _mark_job_failed_and_release(job_uuid: uuid.UUID, attempt_number: int, error_message: str) -> None:
    """Persist terminal job failure and idempotently release reserved credits."""
    with SessionLocal() as db:
        job = db.scalar(select(VideoJob).where(VideoJob.id == job_uuid).with_for_update())
        if job is None or job.attempt_number != attempt_number:
            return
        if job.status in ("completed", "failed"):
            return
        job.status = "failed"
        job.error_message = "Video generation failed during processing; reserved credits were released."
        job.completed_at = utcnow()
        released = release_credits_for_job(db, job.id, "Worker processing failure")
        db.commit()
        logger.error(
            "video_job_failed",
            job_id=str(job.id),
            attempt=attempt_number,
            released_credits=released,
            error=error_message,
        )


@celery_app.task(bind=True, name="app.worker.tasks.generate_video_task", max_retries=5)
def generate_video_task(
    self,
    job_id: str,
    attempt_number: int = 1,
    request_id: str | None = None,
) -> dict[str, str]:
    """Simulate 30-90s video ad generation and capture/release credits safely."""
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(job_id=job_id, request_id=request_id or "worker")

    job_uuid = uuid.UUID(job_id)

    with SessionLocal() as db:
        job = db.scalar(select(VideoJob).where(VideoJob.id == job_uuid).with_for_update())
        if job is None:
            logger.warning("video_job_missing", job_id=job_id)
            return {"status": "missing"}

        if job.attempt_number != attempt_number:
            logger.info(
                "video_job_stale_attempt_ignored",
                expected_attempt=job.attempt_number,
                received_attempt=attempt_number,
            )
            return {"status": "stale_attempt"}

        if job.status in ("completed", "failed"):
            logger.info("video_job_already_terminal", job_id=job_id, status=job.status)
            return {"status": job.status}

        sim_duration = job.sim_duration_seconds
        simulate_failure = job.simulate_failure
        max_retries = job.max_retries
        current_retry = job.retry_count

        job.status = "processing"
        job.started_at = job.started_at or utcnow()
        job.celery_task_id = getattr(self.request, "id", None)
        db.commit()

    logger.info(
        "video_job_processing_started",
        sim_duration_seconds=sim_duration,
        attempt=attempt_number,
        retry_count=current_retry,
    )

    try:
        if sim_duration > 0:
            time.sleep(sim_duration)

        if simulate_failure:
            raise RuntimeError("Simulated rendering pipeline failure")

        with SessionLocal() as db:
            job = db.scalar(select(VideoJob).where(VideoJob.id == job_uuid).with_for_update())
            if job is None or job.attempt_number != attempt_number:
                return {"status": "stale_attempt"}
            if job.status in ("completed", "failed"):
                logger.warning(
                    "video_job_already_terminal_before_capture",
                    job_id=job_id,
                    status=job.status,
                )
                return {"status": job.status}

            product = None
            if job.product_id is not None:
                product = db.scalar(select(Product).where(Product.id == job.product_id))

            template_ver, summary, output_url = build_synthetic_ad_output(product, str(job.id))
            captured = capture_credits_for_job(db, job.id)

            job.prompt_template_version = template_ver
            job.ad_script_summary = summary
            job.output_video_url = output_url
            job.status = "completed"
            job.error_message = None
            job.completed_at = utcnow()
            db.commit()

            logger.info(
                "video_job_completed",
                credits_captured=captured,
                credits_charged=job.credits_charged,
            )
            return {"status": "completed", "job_id": job_id}

    except Exception as exc:
        should_retry = False
        next_retry_count = current_retry + 1
        with SessionLocal() as db:
            job = db.scalar(select(VideoJob).where(VideoJob.id == job_uuid).with_for_update())
            if job is not None and job.attempt_number == attempt_number and job.status != "completed":
                if job.retry_count < max_retries:
                    job.retry_count = next_retry_count
                    job.status = "queued"
                    job.error_message = f"Transient processing error; scheduling retry {next_retry_count}/{max_retries}."
                    db.commit()
                    should_retry = True

        if should_retry:
            logger.warning(
                "video_job_retry_scheduled",
                retry_count=next_retry_count,
                max_retries=max_retries,
                error=str(exc),
            )
            countdown = min(2 ** next_retry_count, 16)
            raise self.retry(exc=exc, countdown=countdown, max_retries=max_retries)

        _mark_job_failed_and_release(job_uuid, attempt_number, str(exc))
        return {"status": "failed", "error": str(exc)}


@celery_app.task(name="app.worker.tasks.reconcile_stale_jobs_task")
def reconcile_stale_jobs_task() -> dict[str, int]:
    """Periodic task that reconciles abandoned jobs and releases stuck credit reservations."""
    settings = get_settings()
    with SessionLocal() as db:
        reconciled_ids, total_released = reconcile_stale_jobs(db, settings.STALE_JOB_TIMEOUT_SECONDS)
        db.commit()
    return {
        "reconciled_jobs": len(reconciled_ids),
        "released_credits": total_released,
    }
