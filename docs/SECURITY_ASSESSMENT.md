# Application Security, Database Isolation & IP Protection Assessment

## 1. Application Attack Surface Map

| Surface | Path / Resource | Exposure | Auth & Roles | Data Store / Dependency | Primary Threats | Controls Applied |
|---|---|---|---|---|---|---|
| **Edge Web App** | `http://localhost:3000/` (`GET /`, `/assets/*`) | Host `:3000` (`edge_net`) | Public static React SPA | Nginx static HTML/JS/CSS | Source-map / secret / prompt leak, XSS, clickjacking | `sourcemap: false`, zero secrets/prompts in bundle, CSP + `X-Frame-Options: DENY` + `nosniff`, `server_tokens off` |
| **Auth API** | `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me` | Via Nginx `/api/` only | Public (`register`/`login`), JWT (`me`) | PostgreSQL (`users`, `credit_ledger`) | Brute force, credential stuffing, mass assignment, JWT tampering | `auth_limit` (`20r/m burst=5`), Argon2id hashing, `extra="forbid"`, JWT `iss`/`aud`/`typ` + DB role match, RLS email lookup policy |
| **Product & Generation API** | `POST/GET /api/products*`, `POST /api/generate`, `GET /api/jobs*`, `POST /api/jobs/{id}/retry`, `GET /api/credits/ledger` | Via Nginx `/api/` only | Authenticated (`user`, `probe`, `admin`) | PostgreSQL + Redis + Celery Worker | IDOR, credit overspend/race, scraping, prompt extraction, payload abuse | Ownership checks + PostgreSQL `FORCE ROW LEVEL SECURITY`, atomic SQL credit `UPDATE`, `Idempotency-Key`, `gen_limit` & `api_limit` (`429`), server-side `prompt_service.py`, `client_max_body_size 1m` |
| **Admin API** | `POST /api/admin/reconcile` | Via Nginx `/api/` only | `role == "admin"` only | PostgreSQL (`video_jobs`, `credit_ledger`) | Privilege escalation (`user`/`probe` -> admin), schema discovery | `require_admin` dependency + OpenAPI `/docs` disabled (`404`) |
| **Internal Metrics & Worker Plane** | `backend:8000/metrics`, `postgres:5432`, `redis:6379`, `worker`, `beat`, exporters | `backend_net` (`internal: true`) & `monitoring_net` | Internal network only; `/metrics` blocked (`403`) at Nginx | PostgreSQL (`securegen_worker` / `get_metrics_snapshot`), Redis | Direct edge bypass, cross-tenant metric leak | Port `8000` unexposed from host; bounded Prometheus labels; `SECURITY DEFINER` aggregate snapshot |
| **Monitoring UIs** | Grafana `:3001`, Prometheus `:9090`, Alertmanager `:9093` | `127.0.0.1` loopback only | Grafana admin password | Local Docker volumes | Unauthorized external monitoring access | Bound to `127.0.0.1`, `GF_USERS_ALLOW_SIGN_UP=false`, rotated credentials |

---

## 2. Trust Boundaries

1. **Untrusted Client -> Nginx Edge (`:3000`):** Terminates HTTP, hides server version, blocks invalid methods/scanner signatures/traversal/hidden files, enforces `1 MB` payload cap, rate-limits auth/generation/API routes (`429`), injects security headers, and propagates `X-Request-ID`.
2. **Nginx Edge -> FastAPI (`backend:8000`, `edge_net`):** Direct host access to `:8000` is closed. FastAPI validates strict Pydantic schemas (`extra="forbid"`), JWT signature & claims (`sub`, `role`, `iss`, `aud`, `typ`, `exp`), and DB-backed role state.
3. **FastAPI -> PostgreSQL (`backend_net`, `internal: true`):** Connects as `securegen_runtime` (`NOSUPERUSER NOBYPASSRLS`) and binds transaction-local `app.current_user_id` via `set_config(..., true)` inside every authenticated transaction, enforcing `FORCE ROW LEVEL SECURITY` at the DB engine level.
4. **Celery Worker / Beat -> PostgreSQL & Redis (`backend_net`):** Connects as `securegen_worker` (`NOSUPERUSER BYPASSRLS`) strictly inside the internal-only Docker network to execute `30–90s` ad generation (`prompt_service.py` server-side templates) and stale-job reconciliation.

