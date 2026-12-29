from datetime import timedelta
import jwt
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.models import User


def _register(client: TestClient, email: str) -> dict:
    res = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Security Tester",
            "password": "StrongSyntheticPass!123",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_jwt_validation_rejects_expired_malformed_and_tampered_tokens(client: TestClient):
    auth = _register(client, "jwt.tester@synthetic.example.com")
    uid = auth["user"]["id"]
    settings = get_settings()

    # Missing or malformed Bearer tokens
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer not.a.jwt"}).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Basic abc123"}).status_code == 401

    # Expired token
    expired = create_access_token(subject=uid, role="user", expires_delta=timedelta(minutes=-5))
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401

    # Wrong issuer/audience/type claims
    wrong_iss = jwt.encode(
        {
            "sub": uid,
            "role": "user",
            "iss": "evil-issuer",
            "aud": settings.JWT_AUDIENCE,
            "typ": "access",
            "iat": 1700000000,
            "exp": 9999999999,
        },
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {wrong_iss}"}).status_code == 401

    wrong_typ = jwt.encode(
        {
            "sub": uid,
            "role": "user",
            "iss": settings.JWT_ISSUER,
            "aud": settings.JWT_AUDIENCE,
            "typ": "refresh",
            "iat": 1700000000,
            "exp": 9999999999,
        },
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {wrong_typ}"}).status_code == 401

    # Role escalation inside forged/mismatched token rejected against DB role
    escalated = create_access_token(subject=uid, role="admin")
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {escalated}"}).status_code == 401


def test_mass_assignment_and_privilege_escalation_blocked(client: TestClient, db_session):
    # Registration with extra role or credits_balance fields must be rejected (422)
    res_role = client.post(
        "/api/auth/register",
        json={
            "email": "escalate@synthetic.example.com",
            "full_name": "Escalator",
            "password": "StrongSyntheticPass!123",
            "role": "admin",
        },
    )
    assert res_role.status_code == 422

    res_credits = client.post(
        "/api/auth/register",
        json={
            "email": "credits@synthetic.example.com",
            "full_name": "Credit Forger",
            "password": "StrongSyntheticPass!123",
            "credits_balance": 99999,
        },
    )
    assert res_credits.status_code == 422

    # Probe user cannot invoke admin endpoints
    probe_auth = _register(client, "probe.sec@synthetic.example.com")
    probe_user = db_session.query(User).filter(User.email == "probe.sec@synthetic.example.com").one()
    probe_user.role = "probe"
    db_session.commit()
    probe_token = create_access_token(subject=str(probe_user.id), role="probe")
    assert (
        client.post(
            "/api/admin/reconcile",
            headers={"Authorization": f"Bearer {probe_token}"},
        ).status_code
        == 403
    )


def test_idor_isolation_across_products_jobs_artifacts_and_ledger(client: TestClient):
    alice = _register(client, "alice.idor@synthetic.example.com")
    bob = _register(client, "bob.idor@synthetic.example.com")
    alice_hdr = {"Authorization": f"Bearer {alice['access_token']}"}
    bob_hdr = {"Authorization": f"Bearer {bob['access_token']}"}

    prod = client.post(
        "/api/products",
        headers=alice_hdr,
        json={
            "title": "Alice Confidential Brief",
            "category": "EdTech",
            "target_audience": "K-12",
            "description": "Alice synthetic product brief for isolation verification.",
        },
    )
    assert prod.status_code == 201
    prod_id = prod.json()["id"]

    job = client.post(
        "/api/generate",
        headers=alice_hdr,
        json={"product_id": prod_id},
    )
    assert job.status_code == 202
    job_id = job.json()["job_id"]

    # Bob cannot access Alice's product, generate using it, view job, or fetch artifact
    assert client.get(f"/api/products/{prod_id}", headers=bob_hdr).status_code == 403
    assert client.post("/api/generate", headers=bob_hdr, json={"product_id": prod_id}).status_code == 403
    assert client.get(f"/api/jobs/{job_id}", headers=bob_hdr).status_code == 403
    assert client.get(f"/api/jobs/{job_id}/artifact", headers=bob_hdr).status_code == 403
    assert client.post(f"/api/jobs/{job_id}/retry", headers=bob_hdr).status_code == 403

    # Bob's list endpoints must contain zero Alice records
    assert client.get("/api/products", headers=bob_hdr).json() == []
    assert client.get("/api/jobs", headers=bob_hdr).json() == []
    bob_ledger = client.get("/api/credits/ledger", headers=bob_hdr).json()
    assert all(entry["job_id"] != job_id for entry in bob_ledger)


def test_ip_and_schema_protection(client: TestClient):
    # OpenAPI / Swagger disabled by default
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/docs").status_code == 404

    auth = _register(client, "ip.protect@synthetic.example.com")
    assert "hashed_password" not in auth["user"]
    hdr = {"Authorization": f"Bearer {auth['access_token']}"}

    # Simulated failure must not leak raw Python exception text
    fail_res = client.post(
        "/api/generate",
        headers=hdr,
        json={
            "title": "Sanitized Error Test",
            "description": "Ensure internal exception messages are sanitized.",
            "simulate_failure": True,
        },
    )
    assert fail_res.status_code == 202
    job = client.get(f"/api/jobs/{fail_res.json()['job_id']}", headers=hdr).json()
    assert job["status"] == "failed"
    assert "RuntimeError" not in (job["error_message"] or "")
    assert "Simulated rendering pipeline failure" not in (job["error_message"] or "")
    assert "prompt_template_version" not in job


def test_random_and_forged_bearer_tokens_cannot_bypass_rate_limit(client: TestClient):
    import base64

    codes = []
    for idx in range(15):
        fake_sig = base64.urlsafe_b64encode(f"random-signature-{idx}".encode()).decode().rstrip("=")
        forged_jwt = f"eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.{fake_sig}"
        res = client.get("/api/auth/me", headers={"Authorization": f"Bearer {forged_jwt}"})
        codes.append(res.status_code)

    assert codes[:10] == [401] * 10
    assert codes[10:] == [429] * 5
