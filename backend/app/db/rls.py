"""Helpers for transaction-scoped PostgreSQL Row Level Security (RLS) context."""
from sqlalchemy import text
from sqlalchemy.orm import Session


def _is_postgres(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def set_rls_user_context(db: Session, user_id: str, role: str = "user") -> None:
    """Bind transaction-local user identity and role for PostgreSQL RLS policies."""
    if not _is_postgres(db):
        return
    db.execute(
        text(
            "SELECT set_config('app.current_user_id', :uid, true), "
            "set_config('app.current_role', :role, true)"
        ),
        {"uid": str(user_id), "role": str(role)},
    )


def set_rls_auth_lookup_email(db: Session, email: str) -> None:
    """Bind transaction-local normalized email strictly for pre-auth login/register lookup."""
    if not _is_postgres(db):
        return
    db.execute(
        text("SELECT set_config('app.auth_lookup_email', :email, true)"),
        {"email": email.lower().strip()},
    )
