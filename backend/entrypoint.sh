#!/bin/sh
set -e

if [ "${RUN_MIGRATIONS:-false}" = "true" ]; then
  echo "Running Alembic migrations..."
  alembic upgrade head
  echo "Provisioning least-privilege PostgreSQL roles..."
  python -m app.scripts.ensure_db_roles
  echo "Ensuring synthetic monitoring probe user exists..."
  python -m app.scripts.ensure_probe_user
fi

exec "$@"
