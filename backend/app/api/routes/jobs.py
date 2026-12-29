import random
import uuid
import structlog
from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_request_id, require_admin
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.metrics import record_auth_failure
from app.db.models import CreditLedger, Product, User, VideoJob
from app.db.rls import set_rls_user_context
from app.db.session import get_db
from app.schemas.api import (
    CreditLedgerResponse,
    GenerateVideoRequest,
    GenerateVideoResponse,
    JobResponse,
    ReconcileResponse,
)
from app.services.credit_service import (
    InsufficientCreditsError,
    ensure_probe_credits,
    reconcile_stale_jobs,
    release_credits_for_job,
    reserve_credits_for_job,
)
from app.worker.tasks import generate_video_task

router = APIRouter(tags=["Jobs & Credits"])
logger = get_logger(__name__)


def _resolve_sim_duration() -> int:
    settings = get_settings()
    low = max(0, settings.SIM_MIN_SECONDS)
    high = max(low, settings.SIM_MAX_SECONDS)
    return random.randint(low, high)


def _enqueue_generation_task(job: VideoJob, request_id: str) -> None:
    generate_video_task.delay(str(job.id), job.attempt_number, request_id)


@router.post("/generate", response_model=GenerateVideoResponse, status_code=status.HTTP_202_ACCEPTED)
def create_generation_job(
    payload: GenerateVideoRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    current_user: User = Depends(get_current_user),
    request_id: str = Depends(get_request_id),
    db: Session = Depends(get_db),
) -> GenerateVideoResponse:
    """Create a background video generation job, reserve credits, and return job ID immediately."""
    settings = get_settings()
    cleaned_key = idempotency_key.strip() if idempotency_key else None

    if cleaned_key:
        existing_job = db.scalar(
            select(VideoJob).where(
                VideoJob.user_id == current_user.id,
                VideoJob.idempotency_key == cleaned_key,
            )
        )
        if existing_job is not None:
            logger.info("idempotent_job_reused", job_id=str(existing_job.id), user_id=str(current_user.id))
            return GenerateVideoResponse(
                job_id=existing_job.id,
                status=existing_job.status,
                credits_reserved=existing_job.credits_reserved,
                attempt_number=existing_job.attempt_number,
                message="Existing job returned for idempotency key",
            )

    product_id = payload.product_id
    if product_id is not None:
        product = db.scalar(select(Product).where(Product.id == product_id))
        if product is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
        if product.owner_id != current_user.id and current_user.role != "admin":
            record_auth_failure("forbidden_ownership")
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cannot use another user's product")
    elif payload.title and payload.description:
        product = Product(
            owner_id=current_user.id,
            title=payload.title.strip(),
            category=(payload.category or "Education").strip(),
            target_audience=(payload.target_audience or "K-12 Educators").strip(),
            description=payload.description.strip(),
        )
        db.add(product)
        db.flush()
        product_id = product.id

    simulate_failure = bool(payload.simulate_failure and settings.ENABLE_TEST_FAILURE_SIMULATION)
    sim_duration = (
        settings.PROBE_SIM_SECONDS
        if current_user.role == "probe"
        else _resolve_sim_duration()
    )

    job = VideoJob(
        user_id=current_user.id,
        product_id=product_id,
        status="queued",
        idempotency_key=cleaned_key,
        attempt_number=1,
        credits_reserved=0,
        credits_charged=0,
        retry_count=0,
        max_retries=settings.JOB_MAX_RETRIES,
        sim_duration_seconds=sim_duration,
        simulate_failure=simulate_failure,
        request_id=request_id,
    )

    try:
        db.add(job)
        db.flush()
        structlog.contextvars.bind_contextvars(job_id=str(job.id))

        if current_user.role == "probe":
            ensure_probe_credits(db, current_user.id, settings.GENERATION_CREDIT_COST)

        reserve_credits_for_job(db, current_user.id, job, settings.GENERATION_CREDIT_COST)
        db.commit()
    except InsufficientCreditsError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=str(exc)) from exc
    except IntegrityError:
        db.rollback()
        if cleaned_key:
            set_rls_user_context(db, str(current_user.id), current_user.role)
            existing_job = db.scalar(
                select(VideoJob).where(
                    VideoJob.user_id == current_user.id,
                    VideoJob.idempotency_key == cleaned_key,
                )
            )
            if existing_job is not None:
                return GenerateVideoResponse(
                    job_id=existing_job.id,
                    status=existing_job.status,
                    credits_reserved=existing_job.credits_reserved,
                    attempt_number=existing_job.attempt_number,
                    message="Existing job returned for concurrent idempotency key",
                )
        raise

    set_rls_user_context(db, str(current_user.id), current_user.role)
    db.refresh(job)

    try:
        _enqueue_generation_task(job, request_id)
    except Exception as exc:
        logger.error("celery_enqueue_failed", job_id=str(job.id), error=str(exc))
        with db.begin():
            set_rls_user_context(db, str(current_user.id), current_user.role)
            failed_job = db.scalar(select(VideoJob).where(VideoJob.id == job.id).with_for_update())
            if failed_job is not None:
                failed_job.status = "failed"
                failed_job.error_message = "Queue unavailable; reservation released."
                release_credits_for_job(db, failed_job.id, "Queue enqueue failure")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Job queue temporarily unavailable; credits were not deducted",
        ) from exc

    logger.info(
        "video_job_enqueued",
        job_id=str(job.id),
        user_id=str(current_user.id),
        credits_reserved=job.credits_reserved,
    )
    return GenerateVideoResponse(
        job_id=job.id,
        status=job.status,
        credits_reserved=job.credits_reserved,
        attempt_number=job.attempt_number,
        message="Video generation job queued",
    )


