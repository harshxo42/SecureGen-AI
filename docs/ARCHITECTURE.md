# SecureGen AI — System Architecture & Security Design

This document describes the **actual implemented architecture** of SecureGen AI as deployed in [docker-compose.yml](../docker-compose.yml). No unimplemented cloud or external services are depicted as active runtime dependencies.

## 1. High-Level System Architecture

SecureGen AI separates public ingress, stateless API execution, asynchronous video generation workers, transactional storage, and observability across isolated Docker bridge networks.

Source diagram: [docs/diagrams/01_system_architecture.mmd](diagrams/01_system_architecture.mmd)

```mermaid
flowchart LR
    User["User / Synthetic Browser\n(Authenticated JWT Session)"] -->|"HTTP :3000"| Edge["Edge Layer: Nginx\n- server_tokens off\n- Security Headers (CSP, XFO, nosniff)\n- WAF Filters (403/405)\n- Tiered Rate Limits (429)"]
    Edge -->|"Static SPA\n(No secrets / no sourcemaps)"| SPA["React 18 + TypeScript + Vite\nBuilt Bundle (/usr/share/nginx/html)"]
    Edge -->|"/api/* (X-Request-ID)\nPort 8000 closed to host"| API["FastAPI Backend (:8000)\n- JWT (iss/aud/typ/jti) + RBAC\n- StrictRequestModel (extra=forbid)\n- Redis Invalid-Auth & User Limiter\n- Server-Side Prompt IP Logic"]

    API -->|"edge_net / backend_net\nsecuregen_runtime (NOBYPASSRLS)"| PG[("PostgreSQL 16\n- FORCE ROW LEVEL SECURITY\n- CHECK & Unique Ledger Constraints\n- get_metrics_snapshot()")]
    API -->|"backend_net\n(internal: true)"| Redis[("Redis 7\n- Celery Broker (DB 0)\n- Result Backend (DB 1)\n- Rate-Limit & Heartbeat Keys")]

    Redis -->|"Task Queue"| Worker["Celery Worker\n(--concurrency=8, securegen_worker)\n- 30-90s Simulated Generation\n- Terminal Status Guards\n- Idempotent Credit Capture/Release"]
    Beat["Celery Beat\n(Every 120s)"] -->|"reconcile_stale_jobs_task"| Redis
    Worker --> PG

    Probe["Playwright Synthetic Probe\n(Headless Chromium, every 30s)"] -->|"Exercises real UI\nrole=probe"| Edge
    Prom["Prometheus (:9090, 127.0.0.1)\n15s Scrape"] -->|"Scrapes /metrics"| API
    Prom -->|"Scrapes :9115"| Probe
    Prom -->|"Scrapes :9121"| RE["Redis Exporter"]
    Prom -->|"Scrapes :9808"| CE["Celery Exporter"]
    RE --> Redis
    CE --> Redis
    Prom -->|"8 Alert Rules\n(5 Ops + 3 Sec)"| AM["Alertmanager (:9093, 127.0.0.1)"]
    Grafana["Grafana (:3001, 127.0.0.1)\n13-Panel Operations Dashboard"] -->|"PromQL"| Prom
```

### Runtime Services (12 Containers)

| Container | Role | Network(s) | Host Exposure |
|---|---|---|---|
| `securegen-frontend` | React SPA + hardened Nginx reverse proxy & WAF | `edge_net` | `0.0.0.0:3000 -> 80` |
| `securegen-backend` | FastAPI API, JWT/RBAC, rate-limiter, `/metrics` | `edge_net`, `backend_net`, `monitoring_net` | Internal `:8000` only |
| `securegen-worker` | Celery worker (`--concurrency=8`), video simulation & ledger capture/release | `backend_net` | None |
| `securegen-beat` | Celery Beat scheduler (runs `reconcile_stale_jobs_task` every 120s) | `backend_net` | None |
| `securegen-postgres` | PostgreSQL 16 with RLS, CHECK constraints, and migration/runtime/worker roles | `backend_net` | None |
| `securegen-redis` | Redis 7 broker, result backend, rate-limit counters, worker heartbeats | `backend_net` | None |
| `securegen-synthetic-probe` | Headless Chromium Playwright probe + Prometheus exporter | `edge_net`, `monitoring_net` | None (`:9115` internal) |
| `securegen-prometheus` | Metrics scraper & rule evaluator (5 ops + 3 security alert rules) | `monitoring_net` | `127.0.0.1:9090 -> 9090` |
| `securegen-grafana` | Provisioned 13-panel operations dashboard | `monitoring_net` | `127.0.0.1:3001 -> 3000` |
| `securegen-alertmanager` | Alert grouping and webhook routing receiver | `monitoring_net` | `127.0.0.1:9093 -> 9093` |
| `securegen-redis-exporter` | Exports Redis & queue lengths (`list_length`) | `backend_net`, `monitoring_net` | None (`:9121` internal) |
| `securegen-celery-exporter` | Exports Celery task success/failure/runtime events | `backend_net`, `monitoring_net` | None (`:9808` internal) |

