"""Security headers middleware, request size cap, and safe archive extraction."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from fastapi import status
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.errors import BadRequestError


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach strict CSP, frame-ancestors, nosniff, Referrer-Policy, and HSTS headers."""

    def __init__(
        self, app: object, *, enable_hsts: bool = False, max_body_bytes: int = 10 * 1024 * 1024
    ) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self._enable_hsts = enable_hsts
        self._max_body_bytes = max_body_bytes

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        content_len = request.headers.get("content-length")
        if content_len and content_len.isdigit() and int(content_len) > self._max_body_bytes:
            return JSONResponse(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                content={
                    "error": {"code": "payload_too_large", "message": "Request body exceeds limit"}
                },
            )

        response = await call_next(request)
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; connect-src 'self' ws: wss:; "
            "frame-ancestors 'none'; base-uri 'self'",
        )
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        if self._enable_hsts:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


def safe_extract_zip(
    data: bytes,
    dest_dir: Path,
    *,
    max_uncompressed_bytes: int = 50 * 1024 * 1024,
    max_files: int = 2000,
) -> list[Path]:
    """Extract a ZIP archive safely with zip-slip and zip-bomb protection."""
    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    total_size = 0

    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise BadRequestError("Archive exceeds maximum file count", code="zip_bomb")
        for info in infos:
            if info.is_dir():
                continue
            # Reject symlinks (external_attr upper 16 bits unix mode 0o120000)
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise BadRequestError("Symlinks in archives are forbidden", code="zip_slip")
            target = (dest_root / info.filename).resolve()
            if not target.is_relative_to(dest_root):
                raise BadRequestError(
                    f"Zip-slip path traversal detected: {info.filename}", code="zip_slip"
                )
            total_size += info.file_size
            if total_size > max_uncompressed_bytes:
                raise BadRequestError("Archive exceeds uncompressed size limit", code="zip_bomb")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as dst:
                while chunk := src.read(65536):
                    total_size_check = dst.tell() + len(chunk)
                    if (
                        total_size_check > info.file_size + 1024
                        and total_size_check > max_uncompressed_bytes
                    ):
                        raise BadRequestError("Archive size mismatch (zip bomb)", code="zip_bomb")
                    dst.write(chunk)
            extracted.append(target)
    return extracted