@router.get("/jobs", response_model=list[JobResponse])
def list_jobs(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[JobResponse]:
    """List video jobs visible to the authenticated user."""
    stmt = select(VideoJob).order_by(VideoJob.created_at.desc()).limit(100)
    if current_user.role != "admin":
        stmt = stmt.where(VideoJob.user_id == current_user.id)
    jobs = db.scalars(stmt).all()
    return [JobResponse.model_validate(j) for j in jobs]


@router.get("/jobs/{job_id}", response_model=JobResponse)
def get_job(
    job_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobResponse:
    """Return status and details for a specific job if authorized."""
    job = db.scalar(select(VideoJob).where(VideoJob.id == job_id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if job.user_id != current_user.id and current_user.role != "admin":
        record_auth_failure("forbidden_ownership")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    return JobResponse.model_validate(job)


@router.post("/jobs/{job_id}/retry", response_model=GenerateVideoResponse, status_code=status.HTTP_202_ACCEPTED)
def retry_job(
    job_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    request_id: str = Depends(get_request_id),
    db: Session = Depends(get_db),
) -> GenerateVideoResponse:
    """Safely retry a failed job without double-charging previous attempts."""
    settings = get_settings()
    job = db.scalar(select(VideoJob).where(VideoJob.id == job_id).with_for_update())
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if job.user_id != current_user.id and current_user.role != "admin":
        record_auth_failure("forbidden_ownership")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    if job.status != "failed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only failed jobs can be retried (current status: {job.status})",
        )

    job.attempt_number += 1
    job.retry_count = 0
    job.status = "queued"
    job.error_message = None
    job.started_at = None
    job.completed_at = None
    job.simulate_failure = False
    job.request_id = request_id

    try:
        reserve_credits_for_job(db, job.user_id, job, settings.GENERATION_CREDIT_COST)
        db.commit()
    except InsufficientCreditsError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=str(exc)) from exc

    try:
        _enqueue_generation_task(job, request_id)
    except Exception as exc:
        logger.error("celery_retry_enqueue_failed", job_id=str(job.id), error=str(exc))
        with db.begin():
            set_rls_user_context(db, str(current_user.id), current_user.role)
            failed_job = db.scalar(select(VideoJob).where(VideoJob.id == job.id).with_for_update())
            if failed_job is not None:
                failed_job.status = "failed"
                failed_job.error_message = "Queue unavailable on retry; reservation released."
                release_credits_for_job(db, failed_job.id, "Queue enqueue failure on retry")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Job queue temporarily unavailable; credits were not deducted",
        ) from exc

    logger.info("video_job_retried", job_id=str(job.id), attempt_number=job.attempt_number)
    return GenerateVideoResponse(
        job_id=job.id,
        status=job.status,
        credits_reserved=job.credits_reserved,
        attempt_number=job.attempt_number,
        message="Failed job requeued for safe retry",
    )


@router.get("/jobs/{job_id}/artifact")
def get_job_artifact(
    job_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Return synthetic video ad artifact metadata exclusively to the owning user or admin."""
    job = db.scalar(select(VideoJob).where(VideoJob.id == job_id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if job.user_id != current_user.id and current_user.role != "admin":
        record_auth_failure("forbidden_ownership")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    if job.status != "completed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Job artifact is not ready yet")
    return {
        "job_id": str(job.id),
        "format": "synthetic-mp4-manifest",
        "ad_script_summary": job.ad_script_summary or "",
        "notice": "Synthetic artifact generated locally for EDXSO assessment.",
    }


@router.get("/credits/ledger", response_model=list[CreditLedgerResponse])
def get_credit_ledger(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[CreditLedgerResponse]:
    """Return immutable credit ledger history for the authenticated user."""
    entries = db.scalars(
        select(CreditLedger)
        .where(CreditLedger.user_id == current_user.id)
        .order_by(CreditLedger.created_at.desc())
        .limit(100)
    ).all()
    return [CreditLedgerResponse.model_validate(e) for e in entries]


@router.post("/admin/reconcile", response_model=ReconcileResponse)
def trigger_reconciliation(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ReconcileResponse:
    """Admin-only endpoint to trigger stale job reconciliation immediately."""
    settings = get_settings()
    reconciled_ids, total_released = reconcile_stale_jobs(db, settings.STALE_JOB_TIMEOUT_SECONDS)
    db.commit()
    return ReconcileResponse(
        reconciled_jobs=len(reconciled_ids),
        released_credits=total_released,
        job_ids=reconciled_ids,
    )
