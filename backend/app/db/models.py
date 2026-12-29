from datetime import datetime, timezone
import uuid
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


def utcnow() -> datetime:
    """Return current UTC timestamp."""
    return datetime.now(timezone.utc)


class User(Base):
    """Synthetic platform user with tracked credit balance and reserved credits."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("credits_balance >= 0", name="ck_users_credits_balance_nonneg"),
        CheckConstraint("credits_reserved >= 0", name="ck_users_credits_reserved_nonneg"),
        CheckConstraint("credits_reserved <= credits_balance", name="ck_users_reserved_le_balance"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="user")
    credits_balance: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    credits_reserved: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    products: Mapped[list["Product"]] = relationship(back_populates="owner", cascade="all, delete-orphan")
    jobs: Mapped[list["VideoJob"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    ledger_entries: Mapped[list["CreditLedger"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    @property
    def available_credits(self) -> int:
        return self.credits_balance - self.credits_reserved


class Product(Base):
    """Synthetic product uploaded by a user for advertisement generation."""

    __tablename__ = "products"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    target_audience: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    asset_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    owner: Mapped["User"] = relationship(back_populates="products")
    jobs: Mapped[list["VideoJob"]] = relationship(back_populates="product")


class VideoJob(Base):
    """Asynchronous video advertisement generation job."""

    __tablename__ = "video_jobs"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_video_jobs_user_idempotency"),
        CheckConstraint("credits_reserved >= 0", name="ck_video_jobs_reserved_nonneg"),
        CheckConstraint("credits_charged >= 0", name="ck_video_jobs_charged_nonneg"),
        CheckConstraint("attempt_number >= 1", name="ck_video_jobs_attempt_ge_one"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    credits_reserved: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    credits_charged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    sim_duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    simulate_failure: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    prompt_template_version: Mapped[str] = mapped_column(
        String(40), nullable=False, default="v1-server-protected"
    )
    ad_script_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_video_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    celery_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    user: Mapped["User"] = relationship(back_populates="jobs")
    product: Mapped["Product | None"] = relationship(back_populates="jobs")
    ledger_entries: Mapped[list["CreditLedger"]] = relationship(back_populates="job")


class CreditLedger(Base):
    """Immutable audit trail for all credit grants, reservations, captures, and releases."""

    __tablename__ = "credit_ledger"
    __table_args__ = (
        UniqueConstraint(
            "job_id",
            "entry_type",
            "attempt_number",
            name="uq_credit_ledger_job_entry_attempt",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("video_jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    entry_type: Mapped[str] = mapped_column(String(20), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    reserved_delta: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    balance_after: Mapped[int] = mapped_column(Integer, nullable=False)
    reserved_after: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    user: Mapped["User"] = relationship(back_populates="ledger_entries")
    job: Mapped["VideoJob | None"] = relationship(back_populates="ledger_entries")