---

## 2. Network Segmentation & Trust Boundaries

All data stores (`postgres`, `redis`) and asynchronous workers (`worker`, `beat`) reside strictly on `backend_net` (`internal: true` — no default external route). Port `8000` is never published to the host, preventing edge bypass.

Source diagram: [docs/diagrams/02_security_trust_boundaries.mmd](diagrams/02_security_trust_boundaries.mmd)

```mermaid
flowchart TB
    subgraph Untrusted["Zone 0: Untrusted Host / Client"]
        Client["Browser / API Client / Controlled Scraper"]
    end

    subgraph EdgeNet["Zone 1: edge_net (Exposed Host Port :3000 Only)"]
        Nginx["Nginx Edge Reverse Proxy (:3000)\nControls: WAF (403/405), 1MB Body Cap,\nJWT-Format & IP Rate Limits (429),\nCSP/XFO/nosniff, /metrics Blocked (403)"]
        Probe["synthetic-probe\n(edge_net + monitoring_net)"]
    end

    subgraph AppBoundary["Zone 2: Application & Monitoring Bridge"]
        API["FastAPI Backend (:8000 internal only)\nControls: JWT Claims + DB Role Match,\nRedis Bad-Auth & User Limits (429),\nextra=forbid, Sanitized Errors,\nServer-Side Prompts"]
        Mon["Prometheus (127.0.0.1:9090)\nGrafana (127.0.0.1:3001)\nAlertmanager (127.0.0.1:9093)\nExporters (internal)"]
    end

    subgraph BackendNet["Zone 3: backend_net (internal: true — No Internet Egress)"]
        PG[("PostgreSQL 16 (5432 internal)\n- securegen_app (Migrations Only)\n- securegen_runtime (NOBYPASSRLS + RLS)\n- securegen_worker (BYPASSRLS)\n- Append-Only credit_ledger")]
        Redis[("Redis 7 (6379 internal)\nQueue + Rate Limits + Heartbeats")]
        Worker["Celery Worker & Beat\n(Non-root appuser 10001)"]
    end

    Client -->|"HTTP :3000\n(Port 8000 Refused)"| Nginx
    Nginx -->|"Proxy /api/* + X-Request-ID"| API
    Probe -->|"UI Check"| Nginx
    API -->|"Transaction-local RLS\nset_config(app.current_user_id)"| PG
    API --> Redis
    Worker --> Redis
    Worker --> PG
    Mon -.->|"monitoring_net Scrapes"| API
    Mon -.->|"monitoring_net Scrapes"| Probe
```

---

## 3. Authentication, Rate Limiting & PostgreSQL RLS Flow

Every API request traverses two enforcement tiers:
1. **Nginx Edge ([frontend/nginx.conf](../frontend/nginx.conf)):** Blocks scanners, disallowed HTTP methods (`405`), oversized bodies (`>1m`), and `/metrics` (`403`); validates syntactic 3-part JWT format before assigning per-token rate buckets so arbitrary strings cannot evade `unauth_api_limit`.
2. **FastAPI + Redis + PostgreSQL ([backend/app/api/deps.py](../backend/app/api/deps.py), [backend/app/core/rate_limit.py](../backend/app/core/rate_limit.py), [backend/app/db/rls.py](../backend/app/db/rls.py)):** Tracks invalid/forged tokens per IP in Redis (`rl:bad_auth:<ip>`, threshold `>10 / 60s -> 429`), verifies JWT claims (`iss`, `aud`, `typ="access"`, `exp`) and active DB `role`, enforces per-verified-user limits (`rl:user:api:<user_id>`), and binds transaction-local PostgreSQL RLS settings via `set_config(..., true)`.

