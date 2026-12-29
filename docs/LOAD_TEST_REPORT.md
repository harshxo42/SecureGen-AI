# Load Testing, Bottleneck Remediation & Security Verification Report — SecureGen AI

## 1. Exact Test Environment

- **Host:** Windows 11 with Docker Desktop (Linux VM allocated `7.594 GiB` RAM)
- **Target Edge URL:** `http://host.docker.internal:3000` (Nginx reverse proxy -> FastAPI `backend` -> PostgreSQL 16 + Redis 7 + Celery `worker`)
- **Load Generator:** `locustio/locust:2.32.6` running `tests/load/locustfile.py` in headless mode across progressive stages:
  - Stage 1: `10` concurrent users (`spawn=5/s`, `30s`)
  - Stage 2: `25` concurrent users (`spawn=10/s`, `35s`)
  - Stage 3: `50` concurrent users (`spawn=15/s`, `45s`)
- **Traffic Mix:** Synthetic authenticated users (`role="user"`, `wait_time = 1.0–2.5s`) running weighted tasks: `POST /api/generate` (`weight=3`, unique `Idempotency-Key`), `GET /api/jobs/{id}` or `/api/jobs` (`weight=5`), `GET /api/auth/me` (`weight=2`).
- **Status Classification:** Intentional rate-limit rejections (`HTTP 429`) and credit guards (`HTTP 402`) are tracked separately in `status_summary_*.json` and never masked as server `5xx` errors or `2xx` successes.

---

## 2. Measured Baseline vs. Post-Remediation Results

### A. Baseline (`docs/evidence/phase5/baseline/progressive_load_results.json`)

| Stage | Total Req | HTTP `200` | HTTP `202` | HTTP `429` (Throttled) | HTTP `5xx` | Throughput (req/s) | Agg. p50 / p95 / p99 (ms) | Queue After | Jobs Created |
|---|---|---|---|---|---|---|---|---|---|
| **10 users (30s)** | 172 | 119 | 15 | **38** (22.1%) | **0** | 5.87 | 12 / 47 / 120 | 11 | 15 |
| **25 users (35s)** | 491* | 181 | 17 | **293** (59.7%) | **0** | 14.20 | 7 / 29 / 250 | 27 | 17 |
| **50 users (45s)** | 1246* | 233 | 20 | **993** (79.7%) | **0** | 27.89 | 6 / 20 / 97 | 49 | 20 |

*\*Total counts from `status_summary_*.json` (`locust_csv_stats` tracks completed stats intervals; `Failure Count` = 0 across all stages).*

- **Baseline Resource Snapshot (50u end):** `frontend` `0.00% CPU / 11.46 MiB`, `backend` `0.16% CPU / 93.75 MiB`, `worker` `1.88% CPU / 849.9 MiB`, `postgres` `0.71% CPU / 49.75 MiB`, `redis` `0.82% CPU / 6.82 MiB`.

### B. Identified Bottlenecks & Justified Remediations

1. **What Broke First — Shared-NAT Per-IP Rate Limiting (`frontend/nginx.conf`):**
   - Because Phase 3 keyed `api_limit` (`5r/s`) and `gen_limit` (`20r/m`) solely on `$binary_remote_addr`, all 50 concurrent users originating from one host (or behind a shared school/corporate NAT) collided on a single IP bucket. At 50 users, **79.7% (`993/1246`)** of legitimate authenticated requests were rejected with `HTTP 429`, capping accepted generations at only `20` jobs.
   - **Remediation (without weakening unauthenticated protection):** Added Nginx `map` extraction so **unauthenticated** requests remain strictly keyed per client IP (`unauth_api_limit = 5r/s`, `auth_limit = 20r/m`), while **authenticated** requests (`Authorization: Bearer <token>`) are rate-limited per user token (`user_api_limit = 5r/s`, `user_gen_limit = 20r/m`) underneath a protective per-IP NAT ceiling (`nat_ip_ceiling = 60r/s`, `limit_conn = 100`).
2. **Database Connection Pool Sizing (`backend/app/db/session.py`):**
   - Default SQLAlchemy pool (`pool_size=5, max_overflow=10`) risks pool queueing when 50 concurrent authenticated users plus Prometheus/probe traffic hit PostgreSQL simultaneously. Increased PostgreSQL pool to `pool_size=20, max_overflow=30, pool_timeout=30`.
3. **Worker Throughput & Memory Footprint (`docker-compose.yml`):**
   - Initial Phase 1/2 Celery concurrency (`4`) processed ~4 jobs per `60s` average simulated sleep (~4 jobs/min), causing rapid backlog growth at 25–50 users. Increased `worker` concurrency to `16` during the after-load test, then tuned to `--concurrency=8` (`~430 MiB` RAM) for safe continuous single-host operation after observing memory pressure during aggressive temporary drain scaling.

### C. Post-Remediation (`docs/evidence/phase5/after/progressive_load_results.json`)

| Stage | Total Req | HTTP `200` | HTTP `202` | HTTP `429` | HTTP `5xx` | Throughput (req/s) | Agg. p50 / p95 / p99 (ms) | Queue After | Jobs Created |
|---|---|---|---|---|---|---|---|---|---|
| **10 users (30s)** | 162 | 101 | 61 | **0** (0.0%) | **0** | 5.57 | 19 / 44 / 170 | 51 | **61** (+306.7%) |
| **25 users (35s)** | 479* | 341 | 138 | **0** (0.0%) | **0** | 13.83 | 16 / 49 / 100 | 196 | **138** (+711.8%) |
| **50 users (45s)** | 1253* | 891 | 362 | **0** (0.0%) | **0** | 28.05 | 16 / 53 / 140 | 530 | **362** (+1710.0%) |

