from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import uuid
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CreditLedger, User, VideoJob
from app.services.credit_service import capture_credits_for_job, reconcile_stale_jobs


def _register_user(client: TestClient, email: str, full_name: str = "Synthetic Tester") -> dict:
    response = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": full_name,
            "password": "SyntheticTestPass!123",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_health_endpoint(client: TestClient):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_generate_job_success_and_credit_capture(client: TestClient, db_session: Session):
    auth = _register_user(client, "alice@synthetic.example.com")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    assert auth["user"]["credits_balance"] == 50
    assert auth["user"]["available_credits"] == 50

    gen_res = client.post(
        "/api/generate",
        headers={**headers, "Idempotency-Key": "req-001"},
        json={
            "title": "Smart Geometry Kit",
            "category": "EdTech Hardware",
            "target_audience": "Middle School Math Teachers",
            "description": "Interactive classroom kit for visualizing 3D geometry concepts.",
        },
    )
    assert gen_res.status_code == 202, gen_res.text
    job_id = gen_res.json()["job_id"]

    job_res = client.get(f"/api/jobs/{job_id}", headers=headers)
    assert job_res.status_code == 200
    job_data = job_res.json()
    assert job_data["status"] == "completed"
    assert job_data["credits_charged"] == 10
    assert job_data["credits_reserved"] == 0
    assert "[PROPRIETARY_TEMPLATE" not in (job_data["ad_script_summary"] or "")

    me_res = client.get("/api/auth/me", headers=headers)
    assert me_res.status_code == 200
    assert me_res.json()["credits_balance"] == 40
    assert me_res.json()["credits_reserved"] == 0
    assert me_res.json()["available_credits"] == 40

    # Idempotency check: same Idempotency-Key must not create a new job or charge again.
    dup_res = client.post(
        "/api/generate",
        headers={**headers, "Idempotency-Key": "req-001"},
        json={
            "title": "Smart Geometry Kit",
            "description": "Interactive classroom kit for visualizing 3D geometry concepts.",
        },
    )
    assert dup_res.status_code == 202
    assert dup_res.json()["job_id"] == job_id

    me_after_dup = client.get("/api/auth/me", headers=headers)
    assert me_after_dup.json()["credits_balance"] == 40

    # Direct idempotency check on capture_credits_for_job
    assert capture_credits_for_job(db_session, uuid.UUID(job_id)) is False


def test_failed_job_releases_credits_and_safe_retry_succeeds(client: TestClient, db_session: Session):
    auth = _register_user(client, "bob@synthetic.example.com")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}

    fail_res = client.post(
        "/api/generate",
        headers=headers,
        json={
            "title": "Lab Safety VR",
            "category": "EdTech Software",
            "target_audience": "High School Science Labs",
            "description": "Virtual chemistry lab safety training module.",
            "simulate_failure": True,
        },
    )
    assert fail_res.status_code == 202
    job_id = fail_res.json()["job_id"]

    job_res = client.get(f"/api/jobs/{job_id}", headers=headers)
    assert job_res.status_code == 200
    job_data = job_res.json()
    assert job_data["status"] == "failed"
    assert job_data["retry_count"] == 2
    assert job_data["credits_charged"] == 0
    assert job_data["credits_reserved"] == 0

    me_res = client.get("/api/auth/me", headers=headers)
    assert me_res.json()["credits_balance"] == 50
    assert me_res.json()["credits_reserved"] == 0

    # Safe manual retry on failed job
    retry_res = client.post(f"/api/jobs/{job_id}/retry", headers=headers)
    assert retry_res.status_code == 202
    assert retry_res.json()["attempt_number"] == 2

    retried_job = client.get(f"/api/jobs/{job_id}", headers=headers).json()
    assert retried_job["status"] == "completed"
    assert retried_job["credits_charged"] == 10

    me_after_retry = client.get("/api/auth/me", headers=headers).json()
    assert me_after_retry["credits_balance"] == 40
    assert me_after_retry["credits_reserved"] == 0

    ledger_entries = db_session.scalars(
        select(CreditLedger).where(CreditLedger.job_id == uuid.UUID(job_id))
    ).all()
    entry_types = sorted((e.attempt_number, e.entry_type) for e in ledger_entries)
    assert entry_types == [(1, "release"), (1, "reserve"), (2, "capture"), (2, "reserve")]


