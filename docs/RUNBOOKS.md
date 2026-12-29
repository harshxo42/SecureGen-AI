# Operational & Security Runbooks — SecureGen AI

> **Shell Convention:** Commands below use **Windows PowerShell 5.1** and `docker-compose` as verified in this environment. Never run `docker-compose down -v` in production or during incident response unless intentionally destroying persistent PostgreSQL/Redis volumes.

---

## Incident Response Lifecycle (Standard Operating Procedure)

For any critical alert (`SEV-1` / `SEV-2`):
1. **Triage (0–5 min):** Inspect Alertmanager (`http://localhost:9093`), Grafana (`http://localhost:3001`), and `docker-compose ps` to identify impacted service(s) and `request_id` / `job_id`.
2. **Contain (5–15 min):** Stop broken rollouts or block abusive traffic without destroying forensic logs, database volumes, or Redis evidence.
3. **Preserve Evidence:** Export `docker-compose logs --since 15m` and Prometheus snapshots before restarting failed containers.
4. **Remediate & Verify:** Apply minimal fix or rollback, run `/api/health/ready`, `pytest`, and synthetic probe checks, and confirm alerts transition from `firing` -> `inactive`.
5. **Communicate & Follow Up:** Record timeline, blast radius, and corrective actions in a blameless postmortem.

---

## RB-01: Initial Application Setup & Startup

- **When to Use:** Clean boot of SecureGen AI with persisted or freshly provisioned `.env`.
- **Commands:**
```powershell
docker-compose config -q
docker-compose up -d --build
docker-compose exec -T backend alembic upgrade head
docker-compose ps
```
- **Expected Output:**
  - `docker-compose config -q` exits `0`.
  - All 12 `securegen-*` containers show `Up` (with `healthy` on health-checked services).
  - `GET http://127.0.0.1:3000/api/health/ready` returns `200 OK` (`{"status":"ready","database":"ok","redis":"ok"}`).
- **Escalation:** If `postgres` fails authentication against an existing volume, verify `.env` passwords match existing PostgreSQL roles (`ALTER ROLE ... WITH PASSWORD ...`) rather than deleting `postgres_data`.

---

## RB-02: Safe Shutdown, Restart & Rollback

- **When to Use:** Planned maintenance, configuration reload, or rolling back a faulty container image.
- **Safe Stop (Preserves All Volumes):**
```powershell
docker-compose stop
# Or to recreate containers safely without touching volumes:
docker-compose down
docker-compose up -d
```
- **Targeted Service Restart / Rollback:**
```powershell
git log -n 5 --oneline
git checkout <known-good-commit> -- frontend/
docker-compose up -d --build frontend
```
- **Warning:** NEVER execute `docker-compose down -v` when preserving customer/job state.
- **Expected Output:** Existing `users`, `video_jobs`, `credit_ledger`, Grafana state, and Redis queue keys persist across restarts.

---

## RB-03: Backend API Failure (`HighAPIErrorRate` or `502`/`503`)

- **Diagnostic Steps:**
```powershell
docker-compose ps backend
docker-compose logs --tail=80 backend
Invoke-WebRequest -Uri http://127.0.0.1:3000/api/health/ready -UseBasicParsing
docker-compose exec -T prometheus wget -qO- "http://127.0.0.1:9090/api/v1/targets"
```
- **Correlate a Failed `request_id`:**
```powershell
docker-compose logs --tail=200 backend | Select-String -Pattern "<request_id>"
```
- **Recovery:**
  1. If `health/ready` shows `"database": "error"` or `"redis": "error"`, follow **RB-05**.
  2. If `backend` is crash-looping (`Restarting` / `Exit 1`), inspect tracebacks in `docker-compose logs backend` and run `docker-compose up -d --build backend`.
  3. Confirm Prometheus target `securegen-backend` returns `health: up` and Grafana Panel 7 returns `0%`.
- **Escalation:** If unhandled `500` errors persist after restart or involve schema corruption, freeze writes at Nginx and escalate to Backend Engineering.

---

## RB-04: Worker Failure & Stalled Jobs (`WorkerUnavailable`)