---

## 3. Local Nginx Edge Controls vs. Managed Cloudflare WAF (Capabilities & Limitations)

| Threat Scenario | Local Nginx Edge Control | Managed Cloudflare WAF / Bot Management |
|---|---|---|
| Single-IP API scraping / auth brute force | **Stops (`429`)** via `limit_req_zone` (`auth_limit`, `gen_limit`, `api_limit`) and `limit_conn` | **Stops** globally across Anycast POPs with distributed rate limiting |
| Basic path traversal, hidden file probes (`/.env`, `/.git`), scanner UAs (`sqlmap`, `nikto`) | **Stops (`403`)** via Nginx location & regex filters | **Stops** with continuously updated OWASP Managed Rulesets |
| Oversized payload / disallowed HTTP methods (`TRACE`) | **Stops (`413` / `405`)** via `client_max_body_size` & method check | **Stops** at edge |
| Distributed botnets / rotating residential proxies | **Cannot stop reliably** (per-IP limits can be bypassed by rotating source IPs) | **Mitigates** via ASN/IP reputation, JA3/TLS fingerprinting, and Turnstile/JS challenges |
| Volumetric Layer 3/4/7 DDoS | **Cannot absorb** on single local host | **Absorbs** at global Anycast network edge |
| Headless browser automation mimicking normal user-agent & slow cadence | **Cannot distinguish** cleanly without behavioral/JS challenges (only rate-limited if bursty) | **Mitigates** via Bot Fight Mode / behavioral scoring |

---

## 4. Conceptual Answer: AI Browser Agent Risk & Controls (Assignment Page 5)

> *"If an AI browser agent or an unauthorized user interacts with a web application, how would you determine what they can see, what they can access, what they can extract and what controls would reduce that risk?"*

1. **Determining What They Can See (Client & Network Inspection):**
   - Inspect built frontend bundles (`dist/assets/*.js`, CSS, HTML) and confirm `sourcemap: false` so internal comments, prompt templates, feature flags, admin routes, or internal hosts (like `localhost:8000`) are not shipped to the browser.
   - Audit every XHR/fetch request and JSON response in browser DevTools / Playwright network logs to verify what fields (`JobResponse`, `UserResponse`, `error_message`) are serialized to the client DOM or network payload.
2. **Determining What They Can Access (AuthN, AuthZ, & DB Isolation Testing):**
   - Test unauthenticated access, expired/tampered JWTs, horizontal access across users (IDOR on `/api/products/{id}`, `/api/jobs/{id}`, `/api/jobs/{id}/artifact`), and vertical privilege escalation (`/api/admin/*`, mass assignment on registration).
   - Verify defense-in-depth at the database layer using a non-superuser `NOBYPASSRLS` runtime role and `FORCE ROW LEVEL SECURITY` so even an application-layer bug cannot read or modify another tenant's rows.
3. **Determining What They Can Extract (Telemetry & Controlled Scraping):**
   - Run controlled automated extraction against list/detail endpoints to measure sustainable extraction throughput and verify structured JSON logs (`request_id`, `uri`, `status`) + Prometheus rate/4xx/429 counters detect abnormal traffic.
4. **Controls That Reduce Risk:**
   - **Keep IP server-side:** Never send proprietary prompt templates, scoring weights, or raw backend exception stacks to the frontend; return only minimal, sanitized output summaries.
   - **Zero-trust API & DB:** Short-lived JWTs with strict `iss`/`aud`/`typ` checks, `extra="forbid"` schemas, per-object ownership checks, and PostgreSQL RLS.
   - **Edge & Bot Controls:** Remove direct backend ports (`:8000`), disable public `/openapi.json` & `/docs`, enforce tiered rate limits (`429`), WAF rules, and CSP/frame headers (paired in production with managed Turnstile/TLS fingerprinting for distributed AI browser agents).
   - **Economic Controls:** Atomic credit reservation + per-account quotas limit the blast radius of automated generation abuse.
