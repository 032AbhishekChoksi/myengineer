"""Domain exceptions and consistent JSON error envelope handlers."""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = structlog.get_logger("app.errors")


class AppError(Exception):
    """Base domain error mapped to a structured JSON error response."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = status.HTTP_400_BAD_REQUEST,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class NotFoundError(AppError):
    """Raised when a requested resource does not exist."""

    def __init__(self, message: str = "Resource not found", code: str = "not_found") -> None:
        super().__init__(code=code, message=message, status_code=status.HTTP_404_NOT_FOUND)


class ConflictError(AppError):
    """Raised when a resource conflicts with an existing one."""

    def __init__(self, message: str = "Resource conflict", code: str = "conflict") -> None:
        super().__init__(code=code, message=message, status_code=status.HTTP_409_CONFLICT)


class BadRequestError(AppError):
    """Raised when input fails domain validation."""

    def __init__(self, message: str = "Invalid request", code: str = "bad_request") -> None:
        super().__init__(code=code, message=message, status_code=status.HTTP_400_BAD_REQUEST)


class PathTraversalError(AppError):
    """Raised when a filesystem operation attempts to escape its root."""

    def __init__(self, message: str = "Invalid workspace path") -> None:
        super().__init__(
            code="invalid_path",
            message=message,
            status_code=status.HTTP_400_BAD_REQUEST,
        )


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", ""))


def error_envelope(code: str, message: str, request_id: str) -> dict[str, Any]:
    """Build the standard API error envelope."""
    return {
        "error": {
            "code": code,
            "message": message,
            "request_id": request_id,
        }
    }


def register_exception_handlers(app: FastAPI) -> None:
    """Register global exception handlers returning the standard error envelope."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_envelope(exc.code, exc.message, _request_id(request)),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        first_err = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(part) for part in first_err.get("loc", []))
        msg = first_err.get("msg", "Validation error")
        detail = f"{loc}: {msg}" if loc else str(msg)
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=error_envelope("validation_error", detail, _request_id(request)),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_envelope(
                f"http_{exc.status_code}",
                str(exc.detail),
                _request_id(request),
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, _exc: Exception) -> JSONResponse:
        logger.exception("unhandled_exception", request_id=_request_id(request))
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=error_envelope(
                "internal_error",
                "An unexpected internal error occurred.",
                _request_id(request),
            ),
        )
