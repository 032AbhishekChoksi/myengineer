"""SafeFetcher: the single SSRF-guarded, IP-pinned, rate-limited outbound HTTP client."""

from __future__ import annotations

import asyncio
import hashlib
import time
import zlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.errors import AppError
from app.research.fetch.robots import RobotsCache
from app.research.fetch.ssrf import (
    DNSResolver,
    SSRFError,
    ValidatedTarget,
    validate_and_resolve_url,
)

_ALLOWED_CONTENT_TYPES = (
    "text/html",
    "text/plain",
    "application/json",
    "application/xml",
    "text/xml",
    "application/pdf",
    "application/xhtml+xml",
)


class FetchError(AppError):
    """Raised when SafeFetcher rejects or fails to fetch a URL."""

    def __init__(self, message: str, code: str = "fetch_error") -> None:
        super().__init__(code=code, message=message, status_code=502)


@dataclass
class FetchedDocument:
    """Result of a validated SafeFetcher fetch."""

    url: str
    final_url: str
    status: int
    content_type: str
    data: bytes
    fetched_at: datetime
    redirect_chain: list[str] = field(default_factory=list)
    from_cache: bool = False
    content_hash: str = ""


class SafeFetcher:
    """Enforces SSRF, IP pinning, size caps, robots.txt, and per-domain rate limits."""

    def __init__(
        self,
        *,
        user_agent: str = "MyEngineerBot/1.0 (+https://github.com/myengineer)",
        respect_robots: bool = True,
        allowed_ports: frozenset[int] = frozenset({80, 443}),
        max_bytes: int = 5 * 1024 * 1024,
        max_redirects: int = 5,
        connect_timeout_s: float = 5.0,
        read_timeout_s: float = 15.0,
        min_domain_interval_s: float = 0.5,
        max_domain_concurrency: int = 2,
        resolver: DNSResolver | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        cache_ttl_s: int = 3600,
    ) -> None:
        self.user_agent = user_agent
        self.respect_robots = respect_robots
        self._allowed_ports = allowed_ports
        self._max_bytes = max_bytes
        self._max_redirects = max_redirects
        self._timeout = httpx.Timeout(
            connect=connect_timeout_s, read=read_timeout_s, write=5.0, pool=5.0
        )
        self._min_domain_interval_s = min_domain_interval_s
        self._max_domain_concurrency = max_domain_concurrency
        self._resolver = resolver
        self._transport = transport
        self._session_factory = session_factory
        self._cache_ttl_s = cache_ttl_s

        self._robots = RobotsCache(user_agent=user_agent)
        self._domain_last_req: dict[str, float] = {}
        self._domain_sems: dict[str, asyncio.Semaphore] = {}
        self._mem_cache: dict[str, tuple[float, FetchedDocument]] = {}
        self.network_requests_count: int = 0

    def _sem_for(self, host: str) -> asyncio.Semaphore:
        sem = self._domain_sems.get(host)
        if sem is None:
            sem = asyncio.Semaphore(self._max_domain_concurrency)
            self._domain_sems[host] = sem
        return sem

    async def _throttle(self, host: str) -> None:
        if self._min_domain_interval_s <= 0:
            return
        last = self._domain_last_req.get(host, 0.0)
        elapsed = time.monotonic() - last
        if elapsed < self._min_domain_interval_s:
            await asyncio.sleep(self._min_domain_interval_s - elapsed)
        self._domain_last_req[host] = time.monotonic()

    @staticmethod
    def _pin_url(target: ValidatedTarget) -> tuple[str, dict[str, str], dict[str, object]]:
        """Rewrite URL host to the validated IP and pass Host header + SNI."""
        p = urlsplit(target.url)
        ip_host = f"[{target.resolved_ip}]" if ":" in target.resolved_ip else target.resolved_ip
        netloc = f"{ip_host}:{target.port}"
        pinned_url = urlunsplit((target.scheme, netloc, p.path or "/", p.query, ""))
        host_header = (
            target.hostname if target.port in (80, 443) else f"{target.hostname}:{target.port}"
        )
        headers = {"Host": host_header}
        extensions: dict[str, object] = {}
        if target.scheme == "https":
            extensions["sni_hostname"] = target.hostname
        return pinned_url, headers, extensions

    async def _raw_fetch_once(self, target: ValidatedTarget) -> httpx.Response:
        """Execute a single IP-pinned HTTP GET without following redirects."""
        self.network_requests_count += 1
        if self._transport is not None:
            # Custom test transport receives the validated URL directly
            async with httpx.AsyncClient(
                timeout=self._timeout,
                follow_redirects=False,
                transport=self._transport,
                headers={"User-Agent": self.user_agent},
            ) as client:
                async with client.stream("GET", target.url) as resp:
                    await self._read_bounded(resp)
                    return resp

        pinned_url, headers, extensions = self._pin_url(target)
        headers["User-Agent"] = self.user_agent
        async with httpx.AsyncClient(
            timeout=self._timeout,
            follow_redirects=False,
            headers=headers,
        ) as client:
            req = client.build_request("GET", pinned_url, extensions=extensions)
            resp = await client.send(req, stream=True)
            try:
                await self._read_bounded(resp)
            finally:
                await resp.aclose()
            return resp

    async def _read_bounded(self, resp: httpx.Response) -> None:
        if resp.is_stream_consumed:
            raw_bytes = resp.content
            if len(raw_bytes) > self._max_bytes:
                raise FetchError(
                    f"Response exceeded max size of {self._max_bytes} bytes",
                    code="response_too_large",
                )
        else:
            buf = bytearray()
            async for chunk in resp.aiter_raw():
                buf.extend(chunk)
                if len(buf) > self._max_bytes:
                    raise FetchError(
                        f"Response exceeded max size of {self._max_bytes} bytes",
                        code="response_too_large",
                    )
            raw_bytes = bytes(buf)
        encoding = (resp.headers.get("content-encoding") or "").lower().strip()
        if encoding == "gzip":
            decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
            out = decomp.decompress(raw_bytes, self._max_bytes * 2 + 1)
            if len(out) > self._max_bytes * 2 or decomp.unconsumed_tail:
                raise FetchError(
                    "Decompressed response exceeded size cap", code="decompression_bomb"
                )
            resp._content = out  # noqa: SLF001
        elif encoding == "deflate":
            decomp = zlib.decompressobj()
            out = decomp.decompress(raw_bytes, self._max_bytes * 2 + 1)
            if len(out) > self._max_bytes * 2 or decomp.unconsumed_tail:
                raise FetchError(
                    "Decompressed response exceeded size cap", code="decompression_bomb"
                )
            resp._content = out  # noqa: SLF001
        else:
            resp._content = raw_bytes  # noqa: SLF001

    async def _ensure_robots(self, target: ValidatedTarget) -> None:
        if not self.respect_robots:
            return
        origin = f"{target.scheme}://{target.hostname}"
        if self._robots.get_cached(origin) is None:
            robots_url = f"{origin}:{target.port}/robots.txt"
            try:
                r_target = await validate_and_resolve_url(
                    robots_url, allowed_ports=self._allowed_ports, resolver=self._resolver
                )
                r_resp = await self._raw_fetch_once(r_target)
                body = r_resp.text if r_resp.status_code == 200 else ""
            except Exception:
                body = ""
            self._robots.set_cached(origin, body)

        if not self._robots.can_fetch(origin, target.url):
            raise FetchError(
                f"Blocked by robots.txt for {target.hostname}",
                code="robots_disallowed",
            )

    async def fetch(self, url: str, *, use_cache: bool = True) -> FetchedDocument:
        """Validate, rate-limit, follow redirects safely, and return FetchedDocument."""
        if use_cache:
            cached = self._mem_cache.get(url)
            if cached is not None and time.monotonic() < cached[0]:
                doc = cached[1]
                return FetchedDocument(
                    url=doc.url,
                    final_url=doc.final_url,
                    status=doc.status,
                    content_type=doc.content_type,
                    data=doc.data,
                    fetched_at=doc.fetched_at,
                    redirect_chain=list(doc.redirect_chain),
                    from_cache=True,
                    content_hash=doc.content_hash,
                )

        current_url = url
        redirect_chain: list[str] = []

        for _hop in range(self._max_redirects + 1):
            target = await validate_and_resolve_url(
                current_url,
                allowed_ports=self._allowed_ports,
                resolver=self._resolver,
            )
            async with self._sem_for(target.hostname):
                await self._ensure_robots(target)
                await self._throttle(target.hostname)
                try:
                    resp = await self._raw_fetch_once(target)
                except SSRFError:
                    raise
                except FetchError:
                    raise
                except httpx.TimeoutException as exc:
                    raise FetchError(f"Fetch timed out: {exc}", code="fetch_timeout") from exc
                except httpx.HTTPError as exc:
                    raise FetchError(f"HTTP error: {exc}", code="fetch_http_error") from exc

            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                if not loc:
                    raise FetchError("Redirect response missing Location header")
                next_url = urljoin(current_url, loc)
                redirect_chain.append(current_url)
                current_url = next_url
                continue

            raw_ct = (
                (resp.headers.get("content-type") or "text/plain").split(";")[0].strip().lower()
            )
            if not any(
                raw_ct == allowed or raw_ct.startswith(allowed)
                for allowed in _ALLOWED_CONTENT_TYPES
            ):
                raise FetchError(
                    f"Unsupported content-type '{raw_ct}'",
                    code="unsupported_content_type",
                )

            data = resp.content
            content_hash = hashlib.sha256(data).hexdigest()
            doc = FetchedDocument(
                url=url,
                final_url=current_url,
                status=resp.status_code,
                content_type=raw_ct,
                data=data,
                fetched_at=datetime.now(UTC),
                redirect_chain=redirect_chain,
                from_cache=False,
                content_hash=content_hash,
            )
            if use_cache and resp.status_code == 200:
                self._mem_cache[url] = (time.monotonic() + self._cache_ttl_s, doc)
            return doc

        raise FetchError(
            f"Exceeded max redirects ({self._max_redirects})",
            code="too_many_redirects",
        )

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        content: bytes | None = None,
        json_body: object | None = None,
    ) -> FetchedDocument:
        """Execute an SSRF-guarded, IP-pinned HTTP request (for APIs & webhooks)."""
        target = await validate_and_resolve_url(
            url,
            allowed_ports=self._allowed_ports,
            resolver=self._resolver,
        )
        req_headers = {"User-Agent": self.user_agent, **(headers or {})}
        self.network_requests_count += 1
        if self._transport is not None:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                resp = await client.request(
                    method.upper(), target.url, headers=req_headers, content=content, json=json_body
                )
        else:
            pinned_url, pin_headers, extensions = self._pin_url(target)
            merged = {**req_headers, **pin_headers}
            async with httpx.AsyncClient(
                timeout=self._timeout,
                follow_redirects=False,
            ) as client:
                resp = await client.request(
                    method.upper(),
                    pinned_url,
                    headers=merged,
                    content=content,
                    json=json_body,
                    extensions=extensions,
                )

        raw_ct = (
            (resp.headers.get("content-type") or "application/json").split(";")[0].strip().lower()
        )
        data = resp.content[: self._max_bytes]
        return FetchedDocument(
            url=url,
            final_url=url,
            status=resp.status_code,
            content_type=raw_ct,
            data=data,
            fetched_at=datetime.now(UTC),
            content_hash=hashlib.sha256(data).hexdigest(),
        )
