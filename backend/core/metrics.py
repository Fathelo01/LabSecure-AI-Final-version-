"""
LabSecure AI v2 — Prometheus Metrics

Exposes operational counters at /metrics. The series here are chosen to answer
the questions an operator actually asks about an access-control system: are
doors responding, are recognitions succeeding, is anything being denied more
than usual, and are the cameras still up.

Deliberately excluded: anything keyed by user identity. Metrics endpoints are
routinely scraped into systems with far looser access control than the
application itself, so per-person access patterns must not leak through here.
"""

import logging
import time

from prometheus_client import Counter, Gauge, Histogram, CollectorRegistry, generate_latest
from prometheus_client import CONTENT_TYPE_LATEST

logger = logging.getLogger(__name__)

registry = CollectorRegistry(auto_describe=True)

http_requests = Counter(
    "labsecure_http_requests_total",
    "HTTP requests handled, by method, route template and status class.",
    ["method", "route", "status"],
    registry=registry,
)

http_latency = Histogram(
    "labsecure_http_request_seconds",
    "HTTP request latency in seconds.",
    ["method", "route"],
    registry=registry,
)

access_decisions = Counter(
    "labsecure_access_decisions_total",
    "Access control decisions, by outcome (granted/denied) and reason.",
    ["outcome", "reason"],
    registry=registry,
)

recognition_events = Counter(
    "labsecure_face_recognitions_total",
    "Face recognition attempts, by result (match/unknown/spoof).",
    ["result"],
    registry=registry,
)

cameras_online = Gauge(
    "labsecure_cameras_online",
    "Number of cameras currently reachable.",
    registry=registry,
)

auth_failures = Counter(
    "labsecure_auth_failures_total",
    "Failed authentication attempts, by stage (password/mfa/token).",
    ["stage"],
    registry=registry,
)


def render() -> tuple[bytes, str]:
    """Return (payload, content_type) for the /metrics endpoint."""
    return generate_latest(registry), CONTENT_TYPE_LATEST


def _route_template(request) -> str:
    """
    Resolve the matched route pattern rather than the concrete path.

    Using the raw path would create a new time series per user id or room id
    and blow up cardinality.
    """
    route = request.scope.get("route")
    return getattr(route, "path", None) or "unmatched"


async def metrics_middleware(request, call_next):
    """Record count and latency for every request."""
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        elapsed = time.perf_counter() - start
        route = _route_template(request)
        # Bucket by status class so a scan producing many distinct codes
        # cannot inflate cardinality.
        status_class = f"{status // 100}xx"
        try:
            http_requests.labels(request.method, route, status_class).inc()
            http_latency.labels(request.method, route).observe(elapsed)
        except Exception as e:  # never let instrumentation break a response
            logger.debug(f"metrics recording failed: {e}")
