# Implementation Plan — SecureGen AI

## 1. Assignment Analysis

EDXSO Assignment 1 evaluates practical engineering across **Production DevOps (Part A)**, **Application Security & IP Protection (Part B)**, and **Communication/Documentation (Part C)** within a 72-hour scope using free local infrastructure and synthetic data.

### Evaluation Weightage & Priority Alignment
| Evaluation Area | Weight | Primary Tasks | Priority |
|---|---|---|---|
| DevOps & infrastructure | 20% | Task 1 (Async queue & safe credits), Task 2 (IaC & reproducible deployment) | P0 — Phase 1 |
| Application & API security | 20% | Task 6 (Auth/RBAC, IDOR, bundle & prompt IP audit, findings register) | P0 — Phase 3 & 5 |
| Database security | 15% | Task 6 (Least-privilege DB role, Postgres RLS, tenant isolation tests) | P1 — Phase 3 & 5 |
| Bot & scraping protection | 15% | Task 6 (Nginx edge WAF/rate-limiting, controlled scraping test, limitations) | P1 — Phase 3 & 5 |
| Monitoring & incident response | 10% | Task 3 (Prometheus/Grafana/Alertmanager, JSON logs), Task 5 (Postmortem), Task 7 (IR runbook) | P1 — Phase 2 & 6 |
| CI/CD security automation | 10% | Task 7 (Gitleaks, pip-audit, npm audit, Trivy, release gates, security alerts) | P2 — Phase 4 |
| Visual communication & documentation | 10% | Part A/B/C diagrams, evidence screenshots, honest reporting | P2 — Phase 6 & 7 |

---

## 2. Proposed System Architecture

```
[ Browser / Synthetic User ]
          │  HTTPS / HTTP (:80 / :3000)
          ▼
[ Edge Layer: Nginx Reverse Proxy + Rate Limiting + Security Headers ]  (Phase 3 full WAF/bot rules; Vite/Nginx proxy in Phase 1)
          │
          ├───► Static React SPA (served cleanly without secrets or proprietary prompt logic)
          │
          └───► /api/*  ───► [ FastAPI Application (:8000) ]
                                  │  JWT Auth, RBAC, Validation, Request-ID, Metrics
                                  ├───► [ PostgreSQL 16 ] (App DB + RLS + Credit Ledger)
                                  └───► [ Redis 7 ] (Celery Broker & Backend)
                                              │
                                              ▼
                                      [ Celery Worker(s) + Beat ]
                                        - 30-90s video ad simulation
                                        - Server-side prompt builder
                                        - Idempotent credit capture/release
                                        - Stale job reconciliation

[ Observability Stack (Phase 2) ]
  Prometheus ◄── FastAPI /metrics, Celery/Redis Exporter, Nginx/Postgres metrics
  Grafana    ◄── Dashboards + Alerting
  Alertmanager ◄── Operational (<5m incident detection) & Security alerts
```

### Trust Boundaries
1. **Untrusted Internet / Browser -> Edge Proxy:** Terminates HTTP, enforces request size caps, rate limits, bot/UA rules, security headers, and hides internal service topology.
2. **Edge Proxy -> Application API:** Only `/api/*` reaches FastAPI; internal worker/broker/DB ports are never exposed externally in production configuration.
3. **Application API -> Data & Private Services:** API authenticates users via JWT, enforces RBAC/ownership, sets PostgreSQL session context for RLS (`app.current_user_id`), and enqueues jobs onto an internal-only Docker network (`backend_net`).
4. **Worker -> Data Layer:** Worker accesses proprietary prompt assembly and video simulation logic entirely server-side; executes transactional credit capture/release.

---

## 3. Technology Choices & Justification

| Layer | Choice | Justification |
|---|---|---|
| **Backend** | Python 3.12 + FastAPI + SQLAlchemy 2.0 + Alembic | Fast async/typed APIs, clean OpenAPI generation, robust transactional ORM support (`SELECT ... FOR UPDATE`), mature Prometheus & structlog ecosystem. |
| **Queue & Worker** | Redis 7 + Celery 5 | Native Python integration with FastAPI, supports task retries with exponential backoff, separate worker container scaling, and Celery Beat for stale-job reconciliation. |
| **Database** | PostgreSQL 16 | Supports `CHECK` constraints, `SELECT FOR UPDATE` row locking, transactional DDL via Alembic, and native Row Level Security (RLS) to satisfy DB security requirements without external paid Supabase dependencies. |
| **Frontend** | React 18 + TypeScript + Vite | Matches preferred stack; cleanly separates client UI from server business logic; uses relative `/api` path proxied by Nginx so `localhost:8000` is never baked into production bundles. |
| **Edge Security** | Nginx (hardened rate-limit/WAF config) | Fully local, reproducible, zero-cost alternative to Cloudflare WAF that demonstrates real rate limiting, burst controls, header/UA filtering, and clear documented limitations (e.g., no JS challenge / global IP reputation). |
| **Monitoring** | Prometheus + Grafana + Alertmanager + Celery/Redis Exporters | Industry-standard, 100% free local stack covering request rate, error rate, latency histograms, queue depth, worker health, and alert firing within 1–5 minutes. |
| **Testing & Security** | Pytest, Locust, Gitleaks, pip-audit, npm audit, Trivy | Covers functional/security tests, 50-user load testing, secret detection, dependency CVEs, and container image scanning. |

---

## 4. Project Directory Structure

