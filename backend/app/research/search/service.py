"""SearchService: URL canonicalization, dedupe, domain filtering, secret screening, caching."""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import tldextract
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import select

from app.errors import BadRequestError
from app.research.search.base import Recency, SearchProvider, SearchResult

_TRACKING_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "ref",
    }
)
_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_-]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
)


def canonicalize_url(raw_url: str) -> str:
    """Normalize scheme/host, strip fragment and tracking query parameters."""
    p = urlsplit(raw_url.strip())
    scheme = p.scheme.lower()
    netloc = p.netloc.lower()
    filtered_qs = [
        (k, v)
        for k, v in parse_qsl(p.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_PARAMS
    ]
    query = urlencode(sorted(filtered_qs))
    path = p.path.rstrip("/") or "/"
    return urlunsplit((scheme, netloc, path, query, ""))


def extract_registered_domain(url: str) -> str:
    """Extract registered domain (e.g. 'python.org' from 'docs.python.org')."""
    ext = tldextract.extract(url)
    if ext.domain and ext.suffix:
        return f"{ext.domain}.{ext.suffix}".lower()
    return (urlsplit(url).hostname or "").lower()


def screen_query_for_secrets(query: str, known_secrets: list[str] | None = None) -> None:
    """Reject search queries containing API-key patterns or known secret values."""
    for pat in _SECRET_PATTERNS:
        if pat.search(query):
            raise BadRequestError(
                "Search query blocked: contains secret/API key pattern",
                code="secret_in_query",
            )
    for secret in known_secrets or []:
        if secret and len(secret) >= 8 and secret in query:
            raise BadRequestError(
                "Search query blocked: contains stored secret",
                code="secret_in_query",
            )


class SearchService:
    """Coordinates SearchProviders with caching, deduplication, domain lists, and logging."""

    def __init__(
        self,
        *,
        primary: SearchProvider,
        fallback: SearchProvider | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        cache_ttl_s: int = 3600,
        domain_allowlist: list[str] | None = None,
        domain_denylist: list[str] | None = None,
        known_secrets: list[str] | None = None,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._session_factory = session_factory
        self._cache_ttl_s = cache_ttl_s
        self._allowlist = {d.lower().strip() for d in (domain_allowlist or []) if d.strip()}
        self._denylist = {d.lower().strip() for d in (domain_denylist or []) if d.strip()}
        self._known_secrets = known_secrets or []
        self._mem_cache: dict[str, tuple[float, list[SearchResult]]] = {}

    def _is_domain_allowed(self, url: str) -> bool:
        host = (urlsplit(url).hostname or "").lower()
        reg = extract_registered_domain(url)
        if self._denylist and (host in self._denylist or reg in self._denylist):
            return False
        if self._allowlist:
            return host in self._allowlist or reg in self._allowlist
        return True

    def _dedupe_and_filter(self, results: list[SearchResult]) -> list[SearchResult]:
        seen: set[str] = set()
        out: list[SearchResult] = []
        for item in results:
            url_str = str(item.url)
            if not self._is_domain_allowed(url_str):
                continue
            canon = canonicalize_url(url_str)
            if canon in seen:
                continue
            seen.add(canon)
            out.append(item)
        return out

    async def search(
        self,
        query: str,
        *,
        task_id: uuid.UUID | None = None,
        max_results: int = 10,
        recency: Recency | None = None,
        region: str | None = None,
    ) -> tuple[list[SearchResult], bool, str]:
        """Run search with caching, fallback, domain filtering, and SearchLog recording.

        Returns (results, from_cache, provider_used).
        """
        normalized_q = " ".join(query.strip().split())
        screen_query_for_secrets(normalized_q, self._known_secrets)

        cache_key_raw = json.dumps(
            {
                "p": self._primary.name,
                "q": normalized_q.lower(),
                "n": max_results,
                "r": recency,
                "reg": region,
            },
            sort_keys=True,
        )
        cache_key = hashlib.sha256(cache_key_raw.encode("utf-8")).hexdigest()

        # Check in-memory / DB cache
        mem_hit = self._mem_cache.get(cache_key)
        if mem_hit is not None and time.monotonic() < mem_hit[0]:
            return list(mem_hit[1]), True, self._primary.name

        if self._session_factory is not None:
            from app.db.models import SearchCache

            async with self._session_factory() as session:
                row = (
                    await session.execute(
                        select(SearchCache).where(SearchCache.cache_key == cache_key)
                    )
                ).scalar_one_or_none()
                if row is not None and row.expires_at > datetime.now(UTC):
                    cached_items = [SearchResult.model_validate(r) for r in row.results_json]
                    filtered = self._dedupe_and_filter(cached_items)
                    self._mem_cache[cache_key] = (
                        time.monotonic() + self._cache_ttl_s,
                        filtered,
                    )
                    return filtered, True, row.provider

        started = time.perf_counter()
        provider_used = self._primary.name
        try:
            raw_results = await self._primary.search(
                normalized_q, max_results=max_results, recency=recency, region=region
            )
        except Exception:
            if self._fallback is None:
                raise
            provider_used = self._fallback.name
            raw_results = await self._fallback.search(
                normalized_q, max_results=max_results, recency=recency, region=region
            )

        filtered = self._dedupe_and_filter(raw_results)
        latency_ms = int((time.perf_counter() - started) * 1000)
        self._mem_cache[cache_key] = (time.monotonic() + self._cache_ttl_s, filtered)

        if self._session_factory is not None:
            from app.db.models import SearchCache, SearchLog

            now = datetime.now(UTC)
            async with self._session_factory() as session:
                session.add(
                    SearchLog(
                        task_id=task_id,
                        query=normalized_q,
                        provider=provider_used,
                        result_count=len(filtered),
                        latency_ms=latency_ms,
                    )
                )
                existing = (
                    await session.execute(
                        select(SearchCache).where(SearchCache.cache_key == cache_key)
                    )
                ).scalar_one_or_none()
                serialized = [r.model_dump(mode="json") for r in filtered]
                if existing is None:
                    session.add(
                        SearchCache(
                            cache_key=cache_key,
                            provider=provider_used,
                            results_json=serialized,
                            expires_at=now + timedelta(seconds=self._cache_ttl_s),
                        )
                    )
                else:
                    existing.results_json = serialized
                    existing.expires_at = now + timedelta(seconds=self._cache_ttl_s)
                    session.add(existing)
                await session.commit()

        return filtered, False, provider_used
