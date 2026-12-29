from datetime import datetime, timedelta, timezone
import uuid
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import CreditLedger, User, VideoJob

logger = get_logger(__name__)


class InsufficientCreditsError(Exception):
    """Raised when a user does not have enough available credits."""


def _existing_ledger_entry(
    db: Session, job_id: uuid.UUID, entry_type: str, attempt_number: int
) -> CreditLedger | None:
    return db.scalar(
        select(CreditLedger).where(
            CreditLedger.job_id == job_id,
            CreditLedger.entry_type == entry_type,
            CreditLedger.attempt_number == attempt_number,
        )
    )


def record_initial_grant(db: Session, user: User, amount: int, note: str = "Synthetic starter credits") -> None:
    """Record the initial credit grant ledger entry for a newly registered user."""
    entry = CreditLedger(
        user_id=user.id,
        job_id=None,
        entry_type="grant",
        attempt_number=1,
        amount=amount,
        reserved_delta=0,
        balance_after=user.credits_balance,
        reserved_after=user.credits_reserved,
        note=note,
    )
    db.add(entry)


def reserve_credits_for_job(db: Session, user_id: uuid.UUID, job: VideoJob, cost: int) -> None:
    """Atomically reserve credits for a job attempt without deducting balance yet."""
    if _existing_ledger_entry(db, job.id, "reserve", job.attempt_number) is not None:
        return

    # Atomic conditional update prevents overspend even under concurrent writers.
    result = db.execute(
        update(User)
        .where(
            User.id == user_id,
            (User.credits_balance - User.credits_reserved) >= cost,
        )
        .values(credits_reserved=User.credits_reserved + cost)
    )
    if result.rowcount == 0:
        user = db.scalar(select(User).where(User.id == user_id))
        if user is None:
            raise ValueError("User not found for credit reservation")
        raise InsufficientCreditsError(
            f"Insufficient available credits: need {cost}, available {user.available_credits}"
        )

    user = db.scalar(select(User).where(User.id == user_id))
    assert user is not None
    db.refresh(user)
    job.credits_reserved = cost

    db.add(
        CreditLedger(
            user_id=user.id,
            job_id=job.id,
            entry_type="reserve",
            attempt_number=job.attempt_number,
            amount=0,
            reserved_delta=cost,
            balance_after=user.credits_balance,
            reserved_after=user.credits_reserved,
            note=f"Reserved {cost} credits for job attempt {job.attempt_number}",
        )
    )
    logger.info(
        "credit_reserved",
        job_id=str(job.id),
        attempt=job.attempt_number,
        credits_reserved=cost,
        available_after=user.available_credits,
    )


def ensure_probe_credits(db: Session, user_id: uuid.UUID, min_required: int, topup_target: int = 100) -> None:
    """Replenish test credits strictly for the dedicated synthetic probe account."""
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None or user.role != "probe":
        return
    if user.available_credits >= min_required:
        return
    delta = max(topup_target - user.available_credits, min_required)
    user.credits_balance += delta
    db.add(
        CreditLedger(
            user_id=user.id,
            job_id=None,
            entry_type="grant",
            attempt_number=1,
            amount=delta,
            reserved_delta=0,
            balance_after=user.credits_balance,
            reserved_after=user.credits_reserved,
            note="Synthetic monitoring probe credit replenishment",
        )
    )
    db.flush()
    logger.info("probe_credits_replenished", added=delta, balance_after=user.credits_balance)