def test_insufficient_credits_rejected(client: TestClient, db_session: Session):
    auth = _register_user(client, "lowcredits@synthetic.example.com")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    user = db_session.scalar(select(User).where(User.email == "lowcredits@synthetic.example.com"))
    assert user is not None
    user.credits_balance = 5
    db_session.commit()

    res = client.post(
        "/api/generate",
        headers=headers,
        json={"title": "Demo", "description": "Testing insufficient credit enforcement."},
    )
    assert res.status_code == 402


def test_stale_job_reconciliation_releases_reserved_credits(client: TestClient, db_session: Session):
    auth = _register_user(client, "stale@synthetic.example.com")
    user = db_session.scalar(select(User).where(User.email == "stale@synthetic.example.com"))
    assert user is not None

    stale_time = datetime.now(timezone.utc) - timedelta(minutes=30)
    stale_job = VideoJob(
        user_id=user.id,
        status="processing",
        attempt_number=1,
        credits_reserved=10,
        credits_charged=0,
        sim_duration_seconds=30,
        created_at=stale_time,
        updated_at=stale_time,
    )
    user.credits_reserved = 10
    db_session.add(stale_job)
    db_session.commit()

    reconciled_ids, released = reconcile_stale_jobs(db_session, stale_after_seconds=600)
    db_session.commit()

    assert stale_job.id in reconciled_ids
    assert released == 10
    db_session.refresh(user)
    db_session.refresh(stale_job)
    assert stale_job.status == "failed"
    assert user.credits_balance == 50
    assert user.credits_reserved == 0


def test_reconciled_failed_job_ignores_late_worker_redelivery(client: TestClient, db_session: Session):
    from app.worker.tasks import generate_video_task

    auth = _register_user(client, "redeliver@synthetic.example.com")
    user = db_session.scalar(select(User).where(User.email == "redeliver@synthetic.example.com"))
    assert user is not None

    stale_time = datetime.now(timezone.utc) - timedelta(minutes=30)
    job = VideoJob(
        user_id=user.id,
        status="processing",
        attempt_number=1,
        credits_reserved=10,
        credits_charged=0,
        sim_duration_seconds=0,
        created_at=stale_time,
        updated_at=stale_time,
    )
    user.credits_reserved = 10
    db_session.add(job)
    db_session.commit()

    reconcile_stale_jobs(db_session, stale_after_seconds=600)
    db_session.commit()

    # Simulate a late Celery redelivery for the already-reconciled failed attempt 1
    res = generate_video_task.run(str(job.id), attempt_number=1, request_id="late-redelivery")
    assert res["status"] == "failed"

    db_session.refresh(job)
    db_session.refresh(user)
    assert job.status == "failed"
    assert job.credits_charged == 0
    assert user.credits_balance == 50
    assert user.credits_reserved == 0


def test_cross_user_isolation_and_rbac(client: TestClient):
    alice = _register_user(client, "alice2@synthetic.example.com")
    bob = _register_user(client, "bob2@synthetic.example.com")
    alice_headers = {"Authorization": f"Bearer {alice['access_token']}"}
    bob_headers = {"Authorization": f"Bearer {bob['access_token']}"}

    gen_res = client.post(
        "/api/generate",
        headers=alice_headers,
        json={"title": "Alice Product", "description": "Private product brief owned by Alice."},
    )
    job_id = gen_res.json()["job_id"]

    # Bob cannot inspect or retry Alice's job, nor call admin reconcile
    assert client.get(f"/api/jobs/{job_id}", headers=bob_headers).status_code == 403
    assert client.post(f"/api/jobs/{job_id}/retry", headers=bob_headers).status_code == 403
    assert client.post("/api/admin/reconcile", headers=bob_headers).status_code == 403


