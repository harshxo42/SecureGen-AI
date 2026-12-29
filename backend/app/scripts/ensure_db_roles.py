"""Idempotently provision least-privilege PostgreSQL runtime and worker roles."""
import os
from sqlalchemy import create_engine, text

from app.core.config import get_settings


def _quote_ident(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def _quote_literal(val: str) -> str:
    return "'" + val.replace("'", "''") + "'"


def main() -> None:
    settings = get_settings()
    mig_url = settings.DATABASE_MIGRATION_URL or settings.DATABASE_URL
    if not mig_url.startswith("postgresql"):
        print("Non-PostgreSQL database configured; skipping role provisioning.")
        return

    runtime_pw = os.environ.get("POSTGRES_RUNTIME_PASSWORD", "").strip()
    worker_pw = os.environ.get("POSTGRES_WORKER_PASSWORD", "").strip()
    if not runtime_pw or not worker_pw:
        print("POSTGRES_RUNTIME_PASSWORD / POSTGRES_WORKER_PASSWORD not set; skipping role provisioning.")
        return

    runtime_role = os.environ.get("POSTGRES_RUNTIME_USER", "securegen_runtime").strip()
    worker_role = os.environ.get("POSTGRES_WORKER_USER", "securegen_worker").strip()

    engine = create_engine(mig_url, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        for role_name, password, bypass_rls in (
            (runtime_role, runtime_pw, False),
            (worker_role, worker_pw, True),
        ):
            exists = conn.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :r"),
                {"r": role_name},
            ).scalar()
            attr = "NOSUPERUSER NOCREATEDB NOCREATEROLE " + (
                "BYPASSRLS" if bypass_rls else "NOBYPASSRLS"
            )
            if not exists:
                conn.execute(
                    text(
                        f"CREATE ROLE {_quote_ident(role_name)} LOGIN {attr} "
                        f"PASSWORD {_quote_literal(password)};"
                    )
                )
            else:
                conn.execute(
                    text(
                        f"ALTER ROLE {_quote_ident(role_name)} WITH LOGIN {attr} "
                        f"PASSWORD {_quote_literal(password)};"
                    )
                )

        # Least-privilege schema & table permissions
        conn.execute(text("REVOKE ALL ON SCHEMA public FROM PUBLIC;"))
        conn.execute(text("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;"))
        conn.execute(text("REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;"))

        for role_name in (runtime_role, worker_role):
            r_id = _quote_ident(role_name)
            conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {r_id};"))
            conn.execute(
                text(
                    f"GRANT SELECT, INSERT, UPDATE, DELETE ON users, products, video_jobs TO {r_id};"
                )
            )
            conn.execute(
                text(f"GRANT SELECT, INSERT ON credit_ledger TO {r_id};")
            )
            conn.execute(
                text(f"REVOKE ALL ON alembic_version FROM {r_id};")
            )

        # Worker needs UPDATE on credit_ledger? Ledger is strictly append-only; worker only INSERTs.
        # Allow runtime role to call bounded aggregate metrics snapshot function.
        conn.execute(
            text(
                f"GRANT EXECUTE ON FUNCTION get_metrics_snapshot(integer) TO {_quote_ident(runtime_role)};"
            )
        )

    print(
        f"Provisioned least-privilege roles: {runtime_role} (NOBYPASSRLS), {worker_role} (BYPASSRLS)."
    )


if __name__ == "__main__":
    main()
