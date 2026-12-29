import time
import uuid
import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.api.routes import auth, health, jobs, products
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.core.metrics import record_http_metric, register_metrics_collector

configure_logging()
logger = get_logger(__name__)
settings = get_settings()
register_metrics_collector()

app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description="EDXSO Assignment 1 synthetic AI video ad studio API.",
    docs_url="/docs" if settings.ENABLE_OPENAPI_DOCS else None,
    redoc_url="/redoc" if settings.ENABLE_OPENAPI_DOCS else None,
    openapi_url="/openapi.json" if settings.ENABLE_OPENAPI_DOCS else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
)


@app.exception_handler(Exception)
async def sanitized_exception_handler(request: Request, _exc: Exception) -> JSONResponse:
    """Ensure unhandled errors never disclose stack traces or internal details."""
    request_id = getattr(request.state, "request_id", "unknown")
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error", "request_id": request_id},
        headers={"X-Request-ID": request_id},
    )


def _resolve_route_label(request: Request) -> str:
    route = request.scope.get("route")
    route_path = getattr(route, "path", "/unmatched")
    if route is not None and request.url.path.startswith(settings.API_PREFIX) and not route_path.startswith(settings.API_PREFIX):
        return f"{settings.API_PREFIX}{route_path}"
    return route_path


@app.middleware("http")
async def request_context_middleware(request: Request, call_next) -> Response:
    """Attach a correlation X-Request-ID, record Prometheus metrics, and emit JSON logs."""
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    request.state.request_id = request_id

    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(
        request_id=request_id,
        method=request.method,
        path=request.url.path,
    )

    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
    except Exception:
        elapsed = time.perf_counter() - started
        route_path = _resolve_route_label(request)
        if request.url.path != "/metrics":
            record_http_metric(request.method, route_path, 500, elapsed)
        logger.exception("http_request_unhandled_error", route=route_path, duration_ms=round(elapsed * 1000, 2))
        raise

    elapsed = time.perf_counter() - started
    route_path = _resolve_route_label(request)
    if request.url.path != "/metrics":
        record_http_metric(request.method, route_path, status_code, elapsed)

    response.headers["X-Request-ID"] = request_id
    if request.url.path != "/metrics":
        logger.info(
            "http_request_completed",
            route=route_path,
            status_code=status_code,
            duration_ms=round(elapsed * 1000, 2),
        )
    return response


@app.get("/metrics", include_in_schema=False)
def prometheus_metrics() -> Response:
    """Expose Prometheus metrics endpoint."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


app.include_router(health.router, prefix=settings.API_PREFIX)
app.include_router(auth.router, prefix=settings.API_PREFIX)
app.include_router(products.router, prefix=settings.API_PREFIX)
app.include_router(jobs.router, prefix=settings.API_PREFIX)
