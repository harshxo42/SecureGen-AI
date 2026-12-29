from datetime import datetime
import uuid
from pydantic import BaseModel, ConfigDict, EmailStr, Field


class StrictRequestModel(BaseModel):
    """Base schema rejecting unexpected input fields to prevent mass-assignment."""

    model_config = ConfigDict(extra="forbid")


class UserRegisterRequest(StrictRequestModel):
    email: EmailStr
    full_name: str = Field(..., min_length=2, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)


class UserLoginRequest(StrictRequestModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    full_name: str
    role: str
    credits_balance: int
    credits_reserved: int
    available_credits: int
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


class ProductCreateRequest(StrictRequestModel):
    title: str = Field(..., min_length=2, max_length=150)
    category: str = Field(..., min_length=2, max_length=80)
    target_audience: str = Field(..., min_length=2, max_length=150)
    description: str = Field(..., min_length=10, max_length=2000)
    asset_filename: str | None = Field(default=None, max_length=255)


class ProductResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    title: str
    category: str
    target_audience: str
    description: str
    asset_filename: str | None
    created_at: datetime


class GenerateVideoRequest(StrictRequestModel):
    product_id: uuid.UUID | None = None
    title: str | None = Field(default=None, min_length=2, max_length=150)
    category: str | None = Field(default=None, min_length=2, max_length=80)
    target_audience: str | None = Field(default=None, min_length=2, max_length=150)
    description: str | None = Field(default=None, min_length=10, max_length=2000)
    simulate_failure: bool = False


class GenerateVideoResponse(BaseModel):
    job_id: uuid.UUID
    status: str
    credits_reserved: int
    attempt_number: int
    message: str


class JobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    product_id: uuid.UUID | None
    status: str
    attempt_number: int
    credits_reserved: int
    credits_charged: int
    retry_count: int
    max_retries: int
    sim_duration_seconds: int
    ad_script_summary: str | None
    output_video_url: str | None
    error_message: str | None
    request_id: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CreditLedgerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    job_id: uuid.UUID | None
    entry_type: str
    attempt_number: int
    amount: int
    reserved_delta: int
    balance_after: int
    reserved_after: int
    note: str
    created_at: datetime


class ReconcileResponse(BaseModel):
    reconciled_jobs: int
    released_credits: int
    job_ids: list[uuid.UUID]
