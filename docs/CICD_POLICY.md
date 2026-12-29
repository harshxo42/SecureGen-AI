# DevSecOps CI/CD Security Policy & Release Gates

This document defines automated security checks in [.github/workflows/ci-security.yml](file:///c:/Users/singh/Desktop/SecureGen%20AI/.github/workflows/ci-security.yml) and clarifies which findings **block** a release versus which generate **warnings**.

---

## 1. Release Gate Matrix

| Check | Tool | Scope | Gate Behavior | Rationale |
|---|---|---|---|---|
| **Secret Scanning** | Gitleaks (`.gitleaks.toml`) | Full Git history & working tree | **BLOCK (`exit 1`)** | Any leaked password, API key, JWT, or private key must halt deployment and trigger immediate rotation. |
| **Python Dependency CVEs** | `pip-audit -r backend/requirements.txt` | All pinned Python packages | **BLOCK (`exit 1`)** | Application dependencies must remain patched (`PyJWT`, `FastAPI`, `Starlette`, `python-multipart`). |
| **Frontend Dependency CVEs (High/Critical)** | `npm audit --audit-level=high` | `frontend/package-lock.json` | **BLOCK (`exit 1`)** | High/Critical JS build/runtime CVEs block release until upgraded (`vite@6.4.6` resolved baseline CVEs). |
| **Frontend Dependency CVEs (Low/Moderate)** | `npm audit --audit-level=low` | `frontend/package-lock.json` | **WARN (`continue-on-error`)** | Surfaced for triage without halting urgent security hotfixes when no upstream fix exists. |
| **Application & Security Tests** | `pytest -v` | Auth, JWT, RBAC, IDOR, credits, metrics | **BLOCK (`exit 1`)** | Regressions in credit safety, authorization, or error sanitization cannot ship. |
| **Frontend Bundle IP Hygiene** | `tsc && vite build` + bundle grep | `frontend/dist/` | **BLOCK (`exit 1`)** | Ensures zero `.map` source maps, zero `localhost:8000` URLs, and zero internal prompt markers ship to clients. |
| **Container Image Scan (Fixable Critical)** | Trivy (`--severity CRITICAL --ignore-unfixed`) | `backend` and `frontend` Docker images | **BLOCK (`exit 1`)** | Fixable critical container or language CVEs must be patched (`apt-get upgrade`, `apk upgrade`, or base-image bump) before release. |
| **Container & IaC Scan (High / Unfixed)** | Trivy (`HIGH,CRITICAL` fs/image) | Base OS layers & compose/Dockerfiles | **WARN (`exit 0`)** | Base-image OS CVEs with no upstream vendor patch or pending upstream rebuild are triaged and tracked in `KNOWN_LIMITATIONS.md`. |

---

## 2. Running All Security Checks Locally

Use the local verification script (uses free Docker containers and `npm`):

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_security_scans.ps1
```

*Note on GitHub Actions vs. Local Execution:* GitHub Actions workflow execution itself requires pushing to GitHub (not performed until candidate approval). All underlying scanners (`gitleaks`, `pip-audit`, `npm audit`, `trivy`, `pytest`) are executed and verified locally.
