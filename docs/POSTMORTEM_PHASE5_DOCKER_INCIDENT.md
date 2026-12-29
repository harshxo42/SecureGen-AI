# Blameless Incident Postmortem — Phase 5 Docker Desktop Memory Exhaustion & Worker Recovery

> **Evidence Integrity Note:** This postmortem documents the **actual operational incident** encountered during Phase 5 background queue draining on `2026-12-29`. Measured counts (`7.594 GiB` VM RAM, `19` reconciled jobs, `5` status-mismatched jobs, `796 completed / 112 failed / 908 reserve`, `0` violations) come directly from observed Docker, PostgreSQL, and Prometheus outputs; per-process pre-hang RAM (`~53 MiB x 160 = ~8.5 GiB`) is explicitly marked as an engineering estimate computed from observed container process footprints.

---

## 1. Incident Summary

| Field | Fact |
|---|---|
| **Incident ID** | `INC-LOCAL-P5-001` |
| **Severity** | `SEV-2` (Local Docker environment became unresponsive during post-benchmark synthetic queue drain; no data volume lost) |
| **Root Cause** | Unbounded temporary Celery prefork scaling (`4` temporary containers × `--concurrency=40` = `160` Python processes, estimated `~8.5 GiB`) exceeded the Docker Desktop Linux VM memory limit (`7.594 GiB` measured via `docker info`) |
| **Impact** | Docker engine daemon hung (`docker ps` / `docker-compose` timed out), temporary API & synthetic probe unavailability until manual Docker Desktop restart; **19** in-flight/queued synthetic benchmark jobs interrupted and **5** status-mismatched jobs uncovered |
| **Financial / Ledger Impact** | **Zero double-charges and zero negative balances** (`0` credit invariant violations across all accounts and ledger entries) |
| **Latent Software Defect Discovered** | Late Celery task redelivery after stale-job reconciliation could overwrite `VideoJob.status` from `failed` back to `processing`/`completed`, even though `CreditLedger` blocked double charging |
| **Resolution** | Manual Docker Desktop restart, bounded worker concurrency (`--concurrency=8`), terminal-status guard remediation in [tasks.py](../backend/app/worker/tasks.py), regression test added, and full PostgreSQL/Redis reconciliation |

---

## 2. Timeline of Facts (Measured Sequence — 2026-12-29)

1. **Before Incident (Measured):** All progressive load tests (`10`, `25`, `50` concurrent synthetic users, both baseline and post-remediation) completed cleanly and wrote raw artifacts to `docs/evidence/phase5/baseline/` and `docs/evidence/phase5/after/`. At the end of the 50-user post-remediation stage, `530` synthetic `30–90s` video generation jobs remained queued in Redis.
2. **Trigger Action (Measured Root Cause):** To drain the `530`-job backlog faster than `--concurrency=16` (`~0.27 jobs/s`), 4 temporary Celery `prefork` containers were started with `--concurrency=40` each (`160` total worker child processes) without host memory headroom checks.
3. **Failure Mode (Measured Impact / Estimated Memory):** Each prefork Python worker loads FastAPI/SQLAlchemy/Celery libraries (`~53 MiB` estimated RSS per child -> `160 * ~53 MiB ≈ ~8.5 GiB` estimated total), surpassing Docker Desktop's `7.594 GiB` Linux VM RAM cap (`docker info`). Linux OOM pressure / swap thrashing inside the VM caused the Docker daemon API pipe to freeze and stop responding to CLI requests.
4. **Recovery Trigger:** Candidate performed a manual restart of Docker Desktop on Windows and confirmed `docker version` and `docker-compose ps` responded with all 12 persistent project containers running and volumes (`postgres_data`, `redis_data`) intact.
5. **Post-Restart Audit (Measured):**
   - Inspecting orphaned/temporary workers and stale jobs found `0` remaining orphaned temporary containers after cleanup, **`19` stalled jobs** needing reconciliation (`190` reserved credits released cleanly), and **`5` jobs** where `credit_ledger` already held a valid `release` entry from `reconcile_stale_jobs`, yet late Celery redelivery after worker restart had overwritten `video_jobs.status` back to `processing`/`completed`.
   - Note: Zero double charges occurred because [credit_service.py](../backend/app/services/credit_service.py) enforces unique `(job_id, entry_type, attempt_number)` checks and `capture_credits_for_job` refuses capture once released.
