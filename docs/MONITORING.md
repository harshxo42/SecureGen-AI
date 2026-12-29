# Monitoring, Alerting & Operational Visibility

This document describes the Phase 2 observability stack for **SecureGen AI**, covering Prometheus metrics, Grafana provisioning, Alertmanager rules, structured JSON logging, and measured incident detection results.

---

## 1. Access URLs & Isolation

| Service | Local URL | Network Isolation | Notes |
|---|---|---|---|
| **Grafana** | `http://localhost:3001` | Bound to `127.0.0.1:3001` (`monitoring_net`) | Dashboard: **SecureGen AI — Production Operations** (`uid: securegen-prod-ops`). Login via `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` in `.env`. |
| **Prometheus** | `http://localhost:9090` | Bound to `127.0.0.1:9090` (`monitoring_net`) | Scrapes backend, Redis exporter, Celery exporter, synthetic probe, and self every `15s`. |
| **Alertmanager** | `http://localhost:9093` | Bound to `127.0.0.1:9093` (`monitoring_net`) | Receives firing/resolved alert notifications from Prometheus. |
| **Backend `/metrics`** | Internal `http://backend:8000/metrics` (`localhost:8000/metrics` in Phase 1/2 dev) | `monitoring_net` | Bounded-label Prometheus metrics endpoint. |
| **Exporters & Probe** | Internal only (`redis-exporter:9121`, `celery-exporter:9808`, `synthetic-probe:9115`) | `backend_net` / `edge_net` / `monitoring_net` | No host ports exposed. |

---

## 2. Collected Metrics (Bounded Labels Only)

No user IDs, job IDs, JWTs, email addresses, or product briefs are placed in Prometheus labels.

| Metric | Type | Labels | Purpose |
|---|---|---|---|
| `securegen_http_requests_total` | Counter | `method`, `route`, `status_class` | Request throughput & HTTP `4xx`/`5xx` error rate (`route` uses FastAPI route templates or `/unmatched`). Pre-initializes `4xx`/`5xx` baseline series so zero-error intervals evaluate to `0%` when healthy and `No data` if backend is down. |
| `securegen_http_request_duration_seconds` | Histogram | `method`, `route` | API latency quantiles (`p50`, `p95`, `p99`). |
| `securegen_redis_queue_length` | Gauge | — | Current `LLEN celery` depth in Redis. |
| `securegen_jobs_by_status` | Gauge | `status` (`queued`, `processing`, `completed`, `failed`) | Live job counts from PostgreSQL. |
| `securegen_jobs_stale_count` | Gauge | — | Jobs in `queued`/`processing` exceeding `STALE_JOB_TIMEOUT_SECONDS`. |
| `securegen_workers_online` | Gauge | — | Live Celery workers publishing a 25s TTL Redis heartbeat every 10s. |
| `securegen_job_processing_duration_seconds` | Histogram | — | Completed job processing duration distribution (`1s`..`120s` buckets). |
| `securegen_credit_ledger_events_total` | Counter | `entry_type` (`grant`, `reserve`, `capture`, `release`) | Credit lifecycle event counts. |
| `securegen_credit_ledger_volume_total` | Counter | `entry_type` | Cumulative credit volume moved per lifecycle stage. |
| `securegen_credits_currently_reserved` | Gauge | — | Active reserved credits held across users. |
| `securegen_dependency_up` | Gauge | `dependency` (`postgres`, `redis`) | Live backend connectivity to PostgreSQL and Redis. |
| `securegen_synthetic_frontend_up` | Gauge | — | Headless Chromium root page load status (`1`/`0`). |
| `securegen_synthetic_generate_success` | Gauge | — | Headless Chromium end-to-end sign-in + Generate Video Ad click status (`1`/`0`). |
| `securegen_synthetic_frontend_api_mismatch` | Gauge | — | `1` if browser attempted `localhost:8000` / wrong API origin. |
| `celery_task_succeeded_total` / `celery_task_failed_total` / `celery_worker_up` | Counter/Gauge | Celery task/worker labels | Real-time Celery event telemetry via `celery-exporter`. |

---

## 3. Grafana Panel Verification (`SecureGen AI — Production Operations`)

- **Panel 7 (`HTTP Error Rate (4xx & 5xx)`) Fix:** Initially showed `No data` because `4xx`/`5xx` label combinations did not exist until an error occurred. Updated PromQL to `(100 * ((sum(rate(securegen_http_requests_total{status_class="5xx"}[2m])) or (0 * sum(rate(securegen_http_requests_total[2m])))) / clamp_min(sum(rate(securegen_http_requests_total[2m])), 0.001))) and on() (up{job="securegen-backend"} == 1)` (and matching `4xx` query) plus baseline `4xx`/`5xx` counter initialization in `metrics.py`. Verified that:
  - Healthy zero-error traffic displays **`0%`**.
  - Controlled `401` and `503` errors display actual measured percentages (`12.24%` `4xx`, `15.88%` `5xx`).
  - Stopping `backend` (`up == 0`) evaluates to empty (**`No data`**), distinguishing unavailable targets/missing telemetry from genuine `0%`.
