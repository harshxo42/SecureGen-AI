# Blameless Incident Postmortem — Frontend API Origin Misconfiguration (EDXSO Task 5 Scenario)

> **Document Scope:** This blameless postmortem covers the **EDXSO Assignment 1 (Task 5 / Page 1) incident scenario** (`10:05–14:10 IST`, 312 failed video generations), combined with the actual measured detection and recovery benchmarks verified on **SecureGen AI** in [Phase 2](evidence/phase2/fictional_incident_detection.json). Scenario metrics (`312` failed attempts, `245` affected users, `14:10 IST` timestamps) are explicitly taken from the assignment brief and are distinguished from local SecureGen AI validation measurements (`71.07s` alert firing, `45.11s` recovery).

---

## 1. Incident Summary

| Field | Details |
|---|---|
| **Incident ID** | `INC-EDXSO-001` (Assignment Reference Scenario) |
| **Severity** | `SEV-1` (Core revenue-generating user journey 100% unavailable) |
| **Incident Window (Scenario)** | `10:05 IST – 14:10 IST` (**4 hours 05 minutes** total duration) |
| **Root Cause** | Frontend deployment hardcoded `http://localhost:8000/api` as the backend base URL instead of the relative `/api` reverse-proxy path |
| **User Impact (Scenario)** | **312 failed video generation clicks** across **245 distinct users**; sign-ups and static page loads continued normally, masking the outage |
| **Detection Blind Spot** | Backend health checks (`HTTP 200`), backend error rates (`0%` 5xx), and server logs remained healthy because browser XHR/Fetch calls failed inside client browsers before reaching Nginx or FastAPI |
| **Resolution** | Rebuilt frontend bundle with `VITE_API_BASE_URL=/api`, verified relative-origin routing through Nginx edge proxy, and deployed synthetic Playwright browser monitoring |

---

## 2. Timeline of Events (Assignment Scenario — IST)

| Time (IST) | Event & Observation | Telemetry / Visibility Gap |
|---|---|---|
| **10:05** | Frontend build deployed with `VITE_API_BASE_URL=http://localhost:8000/api`. Users loading the production SPA receive JavaScript pointing generation requests to their own loopback interface. | CI pipeline lacked an artifact check scanning built JS assets for `localhost:8000`. |
| **10:05 – 12:30** | New users continue signing up (earlier auth flow or cached session), while **every click on "Generate Video" fails in the browser** (`ERR_CONNECTION_REFUSED` / CORS block). Backend `/api/health` stays `200 OK`; Prometheus `5xx` error rate stays `0%`. | Backend-only metrics cannot observe requests that never cross the public edge. |
| **12:45** | Customer support tickets and user complaints escalate regarding broken generation buttons and uncertainty over credit deductions. | No synthetic browser alert existed to detect broken client journeys within 5 minutes. |
| **13:20** | On-call engineer investigates backend API and Celery workers; worker heartbeats, PostgreSQL, Redis, and `/api/health/ready` all report healthy, delaying diagnosis. | Troubleshooting focused on server logs instead of browser network traces. |
| **13:48** | Engineer reproduces issue in browser DevTools Network tab and discovers requests targeting `http://localhost:8000/api`. | — |
| **14:02** | Rebuilt frontend with relative `/api` path and rolled out updated edge static bundle. | — |
| **14:10** | Verified generation flow end-to-end; declared incident resolved. Post-incident audit initiated for all **312** failed generation attempts across **245** users. | Total customer-facing outage: **4h 05m**. |

---

## 3. Root Cause Analysis & Why Monitoring Missed It

### Primary Cause: Build-Time Environment Drift in SPA Assets
Vite embeds `VITE_*` variables statically into compiled client JavaScript during `vite build`. When `VITE_API_BASE_URL=http://localhost:8000/api` (a local-dev fallback) was compiled into the deployment bundle:
1. End-user browsers attempted to send `POST http://localhost:8000/api/generate` to **the user's own device** rather than the application origin (`:3000` / edge domain).
2. The request failed client-side at TCP/CORS before ever reaching Nginx or FastAPI.

### Why Server-Side Monitoring Stayed Green ("Silent Failure")
- **Health Checks Passed:** `GET /api/health` and `/api/health/ready` returned `200 OK`.
- **Zero 5xx Alerts:** Because FastAPI never received the broken `POST /api/generate` calls, `securegen_http_requests_total{status_class="5xx"}` remained at `0%`.
- **Partial Availability Masked Outage:** User registrations succeeded or static UI rendered normally, creating false confidence in backend uptime dashboards.

---

## 4. Implementation Impact & Financial / Credit Exposure Assessment

In an unsafe system without pre-flight validation or atomic ledger transitions, failed UI calls or partial retries risk:
1. **Orphaned Reservations:** Requests that *partially* reach the backend before proxy/timeout failure could leave `credits_reserved > 0` without completing.
2. **Duplicate Retries by Frustrated Users:** Clicking "Generate Video" repeatedly when UI errors appear can submit multiple concurrent charges unless protected by `Idempotency-Key` headers.
3. **Customer Trust Erosion:** Even when zero credits were deducted (`ERR_CONNECTION_REFUSED`), users perceived silent failures or feared lost credits.

