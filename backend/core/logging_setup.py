"""
LabSecure AI v2 — Structured Logging Setup
Configures structlog for JSON output in production and pretty console output in dev.
Adds request_id context to every log line via FastAPI middleware.
"""

import uuid
import logging
import structlog
from typing import Any
from contextvars import ContextVar

# ── Context variable for per-request tracing ID ────────────────
request_id_var: ContextVar[str] = ContextVar("request_id", default="")


def get_request_id() -> str:
    return request_id_var.get("")


def _add_request_id(logger: Any, method: str, event_dict: dict) -> dict:
    rid = request_id_var.get("")
    if rid:
        event_dict["request_id"] = rid
    return event_dict


def _add_app_info(logger: Any, method: str, event_dict: dict) -> dict:
    event_dict["app"] = "labsecure"
    return event_dict


def setup_logging(debug: bool = False) -> None:
    """
    Configure structlog. Call once at application startup.

    In debug mode: pretty colored console output.
    In production: JSON output suitable for Datadog / CloudWatch / Loki.
    """
    log_level = logging.DEBUG if debug else logging.INFO

    # Configure standard library logging to funnel into structlog
    logging.basicConfig(
        format="%(message)s",
        level=log_level,
    )

    shared_processors = [
        structlog.contextvars.merge_contextvars,
        _add_request_id,
        _add_app_info,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
    ]

    if debug:
        # Pretty dev output
        structlog.configure(
            processors=shared_processors + [
                structlog.dev.ConsoleRenderer(colors=True),
            ],
            wrapper_class=structlog.make_filtering_bound_logger(log_level),
            context_class=dict,
            logger_factory=structlog.PrintLoggerFactory(),
            cache_logger_on_first_use=True,
        )
    else:
        # Production JSON output
        structlog.configure(
            processors=shared_processors + [
                structlog.processors.dict_tracebacks,
                structlog.processors.JSONRenderer(),
            ],
            wrapper_class=structlog.make_filtering_bound_logger(log_level),
            context_class=dict,
            logger_factory=structlog.PrintLoggerFactory(),
            cache_logger_on_first_use=True,
        )

    # Silence noisy libs
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


def get_logger(name: str = "") -> Any:
    """Return a structlog bound logger. Use instead of logging.getLogger()."""
    return structlog.get_logger(name)


# ── Request tracing middleware ─────────────────────────────────

async def request_id_middleware(request, call_next):
    """
    Attach a request id to every request and echo it back as X-Request-ID.

    An id supplied by an upstream proxy is honoured so a trace can be followed
    across services; otherwise a fresh one is generated. Every structlog line
    emitted while handling the request carries it via `_add_request_id`.
    """
    incoming = request.headers.get("X-Request-ID", "")
    # Only accept an upstream id that looks like one — this value ends up in
    # log lines, so it must not carry newlines or unbounded text.
    rid = incoming if (incoming and len(incoming) <= 64 and incoming.isascii()
                       and incoming.isprintable()) else uuid.uuid4().hex

    token = request_id_var.set(rid)
    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        return response
    finally:
        request_id_var.reset(token)


def add_rotating_file_handler(path: str = "server_debug.log",
                              max_bytes: int = 10 * 1024 * 1024,
                              backups: int = 5) -> None:
    """
    Mirror logs to a size-capped file.

    The previous plain FileHandler grew without bound and would eventually fill
    the host disk on a long-running deployment.
    """
    from logging.handlers import RotatingFileHandler

    try:
        handler = RotatingFileHandler(path, maxBytes=max_bytes, backupCount=backups)
        handler.setFormatter(logging.Formatter("%(message)s"))
        logging.getLogger().addHandler(handler)
    except OSError as e:
        logging.getLogger(__name__).warning(f"Could not open log file {path}: {e}")