- **Trigger:** `securegen_workers_online == 0` for `30s`, or jobs remain `queued`/`processing` past `STALE_JOB_TIMEOUT_SECONDS` (`600s`).
- **Diagnostic Steps:**
```powershell
docker-compose ps worker beat
docker-compose logs --tail=100 worker beat
docker-compose exec -T redis redis-cli KEYS "securegen:worker:heartbeat:*"
docker-compose exec -T redis redis-cli LLEN celery
```
- **Expected Output:** At least 1 `securegen:worker:heartbeat:*` key exists when workers are online; queue length drains steadily.
- **Recovery:**
```powershell
docker-compose start worker beat
# Wait ~15s and confirm heartbeat restored:
docker-compose exec -T redis redis-cli KEYS "securegen:worker:heartbeat:*"
```
If jobs were stranded in `queued`/`processing` > `STALE_JOB_TIMEOUT_SECONDS` and Beat hasn't run yet:
```powershell
docker-compose exec -T backend python -c "from app.services.credit_service import reconcile_stale_jobs; print(reconcile_stale_jobs())"
```
- **Escalation:** If worker exits immediately with OOM (`Exit 137`), inspect Docker Desktop VM memory (`docker info`) and see **RB-10**.

---

## RB-05: Redis or PostgreSQL Connectivity Failure (`DependencyConnectivityLoss`)

- **Diagnostic Steps:**
```powershell
docker-compose ps postgres redis
docker-compose exec -T postgres pg_isready -U securegen_app -d securegen
docker-compose exec -T redis redis-cli PING
docker-compose network inspect securegen_backend_net
```
- **Expected Output:** `pg_isready` returns `accepting connections`; `redis-cli PING` returns `PONG`; both containers attach to `backend_net`.
- **Recovery:**
  1. Restart or unpause failed dependency: `docker-compose start postgres redis` (or `docker-compose unpause redis`).
  2. Confirm `/api/health/ready` returns `200 OK`.
  3. Run `reconcile_stale_jobs()` (RB-04) and credit integrity check (RB-07) after any broker or DB interruption.
- **Escalation:** If PostgreSQL enters crash-recovery failure or disk exhaustion (`No space left on device`), stop `backend`/`worker`/`beat` immediately and escalate before running `pg_resetwal` or manual WAL interventions.

---

## RB-06: Excessive Queue Backlog (`ExcessiveQueueBacklogOrStalledJobs`)

- **Trigger:** `securegen_redis_queue_length > 20` or `securegen_jobs_stale_count > 0` for `1m`.
- **Diagnostic Steps:**
```powershell
docker-compose exec -T redis redis-cli LLEN celery
docker-compose exec -T backend python -c "from app.core.config import get_settings; from sqlalchemy import create_engine, text; e = create_engine(get_settings().DATABASE_RUNTIME_URL); print(e.connect().execute(text('SELECT get_metrics_snapshot(600)')).scalar())"
docker stats --no-stream
```
- **Recovery:**
  1. Confirm worker is online and processing (`celery-exporter` metrics / `docker-compose logs --tail=20 worker`).
  2. **Memory-Safe Scaling Rule:** Never spawn unbounded `--concurrency=40` workers inside single-VM Docker Desktop. Keep total worker concurrency capped so estimated Python worker RAM (`concurrency * ~55 MiB`) leaves `>= 2 GiB` free in Docker VM memory (`7.594 GiB` cap).
  3. If stale jobs are inflating backlog without active workers, wait for Celery Beat (120s) or trigger `reconcile_stale_jobs()`.
- **Escalation:** If backlog grows continuously due to abusive traffic, verify **RB-08** rate limiting is enforced.

---

## RB-07: Credit Reconciliation & Financial Integrity Verification

- **When to Use:** After any worker crash, Docker restart, stale-job incident, or customer billing discrepancy.
- **Read-Only Integrity Audit Command:**
```powershell
docker-compose exec -T backend python -c "from app.core.config import get_settings; from sqlalchemy import create_engine, text; e = create_engine(get_settings().DATABASE_MIGRATION_URL); c = e.connect(); print('jobs:', c.execute(text('SELECT status, COUNT(*) FROM video_jobs GROUP BY status')).fetchall()); print('ledger:', c.execute(text('SELECT entry_type, COUNT(*) FROM credit_ledger GROUP BY entry_type')).fetchall()); print('negative_balances:', c.execute(text('SELECT COUNT(*) FROM users WHERE credits_balance < 0 OR credits_reserved < 0 OR credits_reserved > credits_balance')).scalar())"
```
- **Expected Invariants:**
  - `negative_balances == 0`
  - Every `completed` job has exact `1` `capture` entry (`completed == capture`).
  - Every `failed` job with a `reserve` entry has exact `1` `release` entry (`failed == release`).
  - When `queued + processing == 0`, `SUM(users.credits_reserved) == 0`.
