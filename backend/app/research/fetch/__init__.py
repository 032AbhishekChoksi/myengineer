"""SSRF-guarded SafeFetcher, DNS IP pinning, and robots.txt checker."""

from app.research.fetch.fetcher import FetchedDocument, SafeFetcher
from app.research.fetch.ssrf import (
    SSRFError,
    ValidatedTarget,
    is_public_ip,
    validate_and_resolve_url,
)

__all__ = [
    "FetchedDocument",
    "SSRFError",
    "SafeFetcher",
    "ValidatedTarget",
    "is_public_ip",
    "validate_and_resolve_url",
]
