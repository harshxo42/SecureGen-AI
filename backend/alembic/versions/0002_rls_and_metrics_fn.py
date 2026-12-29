"""Enable PostgreSQL Row Level Security (RLS) and aggregate metrics snapshot function.

Revision ID: 0002_rls_and_metrics_fn
Revises: 0001_initial_schema
Create Date: 2026-12-29
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0002_rls_and_metrics_fn"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    # Enable and force Row Level Security on all user-owned tables.
    for tbl in ("users", "products", "video_jobs", "credit_ledger"):
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;")

    # Users table policies
    op.execute(
        """
        CREATE POLICY users_select_policy ON users
        FOR SELECT
        USING (
            id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
            OR lower(email) = NULLIF(current_setting('app.auth_lookup_email', true), '')
            OR current_setting('app.current_role', true) = 'admin'
        );
        """
    )
    op.execute(
        """
        CREATE POLICY users_insert_policy ON users
        FOR INSERT
        WITH CHECK (
            id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
        );
        """
    )
    op.execute(
        """
        CREATE POLICY users_update_policy ON users
        FOR UPDATE
        USING (
            id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
            OR current_setting('app.current_role', true) = 'admin'
        )
        WITH CHECK (
            id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
            OR current_setting('app.current_role', true) = 'admin'
        );
        """
    )

    # Products table policies
    op.execute(
        """
        CREATE POLICY products_tenant_isolation ON products
        FOR ALL
        USING (
            owner_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
            OR current_setting('app.current_role', true) = 'admin'
        )
        WITH CHECK (
            owner_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
            OR current_setting('app.current_role', true) = 'admin'
        );
        """
    )

    # Video jobs table policies
    op.execute(
        """
        CREATE POLICY video_jobs_tenant_isolation ON video_jobs
        FOR ALL
        USING (
            user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
            OR current_setting('app.current_role', true) = 'admin'
        )
        WITH CHECK (
            user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
            OR current_setting('app.current_role', true) = 'admin'
        );
        """
    )

    # Credit ledger policies: append-only (SELECT + INSERT only for runtime)
    op.execute(
        """
        CREATE POLICY credit_ledger_select_policy ON credit_ledger
        FOR SELECT
        USING (
            user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
            OR current_setting('app.current_role', true) = 'admin'
        );
        """
    )
    op.execute(
        """
        CREATE POLICY credit_ledger_insert_policy ON credit_ledger
        FOR INSERT
        WITH CHECK (
            user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
            OR current_setting('app.current_role', true) = 'admin'
        );
        """
    )

    # SECURITY DEFINER function returning ONLY bounded aggregate operational metrics (no PII/IDs).
    op.execute(
        """
        CREATE OR REPLACE FUNCTION get_metrics_snapshot(p_stale_seconds integer)
        RETURNS jsonb
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_status jsonb;
            v_stale integer;
            v_reserved bigint;
            v_ledger jsonb;
            v_durations jsonb;
        BEGIN
            SELECT COALESCE(jsonb_object_agg(status, cnt), '{}'::jsonb)
            INTO v_status
            FROM (
                SELECT status, count(*)::integer AS cnt
                FROM video_jobs
                GROUP BY status
            ) s;

            SELECT count(*)::integer
            INTO v_stale
            FROM video_jobs
            WHERE status IN ('queued', 'processing')
              AND updated_at < (now() - make_interval(secs => p_stale_seconds));

            SELECT COALESCE(sum(credits_reserved), 0)::bigint
            INTO v_reserved
            FROM users;

            SELECT COALESCE(jsonb_agg(jsonb_build_object(
                'entry_type', entry_type,
                'cnt', cnt,
                'amt_sum', amt_sum,
                'res_sum', res_sum
            )), '[]'::jsonb)
            INTO v_ledger
            FROM (
                SELECT
                    entry_type,
                    count(*)::integer AS cnt,
                    COALESCE(sum(abs(amount)), 0)::bigint AS amt_sum,
                    COALESCE(sum(abs(reserved_delta)), 0)::bigint AS res_sum
                FROM credit_ledger
                GROUP BY entry_type
            ) l;

            SELECT COALESCE(jsonb_agg(EXTRACT(EPOCH FROM (completed_at - started_at))), '[]'::jsonb)
            INTO v_durations
            FROM video_jobs
            WHERE status = 'completed'
              AND started_at IS NOT NULL
              AND completed_at IS NOT NULL
              AND completed_at >= started_at;

            RETURN jsonb_build_object(
                'status_counts', v_status,
                'stale_count', v_stale,
                'credits_reserved_total', v_reserved,
                'ledger', v_ledger,
                'durations', v_durations
            );
        END;
        $$;
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute("DROP FUNCTION IF EXISTS get_metrics_snapshot(integer);")
    op.execute("DROP POLICY IF EXISTS credit_ledger_insert_policy ON credit_ledger;")
    op.execute("DROP POLICY IF EXISTS credit_ledger_select_policy ON credit_ledger;")
    op.execute("DROP POLICY IF EXISTS video_jobs_tenant_isolation ON video_jobs;")
    op.execute("DROP POLICY IF EXISTS products_tenant_isolation ON products;")
    op.execute("DROP POLICY IF EXISTS users_update_policy ON users;")
    op.execute("DROP POLICY IF EXISTS users_insert_policy ON users;")
    op.execute("DROP POLICY IF EXISTS users_select_policy ON users;")

    for tbl in ("users", "products", "video_jobs", "credit_ledger"):
        op.execute(f"ALTER TABLE {tbl} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;")
