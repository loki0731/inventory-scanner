"""Structured, secret-safe operational logging shared by controller and workers."""

import json
import logging
import re
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from traceback import extract_tb
from uuid import uuid4

from app.core.config import settings

_context = ContextVar("logging_context", default=None)
_FIELDS = (
    "request_id", "correlation_id", "task_id", "scan_id", "asset_id", "project_id", "collector_id",
    "user_id", "export_id", "duration_ms", "outcome", "error_code", "attempt", "http_method",
    "http_route", "http_status", "status", "software_count", "protocol",
)
_SECRET_NAME = re.compile(
    r"password|passwd|secret|authorization|cookie|token|private.?key|api.?key|session|ntlm|"
    r"connection.?string|database.?url|request.?body|response.?body|stdout|stderr|raw.?output|encrypted",
    re.I,
)
_SECRET_ASSIGNMENT = re.compile(
    r"""(?ix) (["']?(?:password|passwd|pwd|secret|authorization|cookie|set-cookie|"""
    r"""(?:access|refresh|session|api|worker)[_-]?(?:token|key|id)|private[_-]?key|ntlm(?:[_-]?hash)?|"""
    r"""(?:request|response)[_-]?body|raw[_-]?output|stdout|stderr)["']?\s*[:=]\s*)[^\r\n;,]+"""
)
_PRIVATE_KEY = re.compile(r"-----BEGIN [^-\r\n]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-\r\n]*PRIVATE KEY-----|\Z)")
_URI_CREDENTIAL = re.compile(r"(://)[^\s/@]+@")
_BEARER = re.compile(r"\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=\-]+", re.I)
_HASH = re.compile(r"\b[\da-f]{32}:[\da-f]{32}\b", re.I)
_CODE = re.compile(r"[A-Z][A-Z_0-9]{0,95}\Z")


def clean_text(value: str, limit: int = 2048) -> str:
    value = _PRIVATE_KEY.sub("[REDACTED]", value)
    value = _URI_CREDENTIAL.sub(r"\1[REDACTED]@", value)
    value = _BEARER.sub("[REDACTED]", value)
    value = _HASH.sub("[REDACTED]", value)
    value = _SECRET_ASSIGNMENT.sub(r"\1[REDACTED]", value)
    for configured in (settings.api_token, settings.cve_monitor_token, settings.credential_encryption_key,
                       *settings.remote_worker_tokens.values()):
        if configured and (secret := configured.get_secret_value()):
            value = value.replace(secret, "[REDACTED]")
    return value[:limit]


def sanitize(value, depth=0):
    """Bound and clean structured data without serializing arbitrary objects."""
    if depth > 6:
        return None
    if isinstance(value, dict):
        return {clean_text(key, 128): sanitize(item, depth + 1) for key, item in list(value.items())[:100]
                if isinstance(key, str) and not _SECRET_NAME.search(key)}
    if isinstance(value, (tuple, list)):
        return [sanitize(item, depth + 1) for item in value[:100]]
    if isinstance(value, str):
        return clean_text(value)
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return None


def context():
    return _context.get() or {}


def set_context(**values):
    current = _context.get()
    if current is not None:
        current.update(values)


@contextmanager
def bind_context(**values):
    token = _context.set({**context(), **values})
    try:
        yield
    finally:
        _context.reset(token)


def operation_id():
    return context().get("correlation_id") or uuid4().hex


def event(logger, level, code, message, *, exc_info=False, **fields):
    logger.log(level, message, extra={"event_code": code, **fields}, exc_info=exc_info)


class JsonFormatter(logging.Formatter):
    def format(self, record):
        code = getattr(record, "event_code", None) or getattr(record, "event", None)
        if not isinstance(code, str) or not _CODE.fullmatch(code):
            code = "COMPONENT_EXCEPTION" if record.exc_info else "COMPONENT_LOG"
        # Third-party messages can contain HTTP URLs, SQL parameters or remote
        # transport output. Runtime arguments on legacy exception calls are equally untrusted.
        if code.startswith("COMPONENT_") and (
            record.exc_info or record.name.startswith(("httpx", "httpcore", "asyncssh", "sqlalchemy", "urllib3", "pypsrp",
                                    "app.collectors", "app.connections"))
        ):
            message = "Component raised an exception" if record.exc_info else "Transport or database event"
        else:
            message = clean_text(record.getMessage())
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname, "event_code": code, "message": message,
            "service": "kage-inventory", "component": record.name.removeprefix("app.").split(".")[0],
            "logger": record.name,
        }
        active = context()
        payload.update(sanitize({key: value for key in _FIELDS
                                 if (value := getattr(record, key, active.get(key))) is not None}))
        if record.exc_info and record.exc_info[0]:
            payload["exception_type"] = record.exc_info[0].__name__
            # Stack frames preserve the call path without exception messages,
            # source lines or locals, all of which may contain secrets.
            payload["stack_trace"] = [
                {"file": Path(frame.filename).name, "line": frame.lineno, "function": frame.name}
                for frame in extract_tb(record.exc_info[2], limit=40)
            ]
        return json.dumps(payload, ensure_ascii=False)


class TextFormatter(JsonFormatter):
    def format(self, record):
        entry = json.loads(super().format(record))
        return f"{entry['timestamp']} {entry['level']} {entry['event_code']} {entry['message']} " + json.dumps(
            {key: value for key, value in entry.items() if key not in {"timestamp", "level", "event_code", "message"}},
            ensure_ascii=False,
        )


def configure_logging():
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if settings.log_format == "json" else TextFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    logging.getLogger("uvicorn.access").disabled = True
    for name in ("httpx", "httpcore", "sqlalchemy.engine", "asyncssh", "apscheduler"):
        logging.getLogger(name).setLevel(logging.WARNING)


class RequestLoggingMiddleware:
    def __init__(self, app):
        self.app = app
        self.logger = logging.getLogger("app.api.http")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id = uuid4().hex
        started = monotonic()
        status = 500

        async def send_with_id(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message["headers"] = [*message.get("headers", []), (b"x-request-id", request_id.encode())]
            await send(message)

        def log_request(failed=False, exc_info=False):
            route = getattr(scope.get("route"), "path", "<unmatched>")
            if route in {"/api/v1/workers/{segment}/claim", "/api/v1/workers/{segment}/{scan_id}/heartbeat"} and not failed and status < 400:
                return
            if route in {"/health", "/ready"} and not failed and status < 400:
                return
            rejected = status >= 400 or failed
            event(self.logger, logging.ERROR if failed else logging.WARNING if rejected else logging.INFO,
                  "API_REQUEST_FAILED" if rejected else "API_REQUEST_COMPLETED", "HTTP request finished",
                  http_method=scope["method"], http_route=route, http_status=status,
                  duration_ms=round((monotonic() - started) * 1000), exc_info=exc_info,
                  outcome="failure" if status >= 400 or failed else "success")

        with bind_context(request_id=request_id, correlation_id=request_id, source_ip=(scope.get("client") or (None,))[0]):
            try:
                await self.app(scope, receive, send_with_id)
            except Exception:
                log_request(True, True)
                raise
            else:
                log_request(status >= 500)
