"""Progressive Locust load test for SecureGen AI (10, 25, 50 concurrent synthetic users).

Tracks exact HTTP status codes separately so intentional edge throttling (HTTP 429)
and credit-exhaustion guards (HTTP 402) are never conflated with server errors (5xx).
"""
from collections import Counter
import json
import os
import threading
import time
import uuid
from locust import HttpUser, between, events, task

_STATS_LOCK = threading.Lock()
_STATUS_COUNTS: Counter[str] = Counter()
_ENDPOINT_STATUS_COUNTS: dict[str, Counter[str]] = {}
_CREATED_JOB_IDS: list[str] = []
_TOKEN_POOL: list[str] = []


def _load_token_pool() -> list[str]:
    token_file = os.environ.get("LOAD_TOKEN_FILE", "")
    if token_file and os.path.exists(token_file):
        with open(token_file, encoding="utf-8") as f:
            data = json.load(f)
            return list(data.get("tokens", []))
    return []


def _record_status(endpoint: str, status_code: int) -> None:
    with _STATS_LOCK:
        _STATUS_COUNTS[str(status_code)] += 1
        if endpoint not in _ENDPOINT_STATUS_COUNTS:
            _ENDPOINT_STATUS_COUNTS[endpoint] = Counter()
        _ENDPOINT_STATUS_COUNTS[endpoint][str(status_code)] += 1


@events.test_start.add_listener
def on_test_start(environment, **_kwargs):
    global _TOKEN_POOL
    with _STATS_LOCK:
        _STATUS_COUNTS.clear()
        _ENDPOINT_STATUS_COUNTS.clear()
        _CREATED_JOB_IDS.clear()
        _TOKEN_POOL = _load_token_pool()


@events.test_stop.add_listener
def on_test_stop(environment, **_kwargs):
    summary_path = os.environ.get("LOAD_SUMMARY_FILE")
    if not summary_path:
        return
    with _STATS_LOCK:
        payload = {
            "status_counts": dict(_STATUS_COUNTS),
            "endpoint_status_counts": {k: dict(v) for k, v in _ENDPOINT_STATUS_COUNTS.items()},
            "jobs_created_count": len(_CREATED_JOB_IDS),
            "sample_job_ids": _CREATED_JOB_IDS[:10],
        }
    os.makedirs(os.path.dirname(summary_path), exist_ok=True)
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


class SecureGenUser(HttpUser):
    wait_time = between(1.0, 2.5)
    host = os.environ.get("LOCUST_HOST", "http://127.0.0.1:3000")

    def on_start(self) -> None:
        self.token: str | None = None
        self.last_job_id: str | None = None
        self.headers = {"User-Agent": "SecureGen-LocustLoadTest/1.0"}

        with _STATS_LOCK:
            if _TOKEN_POOL:
                self.token = _TOKEN_POOL.pop(0)

        if self.token is None:
            # Fallback registration if no pre-seeded token pool was provided
            email = f"locust.{uuid.uuid4().hex[:10]}@synthetic.example.com"
            for attempt in range(4):
                with self.client.post(
                    "/api/auth/register",
                    json={
                        "email": email,
                        "full_name": "Locust Synthetic User",
                        "password": "SyntheticLoadPass!123",
                    },
                    headers=self.headers,
                    name="/api/auth/register",
                    catch_response=True,
                ) as resp:
                    _record_status("/api/auth/register", resp.status_code)
                    if resp.status_code == 201:
                        self.token = resp.json()["access_token"]
                        resp.success()
                        break
                    elif resp.status_code == 429:
                        resp.success()  # Counted separately in status_counts; do not flag as 5xx
                        time.sleep(1.5 * (attempt + 1))
                    else:
                        resp.failure(f"Register failed HTTP {resp.status_code}")
                        break

    def _auth_headers(self) -> dict[str, str]:
        if not self.token:
            return dict(self.headers)
        return {**self.headers, "Authorization": f"Bearer {self.token}"}

    @task(3)
    def submit_generation_job(self) -> None:
        if not self.token:
            return
        idem_key = str(uuid.uuid4())
        with self.client.post(
            "/api/generate",
            json={
                "title": "Synthetic EdTech Load Module",
                "category": "EdTech Software",
                "target_audience": "K-12 Science Classrooms",
                "description": "Controlled synthetic product brief for 50-user concurrency testing.",
            },
            headers={**self._auth_headers(), "Idempotency-Key": idem_key},
            name="/api/generate",
            catch_response=True,
        ) as resp:
            _record_status("/api/generate", resp.status_code)
            if resp.status_code == 202:
                jid = resp.json()["job_id"]
                self.last_job_id = jid
                with _STATS_LOCK:
                    _CREATED_JOB_IDS.append(jid)
                resp.success()
            elif resp.status_code in (402, 429):
                # Intentional credit guard (402) or edge rate-limit (429): tracked separately from server failures
                resp.success()
            else:
                resp.failure(f"Unexpected status {resp.status_code}")

    @task(5)
    def poll_jobs_and_profile(self) -> None:
        if not self.token:
            return
        target = f"/api/jobs/{self.last_job_id}" if self.last_job_id else "/api/jobs"
        label = "/api/jobs/{id}" if self.last_job_id else "/api/jobs"
        with self.client.get(
            target,
            headers=self._auth_headers(),
            name=label,
            catch_response=True,
        ) as resp:
            _record_status(label, resp.status_code)
            if resp.status_code in (200, 429):
                resp.success()
            else:
                resp.failure(f"Unexpected status {resp.status_code}")

    @task(2)
    def check_credits_and_ledger(self) -> None:
        if not self.token:
            return
        with self.client.get(
            "/api/auth/me",
            headers=self._auth_headers(),
            name="/api/auth/me",
            catch_response=True,
        ) as resp:
            _record_status("/api/auth/me", resp.status_code)
            if resp.status_code in (200, 429):
                resp.success()
            else:
                resp.failure(f"Unexpected status {resp.status_code}")