In **SecureGen AI**, the implemented backend credit engine mitigates financial loss for any request that *does* reach the API via:
- Atomic `reserve -> capture / release` transitions backed by PostgreSQL `CHECK` constraints (`credits_reserved <= credits_balance`) and unique `(job_id, entry_type, attempt_number)` ledger entries.
- Mandatory client `Idempotency-Key` deduplication.

---

## 5. Credit & Job Reconciliation Plan (For the 312 Failed Generations)

When an incident affects **312** generation attempts across **245** accounts during a known UTC/IST window (`T_start` to `T_end`), engineering executes a read-only audit first, followed by idempotent compensation:

### Step 1: Identify Any Orphaned `queued` / `processing` Jobs & Unreleased Reservations
Run a bounded audit query as a privileged maintenance role inside PostgreSQL:

```sql
-- Audit jobs created during the incident window that have not reached terminal completed/failed parity
SELECT j.id AS job_id,
       j.user_id,
       j.status,
       j.credit_cost,
       j.attempt_number,
       j.created_at,
       EXISTS (
           SELECT 1 FROM credit_ledger l
           WHERE l.job_id = j.id AND l.entry_type = 'capture'
       ) AS has_capture,
       EXISTS (
           SELECT 1 FROM credit_ledger l
           WHERE l.job_id = j.id AND l.entry_type = 'release'
       ) AS has_release
FROM video_jobs j
WHERE j.created_at BETWEEN '2026-12-29T04:35:00Z' AND '2026-12-29T08:40:00Z'
ORDER BY j.created_at;
```

### Step 2: Reconcile Stale Reservations via Built-in Maintenance Routine
Invoke the idempotent backend reconciler (`backend/app/services/credit_service.py` -> `reconcile_stale_jobs`), which transitions stalled jobs to `failed` and records compensating `release` entries while leaving already-released or captured jobs untouched:

```powershell
docker-compose exec -T backend python -c "from app.services.credit_service import reconcile_stale_jobs; print(reconcile_stale_jobs())"
```

### Step 3: Verify Zero Invariant Violations Across All 245 Affected Accounts
Confirm post-reconciliation financial parity:
- Every `reserve` entry without a matching `capture` has exactly one `release`.
- Every `user.credits_reserved` equals the sum of active non-terminal `queued`/`processing`/`retry_queued` job costs (`0` once drained).
- No negative `credits_balance` or `credits_reserved < 0` rows exist.

---

## 6. Corrective & Preventive Actions (`>= 5` Tracked Items)

| Action ID | Corrective Action | Owner | Priority | Verification Status in SecureGen AI |
|---|---|---|---|---|
| **CAP-01** | **Deploy Headless-Browser Synthetic User Journey (`synthetic-probe`)**: Automate Chromium sign-in + "Generate Video Ad" click every `30s` and detect browser requests hitting wrong origins (`localhost:8000`). | SRE / Monitoring | **P0** | **Implemented & Verified.** `GenerationUserJourneyFailure` fired in **`71.07s`** (< 5 min target) during controlled misconfiguration test ([fictional_incident_detection.json](evidence/phase2/fictional_incident_detection.json)). |
| **CAP-02** | **Add CI Bundle Hygiene Gate**: Fail CI/CD builds if `dist/assets/*.js` contains `localhost:8000`, `.map` sourcemaps, or leaked server prompt phrases. | DevSecOps | **P0** | **Implemented & Verified.** Enforced in [.github/workflows/ci-security.yml](../.github/workflows/ci-security.yml) (`app-and-ip-hygiene` job) and [scripts/run_security_scans.ps1](../scripts/run_security_scans.ps1). |
| **CAP-03** | **Default Frontend API Base URL to Relative `/api`**: Remove direct backend port `:8000` from production Nginx/Vite defaults and bind `backend:8000` strictly internal. | Frontend / DevOps | **P0** | **Implemented & Verified.** `frontend/Dockerfile` defaults to `/api`; host port `8000` is closed (`SEC-01`). |
| **CAP-04** | **Verify Post-Deploy Recovery & Alert Resolution SLAs**: Validate synthetic check recovers `< 60s` after rollout before closing change windows. | Release Eng | **P1** | **Implemented & Verified.** Measured recovery time **`45.11s`** after restoring clean frontend image. |
| **CAP-05** | **Enforce Idempotent Reservations & Stale-Job Reconciliation**: Ensure UI retries use `Idempotency-Key` and Celery Beat clears abandoned jobs every `120s`. | Backend Eng | **P1** | **Implemented & Verified.** Tested in [test_jobs_and_credits.py](../backend/tests/test_jobs_and_credits.py) (`16` tests passing). |
| **CAP-06** | **Maintain Incident Runbooks for Silent Frontend Failures**: Train responders to check synthetic browser probes and DevTools console immediately alongside `/api/health`. | Operations | **P2** | **Implemented.** Documented in [docs/RUNBOOKS.md](RUNBOOKS.md). |

---

## 7. Blameless Takeaways

- **Do not treat backend health checks as proof of customer usability.** A frontend routing defect broke 100% of generations while every server telemetry signal stayed green.
- **Prevent configuration drift at build time AND runtime:** Both CI bundle scanning (prevention) and Chromium synthetic probing (detection within `71.07s`) are now automated, shrinking hypothetical mean-time-to-detect (MTTD) from `> 3 hours` down to **`~1.2 minutes`**.
