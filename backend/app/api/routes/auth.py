import uuid
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.metrics import record_auth_failure
from app.core.security import create_access_token, hash_password, verify_password
from app.db.models import User
from app.db.rls import set_rls_auth_lookup_email, set_rls_user_context
from app.db.session import get_db
from app.schemas.api import TokenResponse, UserLoginRequest, UserRegisterRequest, UserResponse
from app.services.credit_service import ensure_probe_credits, record_initial_grant

router = APIRouter(prefix="/auth", tags=["Authentication"])
logger = get_logger(__name__)


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(payload: UserRegisterRequest, db: Session = Depends(get_db)) -> TokenResponse:
    """Register a synthetic user account with starter test credits."""
    settings = get_settings()
    normalized_email = payload.email.lower().strip()
    set_rls_auth_lookup_email(db, normalized_email)
    existing = db.scalar(select(User).where(User.email == normalized_email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    new_user_id = uuid.uuid4()
    set_rls_user_context(db, str(new_user_id), "user")
    user = User(
        id=new_user_id,
        email=normalized_email,
        full_name=payload.full_name.strip(),
        hashed_password=hash_password(payload.password),
        role="user",
        credits_balance=settings.INITIAL_USER_CREDITS,
        credits_reserved=0,
    )
    db.add(user)
    db.flush()

    record_initial_grant(
        db,
        user,
        settings.INITIAL_USER_CREDITS,
        note="Synthetic account starter credits",
    )
    db.commit()
    set_rls_user_context(db, str(new_user_id), "user")
    db.refresh(user)

    token = create_access_token(subject=str(user.id), role=user.role)
    logger.info("user_registered", user_id=str(user.id), role=user.role)
    return TokenResponse(access_token=token, user=UserResponse.model_validate(user))


@router.post("/login", response_model=TokenResponse)
def login(payload: UserLoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    """Authenticate an existing synthetic user and issue a JWT."""
    normalized_email = payload.email.lower().strip()
    set_rls_auth_lookup_email(db, normalized_email)
    user = db.scalar(select(User).where(User.email == normalized_email))
    if user is None or not verify_password(payload.password, user.hashed_password):
        record_auth_failure("invalid_credentials")
        logger.warning("user_login_failed", reason="invalid_credentials")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is disabled")

    set_rls_user_context(db, str(user.id), user.role)
    if user.role == "probe":
        settings = get_settings()
        ensure_probe_credits(db, user.id, settings.GENERATION_CREDIT_COST)
        db.commit()
        set_rls_user_context(db, str(user.id), user.role)
        db.refresh(user)

    token = create_access_token(subject=str(user.id), role=user.role)
    logger.info("user_logged_in", user_id=str(user.id), role=user.role)
    return TokenResponse(access_token=token, user=UserResponse.model_validate(user))


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)) -> UserResponse:
    """Return authenticated user profile and live credit summary."""
    return UserResponse.model_validate(current_user)