Source diagram: [docs/diagrams/03_auth_rls_isolation_flow.mmd](diagrams/03_auth_rls_isolation_flow.mmd)

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant N as Nginx Edge (:3000)
    participant A as FastAPI API (deps.py)
    participant R as Redis Rate Limiter
    participant P as PostgreSQL (RLS)

    C->>N: GET/POST /api/* (Authorization: Bearer <token>)
    alt Missing or non-3-part JWT format
        N-->>N: Key by $binary_remote_addr (unauth_api_limit 5r/s)
    else Syntactic 3-part JWT
        N-->>N: Key by token (user_api_limit / user_gen_limit) + nat_ip_ceiling
    end
    N->>A: Forward request + X-Real-IP + X-Request-ID

    A->>R: Check rl:bad_auth:<ip> (>10 failures in 60s?)
    alt Excessive invalid tokens from IP
        R-->>A: Count > 10
        A-->>C: HTTP 429 Too Many Requests (Retry-After: 60)
    end

    A->>A: decode_access_token() (HS256, iss, aud, typ=access, exp)
    alt Invalid / Expired / Forged JWT
        A->>R: Increment rl:bad_auth:<ip> + record_auth_failure
        A-->>C: HTTP 401 Unauthorized (or 429 if >10)
    end

    A->>P: BEGIN + set_config('app.current_user_id', uid, true)
    P->>P: RLS Policy enforces id = current_user_id
    P-->>A: User row (verified active & role == token_role)
    A->>R: Check rl:user:api:<user_id> (120 req/10s)
    A->>P: SELECT set_config('app.current_role', user.role, true)
    A->>P: Query tenant-owned products / jobs / ledger (FORCE RLS)
    P-->>A: Only rows owned by current_user_id (or all if admin)
    A-->>C: HTTP 200 / 202 (403/404 for cross-tenant IDs)
```

---

## 4. Asynchronous Job Queue & Credit Reservation Lifecycle

Credits follow a strict **reserve -> capture / release** financial state machine (`CREDIT_COST_PER_VIDEO = 10`). Proprietary video script templates live strictly server-side inside [backend/app/services/prompt_service.py](../backend/app/services/prompt_service.py) and are never returned to clients.

Source diagram: [docs/diagrams/04_async_job_credit_lifecycle.mmd](diagrams/04_async_job_credit_lifecycle.mmd)

```mermaid
stateDiagram-v2
    [*] --> Queued: POST /api/generate (Idempotency-Key) + Reserve 10 credits (credits_reserved += 10)
    Queued --> Processing: Celery Worker picks task + Check terminal guard + Set started_at
    Processing --> Completed: 30-90s sim finishes -> capture_credits_for_job() (balance -= 10, reserved -= 10)
    Processing --> RetryQueued: Transient failure (retry_count < max_retries) -> Exponential backoff
    RetryQueued --> Processing: Same attempt_number (No extra reserve)
    Processing --> Failed: Exhausted retries or simulated failure -> release_credits_for_job() (reserved -= 10)
    Queued --> Failed: Celery Beat reconcile_stale_jobs (>600s) -> release_credits_for_job()
    Processing --> Failed: Celery Beat reconcile_stale_jobs (>600s) -> Terminal guard blocks late redelivery
    Failed --> Queued: POST /api/jobs/{id}/retry -> attempt_number += 1 + New reserve
    Completed --> [*]
```

---

## 5. Monitoring, Synthetic Probe & Alerting Architecture

Prometheus scrapes 5 targets every 15s and evaluates 8 alert rules (5 operational, 3 security). Because backend API metrics cannot detect a broken frontend API URL, `synthetic-probe` runs a real headless Chromium Playwright session every 30s through `http://frontend/api`.

Source diagram: [docs/diagrams/05_monitoring_alerting_architecture.mmd](diagrams/05_monitoring_alerting_architecture.mmd)

```mermaid
flowchart LR
    subgraph Targets["Monitored Targets"]
        BE["FastAPI /metrics\n(HTTP, Latency, Jobs, Credits,\nAuth Failures, Admin, Heartbeats)"]
        RE["Redis Exporter (:9121)\nQueue Length & Broker Health"]
        CE["Celery Exporter (:9808)\nTask Success / Failure Events"]
        SP["Playwright Synthetic Probe (:9115)\nHeadless Chromium UI Sign-in + Generate"]
    end

    Prom["Prometheus (:9090)\n15s Scrape & Rule Eval"]
    BE --> Prom
    RE --> Prom
    CE --> Prom
    SP --> Prom

    Prom -->|"5 Operational Alerts\n(GenerationUserJourneyFailure <5m,\nWorkerUnavailable, HighAPIErrorRate,\nExcessiveQueueBacklogOrStalledJobs,\nDependencyConnectivityLoss)"| AM["Alertmanager (:9093)"]
    Prom -->|"3 Security Alerts\n(RepeatedAuthorizationFailures,\nAbnormalAPIRequestVolume,\nUnexpectedAdminActivity)"| AM

    Graf["Grafana (:3001)\nSecureGen AI — Production Operations\n(13 Live Panels)"] -->|"PromQL"| Prom
```

---

## 6. DevSecOps CI/CD & Local Security Gate Pipeline

All security gates defined in [.github/workflows/ci-security.yml](../.github/workflows/ci-security.yml) mirror the local runner [scripts/run_security_scans.ps1](../scripts/run_security_scans.ps1). Note that GitHub Actions execution is not triggered remotely until the repository is pushed; local gate execution provides verified pre-push parity.

Source diagram: [docs/diagrams/06_devsecops_cicd_pipeline.mmd](diagrams/06_devsecops_cicd_pipeline.mmd)

```mermaid
flowchart LR
    Push["Git Push / PR to main\n(.github/workflows/ci-security.yml)"] --> Secrets["Job 1: Gitleaks Secret Scan\n[BLOCKING exit 1]"]
    Push --> Deps["Job 2: Dependency Scans\n- pip-audit [BLOCKING]\n- npm audit high [BLOCKING]\n- npm audit low [WARN]"]
    Push --> Tests["Job 3: App & IP Hygiene Tests\n- pytest -v [BLOCKING]\n- tsc + vite build\n- No .map / localhost:8000 / prompts [BLOCKING]"]

    Secrets --> Images["Job 4: Container & IaC Scans (Trivy)\n- Backend CRITICAL ignore-unfixed [BLOCKING]\n- Frontend CRITICAL ignore-unfixed [BLOCKING]\n- Repo FS HIGH/CRITICAL [WARN]"]
    Tests --> Images
    Deps --> Release["Release Candidate Approved\n(Local Parity: scripts/run_security_scans.ps1)"]
    Images --> Release
```

---

## 7. Visual Risk Assessment (`ASSET -> THREAT -> CONTROL -> EVIDENCE`)

Mapping required by Part B of the assessment linking every critical asset to verified controls and collected evidence.

Source diagram: [docs/diagrams/07_visual_risk_assessment.mmd](diagrams/07_visual_risk_assessment.mmd)

```mermaid
flowchart TB
    subgraph Assets["Assets"]
        A1["Public Edge & Frontend SPA"]
        A2["FastAPI Auth, Jobs & Admin APIs"]
        A3["PostgreSQL Data & Credit Ledger"]
        A4["Proprietary Prompts & Secrets"]
    end

    subgraph Threats["Threats Identified"]
        T1["Edge Bypass (:8000), Scraping & Random Token Flood (SEC-01, SEC-03, SEC-08)"]
        T2["Cross-Tenant IDOR, JWT Tampering & Mass Assignment (SEC-04)"]
        T3["Superuser DB Access, Missing RLS & Ledger Tampering (SEC-02)"]
        T4["Bundle Source Maps, Raw Errors & Dependency CVEs (SEC-05, SEC-06)"]
    end

    subgraph Controls["Implemented Controls"]
        C1["Port 8000 Closed, Nginx WAF/429, JWT-Format Check + Redis Invalid-Auth 429"]
        C2["Strict JWT Claims, DB Role Check, extra=forbid, require_admin"]
        C3["securegen_runtime (NOBYPASSRLS), FORCE RLS, Append-Only Ledger"]
        C4["sourcemap: false, Server Prompts, Sanitized Errors, CI Gates (pip/npm/Trivy/Gitleaks)"]
    end

    subgraph Evidence["Verified Evidence"]
        E1["verify_phase3_controls.py, verify_phase6_security.py (403/405/429)"]
        E2["pytest (16 passed), test_security.py, verify_phase5_security_and_credits.py"]
        E3["Direct psql RLS checks (0 cross-tenant rows, DELETE denied)"]
        E4["security_scans_phase6.txt (0 CVEs pip/npm, 0 CRITICAL Trivy, 0 leaks)"]
    end

    A1 --> T1 --> C1 --> E1
    A2 --> T2 --> C2 --> E2
    A3 --> T3 --> C3 --> E3
    A4 --> T4 --> C4 --> E4
```
