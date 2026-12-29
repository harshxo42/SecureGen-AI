"""Headless Chromium synthetic user-journey probe for frontend + generation flow."""
import os
import signal
import sys
import time
import structlog
from prometheus_client import Gauge, start_http_server
from playwright.sync_api import sync_playwright

structlog.configure(
    processors=[
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.stdlib.add_log_level,
        structlog.processors.JSONRenderer(),
    ]
)
logger = structlog.get_logger("synthetic-probe")

FRONTEND_URL = os.environ.get("PROBE_FRONTEND_URL", "http://frontend:3000")
PROBE_EMAIL = os.environ["PROBE_USER_EMAIL"]
PROBE_PASSWORD = os.environ["PROBE_USER_PASSWORD"]
PROBE_INTERVAL_SECONDS = int(os.environ.get("PROBE_INTERVAL_SECONDS", "30"))
PROBE_PORT = int(os.environ.get("PROBE_METRICS_PORT", "9115"))

FRONTEND_UP = Gauge(
    "securegen_synthetic_frontend_up",
    "1 if the frontend UI loaded cleanly in headless Chromium, else 0",
)
GENERATE_SUCCESS = Gauge(
    "securegen_synthetic_generate_success",
    "1 if the full browser sign-in + Generate Video Ad journey succeeded, else 0",
)
API_MISMATCH = Gauge(
    "securegen_synthetic_frontend_api_mismatch",
    "1 if browser requests targeted localhost:8000 or an unreachable non-origin API, else 0",
)
JOURNEY_DURATION = Gauge(
    "securegen_synthetic_journey_duration_seconds",
    "Wall-clock duration of the latest browser synthetic generation probe",
)
LAST_SUCCESS_TS = Gauge(
    "securegen_synthetic_last_success_timestamp",
    "Unix timestamp of the last successful synthetic generation probe",
)

_STOP = False


def _handle_signal(_signum, _frame):
    global _STOP
    _STOP = True


signal.signal(signal.SIGTERM, _handle_signal)
signal.signal(signal.SIGINT, _handle_signal)


def run_single_probe() -> None:
    started = time.perf_counter()
    frontend_loaded = 0
    generate_ok = 0
    api_mismatch = 0
    failed_urls: list[str] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context()
            page = context.new_page()
            page.set_default_timeout(15000)

            def on_request(req):
                if "localhost:8000" in req.url or "127.0.0.1:8000" in req.url:
                    nonlocal api_mismatch
                    api_mismatch = 1
                    failed_urls.append(req.url)

            def on_request_failed(req):
                if "/api/" in req.url or ":8000" in req.url:
                    nonlocal api_mismatch
                    if "localhost:8000" in req.url or "127.0.0.1:8000" in req.url:
                        api_mismatch = 1
                    failed_urls.append(f"{req.url} ({req.failure})")

            page.on("request", on_request)
            page.on("requestfailed", on_request_failed)

            resp = page.goto(FRONTEND_URL, wait_until="domcontentloaded")
            if resp is None or resp.status >= 400:
                raise RuntimeError(f"Frontend root returned status {getattr(resp, 'status', None)}")

            page.wait_for_selector("text=SecureGen AI Studio")
            frontend_loaded = 1

            # Switch to Sign In tab and authenticate using the dedicated synthetic probe account
            page.get_by_role("button", name="Sign In", exact=True).click()
            page.fill("#email", PROBE_EMAIL)
            page.fill("#password", PROBE_PASSWORD)

            with page.expect_response(
                lambda r: "/api/auth/login" in r.url and r.request.method == "POST",
                timeout=15000,
            ) as login_resp_info:
                page.locator("form button[type='submit']").click()

            login_resp = login_resp_info.value
            if login_resp.status != 200:
                raise RuntimeError(f"Probe login returned HTTP {login_resp.status}")

            page.wait_for_selector("text=Generate Synthetic Video Ad")

            # Submit a synthetic product brief through the real UI form
            page.fill("#prod-title", "Synthetic Probe Health Check")
            page.fill("#prod-desc", "Automated browser probe verifying frontend-to-backend generation flow.")

            with page.expect_response(
                lambda r: "/api/generate" in r.url and r.request.method == "POST",
                timeout=15000,
            ) as gen_resp_info:
                page.get_by_role("button", name="Generate Video Ad").click()

            gen_resp = gen_resp_info.value
            if gen_resp.status != 202:
                raise RuntimeError(f"Generate endpoint returned HTTP {gen_resp.status}")

            page.wait_for_selector("text=credits reserved", timeout=10000)
            generate_ok = 1
            browser.close()

    except Exception as exc:
        logger.error(
            "synthetic_probe_failed",
            error=str(exc),
            api_mismatch=api_mismatch,
            failed_urls=failed_urls,
        )
    else:
        LAST_SUCCESS_TS.set(time.time())
        logger.info(
            "synthetic_probe_passed",
            duration_seconds=round(time.perf_counter() - started, 3),
        )
    finally:
        FRONTEND_UP.set(frontend_loaded)
        GENERATE_SUCCESS.set(generate_ok)
        API_MISMATCH.set(api_mismatch)
        JOURNEY_DURATION.set(round(time.perf_counter() - started, 3))


def main() -> int:
    start_http_server(PROBE_PORT)
    logger.info("synthetic_probe_exporter_started", port=PROBE_PORT, frontend_url=FRONTEND_URL)
    while not _STOP:
        run_single_probe()
        for _ in range(PROBE_INTERVAL_SECONDS):
            if _STOP:
                break
            time.sleep(1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