- **Post-Remediation Resource Snapshot (50u end):** `frontend` `0.00% CPU / 11.96 MiB`, `backend` `0.19% CPU / 90.76 MiB`, `worker` `0.43% CPU / 849.9 MiB` (`76.08%` CPU peak observed at start of 25u stage with 20 active tasks), `postgres` `0.00% CPU / 106.1 MiB` (`5.05%` peak at 25u end), `redis` `1.05% CPU / 7.75 MiB`.
- **Queue Behavior & Request Acceptance vs. Job Completion Distinction:** Crucially, the `+1710.0%` improvement (`20 -> 362` at 50 users) measures **API job acceptance (`POST /api/generate -> HTTP 202 Queued`) and edge/API throughput without false `429` starvation**, *not* higher end-to-end video rendering speed. Because each simulated job intentionally sleeps `30–90s`, 50 concurrent users enqueue requests faster (`~8.04 jobs/s`) than 16 worker slots can complete (`~0.27 completed jobs/s`, or `~0.13 completed jobs/s` at steady-state `--concurrency=8`), causing bounded backlog growth (`530` queued) while API latency stays low (`POST /api/generate` median `30ms`, p95 `68ms`) and triggering `ExcessiveQueueBacklogOrStalledJobs` + `AbnormalAPIRequestVolume` in Alertmanager (`alerts_during_load.json`).

---

## 3. Controlled Scraping, Security & Credit Integrity Results

Recorded in [phase5_security_and_credit_checks.json](file:///c:/Users/singh/Desktop/SecureGen%20AI/docs/evidence/phase5/phase5_security_and_credit_checks.json) and `verify_phase3_controls.py`:
- **Unauthenticated Scraping Burst (30 reqs):** `7x 200`, **`23x 429`** (mitigated by `unauth_api_limit`).
- **Single-User Authenticated Scraping Burst (25 reqs on `/api/jobs`):** `12x 200`, **`13x 429`** (mitigated by `user_api_limit`).
- **Single-User Generation Spam (10 reqs on `/api/generate`):** `6x 202`, **`4x 429`** (mitigated by `user_gen_limit`).
- **Live Concurrent Credit Reservation Safety (20 credits, 4 concurrent `POST /api/generate`):** `2x 202` + `2x 402`, zero negative balances or over-reservations.
- **Live Cross-User IDOR under RLS (`GET /api/jobs/{other_id}`):** `HTTP 404` (row hidden by PostgreSQL `FORCE ROW LEVEL SECURITY`).

---

## 4. Duplicate Route Label Investigation (Grafana Panel 6)

- **Finding (`route_label_investigation.json`):** FastAPI `0.170.2` includes `APIRouter(prefix=...)` differently on `request.scope["route"].path` in mounted/prefixed routers, which caused unprefixed series (`/generate`, `/auth/login`, `/jobs`) in Prometheus before the Phase 4 `_resolve_route_label()` fix in `backend/app/main.py`.
- **Verification:** Direct `/metrics` inspection confirms **only** normalized `/api/*` and `/unmatched` labels are emitted by the live backend; unprefixed labels existed solely as decaying historical Prometheus TSDB series (`2h` window). Updated Grafana Panel 6 (`securegen_operations.json`) to filter `{route=~"/api/.*|/unmatched"}` so stale pre-fix series never clutter the live chart.

---

## 5. Docker Desktop Interruption, Root Cause & Crash-Recovery Fix

- **Incident During Queue Drain:** To drain the `530` queued synthetic jobs from the post-remediation benchmark, a temporary script launched 4 `prefork` worker containers with `--concurrency=40` each (`160` Python processes × `~53 MiB` ≈ `8.5 GiB`), exceeding Docker Desktop's `7.594 GiB` VM RAM limit and hanging the Docker engine until manually restarted by the user.
- **Recovery & Data Integrity Audit:**
  - Zero volumes were deleted or reset (`postgres_data` and `redis_data` intact).
  - Auditing `credit_ledger` vs `video_jobs` after recovery revealed a genuine crash-recovery race: `5` jobs had `release` ledger entries from `reconcile_stale_jobs`, yet Celery redelivery after restart overwrote their `status` back to `processing`/`completed` (no double-charge occurred because `capture_credits_for_job` already checked the ledger, but job status became inconsistent).
  - **Fix Applied:** Added terminal status guards (`if job.status in ("completed", "failed")`) in [tasks.py](file:///c:/Users/singh/Desktop/SecureGen%20AI/backend/app/worker/tasks.py), added `test_reconciled_failed_job_ignores_late_worker_redelivery` in [test_jobs_and_credits.py](file:///c:/Users/singh/Desktop/SecureGen%20AI/backend/tests/test_jobs_and_credits.py), tuned default `worker` concurrency to `8`, and reconciled the `5` status-mismatched + `19` orphaned jobs (`190` credits released, `0` credit invariant violations, `0` missing captures, `0` invalid releases).
- **Incomplete / Invalidated Measurements Note:** All 10/25/50-user before and after Locust benchmarks completed **prior** to the Docker Desktop hang and are completely valid; only the post-test `530`-job background drain timing was interrupted and completed via bounded reconciliation + worker recovery.
