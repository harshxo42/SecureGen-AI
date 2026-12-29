from datetime import datetime, timedelta, timezone
import time
import redis
from sqlalchemy import func, select, text
from prometheus_client import Counter, Histogram, REGISTRY
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, HistogramMetricFamily

from app.core.config import get_settings
from app.db.models import CreditLedger, User, VideoJob
from app.db.session import SessionLocal

HTTP_REQUESTS_TOTAL = Counter(
    "securegen_http_requests_total",
    "Total HTTP requests handled by the FastAPI application",
    ["method", "route", "status_class"],
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "securegen_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

AUTH_FAILURES_TOTAL = Counter(
    "securegen_auth_failures_total",
    "Authentication and authorization failures by bounded reason",
    ["reason"],
)

ADMIN_ACTIVITY_TOTAL = Counter(
    "securegen_admin_activity_total",
    "Administrative endpoint invocations by outcome",
    ["outcome"],
)

_AUTH_FAILURE_REASONS = (
    "invalid_credentials",
    "invalid_token",
    "forbidden_role",
    "forbidden_ownership",
)
_ADMIN_OUTCOMES = ("allowed", "denied")

_JOB_DURATION_BUCKETS = (1.0, 5.0, 15.0, 30.0, 45.0, 60.0, 75.0, 90.0, 120.0)
_JOB_STATUSES = ("queued", "processing", "completed", "failed")
_LEDGER_TYPES = ("grant", "reserve", "capture", "release")


class SecureGenCollector:
    """Prometheus collector exporting bounded database, queue, worker, and credit metrics."""

    def collect(self):
        settings = get_settings()
        db_up = 0
        redis_up = 0
        queue_len = 0
        workers_online = 0
        status_counts = {s: 0 for s in _JOB_STATUSES}
        stale_count = 0
        credits_reserved_total = 0
        ledger_counts = {t: 0 for t in _LEDGER_TYPES}
        ledger_volume = {t: 0 for t in _LEDGER_TYPES}
        durations: list[float] = []

        # Check Redis connectivity, queue depth, and live worker heartbeats
        try:
            r = redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=1.5, socket_timeout=1.5)
            if r.ping():
                redis_up = 1
                queue_len = int(r.llen("celery"))
                workers_online = sum(1 for _ in r.scan_iter(match="securegen:worker:heartbeat:*", count=50))
        except Exception:
            redis_up = 0

        # Query PostgreSQL metrics safely with short session scope
        try:
            with SessionLocal() as db:
                db.execute(text("SELECT 1"))
                db_up = 1

                if db.bind is not None and db.bind.dialect.name == "postgresql":
                    snap = db.execute(
                        text("SELECT get_metrics_snapshot(:stale_sec)"),
                        {"stale_sec": settings.STALE_JOB_TIMEOUT_SECONDS},
                    ).scalar() or {}
                    for st, cnt in (snap.get("status_counts") or {}).items():
                        if st in status_counts:
                            status_counts[st] = int(cnt)
                    stale_count = int(snap.get("stale_count") or 0)
                    credits_reserved_total = int(snap.get("credits_reserved_total") or 0)
                    for item in snap.get("ledger") or []:
                        et = item.get("entry_type")
                        if et in ledger_counts:
                            ledger_counts[et] = int(item.get("cnt") or 0)
                            amt_sum = int(item.get("amt_sum") or 0)
                            res_sum = int(item.get("res_sum") or 0)
                            ledger_volume[et] = amt_sum if amt_sum > 0 else res_sum
                    for d in snap.get("durations") or []:
                        val = float(d)
                        if val >= 0:
                            durations.append(val)
                else:
                    for row_status, cnt in db.execute(
                        select(VideoJob.status, func.count(VideoJob.id)).group_by(VideoJob.status)
                    ):
                        if row_status in status_counts:
                            status_counts[row_status] = int(cnt)

                    cutoff = datetime.now(timezone.utc) - timedelta(seconds=settings.STALE_JOB_TIMEOUT_SECONDS)
                    stale_val = db.scalar(
                        select(func.count(VideoJob.id)).where(
                            VideoJob.status.in_(["queued", "processing"]),
                            VideoJob.updated_at < cutoff,
                        )
                    )
                    stale_count = int(stale_val or 0)

                    reserved_sum = db.scalar(select(func.coalesce(func.sum(User.credits_reserved), 0)))
                    credits_reserved_total = int(reserved_sum or 0)

                    for entry_type, cnt, amt_sum, res_sum in db.execute(
                        select(
                            CreditLedger.entry_type,
                            func.count(CreditLedger.id),
                            func.coalesce(func.sum(func.abs(CreditLedger.amount)), 0),
                            func.coalesce(func.sum(func.abs(CreditLedger.reserved_delta)), 0),
                        ).group_by(CreditLedger.entry_type)
                    ):
                        if entry_type in ledger_counts:
                            ledger_counts[entry_type] = int(cnt)
                            ledger_volume[entry_type] = int(amt_sum if amt_sum > 0 else res_sum)

                    completed_jobs = db.execute(
                        select(VideoJob.started_at, VideoJob.completed_at).where(
                            VideoJob.status == "completed",
                            VideoJob.started_at.is_not(None),
                            VideoJob.completed_at.is_not(None),
                        )
                    ).all()
                    for started_at, completed_at in completed_jobs:
                        delta = (completed_at - started_at).total_seconds()
                        if delta >= 0:
                            durations.append(delta)
        except Exception:
            db_up = 0

        dep_metric = GaugeMetricFamily(
            "securegen_dependency_up",
            "Connectivity status for core backend dependencies (1=up, 0=down)",
            labels=["dependency"],
        )
        dep_metric.add_metric(["postgres"], db_up)
        dep_metric.add_metric(["redis"], redis_up)
        yield dep_metric

        q_metric = GaugeMetricFamily(
            "securegen_redis_queue_length",
            "Current length of the Celery Redis queue",
        )
        q_metric.add_metric([], queue_len)
        yield q_metric

        w_metric = GaugeMetricFamily(
            "securegen_workers_online",
            "Number of active Celery workers publishing a live heartbeat",
        )
        w_metric.add_metric([], workers_online)
        yield w_metric

        jobs_metric = GaugeMetricFamily(
            "securegen_jobs_by_status",
            "Current count of video jobs grouped by lifecycle status",
            labels=["status"],
        )
        for st in _JOB_STATUSES:
            jobs_metric.add_metric([st], status_counts[st])
        yield jobs_metric

        stale_metric = GaugeMetricFamily(
            "securegen_jobs_stale_count",
            "Number of queued or processing jobs exceeding stale timeout",
        )
        stale_metric.add_metric([], stale_count)
        yield stale_metric

        reserved_metric = GaugeMetricFamily(
            "securegen_credits_currently_reserved",
            "Total credits currently held in active reservations across users",
        )
        reserved_metric.add_metric([], credits_reserved_total)
        yield reserved_metric

        ledger_cnt_metric = CounterMetricFamily(
            "securegen_credit_ledger_events_total",
            "Total credit ledger transactions by entry type",
            labels=["entry_type"],
        )
        ledger_vol_metric = CounterMetricFamily(
            "securegen_credit_ledger_volume_total",
            "Cumulative credit units processed by entry type",
            labels=["entry_type"],
        )
        for et in _LEDGER_TYPES:
            ledger_cnt_metric.add_metric([et], ledger_counts[et])
            ledger_vol_metric.add_metric([et], ledger_volume[et])
        yield ledger_cnt_metric
        yield ledger_vol_metric

        bucket_counts = []
        for bound in _JOB_DURATION_BUCKETS:
            bucket_counts.append((str(bound), sum(1 for d in durations if d <= bound)))
        bucket_counts.append(("+Inf", len(durations)))

        dur_metric = HistogramMetricFamily(
            "securegen_job_processing_duration_seconds",
            "Histogram of completed video job processing durations in seconds",
        )
        dur_metric.add_metric([], buckets=bucket_counts, sum_value=sum(durations))
        yield dur_metric


