import uuid
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.metrics import record_admin_activity, record_auth_failure
from app.core.rate_limit import (
    check_invalid_auth_rate_limit,
    check_user_action_rate_limit,
    is_invalid_auth_rate_limited,
)
from app.core.security import decode_access_token
from app.db.models import User
from app.db.rls import set_rls_user_context
from app.db.session import get_db

bearer_scheme = HTTPBearer(auto_error=False)


def get_request_id(request: Request) -> str:
    """Return the correlation request ID attached by middleware."""
    return getattr(request.state, "request_id", "unknown")


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Validate Bearer JWT, enforce invalid-token/per-user rate limits, bind RLS context, and return user."""
    if is_invalid_auth_rate_limited(request):
        record_auth_failure("invalid_token")
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many invalid authentication attempts; retry shortly",
            headers={"Retry-After": "60"},
        )

    if credentials is None or credentials.scheme.lower() != "bearer":
        record_auth_failure("invalid_token")
        if check_invalid_auth_rate_limit(request):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many invalid authentication attempts; retry shortly",
                headers={"Retry-After": "60"},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = uuid.UUID(payload["sub"])
        token_role = payload["role"]
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        record_auth_failure("invalid_token")
        if check_invalid_auth_rate_limit(request):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many invalid authentication attempts; retry shortly",
                headers={"Retry-After": "60"},
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    # Bind transaction-local user identity before querying so RLS enforces isolation.
    set_rls_user_context(db, str(user_id), "user")
    user = db.scalar(select(User).where(User.id == user_id))
    if user is None or not user.is_active:
        record_auth_failure("invalid_token")
        if check_invalid_auth_rate_limit(request):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many invalid authentication attempts; retry shortly",
                headers={"Retry-After": "60"},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if user.role != token_role:
        record_auth_failure("invalid_token")
        if check_invalid_auth_rate_limit(request):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many invalid authentication attempts; retry shortly",
                headers={"Retry-After": "60"},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token role no longer matches account privileges",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Enforce per-verified-user rate limiting so token rotation cannot bypass identity limits.
    if user.role != "probe" and check_user_action_rate_limit(str(user.id), "api", max_requests=120, window_seconds=10):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Authenticated user API rate limit exceeded",
            headers={"Retry-After": "10"},
        )

    # Apply verified DB role (only 'admin' gets admin RLS visibility).
    set_rls_user_context(db, str(user.id), user.role)
    return user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    """Enforce admin role for privileged endpoints."""
    if current_user.role != "admin":
        record_auth_failure("forbidden_role")
        record_admin_activity("denied")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator role required",
        )
    record_admin_activity("allowed")
    return current_user