def capture_credits_for_job(db: Session, job_id: uuid.UUID) -> bool:
    """Idempotently deduct reserved credits upon successful job completion."""
    job = db.scalar(select(VideoJob).where(VideoJob.id == job_id).with_for_update())
    if job is None:
        return False

    if _existing_ledger_entry(db, job.id, "capture", job.attempt_number) is not None:
        logger.info("credit_capture_already_recorded", job_id=str(job.id), attempt=job.attempt_number)
        return False

    if _existing_ledger_entry(db, job.id, "release", job.attempt_number) is not None:
        logger.warning("credit_capture_skipped_already_released", job_id=str(job.id), attempt=job.attempt_number)
        return False

    cost = job.credits_reserved
    if cost <= 0:
        return False

    res = db.execute(
        update(User)
        .where(
            User.id == job.user_id,
            User.credits_balance >= cost,
            User.credits_reserved >= cost,
        )
        .values(
            credits_balance=User.credits_balance - cost,
            credits_reserved=User.credits_reserved - cost,
        )
    )
    if res.rowcount == 0:
        raise ValueError("User not found or insufficient reserved balance for credit capture")

    user = db.scalar(select(User).where(User.id == job.user_id))
    assert user is not None
    db.refresh(user)

    job.credits_reserved = 0
    job.credits_charged += cost

    db.add(
        CreditLedger(
            user_id=user.id,
            job_id=job.id,
            entry_type="capture",
            attempt_number=job.attempt_number,
            amount=-cost,
            reserved_delta=-cost,
            balance_after=user.credits_balance,
            reserved_after=user.credits_reserved,
            note=f"Captured {cost} credits on job completion (attempt {job.attempt_number})",
        )
    )
    logger.info(
        "credit_captured",
        job_id=str(job.id),
        attempt=job.attempt_number,
        amount=cost,
        balance_after=user.credits_balance,
    )
    return True


def release_credits_for_job(db: Session, job_id: uuid.UUID, reason: str) -> int:
    """Idempotently release reserved credits when a job fails or is reconciled."""
    job = db.scalar(select(VideoJob).where(VideoJob.id == job_id).with_for_update())
    if job is None:
        return 0

    if _existing_ledger_entry(db, job.id, "release", job.attempt_number) is not None:
        return 0

    if _existing_ledger_entry(db, job.id, "capture", job.attempt_number) is not None:
        return 0

    cost = job.credits_reserved
    if cost <= 0:
        return 0

    res = db.execute(
        update(User)
        .where(
            User.id == job.user_id,
            User.credits_reserved >= cost,
        )
        .values(credits_reserved=User.credits_reserved - cost)
    )
    if res.rowcount == 0:
        raise ValueError("User not found or insufficient reserved balance for credit release")

    user = db.scalar(select(User).where(User.id == job.user_id))
    assert user is not None
    db.refresh(user)

    job.credits_reserved = 0

    db.add(
        CreditLedger(
            user_id=user.id,
            job_id=job.id,
            entry_type="release",
            attempt_number=job.attempt_number,
            amount=0,
            reserved_delta=-cost,
            balance_after=user.credits_balance,
            reserved_after=user.credits_reserved,
            note=f"Released {cost} reserved credits: {reason[:180]}",
        )
    )
    logger.info(
        "credit_released",
        job_id=str(job.id),
        attempt=job.attempt_number,
        released=cost,
        balance_after=user.credits_balance,
    )
    return cost


def reconcile_stale_jobs(db: Session, stale_after_seconds: int) -> tuple[list[uuid.UUID], int]:
    """Fail abandoned queued/processing jobs older than threshold and release reserved credits."""
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=stale_after_seconds)
    stale_jobs = db.scalars(
        select(VideoJob)
        .where(
            VideoJob.status.in_(["queued", "processing"]),
            VideoJob.updated_at < cutoff,
        )
        .with_for_update()
    ).all()

    reconciled_ids: list[uuid.UUID] = []
    total_released = 0
    now = datetime.now(timezone.utc)

    for job in stale_jobs:
        job.status = "failed"
        job.error_message = "Job exceeded worker timeout and was reconciled; reserved credits released."
        job.completed_at = now
        released = release_credits_for_job(db, job.id, "Stale job reconciliation")
        reconciled_ids.append(job.id)
        total_released += released
        logger.warning("stale_job_reconciled", job_id=str(job.id), released_credits=released)

    return reconciled_ids, total_released
