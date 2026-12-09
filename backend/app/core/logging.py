"""Structured JSON logging with redaction.

Two redaction layers run on every log event, including third-party library logs:

1. Key-based: values under keys that look like credentials (authorization, cookie,
   password, secret, token, api key, ...) are replaced, at any nesting depth.
2. Value-based: every configured secret value is scrubbed from all strings,
   including rendered exception tracebacks.

Document content must never be passed to the logger at all; redaction is a
safety net, not a licence to log sensitive data.
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Iterable, Mapping, MutableMapping
from typing import Any

import structlog
from structlog.types import EventDict, Processor, WrappedLogger

REDACTED = "[REDACTED]"
_SENSITIVE_KEY = re.compile(
    r"authorization|cookie|passw(or)?d|secret|token|api[_-]?key|access[_-]?key|credential|"
    r"session|signature|dsn|database_url",
    re.IGNORECASE,
)
_MIN_SCRUB_LENGTH = 6


class Redactor:
    """Removes credentials from log events. Holds the secret values to scrub."""

    def __init__(self, secret_values: Iterable[str] = ()) -> None:
        values = {v for v in secret_values if len(v) >= _MIN_SCRUB_LENGTH}
        # Longest first so overlapping secrets are fully removed.
        self._pattern = (
            re.compile("|".join(re.escape(v) for v in sorted(values, key=len, reverse=True)))
            if values
            else None
        )

    def scrub(self, value: Any) -> Any:
        if isinstance(value, str):
            return self._pattern.sub(REDACTED, value) if self._pattern else value
        if isinstance(value, Mapping):
            return {
                k: REDACTED if isinstance(k, str) and _SENSITIVE_KEY.search(k) else self.scrub(v)
                for k, v in value.items()
            }
        if isinstance(value, list | tuple | set):
            return type(value)(self.scrub(v) for v in value)
        return value

    def __call__(self, _logger: WrappedLogger, _method: str, event_dict: EventDict) -> EventDict:
        return self.scrub_event(event_dict)

    def scrub_event(self, event_dict: MutableMapping[str, Any]) -> EventDict:
        return {
            key: REDACTED if _SENSITIVE_KEY.search(key) and key != "event" else self.scrub(value)
            for key, value in event_dict.items()
        }


def configure_logging(
    level: str, secret_values: Iterable[str] = (), *, stream: Any = None
) -> Redactor:
    """Configure structlog and the standard library to emit redacted JSON lines."""
    redactor = Redactor(secret_values)
    shared: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
    ]
    renderer_chain: list[Processor] = [
        structlog.stdlib.ProcessorFormatter.remove_processors_meta,
        structlog.processors.format_exc_info,
        redactor,  # after exception rendering, so tracebacks are scrubbed too
        structlog.processors.JSONRenderer(),
    ]

    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )

    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(foreign_pre_chain=shared, processors=renderer_chain)
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)

    # Uvicorn's own access log would duplicate ours and include query strings.
    logging.getLogger("uvicorn.access").disabled = True
    # HTTP client libraries log every request URL at INFO; keep only problems.
    for name in ("httpx", "httpcore", "botocore", "boto3", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True
    return redactor


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(name)
    return logger
