"""FastAPI application: middleware, error format, health checks, metrics and routes."""

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import redis
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app.api import analytics, auth, executions, knowledge, workflows, workspaces
from app.api.deps import redis_client
from app.config import get_settings
from app.db import session_scope
from app.errors import AppError
from app.logs import configure_logging, request_id
from app.models import Execution

settings = get_settings()
configure_logging(settings.log_level)
logger = logging.getLogger("signoff.api")

app = FastAPI(
    title="Signoff",
    version="1.0.0",
    description="Multi-agent workflow automation with human approval.",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    redoc_url=None,
)

REQUESTS = Counter("signoff_http_requests_total", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram("signoff_http_request_seconds", "Time to first byte", ["method", "route"])
EXECUTIONS = Gauge("signoff_executions", "Executions by status", ["status"])


def _error(status: int, code: str, message: str, details: Any = None) -> JSONResponse:
    body = {
        "error": {
            "code": code, "message": message, "details": details, "request_id": request_id.get(),
        }
    }  # fmt: skip
    return JSONResponse(body, status_code=status)


@app.exception_handler(AppError)
async def _app_error(_: Request, error: AppError) -> JSONResponse:
    return _error(error.status, error.code, error.message, error.details)


@app.exception_handler(HTTPException)
async def _http_error(_: Request, error: HTTPException) -> JSONResponse:
    return _error(error.status_code, "http_error", str(error.detail))


@app.exception_handler(RequestValidationError)
async def _validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
    # Leave out the rejected values: one of them may be a password.
    details = [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in error.errors()]
    first = details[0] if details else {"field": "request", "message": "invalid"}
    field = first["field"].removeprefix("body.")
    return _error(422, "invalid", f"{field}: {first['message']}", details)


@app.middleware("http")
async def _observe(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    given = request.headers.get("x-request-id", "")
    current = given if re.fullmatch(r"[\w-]{8,64}", given) else uuid.uuid4().hex
    request_id.set(current)
    started = time.monotonic()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("Unhandled error")
        response = _error(500, "internal_error", "Something went wrong on our side")
    seconds = time.monotonic() - started
    # The route template, not the path: raw ids would create endless metric series.
    route = getattr(request.scope.get("route"), "path", "unmatched")
    REQUESTS.labels(request.method, route, str(response.status_code)).inc()
    LATENCY.labels(request.method, route).observe(seconds)
    if route not in ("/healthz", "/readyz", "/metrics"):
        fields = {"method": request.method, "route": route, "status": response.status_code,
                  "ms": round(seconds * 1000)}  # fmt: skip
        logger.info("request", extra={"fields": fields})
    response.headers["X-Request-ID"] = current
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/healthz", include_in_schema=False)
def healthz() -> dict[str, str]:
    """The process is up. Deliberately checks nothing else."""
    return {"status": "ok"}


@app.get("/readyz", include_in_schema=False)
def readyz() -> JSONResponse:
    checks = {}
    try:
        with session_scope() as db:
            db.execute(text("SELECT 1 FROM users LIMIT 1"))
        checks["database"] = "ok"
    except SQLAlchemyError:
        checks["database"] = "unavailable"
    try:
        redis_client.ping()
        checks["redis"] = "ok"
    except redis.RedisError:
        checks["redis"] = "unavailable"
    ready = all(v == "ok" for v in checks.values())
    return JSONResponse(checks, status_code=200 if ready else 503)


@app.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    """Scraped inside the private network; the web proxy does not expose it."""
    with session_scope() as db:
        rows = db.execute(select(Execution.status, func.count()).group_by(Execution.status)).all()
    counts = {r[0]: r[1] for r in rows}
    for status in ("QUEUED", "RUNNING", "WAITING_FOR_APPROVAL", "PAUSED", "COMPLETED", "FAILED"):
        EXECUTIONS.labels(status).set(counts.get(status, 0))
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


for module in (auth, workspaces, workflows, executions, knowledge, analytics):
    app.include_router(module.router, prefix="/api/v1")
