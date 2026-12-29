# Submission Evidence Index — SecureGen AI

This index maps every **EDXSO Assignment 1** requirement and deliverable to genuine verification artifacts collected across Phases 1–6. Zero test outputs, benchmarks, or screenshots are fabricated.

---

## 1. Assignment Deliverable Mapping (Part C)

| Deliverable | Assignment Requirement | Primary Artifact(s) | Status |
|---|---|---|---|
| **D1** | GitHub-ready repo with app, worker, queue, IaC, CI/CD, security & load scripts | `backend/`, `frontend/`, `infra/`, `docker-compose.yml`, `.github/workflows/ci-security.yml`, `scripts/run_security_scans.ps1`, `tests/` | Complete (Private repo `https://github.com/harshxo42/SecureGen-AI` @ `1c1b5c5`, Hosted CI Run `52546483590` Green) |
| **D2** | System architecture, trust boundaries & visual risk assessment diagrams | [docs/ARCHITECTURE.md](ARCHITECTURE.md), [docs/diagrams/01_system_architecture.mmd](diagrams/01_system_architecture.mmd) .. [07_visual_risk_assessment.mmd](diagrams/07_visual_risk_assessment.mmd) | Complete |
| **D3** | Live monitoring dashboard & alert firing visual evidence | [docs/MONITORING.md](MONITORING.md), [docs/evidence/phase2/alertmanager.png](evidence/phase2/alertmanager.png), [prometheus_alerts.png](evidence/phase2/prometheus_alerts.png), [panel_verification_final.txt](evidence/phase2/panel_verification_final.txt), candidate host-browser screenshots | Collected (candidate organizing external screenshots) |
| **D4** | Security risk assessment, findings register, >= 2 remediated findings with before/after retests | [docs/SECURITY_ASSESSMENT.md](SECURITY_ASSESSMENT.md), [docs/FINDINGS_REGISTER.md](FINDINGS_REGISTER.md) (`8` findings `SEC-01`–`SEC-08` + `PERF-01`), `docs/evidence/phase3/`, `phase4/`, `phase6/` | Complete & Verified |
| **D5** | Load-test & security verification reports (before/after measurements) | [docs/LOAD_TEST_REPORT.md](LOAD_TEST_REPORT.md), `docs/evidence/phase5/baseline/`, `docs/evidence/phase5/after/`, [phase5_security_and_credit_checks.json](evidence/phase5/phase5_security_and_credit_checks.json) | Complete & Verified |
| **D6** | Blameless incident postmortem + credit reconciliation plan | [docs/POSTMORTEM.md](POSTMORTEM.md) (EDXSO scenario + reconciliation plan), [docs/POSTMORTEM_PHASE5_DOCKER_INCIDENT.md](POSTMORTEM_PHASE5_DOCKER_INCIDENT.md) (actual Phase 5 Docker VM incident) | Complete |
| **D7** | Actionable runbooks (setup, deploy, rollback, IR, recovery) & known limitations | [docs/RUNBOOKS.md](RUNBOOKS.md), [docs/KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) | Complete |
| **D8** | AI usage disclosure & conceptual browser-agent risk answer | [AI_USAGE.md](../AI_USAGE.md), [docs/SECURITY_ASSESSMENT.md#L39-L54](SECURITY_ASSESSMENT.md#L39-L54) | Complete |

---

## 2. Phase-by-Phase Evidence Inventory (`docs/evidence/`)

### Phase 2 — Monitoring, Incident Detection & Correlated Logs (`docs/evidence/phase2/`)
- [fictional_incident_detection.json](evidence/phase2/fictional_incident_detection.json) — Controlled `http://localhost:8000/api` misconfiguration test: `GenerationUserJourneyFailure` fired in **`71.07s`** (< 5 min SLA), recovered in **`45.11s`**.
- [worker_and_backlog_alerts.json](evidence/phase2/worker_and_backlog_alerts.json) — `WorkerUnavailable` fired in `42.9s`; `ExcessiveQueueBacklogOrStalledJobs` fired in `82.95s`; both recovered in `15.02s`.
- [error_rate_and_high_error_alert.json](evidence/phase2/error_rate_and_high_error_alert.json) — Controlled `401` (`12.24%`) & Redis-pause `503` (`15.88%`) metrics, `HighAPIErrorRate` firing in `85.59s`, and backend-stopped `No data` check.
- [grafana_and_metrics_verification.json](evidence/phase2/grafana_and_metrics_verification.json) & [panel_verification_final.txt](evidence/phase2/panel_verification_final.txt) — All 13 panels in `SecureGen AI — Production Operations` verified.
- [correlated_log_trace.txt](evidence/phase2/correlated_log_trace.txt) — End-to-end JSON log correlation across Nginx (`X-Request-ID`), FastAPI, and Celery worker (`request_id` + `job_id`).
- [prometheus_alerts.png](evidence/phase2/prometheus_alerts.png), [alertmanager.png](evidence/phase2/alertmanager.png), [pytest_phase2.txt](evidence/phase2/pytest_phase2.txt), [containers_phase2.txt](evidence/phase2/containers_phase2.txt).

### Phase 3 — Application, Database, Edge & IP Security (`docs/evidence/phase3/`)
- [baseline_security_audit.json](evidence/phase3/baseline_security_audit.json) — Pre-hardening audit (`port 8000` exposed, `OpenAPI 200`, `relrowsecurity=f`, no `429` limits, missing headers).
- [phase3_security_verification.json](evidence/phase3/phase3_security_verification.json) — Post-hardening verification (`port 8000` refused, `/api/docs` `404`, `/metrics` `403`, `FORCE RLS` cross-tenant `0` rows, `DELETE FROM credit_ledger` denied, `403`/`405`/`429` WAF/rate limits, `0` `.map` files).
- [pytest_phase3.txt](evidence/phase3/pytest_phase3.txt) (`14 passed`), [containers_phase3.txt](evidence/phase3/containers_phase3.txt).

### Phase 4 — DevSecOps CI/CD & Security Scanning (`docs/evidence/phase4/`)
- Before/After Dependency & Container Scans:
  - [pip_audit_baseline.json](evidence/phase4/pip_audit_baseline.json) (`4` CVEs) -> [pip_audit_after.json](evidence/phase4/pip_audit_after.json) (**`0` CVEs**)
  - [npm_audit_baseline.json](evidence/phase4/npm_audit_baseline.json) (`Critical/Mod`) -> [npm_audit_after.json](evidence/phase4/npm_audit_after.json) (**`0` CVEs**)
  - [trivy_frontend_baseline.json](evidence/phase4/trivy_frontend_baseline.json) (`3 Critical, 77 High`) -> [trivy_frontend_after.json](evidence/phase4/trivy_frontend_after.json) (**`0` HIGH/CRITICAL**)
  - [trivy_backend_baseline.json](evidence/phase4/trivy_backend_baseline.json) (`1 Critical, 12 High`) -> [trivy_backend_after.json](evidence/phase4/trivy_backend_after.json) (**`0` CRITICAL**)
  - [gitleaks_after.json](evidence/phase4/gitleaks_after.json) (**`0` leaks**), [security_scans_after.txt](evidence/phase4/security_scans_after.txt) (`exit 0`).
- [security_alerts_verification.json](evidence/phase4/security_alerts_verification.json) — Live firing & recovery of `RepeatedAuthorizationFailures`, `AbnormalAPIRequestVolume`, and `UnexpectedAdminActivity`.
- [pytest_phase4.txt](evidence/phase4/pytest_phase4.txt), [containers_phase4.txt](evidence/phase4/containers_phase4.txt).

### Phase 5 — Load Tests, Remediation, Scraping & Docker Recovery (`docs/evidence/phase5/`)
- Baseline (`docs/evidence/phase5/baseline/`): `10u`/`25u`/`50u` Locust CSVs, status summaries (`50u`: `993/1246` `429`s, `20` jobs), [baseline/progressive_load_results.json](evidence/phase5/baseline/progressive_load_results.json).
- Post-Remediation (`docs/evidence/phase5/after/`): `10u`/`25u`/`50u` Locust CSVs, status summaries (`50u`: `0` `429`s, `362` accepted jobs, `p50=16ms`, `p95=53ms`, `p99=140ms`), [after/progressive_load_results.json](evidence/phase5/after/progressive_load_results.json).
- [alerts_during_load.json](evidence/phase5/alerts_during_load.json), [phase5_security_and_credit_checks.json](evidence/phase5/phase5_security_and_credit_checks.json), [route_label_investigation.json](evidence/phase5/route_label_investigation.json), [pytest_phase5.txt](evidence/phase5/pytest_phase5.txt) (`15 passed`), [security_scans_phase5.txt](evidence/phase5/security_scans_phase5.txt), [containers_phase5.txt](evidence/phase5/containers_phase5.txt).

### Phase 6 — Final Hardening, Targets, Regression & Scans (`docs/evidence/phase6/`)
- [phase6_security_verification.json](evidence/phase6/phase6_security_verification.json) — `SEC-08` live check: `20` malformed Bearer bursts (`10x 401`, `10x 429`), `15` rotating forged 3-part JWTs (`10x 401`, `5x 429`), post-test valid user `200`.
- [prometheus_targets_phase6.json](evidence/phase6/prometheus_targets_phase6.json) — All 5 targets `up`.
- [pytest_phase6.txt](evidence/phase6/pytest_phase6.txt) (`16 passed`).
- [security_scans_phase6.txt](evidence/phase6/security_scans_phase6.txt) — Final pre-submission run of `scripts/run_security_scans.ps1`.
- [credit_integrity_phase6.txt](evidence/phase6/credit_integrity_phase6.txt) — Final DB & ledger reconciliation check.
- [containers_phase6.txt](evidence/phase6/containers_phase6.txt) — Final 12-container health snapshot.

---

## 3. Candidate Screenshot Checklist (Manual Submission Package)

Use the table below to organize existing host-browser screenshots and capture any remaining optional visuals. Recommended folder structure for your final submission archive: `docs/evidence/screenshots/`.

| # | Browser URL / Screen | Required Visible Information | Recommended Filename | Destination Folder | Requirement | Status |
|---|---|---|---|---|---|---|
| 1 | `http://localhost:3000` (Register & Dashboard) | Synthetic user account, initial `50` credits (`0` reserved, `50` available) | `01_phase1_register_initial_credits.png` | `docs/evidence/screenshots/` | Task 1 (`T1.4`) | Captured by Candidate (Phase 1) |
| 2 | `http://localhost:3000` (Job Processing) | Job `processing`, `10` reserved credits, `40` available, no premature deduction | `02_phase1_processing_reserved.png` | `docs/evidence/screenshots/` | Task 1 (`T1.1`, `T1.4`) | Captured by Candidate (Phase 1) |
| 3 | `http://localhost:3000` (Completed Job & Ledger) | Job `completed` (`30–90s` duration), `40` final credits, `0` reserved, `grant`/`reserve`/`capture` ledger rows | `03_phase1_completed_ledger.png` | `docs/evidence/screenshots/` | Task 1 (`T1.2`–`T1.4`) | Captured by Candidate (Phase 1) |
| 4 | `http://localhost:3001` (Grafana `SecureGen AI — Production Operations`) | Healthy services (`Backend API UP`, `Synthetic Journey HEALTHY`, `1` worker online, `0%` error rate, `0` firing alerts) | `04_grafana_healthy_dashboard.png` | `docs/evidence/screenshots/` | Task 3 (`T3.1`, `T3.2`, `D3`) | Captured by Candidate (Phases 2 & 5) |
| 5 | `http://localhost:9090/targets` & `/alerts` | `5/5` targets `UP`; all `8` alert rules visible (`inactive` when healthy, `FIRING` during simulated worker stop) | `05_prometheus_targets_and_alerts.png` | `docs/evidence/screenshots/` | Task 3 (`T3.1`, `T3.2`, `D3`) | Captured by Candidate (Phase 2; `prometheus_alerts.png` saved) |
| 6 | `http://localhost:9093` (Alertmanager) | Critical alert received during incident simulation & empty active alerts after recovery | `06_alertmanager_firing_and_clear.png` | `docs/evidence/screenshots/` | Task 3 (`T3.2`, `D3`) | Captured by Candidate (Phase 2; `alertmanager.png` saved) |
| 7 | `http://localhost:8000` & `:3000/api/docs` & `:3000/metrics` | Port `8000` refused/inaccessible, `/api/docs` `404 Not Found`, `/metrics` & `.env` `403 Forbidden` | `07_edge_hardening_and_blocks.png` | `docs/evidence/screenshots/` | Task 6 (`T6.1`, `T6.2`, `T6.5`, `D4`) | Captured by Candidate (Phase 3) |
| 8 | Terminal (`docker-compose ps`) | All `12` `securegen-*` containers `Up` / `healthy` | `08_docker_containers_healthy.png` | `docs/evidence/screenshots/` | Task 2 (`T2.1`, `T2.2`) | Captured by Candidate (Phase 5) / `containers_phase7.txt` |
| 9 | Terminal (`scripts/run_security_scans.ps1`) | `gitleaks-git=0`, `gitleaks-dir=0`, `pip-audit=0`, `npm-audit=0`, `trivy-backend=0`, `trivy-frontend=0` | `09_local_security_scans_pass.png` | `docs/evidence/screenshots/` | Task 7 (`T7.1`–`T7.4`) | Captured by Candidate (Phase 4) / `security_scans_phase7.txt` |
| 10 | `https://github.com/harshxo42/SecureGen-AI/actions/runs/52546483590` | Hosted `DevSecOps Security & Quality Gates` workflow green across all 4 jobs (`2m 30s`) | `10_github_actions_ci_green.png` | `docs/evidence/screenshots/` | Task 7 (`T7.4`, `D1`) | **Verified by Candidate (Hosted CI Run `52546483590` Passed — Attach Screenshot)** |

> *Workspace Disk Check:* Inside this workspace, `docs/evidence/phase2/alertmanager.png`, `docs/evidence/phase2/prometheus_alerts.png`, and the 7 rendered `docs/diagrams/*.png` files are stored on disk. Host-browser screenshots (`01`–`04`, `07`–`10`) are held externally by the candidate and must be copied into `docs/evidence/screenshots/` (or attached directly to your submission) before final submission.