- **Remediation:** If abandoned jobs hold reservations, execute `reconcile_stale_jobs()`. Never manually `DELETE` or `UPDATE` historical rows in `credit_ledger` (insert compensating ledger entries only).

---

## RB-08: Security Alert Investigation (`RepeatedAuthorizationFailures`, `AbnormalAPIRequestVolume`, `UnexpectedAdminActivity`)

- **Diagnostic Steps:**
```powershell
docker-compose logs --tail=150 frontend | Select-String -Pattern "401|403|405|429"
docker-compose logs --tail=150 backend | Select-String -Pattern "auth|admin|forbidden|rate"
docker-compose exec -T redis redis-cli --scan --pattern "rl:*"
```
- **Interpretation & Response:**
  - **`RepeatedAuthorizationFailures` (`> 10` in 2m):** Inspect Nginx/backend logs for client IPs triggering `401` / `403` / `429`. Verify `rl:bad_auth:<ip>` keys are accumulating in Redis and legitimate users are unaffected. Rotate compromised user JWT secret (`JWT_SECRET_KEY`) if credential stuffing succeeded.
  - **`AbnormalAPIRequestVolume` (`> 15 req/s` / `> 2 req/s` on `/api/generate`):** Distinguish authorized load tests from scraping bursts by inspecting User-Agent, `429` ratios, and distinct user accounts.
  - **`UnexpectedAdminActivity`:** Audit `GET/POST /api/admin/*` log lines with `request_id` and `actor_user_id`. Confirm user holds verified `role="admin"`. If unauthorized, immediately deactivate user (`UPDATE users SET is_active = false`) and rotate `JWT_SECRET_KEY`.

---

## RB-09: Dependency & Container Vulnerability Remediation

- **When to Use:** Before releases or when `pip-audit`, `npm audit`, or `Trivy` flags a new CVE.
- **Commands:**
```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_security_scans.ps1
```
- **Remediation Steps:**
  1. Pin patched package version in `backend/requirements.txt` or upgrade in `frontend` via `npm install <pkg>@<version>` (updating `package-lock.json`).
  2. Rebuild affected container(s) (`docker-compose build backend frontend`).
  3. Re-run `scripts/run_security_scans.ps1` and `docker-compose exec -T backend pytest -v`.
  4. Never suppress a CVE in `.trivyignore` or CI without documented risk acceptance in `docs/KNOWN_LIMITATIONS.md`.

---

## RB-10: Docker Desktop Memory Exhaustion & Recovery

- **Symptoms:** `docker ps` or `docker-compose` hangs indefinitely; `open //./pipe/docker_engine` errors; sudden container freezes under load.
- **Prevention Guardrail:** Check `docker info --format "{{.MemTotal}}"` (`7.594 GiB` in local environment) and `docker stats --no-stream` before scaling workers. Keep `worker` concurrency `<= 8` alongside full monitoring stack.
- **Recovery Steps:**
  1. Quit and restart Docker Desktop manually from Windows system tray (or Wait until `docker version` responds).
  2. Confirm all 12 persistent containers restarted cleanly: `docker-compose ps`.
  3. Check for any unintended high-concurrency worker containers and remove ONLY temporary drain containers (`docker rm -f <temp_worker>`).
  4. Wait 120s (or run RB-04 `reconcile_stale_jobs()`) and verify credit parity via **RB-07**.
  5. Confirm Grafana, Prometheus targets (`5/5 up`), and `synthetic-probe` recover.

---

## RB-11: CI/CD Security Gate Failures (`.github/workflows/ci-security.yml`)

- **Gate Diagnostics & Local Reproduction:**
```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_security_scans.ps1
```
- **Failure Actions by Gate:**
  - **Gitleaks Secret Scan Failure:** Never rewrite history silently if pushed; immediately rotate any exposed secret/credential, remove committed artifact/token from tracked files (check `.gitleaks.toml`), and re-scan `git diff`.
  - **Dependency Audit Failure (`pip-audit` / `npm audit`):** Follow **RB-09**.
  - **App & IP Hygiene Test Failure (`localhost:8000`, `.map`, prompt keywords):** Inspect `frontend/dist/assets/` build flags (`VITE_API_BASE_URL`, `sourcemap: false` in `frontend/vite.config.ts`) and verify proprietary prompts remain exclusively in `backend/app/services/prompt_service.py`.
  - **Trivy CRITICAL Failure:** Rebuild base images cleanly (`docker-compose build --no-cache backend frontend`) so `apt-get upgrade` / `apk upgrade` picks up distro patches, then re-scan.
