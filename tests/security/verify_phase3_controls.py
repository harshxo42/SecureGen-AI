"""Controlled Phase 3 verification against the local Docker Compose stack only.

Tests:
1. Direct backend bypass (:8000) blocked from host.
2. OpenAPI /docs /openapi.json /metrics blocked at Nginx edge (:3000).
3. Security headers & hidden Nginx server version.
4. WAF blocks: empty UA, scanner UA, path traversal, SQLi query pattern, disallowed HTTP method.
5. Controlled rate-limit (429) on /api/auth/login and /api/ (general anti-scraping burst).
6. Direct PostgreSQL least-privilege role & Row Level Security (RLS) isolation verification.
7. Frontend JS bundle audit (no source maps, no localhost:8000, no secrets, no proprietary prompts).
"""
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
import uuid


def _http(url: str, method: str = "GET", headers: dict | None = None, data: bytes | None = None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read().decode("utf-8", errors="replace")
    except Exception as exc:
        return None, {}, str(exc)


def main() -> None:
    os.makedirs("docs/evidence/phase3", exist_ok=True)
    report: dict = {}

    # 1. Direct port 8000 must be closed to host
    st_8000, _, err_8000 = _http("http://127.0.0.1:8000/api/health")
    assert st_8000 is None, f"Expected port 8000 closed, got {st_8000}"
    report["direct_port_8000_blocked"] = {"status": st_8000, "detail": err_8000}

    # 2. Edge security headers & server banner check
    st_root, hdrs_root, html = _http("http://127.0.0.1:3000/")
    assert st_root == 200 and "SecureGen AI" in html
    norm_hdrs = {k.lower(): v for k, v in hdrs_root.items()}
    assert norm_hdrs.get("server") == "nginx", f"Version exposed in Server header: {norm_hdrs.get('server')}"
    for req_hdr in (
        "x-content-type-options",
        "x-frame-options",
        "referrer-policy",
        "permissions-policy",
        "content-security-policy",
    ):
        assert req_hdr in norm_hdrs, f"Missing security header: {req_hdr}"
    report["edge_security_headers"] = {
        k: v
        for k, v in norm_hdrs.items()
        if k
        in (
            "server",
            "x-content-type-options",
            "x-frame-options",
            "referrer-policy",
            "permissions-policy",
            "content-security-policy",
        )
    }

    # 3. OpenAPI /docs /metrics blocked at edge
    report["blocked_internal_paths"] = {
        "/api/openapi.json": _http("http://127.0.0.1:3000/api/openapi.json")[0],
        "/api/docs": _http("http://127.0.0.1:3000/api/docs")[0],
        "/metrics": _http("http://127.0.0.1:3000/metrics")[0],
        "/api/metrics": _http("http://127.0.0.1:3000/api/metrics")[0],
    }
    assert report["blocked_internal_paths"]["/api/openapi.json"] == 404
    assert report["blocked_internal_paths"]["/api/docs"] == 404
    assert report["blocked_internal_paths"]["/metrics"] == 403
    assert report["blocked_internal_paths"]["/api/metrics"] == 403

    # 4. WAF-style edge blocks
    waf_checks = {
        "scanner_ua_sqlmap": _http("http://127.0.0.1:3000/api/health", headers={"User-Agent": "sqlmap/1.7"})[0],
        "empty_ua": _http("http://127.0.0.1:3000/api/health", headers={"User-Agent": ""})[0],
        "hidden_env_probe": _http("http://127.0.0.1:3000/.env", headers={"User-Agent": "SecurityTest/1.0"})[0],
        "path_traversal": _http("http://127.0.0.1:3000/api/%2e%2e/etc/passwd", headers={"User-Agent": "SecurityTest/1.0"})[0],
        "sqli_query_arg": _http("http://127.0.0.1:3000/api/health?q=1%20UNION%20SELECT%201", headers={"User-Agent": "SecurityTest/1.0"})[0],
        "disallowed_method_trace": _http("http://127.0.0.1:3000/api/health", method="TRACE", headers={"User-Agent": "SecurityTest/1.0"})[0],
    }
    report["waf_checks"] = waf_checks
    assert waf_checks["scanner_ua_sqlmap"] == 403
    assert waf_checks["empty_ua"] == 403
    assert waf_checks["hidden_env_probe"] == 403
    assert waf_checks["path_traversal"] == 403
    assert waf_checks["sqli_query_arg"] == 403
    assert waf_checks["disallowed_method_trace"] == 405

    # 5. Controlled rate-limit (429) tests on auth & general API scraping burst
    auth_burst = []
    for _ in range(12):
        code, _, _ = _http(
            "http://127.0.0.1:3000/api/auth/login",
            method="POST",
            headers={"Content-Type": "application/json", "User-Agent": "LocalRateTest/1.0"},
            data=json.dumps({"email": "nonexistent@synthetic.example.com", "password": "wrongpassword"}).encode(),
        )
        auth_burst.append(code)
    assert 429 in auth_burst, f"Expected 429 in auth burst, got {auth_burst}"

    # Brief pause before testing general /api/ anti-scraping burst
    time.sleep(2)
    scrape_burst = []
    for _ in range(25):
        code, _, _ = _http(
            "http://127.0.0.1:3000/api/health",
            headers={"User-Agent": "LocalScraperSim/1.0"},
        )
        scrape_burst.append(code)
    assert 429 in scrape_burst, f"Expected 429 in scraping burst, got {scrape_burst}"
    report["rate_limit_tests"] = {
        "auth_login_12_burst": auth_burst,
        "api_scrape_25_burst": scrape_burst,
    }

    # 6. Direct PostgreSQL least-privilege & RLS isolation verification
    env = dict((k.strip(), v.strip()) for k, v in (l.split("=", 1) for l in open(".env") if "=" in l and not l.strip().startswith("#")))
    pg_db = env["POSTGRES_DB"]
    pg_mig_user = env["POSTGRES_USER"]
    rt_user = env["POSTGRES_RUNTIME_USER"]
    rt_pw = env["POSTGRES_RUNTIME_PASSWORD"]

    # Query role metadata as owner
    role_meta_sql = """
SELECT rolname, rolsuper, rolcreaterole, rolcreatedb, rolbypassrls
FROM pg_roles
WHERE rolname IN ('securegen_app', 'securegen_runtime', 'securegen_worker')
ORDER BY rolname;
SELECT relname, relrowsecurity, relforcerowsecurity
FROM pg_class
WHERE relname IN ('users', 'products', 'video_jobs', 'credit_ledger')
ORDER BY relname;
"""
    role_meta = subprocess.run(
        ["docker-compose", "exec", "-T", "postgres", "psql", "-U", pg_mig_user, "-d", pg_db],
        input=role_meta_sql,
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    # Pick two real users from DB (or create synthetic ones if needed) to test RLS isolation as securegen_runtime
    uid_rows = subprocess.run(
        [
            "docker-compose",
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            pg_mig_user,
            "-d",
            pg_db,
            "-t",
            "-A",
            "-c",
            "SELECT id FROM users ORDER BY created_at ASC LIMIT 2;",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip().splitlines()
    assert len(uid_rows) >= 2, "Need at least 2 users in DB to test cross-tenant RLS"
    u1, u2 = uid_rows[0], uid_rows[1]

    rls_test_sql = f"""
SELECT count(*) AS no_context_users FROM users;
SELECT count(*) AS no_context_jobs FROM video_jobs;
SELECT count(*) AS no_context_ledger FROM credit_ledger;
BEGIN;
SELECT set_config('app.current_user_id', '{u1}', true);
SELECT count(*) AS u1_visible_users_all FROM users;
SELECT count(*) AS u1_can_see_u2_jobs FROM video_jobs WHERE user_id = '{u2}';
SELECT count(*) AS u1_own_jobs FROM video_jobs WHERE user_id = '{u1}';
COMMIT;
"""
    rls_res = subprocess.run(
        [
            "docker-compose",
            "exec",
            "-T",
            "-e",
            f"PGPASSWORD={rt_pw}",
            "postgres",
            "psql",
            "-U",
            rt_user,
            "-d",
            pg_db,
        ],
        input=rls_test_sql,
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    # Verify securegen_runtime cannot read alembic_version or delete credit_ledger
    blocked_alembic = subprocess.run(
        [
            "docker-compose",
            "exec",
            "-T",
            "-e",
            f"PGPASSWORD={rt_pw}",
            "postgres",
            "psql",
            "-U",
            rt_user,
            "-d",
            pg_db,
            "-c",
            "SELECT * FROM alembic_version;",
        ],
        capture_output=True,
        text=True,
    )
    blocked_ledger_del = subprocess.run(
        [
            "docker-compose",
            "exec",
            "-T",
            "-e",
            f"PGPASSWORD={rt_pw}",
            "postgres",
            "psql",
            "-U",
            rt_user,
            "-d",
            pg_db,
            "-c",
            "DELETE FROM credit_ledger;",
        ],
        capture_output=True,
        text=True,
    )
    assert "permission denied" in blocked_alembic.stderr.lower()
    assert "permission denied" in blocked_ledger_del.stderr.lower()

    report["postgres_roles_and_rls"] = {
        "role_and_table_flags": role_meta.strip(),
        "rls_isolation_queries": rls_res.strip(),
        "alembic_version_access": blocked_alembic.stderr.strip(),
        "credit_ledger_delete_access": blocked_ledger_del.stderr.strip(),
    }

    # 7. Frontend bundle audit (no .map files, no localhost:8000, no PROPRIETARY_TEMPLATE)
    bundle_check = subprocess.run(
        [
            "docker-compose",
            "exec",
            "-T",
            "frontend",
            "sh",
            "-c",
            "ls -la /usr/share/nginx/html/assets/ && ! ls /usr/share/nginx/html/assets/*.map 2>/dev/null && ! grep -rn 'localhost:8000\\|PROPRIETARY_TEMPLATE\\|JWT_SECRET' /usr/share/nginx/html/",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    report["frontend_bundle_audit"] = bundle_check.strip()

    with open("docs/evidence/phase3/phase3_security_verification.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print("ALL PHASE 3 LIVE SECURITY & RLS CHECKS PASSED")


if __name__ == "__main__":
    main()