6. **Code Remediation & Final Verification (Measured):**
   - Added terminal-status guard (`if job.status in ("completed", "failed")`) in `backend/app/worker/tasks.py`.
   - Added regression test `test_reconciled_failed_job_ignores_late_worker_redelivery` in `backend/tests/test_jobs_and_credits.py`.
   - Configured steady-state `worker` concurrency to `--concurrency=8` in `docker-compose.yml` (`~430 MiB` measured worker memory footprint).
   - Verified final DB parity: **`796 completed` == `796 capture`**, **`112 failed` == `112 release`**, **`908 reserve`**, **`0` queued/processing**, **`0` credit invariant violations**.

---

## 3. Root Cause & Latent Race Condition Analysis

### A. Infrastructure Root Cause: Unbounded Prefork Concurrency on Fixed VM Memory
Celery's default `prefork` pool spawns `N` independent OS processes (`N = --concurrency`). Unlike thread/gevent pools, memory scales nearly linearly with `N`. Launching `160` simultaneous prefork children inside a `7.594 GiB` shared VM left zero headroom for `postgres`, `redis`, `backend`, `synthetic-probe`, Prometheus, and Grafana.

### B. Software Root Cause Discovered: Missing Terminal-State Guard on Celery Redelivery
When Redis/Celery experiences an ungraceful worker disconnect (broker `visibility_timeout` or container freeze), Celery re-delivers unacknowledged tasks upon restart:
- Meanwhile, Celery Beat (`reconcile_stale_jobs`) marked jobs exceeding `STALE_JOB_TIMEOUT_SECONDS` as `failed` and released their `10` reserved credits.
- Previously, `generate_video_task` exited only if `job.status == "completed"`, allowing a redelivered task for a reconciled `failed` job to set `status = "processing"` and attempt completion.
- Although the append-only `credit_ledger` prevented double charges, the job status column drifted out of sync with financial reality until corrected.

---

## 4. Preventive & Corrective Actions

| Action | Status | Details |
|---|---|---|
| **Enforce Terminal-Status Guard in `tasks.py`** | **Done** | Reject late Celery deliveries when `job.status in ("completed", "failed")` (`backend/app/worker/tasks.py`). |
| **Add Crash-Recovery Regression Test** | **Done** | `test_reconciled_failed_job_ignores_late_worker_redelivery` passes in CI/pytest (`pytest_phase6.txt`). |
| **Bound Default Worker Concurrency (`8`)** | **Done** | `docker-compose.yml` keeps `--concurrency=8` (~`430 MiB`), leaving >`5.5 GiB` VM headroom. |
| **Document Memory-Safe Draining & Emergency Recovery** | **Done** | Added dedicated Docker VM Memory Exhaustion and Queue Drain runbooks in [docs/RUNBOOKS.md](RUNBOOKS.md). |
| **Evaluate Eventlet / Threads Pool for I/O-Bound Sim Workers** | **Backlog (Phase 7+)** | For real external rendering API calls (I/O-bound), threads/gevent or Kubernetes HPA autoscaling avoids per-process Python RAM overhead. |

---

## 5. Remaining Operational Limitations

1. **Simulated CPU/Sleep Workloads:** With `30–90s` simulated rendering per slot at `--concurrency=8`, continuous sustained intake above `~8 jobs/min` will queue in Redis by design rather than overcommitting VM memory.
2. **Docker Desktop Single-VM Ceiling:** Load tests exceeding 50 concurrent users or high worker counts require either multi-node orchestrators or higher Docker Desktop VM memory allocation.
3. **Evidence Preservation:** Because the Docker restart interrupted the post-benchmark queue drain *after* all 10/25/50-user before/after Locust benchmarks completed, all reported latency/throughput measurements remain intact, while post-benchmark backlog clearing timing is explicitly excluded from throughput claims.
