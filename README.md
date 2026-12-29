# SecureGen AI — DevSecOps & Product Security Assessment Platform

> **Assessment Notice:** SecureGen AI is a **synthetic demonstration platform** built for the **EDXSO DevSecOps & Product Security Intern Assignment 1**. All users, products, credit balances, video generations (`30–90s` simulated worker sleep), and incident scenarios are synthetic and run exclusively on free local Docker infrastructure. No paid APIs or external production systems are used, and no claims of live production deployment are made. Hosted GitHub Actions CI/CD execution has been verified on private repository `https://github.com/harshxo42/SecureGen-AI` (Run [`52546483590`](https://github.com/harshxo42/SecureGen-AI/actions/runs/52546483590), commit `1c1b5c5`).

---

## 1. Overview & Problem Statement

AI video generation platforms face two coupled engineering risks:
1. **Operational & Financial Integrity:** Synchronous API calls time out during `30–90s` rendering, while naive credit deduction risks double-charging on retries or losing credits on worker crashes.
2. **Application, Data & Edge Security:** Exposed backend ports, missing row-level tenant isolation, client-side prompt leakage, weak authentication rate limits, and unmonitored frontend misconfigurations (such as an SPA calling `http://localhost:8000/api` while `/api/health` stays `200 OK`) create silent outages and security exposure.

SecureGen AI addresses both through an asynchronous FastAPI + Celery/Redis + PostgreSQL stack wrapped in a hardened Nginx edge, least-privilege database roles with Row Level Security (RLS), Prometheus/Grafana/Alertmanager observability with a headless Playwright synthetic probe, and automated DevSecOps release gates.

---

## 2. Key Features

- **Asynchronous Video Ad Generation:** `POST /api/generate` validates requests, reserves `10` credits atomically, enqueues Celery tasks on Redis, and returns `HTTP 202` immediately (`GET /api/jobs/{id}` polls `queued -> processing -> completed/failed`).
- **Safe Credit Lifecycle & Reconciliation:** `SELECT ... FOR UPDATE` row locking, `CHECK` constraints (`0 <= credits_reserved <= credits_balance`), `Idempotency-Key` deduplication, append-only `credit_ledger`, terminal-status redelivery guards, and Celery Beat stale-job reconciliation (`reconcile_stale_jobs`).
- **Defense-in-Depth Security:** Closed direct backend port (`:8000`), Nginx WAF/security headers, syntactic JWT-format + Redis invalid-auth/per-user rate limiting (`SEC-08`), strict Pydantic schemas (`extra="forbid"`), server-side prompt templates (`prompt_service.py`), disabled OpenAPI docs, and PostgreSQL `FORCE ROW LEVEL SECURITY` under `securegen_runtime` (`NOBYPASSRLS`).
- **Full-Stack Observability (< 5 min Silent Outage Detection):** `13`-panel Grafana dashboard, `8` Prometheus alert rules (`5` operational + `3` security), Alertmanager, `redis-exporter`, `celery-exporter`, correlated JSON logging (`X-Request-ID` + `job_id`), and headless Chromium `synthetic-probe`.
- **Automated DevSecOps Gates:** Gitleaks secret scanning, `pip-audit`, `npm audit`, `pytest`, Vite bundle IP hygiene checks, and Trivy container image scanning.

---

## 3. Technology Stack

| Layer | Technology |
|---|---|
| **Frontend** | React 18, TypeScript, Vite 6 (`sourcemap: false`) |
| **Edge / WAF** | Nginx (`nginx:1.31-alpine`), custom WAF rules, security headers, tiered `limit_req` |
| **Backend API** | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, PyJWT, Argon2 (`pwdlib`) |
| **Queue & Workers** | Redis 7, Celery 5 (`--concurrency=8` steady-state), Celery Beat |
| **Database** | PostgreSQL 16 (`FORCE ROW LEVEL SECURITY`, `securegen_app` / `securegen_runtime` / `securegen_worker`) |
| **Observability** | Prometheus, Grafana 11, Alertmanager, `redis-exporter`, `celery-exporter`, Playwright Chromium probe |
| **Testing & Security** | Pytest (`16` tests), Locust (`10/25/50`-user benchmarks), Gitleaks, `pip-audit`, `npm audit`, Trivy |

---

## 4. System & Security Architecture

Detailed explanations and all seven rendered `.svg` / `.png` diagrams live in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/diagrams/](docs/diagrams/).

![SecureGen AI System Architecture](docs/diagrams/01_system_architecture.svg)

- **Trust Boundaries & Network Isolation:** `postgres`, `redis`, `worker`, and `beat` reside exclusively on `backend_net` (`internal: true`, no internet egress). Only Nginx (`:3000`) is publicly bound; monitoring UIs bind to `127.0.0.1` (`3001`, `9090`, `9093`). See [02_security_trust_boundaries.svg](docs/diagrams/02_security_trust_boundaries.svg) and [docs/SECURITY_ASSESSMENT.md](docs/SECURITY_ASSESSMENT.md).
- **Auth & PostgreSQL RLS Flow:** Verified JWTs bind transaction-local `app.current_user_id` and `app.current_role` before querying tenant tables under `FORCE ROW LEVEL SECURITY`. See [03_auth_rls_isolation_flow.svg](docs/diagrams/03_auth_rls_isolation_flow.svg).

![Visual Risk Assessment](docs/diagrams/07_visual_risk_assessment.svg)

---

## 5. Asynchronous Generation & Credit Lifecycle

1. **Reserve (`POST /api/generate`):** Checks `Idempotency-Key`, locks user row (`FOR UPDATE`), increments `credits_reserved += 10`, writes `reserve` ledger entry, and dispatches Celery task (`202 Accepted`).
2. **Execute (`worker`):** Checks terminal-status guard (`completed`/`failed`), executes `30–90s` simulated generation, builds prompt templates strictly server-side, and captures credits (`credits_balance -= 10`, `credits_reserved -= 10`, `capture` entry).
3. **Failure & Reconciliation:** Retries reuse the original reservation without double-charging. Terminal failure or Beat stale-job timeout (`>600s`) executes `release_credits_for_job()` (`credits_reserved -= 10`, `release` entry). See [04_async_job_credit_lifecycle.svg](docs/diagrams/04_async_job_credit_lifecycle.svg).

---

## 6. Monitoring, Observability & DevSecOps Pipeline

- **Monitoring Architecture:** [05_monitoring_alerting_architecture.svg](docs/diagrams/05_monitoring_alerting_architecture.svg) & [docs/MONITORING.md](docs/MONITORING.md).
- **Measured Silent-Outage Detection:** Reproducing the frontend misconfiguration (`VITE_API_BASE_URL=http://localhost:8000/api`) triggered `GenerationUserJourneyFailure` via headless Chromium in **`71.07s`** (under the 5-minute SLA) while `/api/health/ready` stayed `200 OK`, recovering in **`45.11s`** after restoring `/api`.
- **DevSecOps Pipeline:** [06_devsecops_cicd_pipeline.svg](docs/diagrams/06_devsecops_cicd_pipeline.svg), [.github/workflows/ci-security.yml](.github/workflows/ci-security.yml), and [docs/CICD_POLICY.md](docs/CICD_POLICY.md).
  - *Hosted CI/CD Verified:* All four jobs in `DevSecOps Security & Quality Gates` passed on GitHub-hosted runners (Run [`52546483590`](https://github.com/harshxo42/SecureGen-AI/actions/runs/52546483590), commit `1c1b5c5`, `2m 30s`: `Secret Scan (Gitleaks)` `7s`, `Dependency Vulnerability Scans` `28s`, `Automated Tests & Bundle IP Check` `33s`, `Container Image & IaC Scan (Trivy)` `1m 39s`), following remediation of the initial `trivy-action@0.29.0` tag reference failure in Run [`52544412341`](https://github.com/harshxo42/SecureGen-AI/actions/runs/52544412341). Local parity is verified via [scripts/run_security_scans.ps1](scripts/run_security_scans.ps1).

---

## 7. Load Testing Results (Before vs. After Remediation)

Progressive Locust benchmarks (`10`, `25`, `50` concurrent synthetic users) identified and remediated shared-NAT per-IP `429` starvation (`79.7%` throttled at 50u) by keying authenticated Nginx limits per syntactic 3-part Bearer JWT underneath a `60r/s` NAT ceiling, sizing the SQLAlchemy pool (`20+30`), and bounding worker concurrency (`8` steady-state).

| Stage (45s @ 50u) | Baseline (`429`s) | After (`429`s) | `5xx` Errors | Jobs Accepted (`HTTP 202`) | Agg. p50 / p95 / p99 |
|---|---|---|---|---|---|
| **10 users (30s)** | `38 / 172` (22.1%) | **`0 / 162`** (0%) | `0` | `15 -> 61` (`+306.7%`) | `19 / 44 / 170 ms` |
| **25 users (35s)** | `293 / 491` (59.7%) | **`0 / 479`** (0%) | `0` | `17 -> 138` (`+711.8%`) | `16 / 49 / 100 ms` |
| **50 users (45s)** | `993 / 1246` (79.7%) | **`0 / 1253`** (0%) | `0` | `20 -> 362` (`+1710.0%`) | `16 / 53 / 140 ms` |

> *Clarification:* `20 -> 362` measures **API job acceptance (`POST /api/generate -> 202`)** without false `429` starvation; end-to-end rendering remains intentionally bounded by the `30–90s` worker sleep and safe `--concurrency=8` VM memory limits. Controlled single-user scraping bursts still return `HTTP 429` (`13/25` on `/api/jobs`, `4/10` on `/api/generate`). Full details: [docs/LOAD_TEST_REPORT.md](docs/LOAD_TEST_REPORT.md).

---

## 8. Incident Response & Postmortems

- **EDXSO Scenario Postmortem (`INC-EDXSO-001`):** [docs/POSTMORTEM.md](docs/POSTMORTEM.md) — covers the `10:05–14:10 IST` frontend origin outage (`312` failed generations, `245` users), SQL/script credit reconciliation plan, and `6` corrective actions.
- **Actual Phase 5 Docker Recovery Postmortem (`INC-LOCAL-P5-001`):** [docs/POSTMORTEM_PHASE5_DOCKER_INCIDENT.md](docs/POSTMORTEM_PHASE5_DOCKER_INCIDENT.md) — documents the actual Docker Desktop VM RAM exhaustion during aggressive temporary queue draining, discovery & fix of a late Celery redelivery status race, and full ledger reconciliation (`0` double charges).
- **Operational Runbooks (`RB-01`–`RB-11`):** [docs/RUNBOOKS.md](docs/RUNBOOKS.md).

---

## 9. Local Setup & Verification Commands

1. **Create `.env` from placeholders (never commit `.env`):**
   ```powershell
   Copy-Item .env.example .env
   ```
   Replace all `CHANGE_ME_*` placeholders in `.env` with local development secrets.
2. **Start the 12-container stack:**
   ```powershell
   docker-compose up -d --build
   docker-compose exec -T backend alembic upgrade head
   docker-compose ps
   ```
3. **Access local endpoints:**
   - **Web App & Hardened Edge:** `http://localhost:3000` (direct backend `:8000` is closed; `/api/docs` & `/openapi.json` return `404`; `/metrics` returns `403`)
   - **Grafana (`SecureGen AI — Production Operations`):** `http://localhost:3001` (`127.0.0.1` only)
   - **Prometheus:** `http://localhost:9090` (`127.0.0.1` only)
   - **Alertmanager:** `http://localhost:9093` (`127.0.0.1` only)
4. **Run automated tests & local DevSecOps gates:**
   ```powershell
   docker-compose exec -T backend pytest -v
   powershell -ExecutionPolicy Bypass -File scripts/run_security_scans.ps1
   ```

---

## 10. Evidence, Known Limitations & Documentation Index

- **Evidence & Screenshot Checklist:** [docs/EVIDENCE_INDEX.md](docs/EVIDENCE_INDEX.md) and `docs/evidence/phase2`–`phase7`
- **Assessment Compliance Checklist:** [docs/SUBMISSION_CHECKLIST.md](docs/SUBMISSION_CHECKLIST.md) & [docs/REQUIREMENTS_MATRIX.md](docs/REQUIREMENTS_MATRIX.md)
- **Known Limitations:** [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md)
- **Findings Register (`SEC-01`–`SEC-08`, `PERF-01`):** [docs/FINDINGS_REGISTER.md](docs/FINDINGS_REGISTER.md)
- **Full Documentation Index:** [Implementation Plan](docs/IMPLEMENTATION_PLAN.md) | [Architecture](docs/ARCHITECTURE.md) | [Monitoring](docs/MONITORING.md) | [Security Assessment](docs/SECURITY_ASSESSMENT.md) | [CI/CD Policy](docs/CICD_POLICY.md) | [Load Test Report](docs/LOAD_TEST_REPORT.md) | [Runbooks](docs/RUNBOOKS.md) | [Progress](docs/PROGRESS.md) | [AI Usage](AI_USAGE.md)