```
SecureGen AI/
├── .github/workflows/       # Phase 4: CI & DevSecOps security gates
├── backend/
│   ├── alembic/             # Database schema migrations
│   ├── app/
│   │   ├── api/             # Auth, products, jobs, health, admin routes
│   │   ├── core/            # Config, security (JWT/hashing), logging, metrics
│   │   ├── db/              # Session, base, models, RLS helpers
│   │   ├── services/        # Credit ledger service, job service, prompt IP logic
│   │   └── worker/          # Celery app, generation task, reconciliation task
│   ├── tests/               # Unit, integration, credit safety, security tests
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/
│   ├── src/                 # React TypeScript UI components & API client
│   ├── nginx.conf           # Serves SPA + proxies /api to backend
│   ├── Dockerfile
│   └── package.json
├── infra/
│   ├── nginx/               # Phase 3: Edge WAF / rate-limit config
│   ├── prometheus/          # Phase 2: Scrape configs & alert rules
│   ├── alertmanager/        # Phase 2: Alert routing config
│   └── grafana/             # Phase 2: Provisioned datasources & dashboards
├── tests/
│   ├── load/                # Phase 5: Locust 50-user load test scripts
│   └── security/            # Phase 5: Controlled scraping & authz test scripts
├── docs/
│   ├── IMPLEMENTATION_PLAN.md
│   ├── REQUIREMENTS_MATRIX.md
│   ├── PROGRESS.md
│   ├── KNOWN_LIMITATIONS.md
│   ├── FINDINGS_REGISTER.md # Phase 5/6
│   ├── POSTMORTEM.md        # Phase 6
│   ├── RUNBOOKS.md          # Phase 6
│   ├── diagrams/            # Phase 6: Mermaid/SVG/PNG architecture visuals
│   └── evidence/            # Phase 2/5/6: Screenshots & scan outputs
├── .env.example             # Placeholders only
├── .gitignore
├── AI_USAGE.md
├── README.md
└── docker-compose.yml
```

---

## 5. Phase-Wise Implementation Plan & Effort Estimates

| Phase | Scope | Key Deliverables | Priority | Est. Effort (72h Window) |
|---|---|---|---|---|
| **Phase 1** | Core app, async job queue, atomic credit ledger, migrations, React UI, Docker Compose | Working `backend`, `worker`, `beat`, `postgres`, `redis`, `frontend`; pytest suite; smoke tests | P0 (40% weight foundation) | Hours 0–16 |
| **Phase 2** | Structured JSON logs (`request_id`/`job_id`), Prometheus metrics, Grafana dashboard, >=3 alerts (<5m incident detection) | `prometheus`, `grafana`, `alertmanager`, `redis-exporter`, `celery-exporter`, alert test | P1 (10% + postmortem link) | Hours 16–26 |
| **Phase 3** | App security audit, server-side prompt IP protection, Postgres least-privilege + RLS, Nginx edge WAF/rate limits | Hardened API/RBAC, RLS policies, edge Nginx container, bundle audit | P0/P1 (50% security weight) | Hours 26–42 |
| **Phase 4** | CI/CD pipeline with Gitleaks, pip-audit, npm audit, Trivy, release gate policy, >=2 security alerts | `.github/workflows/ci-security.yml`, `docs/CICD_POLICY.md`, security alert rules | P2 (10%) | Hours 42–50 |
| **Phase 5** | 50-user Locust load test (before/after), controlled scraping & IDOR tests, remediation & retesting | `locustfile.py`, scraper test, before/after metrics, remediated findings | P1 | Hours 50–60 |
| **Phase 6** | Architecture & trust-boundary diagrams, visual risk heatmap, 2–4 page incident postmortem, runbooks, evidence capture | Diagrams, `POSTMORTEM.md`, `FINDINGS_REGISTER.md`, `RUNBOOKS.md`, screenshots | P1/P2 (10%+) | Hours 60–68 |
| **Phase 7** | Clean clone verification, secret hygiene check, docs consistency audit, submission checklist | Verified clean repo ready for user review | P0 | Hours 68–72 |

---

## 6. Testing & Evidence Collection Strategy

- **Automated Backend Tests (`pytest`):** Unit and integration tests covering auth, ownership enforcement, credit reservation/capture/release, retry idempotency (no double-charging), stale job reconciliation, and concurrency behavior.
- **End-to-End Smoke Tests:** Automated script / curl sequence against live Docker Compose stack testing user registration -> login -> product creation -> `POST /api/generate` -> `GET /api/jobs/{id}` polling -> completion -> credit balance & ledger verification.
- **Monitoring & Alerting Evidence (Phase 2):** Simulate incident condition (high 5xx/4xx or frontend-API disconnect / queue stall) and capture Grafana dashboard + Alertmanager firing screenshots.
- **Load & Security Evidence (Phase 5):** Save raw Locust CSV/summaries, before/after bottleneck fix comparison, controlled scraper output (`200` before -> `429` after), and before/after pytest security assertions.

---

## 7. Potential Risks & Limitations

1. **Local vs. Managed Cloud Edge:** Using local Nginx rate-limiting and WAF rules instead of Cloudflare Enterprise means we cannot enforce global IP reputation, TLS fingerprinting, or managed JS CAPTCHAs; this will be explicitly documented with compensating controls.
2. **Docker Desktop Resource Limits on Windows:** Simulating 50 concurrent users + full monitoring stack on a single laptop may encounter CPU/memory or connection-pool bottlenecks (which is valuable to observe and document honestly in Task 4).
3. **Synthetic Video Generation:** Uses a deterministic/configurable 30–90s sleep and synthetic metadata rather than calling paid external video AI APIs, per the assignment's free-tier safeguard.
4. **CI Execution Context:** GitHub Actions workflows will be validated syntactically and via local tool equivalents (`gitleaks`, `pip-audit`, `trivy`, `npm audit`) prior to any user-approved remote push.
