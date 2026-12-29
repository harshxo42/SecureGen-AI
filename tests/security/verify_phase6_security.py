"""Phase 6 targeted security verification against the live local Docker edge.

Verifies SEC-08 remediation:
1. Random / malformed non-JWT Bearer strings (`Bearer random_<uuid>`) stay in Nginx's
   per-IP unauthenticated limit zone (`unauth_api_limit`, 5r/s burst=10) -> 401 + 429.
2. Forged 3-part JWTs rotating on every request below Nginx's per-token rate still trigger
   FastAPI's Redis-backed `rl:bad_auth:<ip>` limiter after 10 invalid tokens -> 429.
3. Legitimate authenticated user access works normally (and test rate-limit key cleanup
   avoids leaving the host IP throttled after the synthetic check).
"""
import base64
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
import uuid


def _http(url: str, method: str = "GET", headers: dict | None = None):
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode("utf-8", errors="replace")


def _fake_jwt(i: int) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
    pay = base64.urlsafe_b64encode(json.dumps({"sub": f"forged-{i}-{uuid.uuid4()}", "role": "user"}).encode()).decode().rstrip("=")
    sig = base64.urlsafe_b64encode(f"forgedsignature{i:04d}padding".encode()).decode().rstrip("=")
    return f"{hdr}.{pay}.{sig}"


def main() -> None:
    os.makedirs("docs/evidence/phase6", exist_ok=True)
    report: dict = {}

    # Clear any prior test rl:bad_auth:* keys before starting measurement
    subprocess.run(
        ["docker-compose", "exec", "-T", "redis", "redis-cli", "--scan", "--pattern", "rl:bad_auth:*"],
        capture_output=True,
        text=True,
    )

    # 1. Burst 20 distinct malformed Bearer strings (non-JWT format)
    # Wait briefly first so Nginx rate buckets start fresh.
    time.sleep(2.5)
    malformed_codes: list[int] = []
    for _ in range(20):
        code, _ = _http(
            "http://127.0.0.1:3000/api/auth/me",
            headers={"Authorization": f"Bearer random_{uuid.uuid4().hex}"},
        )
        malformed_codes.append(code)
    assert 429 in malformed_codes, f"Expected 429 from Nginx unauth_api_limit, got {malformed_codes}"
    report["malformed_bearer_burst_20"] = {
        "codes": malformed_codes,
        "counts": {str(c): malformed_codes.count(c) for c in sorted(set(malformed_codes))},
    }

    # Wait 3s for Nginx burst window to drain and reset rl:bad_auth before testing forged 3-part JWTs independently
    scan_mid = subprocess.run(
        ["docker-compose", "exec", "-T", "redis", "redis-cli", "--scan", "--pattern", "rl:bad_auth:*"],
        capture_output=True,
        text=True,
        check=True,
    )
    for k in [line.strip() for line in scan_mid.stdout.splitlines() if line.strip()]:
        subprocess.run(["docker-compose", "exec", "-T", "redis", "redis-cli", "DEL", k], capture_output=True, text=True, check=True)
    time.sleep(3.0)

    # 2. Send 15 rotating forged 3-part JWTs spaced at 0.25s (under Nginx 5r/s per token, hits FastAPI rl:bad_auth)
    forged_codes: list[int] = []
    for i in range(15):
        code, _ = _http(
            "http://127.0.0.1:3000/api/auth/me",
            headers={"Authorization": f"Bearer {_fake_jwt(i)}"},
        )
        forged_codes.append(code)
        time.sleep(0.25)
    assert forged_codes.count(401) <= 10 and forged_codes.count(429) >= 5, (
        f"Expected <=10 401 and >=5 429 from rl:bad_auth, got {forged_codes}"
    )
    report["rotating_forged_jwt_15"] = {
        "codes": forged_codes,
        "counts": {str(c): forged_codes.count(c) for c in sorted(set(forged_codes))},
    }

    # Clean only synthetic test rl:bad_auth keys from Redis so host test IP is not left blocked
    scan = subprocess.run(
        ["docker-compose", "exec", "-T", "redis", "redis-cli", "--scan", "--pattern", "rl:bad_auth:*"],
        capture_output=True,
        text=True,
        check=True,
    )
    deleted_keys = []
    for key in [k.strip() for k in scan.stdout.splitlines() if k.strip()]:
        subprocess.run(
            ["docker-compose", "exec", "-T", "redis", "redis-cli", "DEL", key],
            capture_output=True,
            text=True,
            check=True,
        )
        deleted_keys.append(key)
    report["cleaned_test_redis_keys"] = deleted_keys

    # 3. Verify health and valid synthetic user check after cleanup
    health_code, health_body = _http("http://127.0.0.1:3000/api/health")
    assert health_code == 200, f"Expected 200 on /api/health, got {health_code}: {health_body}"

    helper = """
from app.core.security import create_access_token
from app.db.models import User
from app.core.config import get_settings
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
s = get_settings()
eng = create_engine(s.DATABASE_MIGRATION_URL or s.DATABASE_URL)
with sessionmaker(bind=eng)() as db:
    u = db.scalar(select(User).where(User.role == "user", User.is_active == True).limit(1))
    print(create_access_token(subject=str(u.id), role=u.role))
"""
    tok_res = subprocess.run(
        ["docker-compose", "exec", "-T", "backend", "python", "-c", helper],
        capture_output=True,
        text=True,
        check=True,
    )
    valid_tok = tok_res.stdout.strip().splitlines()[-1]
    me_code, _ = _http(
        "http://127.0.0.1:3000/api/auth/me",
        headers={"Authorization": f"Bearer {valid_tok}"},
    )
    assert me_code == 200, f"Expected 200 for valid user after cleanup, got {me_code}"
    report["post_test_valid_user_me_status"] = me_code
    report["health_status"] = health_code

    with open("docs/evidence/phase6/phase6_security_verification.json", "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