_collector_registered = False


def register_metrics_collector() -> None:
    """Register the custom SecureGen collector once per process."""
    global _collector_registered
    if not _collector_registered:
        REGISTRY.register(SecureGenCollector())
        # Initialize 4xx/5xx series to 0 so Prometheus rate/increase and Grafana
        # distinguish a genuine 0% error rate from an unavailable backend target.
        HTTP_REQUESTS_TOTAL.labels(method="GET", route="/api/health/ready", status_class="5xx")
        HTTP_REQUESTS_TOTAL.labels(method="POST", route="/api/generate", status_class="4xx")
        HTTP_REQUESTS_TOTAL.labels(method="POST", route="/api/generate", status_class="5xx")
        for reason in _AUTH_FAILURE_REASONS:
            AUTH_FAILURES_TOTAL.labels(reason=reason)
        for outcome in _ADMIN_OUTCOMES:
            ADMIN_ACTIVITY_TOTAL.labels(outcome=outcome)
        _collector_registered = True


def record_http_metric(method: str, route: str, status_code: int, duration_seconds: float) -> None:
    """Record bounded HTTP request count and latency observation."""
    status_class = f"{status_code // 100}xx"
    HTTP_REQUESTS_TOTAL.labels(method=method, route=route, status_class=status_class).inc()
    HTTP_REQUEST_DURATION_SECONDS.labels(method=method, route=route).observe(duration_seconds)


def record_auth_failure(reason: str) -> None:
    """Record a bounded authentication or authorization failure metric."""
    safe_reason = reason if reason in _AUTH_FAILURE_REASONS else "invalid_token"
    AUTH_FAILURES_TOTAL.labels(reason=safe_reason).inc()


def record_admin_activity(outcome: str) -> None:
    """Record administrative endpoint usage or unauthorized attempt."""
    safe_outcome = outcome if outcome in _ADMIN_OUTCOMES else "denied"
    ADMIN_ACTIVITY_TOTAL.labels(outcome=safe_outcome).inc()
