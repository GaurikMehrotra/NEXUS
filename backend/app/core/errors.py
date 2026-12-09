"""RFC 9457 problem details for every error response.

Clients never see stack traces, SQL, file paths or upstream provider messages.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.context import current_request_id

PROBLEM_CONTENT_TYPE = "application/problem+json"
ERROR_TYPE_PREFIX = "nexus:errors/"

_TYPES_BY_STATUS = {
    400: "bad-request",
    401: "unauthenticated",
    403: "forbidden",
    404: "not-found",
    405: "method-not-allowed",
    409: "conflict",
    410: "gone",
    412: "precondition-failed",
    413: "payload-too-large",
    415: "unsupported-media-type",
    422: "validation",
    429: "rate-limited",
    503: "unavailable",
}


class ProblemError(Exception):
    """Raise from services to return a specific, safe problem response."""

    def __init__(
        self,
        status: int,
        detail: str,
        *,
        type_: str | None = None,
        headers: Mapping[str, str] | None = None,
        extensions: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.type_ = type_ or _TYPES_BY_STATUS.get(status, "error")
        self.headers = headers
        self.extensions = dict(extensions) if extensions else None


def problem_body(
    status: int,
    detail: str | None = None,
    *,
    type_: str | None = None,
    errors: list[dict[str, Any]] | None = None,
    extensions: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "type": ERROR_TYPE_PREFIX + (type_ or _TYPES_BY_STATUS.get(status, "error")),
        "title": HTTPStatus(status).phrase,
        "status": status,
        "detail": detail or HTTPStatus(status).description,
        "request_id": current_request_id(),
    }
    if errors:
        body["errors"] = errors
    if extensions:
        body.update(extensions)  # RFC 9457 extension members, set by our own code only
    return body


def problem_response(
    status: int,
    detail: str | None = None,
    *,
    type_: str | None = None,
    errors: list[dict[str, Any]] | None = None,
    headers: Mapping[str, str] | None = None,
    extensions: Mapping[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        problem_body(status, detail, type_=type_, errors=errors, extensions=extensions),
        status_code=status,
        media_type=PROBLEM_CONTENT_TYPE,
        headers=dict(headers) if headers else None,
    )


def internal_error_bytes(request_id: str) -> bytes:
    """Body for unhandled exceptions, built without touching request state."""
    body = problem_body(500, "An unexpected error occurred.", type_="internal")
    body["request_id"] = request_id
    return json.dumps(body).encode()


def _validation_errors(exc: RequestValidationError) -> list[dict[str, Any]]:
    # Echo locations and messages only; never the submitted input values.
    return [
        {
            "loc": [str(part) for part in err.get("loc", ())],
            "msg": err.get("msg", ""),
            "type": err.get("type", ""),
        }
        for err in exc.errors()
    ]


async def _handle_problem(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ProblemError)
    return problem_response(
        exc.status, exc.detail, type_=exc.type_, headers=exc.headers, extensions=exc.extensions
    )


async def _handle_http(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    # Only our own code raises HTTPException with a custom detail; framework
    # errors (404 route, 405) use the standard description.
    detail = exc.detail if isinstance(exc.detail, str) else None
    return problem_response(exc.status_code, detail, headers=exc.headers)


async def _handle_validation(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    return problem_response(
        422, "The request is invalid.", type_="validation", errors=_validation_errors(exc)
    )


# PostgreSQL reports these when concurrent transactions collide; retrying is safe.
_RETRYABLE_SQLSTATES = frozenset({"40001", "40P01"})  # serialization failure, deadlock


def _sqlstate(exc: DBAPIError) -> str | None:
    current: BaseException | None = exc.orig
    for _ in range(5):
        if current is None:
            return None
        code = getattr(current, "sqlstate", None)
        if isinstance(code, str):
            return code
        current = current.__cause__
    return None


async def _handle_database(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DBAPIError)
    if _sqlstate(exc) in _RETRYABLE_SQLSTATES:
        return problem_response(
            409,
            "The request conflicted with a concurrent change. Try again.",
            type_="concurrent-update",
            headers={"Retry-After": "1"},
        )
    raise exc  # everything else is a 500 from the request-context middleware


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DBAPIError, _handle_database)
    app.add_exception_handler(ProblemError, _handle_problem)
    app.add_exception_handler(StarletteHTTPException, _handle_http)
    app.add_exception_handler(RequestValidationError, _handle_validation)
