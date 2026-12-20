"""Global exception classes and FastAPI error handlers.

Ensures clients always receive predictable JSON error payloads with a
traceable request ID while keeping raw tracebacks strictly in local logs.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger("sayron.errors")


class SayronError(Exception):
    """Base application error for predictable API responses."""

    def __init__(self, message: str, code: str = "sayron_error", status_code: int = 500) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


def _build_error_payload(
    request: Request,
    code: str,
    message: str,
    details: Any = None,
) -> dict[str, Any]:
    request_id = getattr(request.state, "request_id", None) or uuid.uuid4().hex[:12]
    payload: dict[str, Any] = {
        "ok": False,
        "error": {
            "code": code,
            "message": message,
            "request_id": request_id,
        },
    }
    if details is not None:
        payload["error"]["details"] = details
    return payload


def register_exception_handlers(app: FastAPI) -> None:
    """Attach consistent JSON error handlers to the FastAPI instance."""

    @app.exception_handler(SayronError)
    async def handle_sayron_error(request: Request, exc: SayronError) -> JSONResponse:
        logger.warning("Application error [%s]: %s", exc.code, exc.message)
        return JSONResponse(
            status_code=exc.status_code,
            content=_build_error_payload(request, exc.code, exc.message),
        )

    @app.exception_handler(HTTPException)
    async def handle_http_error(request: Request, exc: HTTPException) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else "Request could not be completed."
        return JSONResponse(
            status_code=exc.status_code,
            content=_build_error_payload(request, f"http_{exc.status_code}", message),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        logger.warning("Validation error on %s: %s", request.url.path, exc.errors())
        return JSONResponse(
            status_code=422,
            content=_build_error_payload(
                request,
                "validation_error",
                "One or more request parameters are invalid.",
                details=exc.errors(),
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception on %s: %s", request.url.path, exc)
        return JSONResponse(
            status_code=500,
            content=_build_error_payload(
                request,
                "internal_error",
                "An unexpected local backend error occurred. Check the backend log file for details.",
            ),
        )