def test_concurrent_credit_reservations_prevent_overspend(client: TestClient, db_session: Session):
    auth = _register_user(client, "concurrent@synthetic.example.com")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    user = db_session.scalar(select(User).where(User.email == "concurrent@synthetic.example.com"))
    assert user is not None
    user.credits_balance = 20
    db_session.commit()

    def submit_one(idx: int) -> int:
        res = client.post(
            "/api/generate",
            headers={**headers, "Idempotency-Key": f"concurrent-{idx}"},
            json={"title": f"Concurrent Product {idx}", "description": "Testing concurrent credit reservations."},
        )
        return res.status_code

    with ThreadPoolExecutor(max_workers=5) as pool:
        statuses = list(pool.map(submit_one, range(5)))

    assert statuses.count(202) == 2
    assert statuses.count(402) == 3

    me = client.get("/api/auth/me", headers=headers).json()
    assert me["credits_balance"] == 0
    assert me["credits_reserved"] == 0
    assert me["available_credits"] == 0


def test_duplicate_idempotency_keys_concurrent_requests(client: TestClient):
    auth = _register_user(client, "idemp@synthetic.example.com")
    headers = {"Authorization": f"Bearer {auth['access_token']}", "Idempotency-Key": "shared-key-xyz"}

    def submit_dup(_idx: int):
        res = client.post(
            "/api/generate",
            headers=headers,
            json={"title": "Idempotent Product", "description": "Testing duplicate concurrent idempotency keys."},
        )
        return res.status_code, res.json()["job_id"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(submit_dup, range(4)))

    assert all(code == 202 for code, _ in results)
    job_ids = {jid for _, jid in results}
    assert len(job_ids) == 1

    me = client.get("/api/auth/me", headers={"Authorization": headers["Authorization"]}).json()
    assert me["credits_balance"] == 40
    assert me["credits_reserved"] == 10 or me["credits_reserved"] == 0


def test_prometheus_metrics_endpoint_and_bounded_labels(client: TestClient):
    auth = _register_user(client, "metrics@synthetic.example.com")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    client.post(
        "/api/generate",
        headers=headers,
        json={"title": "Metrics Product", "description": "Verify bounded Prometheus labels and metrics."},
    )

    metrics_res = client.get("/metrics")
    assert metrics_res.status_code == 200
    body = metrics_res.text
    assert "securegen_http_requests_total" in body
    assert 'status_class="4xx"' in body
    assert 'status_class="5xx"' in body
    assert "securegen_http_request_duration_seconds_bucket" in body
    assert "securegen_jobs_by_status" in body
    assert "securegen_credit_ledger_events_total" in body
    assert "securegen_dependency_up" in body
    assert "metrics@synthetic.example.com" not in body
    assert auth["access_token"] not in body


def test_http_4xx_and_5xx_metrics_recorded(client: TestClient):
    # Trigger a real 401 (4xx) without credentials
    unauth = client.get("/api/auth/me")
    assert unauth.status_code == 401

    # Trigger a real 503 (5xx) via readiness check when Redis is unreachable (using bogus Redis URL)
    from app.core.config import get_settings

    settings = get_settings()
    orig_redis_url = settings.REDIS_URL
    settings.REDIS_URL = "redis://127.0.0.1:6399/0"
    try:
        ready_fail = client.get("/api/health/ready")
        assert ready_fail.status_code == 503
    finally:
        settings.REDIS_URL = orig_redis_url

    metrics_body = client.get("/metrics").text
    assert 'securegen_http_requests_total{method="GET",route="/api/auth/me",status_class="4xx"}' in metrics_body
    assert 'securegen_http_requests_total{method="GET",route="/api/health/ready",status_class="5xx"}' in metrics_body
