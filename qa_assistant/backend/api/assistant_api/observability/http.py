"""HTTP middleware that records request volume and latency."""

import logging
import time

from fastapi import FastAPI, Request

from backend.api.assistant_api.observability.metrics import Metrics

# Health checks and scrapes would drown the real traffic.
IGNORED_PATHS = frozenset({"/metrics", "/openapi.json"})


def configure_logging() -> None:
    logger = logging.getLogger("qa_assistant")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        )
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)


def instrument(app: FastAPI, metrics: Metrics) -> None:
    @app.middleware("http")
    async def record_request(request: Request, call_next):
        if request.url.path in IGNORED_PATHS:
            return await call_next(request)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = getattr(request.scope.get("route"), "path", "unmatched")
            metrics.http_requests.labels(request.method, route, str(status)).inc()
            metrics.http_duration.labels(request.method, route).observe(
                time.perf_counter() - started
            )
