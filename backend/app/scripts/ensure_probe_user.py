"""Ensure the dedicated synthetic probe user exists with role='probe'."""
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.models import User
from app.services.credit_service import record_initial_grant


def main() -> None:
    settings = get_settings()
    if not settings.PROBE_USER_EMAIL or not settings.PROBE_USER_PASSWORD:
        print("PROBE_USER_EMAIL / PROBE_USER_PASSWORD not configured; skipping probe user creation.")
        return

    email = settings.PROBE_USER_EMAIL.lower().strip()
    mig_url = settings.DATABASE_MIGRATION_URL or settings.DATABASE_URL
    engine = create_engine(mig_url, pool_pre_ping=True)
    MigSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    with MigSession() as db:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(
                email=email,
                full_name="Synthetic Monitoring Probe",
                hashed_password=hash_password(settings.PROBE_USER_PASSWORD),
                role="probe",
                credits_balance=100,
                credits_reserved=0,
                is_active=True,
            )
            db.add(user)
            db.flush()
            record_initial_grant(db, user, 100, note="Initial synthetic probe credits")
            db.commit()
            print(f"Created synthetic probe user: {email}")
        else:
            user.role = "probe"
            user.hashed_password = hash_password(settings.PROBE_USER_PASSWORD)
            user.is_active = True
            db.commit()
            print(f"Verified synthetic probe user: {email}")


if __name__ == "__main__":
    main()