- **Panel 13 (`Active Prometheus Alerts`):** Configured `noValue: "No active alerts"` so healthy intervals show `No active alerts` instead of `No data`.
- All 13 panels were verified against live Prometheus queries ([panel_verification_final.txt](file:///c:/Users/singh/Desktop/SecureGen%20AI/docs/evidence/phase2/panel_verification_final.txt)).

---

## 4. Configured Alert Rules (`infra/prometheus/alerts.yml`)

| Alert | Severity | Condition & Evaluation Window | Purpose & Action |
|---|---|---|---|
| `GenerationUserJourneyFailure` | `critical` | `securegen_synthetic_generate_success == 0 or securegen_synthetic_frontend_api_mismatch == 1` for `30s` | Detects frontend-to-API misconfigurations (e.g., calling `http://localhost:8000/api`) even when backend `/api/health` is healthy. Inspect Nginx proxy config & JS bundle; roll back broken frontend. |
| `HighAPIErrorRate` | `critical` | `5xx` ratio `> 5%` over `2m` with `>= 3` `5xx` responses for `1m` | Detects backend failures. Correlate `request_id` in JSON logs; inspect DB/Redis health. |
| `WorkerUnavailable` | `critical` | `securegen_workers_online == 0` for `30s` | Detects Celery worker crash or shutdown. Inspect `docker-compose logs worker` and restart worker. |
| `ExcessiveQueueBacklogOrStalledJobs` | `warning` | `securegen_redis_queue_length > 20 or securegen_jobs_stale_count > 0` for `1m` | Detects queue saturation or stalled jobs. Check worker concurrency and Beat reconciliation. |
| `DependencyConnectivityLoss` | `critical` | `securegen_dependency_up == 0` for `30s` | Detects PostgreSQL or Redis outage from backend perspective. |

---

## 5. Measured Incident Detection & Alert Verification Results

### A. Fictional Frontend Misconfiguration (`http://localhost:8000/api`)
- **Test Setup:** Built a temporary test frontend image with `VITE_API_BASE_URL=http://localhost:8000/api` and deployed it to `securegen-frontend` while keeping `backend`, `postgres`, `redis`, and `worker` healthy.
- **Observed System State During Incident:**
  - Backend `/api/health/ready` returned `200 OK` (`{"status": "ready", "database": "ok", "redis": "ok"}`).
  - Direct API registration (`POST /api/auth/register`) succeeded with `HTTP 201`.
  - Browser synthetic probe (`securegen-synthetic-probe`) detected the failed browser journey (`api_mismatch=1`) and flipped `securegen_synthetic_generate_success` to `0`.
- **Measured Detection Time:** `GenerationUserJourneyFailure` became `active` in Alertmanager in **`71.07 seconds`** (under the 5-minute / `300s` target).
- **Measured Recovery Time:** After restoring the `/api` frontend image, the alert resolved and the synthetic probe returned healthy (`1`) in **`45.11 seconds`**.
- **Evidence:** [fictional_incident_detection.json](file:///c:/Users/singh/Desktop/SecureGen%20AI/docs/evidence/phase2/fictional_incident_detection.json)

### B. Worker Outage & Queue Backlog Detection
- **Test Setup:** Stopped `securegen-worker` (`docker-compose stop worker`) and enqueued `22` quick synthetic probe jobs (`queue_length = 22 > 20`).
- **Measured Detection Time:** `WorkerUnavailable` fired in **`42.9 seconds`**; `ExcessiveQueueBacklogOrStalledJobs` fired in **`82.95 seconds`**.
- **Measured Recovery Time:** Both alerts resolved in **`15.02 seconds`** after restarting `worker`.
- **Evidence:** [worker_and_backlog_alerts.json](file:///c:/Users/singh/Desktop/SecureGen%20AI/docs/evidence/phase2/worker_and_backlog_alerts.json)

### C. Controlled 4xx, 5xx & `HighAPIErrorRate` Alert Verification
- **4xx Test:** Sent 6 unauthenticated requests (`401`) to `/api/auth/me` across 2 scrape intervals -> measured Panel 7 `4xx Error %` at **`12.24%`**.
- **5xx & `HighAPIErrorRate` Test:** Paused `redis` for `15.41s` and sent 6 requests to `GET /api/health/ready` (returning real `HTTP 503` after fixing `socket_timeout=2` in `health.py`), then unpaused `redis` -> measured Panel 7 peak `5xx Error %` at **`15.88%`**; `HighAPIErrorRate` fired in Alertmanager in **`85.59s`** and resolved back to `0%` at `t+130.7s`.
- **Target-Down (`No data`) Test:** Stopped `backend` until `up{job="securegen-backend"} == 0` -> verified Panel 7 returned `[]` (`No data`) instead of a false `0%`, then restarted `backend` and confirmed `0%` resumed.
- **Evidence:** [error_rate_and_high_error_alert.json](file:///c:/Users/singh/Desktop/SecureGen%20AI/docs/evidence/phase2/error_rate_and_high_error_alert.json)

---

## 6. End-to-End Structured JSON Log Correlation

Nginx (`frontend/nginx.conf`) propagates `X-Request-ID` (`$corr_request_id`) to FastAPI (`backend/app/main.py`), which binds `request_id` and `job_id` into `structlog` contextvars and passes `request_id` to `generate_video_task` in Celery (`backend/app/worker/tasks.py`). Passwords, JWTs, secrets, and product briefs are excluded from logs.

Verified reproducible trace (`request_id: trace-3f5d8f0b1187`, `job_id: d2134ad6-7df7-4d3a-8578-66543407afa0`) captured in [correlated_log_trace.txt](file:///c:/Users/singh/Desktop/SecureGen%20AI/docs/evidence/phase2/correlated_log_trace.txt).
