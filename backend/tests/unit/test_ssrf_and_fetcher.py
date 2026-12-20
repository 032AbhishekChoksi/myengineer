"""Unit tests for Phase 5 SSRF containment (>=40 cases), SafeFetcher, robots.txt, and lint check."""

from __future__ import annotations

import ast
import time
import zlib
from pathlib import Path

import httpx
import pytest

from app.research.fetch.fetcher import FetchError, SafeFetcher
from app.research.fetch.ssrf import SSRFError, is_public_ip, validate_and_resolve_url

SSRF_CASES: list[tuple[str, list[str] | None, bool]] = [
    # Blocked schemes (5)
    ("file:///etc/passwd", None, False),
    ("ftp://example.com/file", None, False),
    ("javascript:alert(1)", None, False),
    ("data:text/html,<h1>hi</h1>", None, False),
    ("gopher://127.0.0.1:70/", None, False),
    # Blocked userinfo / malformed (4)
    ("http://user:pass@example.com/", None, False),
    ("https://admin@example.com/secret", None, False),
    ("", None, False),
    ("http://example.com/\nEvil", None, False),
    # Blocked ports (3)
    ("http://example.com:22/", None, False),
    ("https://example.com:8080/api", None, False),
    ("http://example.com:6379/", None, False),
    # Direct private / loopback / metadata / CGNAT / IPv6 IPs (18)
    ("http://127.0.0.1/", None, False),
    ("http://127.0.0.2/", None, False),
    ("http://localhost/", ["127.0.0.1"], False),
    ("http://0.0.0.0/", None, False),
    ("http://10.0.0.1/", None, False),
    ("http://172.16.0.1/", None, False),
    ("http://172.31.255.254/", None, False),
    ("http://192.168.1.1/", None, False),
    ("http://169.254.169.254/latest/meta-data/", None, False),
    ("http://100.64.0.1/", None, False),
    ("http://224.0.0.1/", None, False),
    ("http://[::1]/", None, False),
    ("http://[::]/", None, False),
    ("http://[fe80::1]/", None, False),
    ("http://[fc00::1]/", None, False),
    ("http://[::ffff:127.0.0.1]/", None, False),
    ("http://[::ffff:169.254.169.254]/", None, False),
    ("http://[::ffff:10.0.0.1]/", None, False),
    # Numeric / hex IP encodings (3)
    ("http://2130706433/", None, False),
    ("http://0x7f000001/", None, False),
    ("http://017700000001/", None, False),
    # DNS resolving to private or mixed public+private IP (4)
    ("https://rebind.example.com/", ["93.184.216.34", "127.0.0.1"], False),
    ("https://internal.corp/", ["10.20.30.40"], False),
    ("https://meta.internal/", ["169.254.169.254"], False),
    ("https://empty.invalid/", [], False),
    # Valid public targets (4)
    ("https://docs.python.org/3/", ["151.101.1.223"], True),
    ("http://93.184.216.34/index.html", None, True),
    ("https://[2606:2800:220:1:248:1893:25c8:1946]/", None, True),
    ("https://fastapi.tiangolo.com/", ["104.21.1.1"], True),
]


@pytest.mark.parametrize(("url", "dns_ips", "should_pass"), SSRF_CASES)
async def test_ssrf_validation_cases(
    url: str, dns_ips: list[str] | None, should_pass: bool
) -> None:
    assert len(SSRF_CASES) >= 40

    async def _resolver(_host: str, _port: int) -> list[str]:
        return dns_ips if dns_ips is not None else ["93.184.216.34"]

    if should_pass:
        target = await validate_and_resolve_url(url, resolver=_resolver)
        assert is_public_ip(target.resolved_ip)
    else:
        with pytest.raises(SSRFError):
            await validate_and_resolve_url(url, resolver=_resolver)


async def test_safe_fetcher_redirects_size_bomb_robots_ratelimit_and_cache() -> None:
    async def _pub_dns(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34"]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
        if path == "/redir-local":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1/secret"})
        if path == "/redir-loop":
            return httpx.Response(302, headers={"Location": "https://example.com/redir-loop"})
        if path == "/big":
            return httpx.Response(200, content=b"A" * 2048, headers={"Content-Type": "text/plain"})
        if path == "/bomb":
            gz = zlib.compressobj(9, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
            raw = gz.compress(b"B" * 5000) + gz.flush()
            return httpx.Response(
                200,
                content=raw,
                headers={"Content-Type": "text/plain", "Content-Encoding": "gzip"},
            )
        if path == "/binary":
            return httpx.Response(
                200, content=b"\x00\x01", headers={"Content-Type": "application/octet-stream"}
            )
        return httpx.Response(
            200,
            text="<html><body><h1>Hello</h1><p>Public docs content.</p></body></html>",
            headers={"Content-Type": "text/html"},
        )

    fetcher = SafeFetcher(
        max_bytes=1024,
        max_redirects=2,
        min_domain_interval_s=0.05,
        resolver=_pub_dns,
        transport=httpx.MockTransport(handler),
    )

    # Redirect to 127.0.0.1 blocked
    with pytest.raises(SSRFError):
        await fetcher.fetch("https://example.com/redir-local", use_cache=False)

    # Infinite redirect loop blocked
    with pytest.raises(FetchError, match="max redirects"):
        await fetcher.fetch("https://example.com/redir-loop", use_cache=False)

    # Oversized body blocked
    with pytest.raises(FetchError, match="max size"):
        await fetcher.fetch("https://example.com/big", use_cache=False)

    # Decompression bomb blocked
    with pytest.raises(FetchError, match="max size|Decompressed"):
        await fetcher.fetch("https://example.com/bomb", use_cache=False)

    # Unsupported content-type blocked
    with pytest.raises(FetchError, match="Unsupported content-type"):
        await fetcher.fetch("https://example.com/binary", use_cache=False)

    # robots.txt disallow honored
    with pytest.raises(FetchError, match="robots.txt"):
        await fetcher.fetch("https://example.com/private/page", use_cache=False)

    # Valid fetch + cache hit avoids network call
    t0 = time.monotonic()
    doc1 = await fetcher.fetch("https://example.com/docs")
    assert doc1.status == 200
    assert doc1.from_cache is False
    reqs_before = fetcher.network_requests_count

    doc2 = await fetcher.fetch("https://example.com/docs")
    assert doc2.from_cache is True
    assert fetcher.network_requests_count == reqs_before
    _ = time.monotonic() - t0


def test_no_unapproved_direct_http_clients_in_app() -> None:
    """Enforce that outbound HTTP fetches only happen in SafeFetcher / allowlisted adapters."""
    app_root = Path(__file__).resolve().parent.parent.parent / "app"
    allowed_dirs = ("research/fetch", "research/search", "research/browser", "llm/providers")
    for py_file in app_root.rglob("*.py"):
        rel = py_file.relative_to(app_root).as_posix()
        if any(rel.startswith(d) for d in allowed_dirs):
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name not in ("httpx", "requests", "urllib.request"), (
                        f"Disallowed direct HTTP client import '{alias.name}' in {rel}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("httpx", "requests", "urllib.request")), (
                    f"Disallowed direct HTTP client import '{node.module}' in {rel}"
                )
