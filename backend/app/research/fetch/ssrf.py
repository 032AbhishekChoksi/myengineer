"""SSRF validation, DNS resolution, and public-IP verification."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

import anyio

from app.errors import AppError

_CGNAT_NET = ipaddress.IPv4Network("100.64.0.0/10")
_DEFAULT_ALLOWED_PORTS = frozenset({80, 443})

DNSResolver = Callable[[str, int], Awaitable[list[str]]]


class SSRFError(AppError):
    """Raised when a URL or resolved IP violates SSRF containment rules."""

    def __init__(self, message: str) -> None:
        super().__init__(code="ssrf_blocked", message=message, status_code=400)


@dataclass(frozen=True)
class ValidatedTarget:
    """A URL whose scheme, port, hostname, and resolved IP have passed SSRF checks."""

    url: str
    scheme: str
    hostname: str
    port: int
    resolved_ip: str


def is_public_ip(raw_ip: str) -> bool:
    """Return True iff raw_ip is a globally routable public IPv4 or IPv6 address."""
    try:
        ip = ipaddress.ip_address(raw_ip.strip())
    except ValueError:
        return False

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False

    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return False

    return True


async def default_dns_resolver(hostname: str, port: int) -> list[str]:
    """Resolve hostname to IP strings off the event loop."""

    def _resolve() -> list[str]:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        ips: list[str] = []
        for _fam, _type, _proto, _canon, sockaddr in infos:
            ip_str = str(sockaddr[0])
            # Strip IPv6 zone index if present
            if "%" in ip_str:
                ip_str = ip_str.split("%", 1)[0]
            if ip_str not in ips:
                ips.append(ip_str)
        return ips

    return await anyio.to_thread.run_sync(_resolve)


async def validate_and_resolve_url(
    url: str,
    *,
    allowed_ports: frozenset[int] = _DEFAULT_ALLOWED_PORTS,
    resolver: DNSResolver | None = None,
) -> ValidatedTarget:
    """Validate URL scheme/authority/port, resolve DNS, and reject non-public IPs."""
    cleaned = url.strip()
    if not cleaned or any(ord(c) < 32 for c in cleaned):
        raise SSRFError("URL is empty or contains control characters")

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise SSRFError(f"Unsupported URL scheme '{scheme}'; only http/https allowed")

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise SSRFError("URLs containing userinfo/credentials are rejected")

    raw_host = parsed.hostname
    if not raw_host:
        raise SSRFError("URL is missing a hostname")

    # Normalize IDNA / Unicode hostnames
    try:
        ascii_host = raw_host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise SSRFError(f"Invalid hostname encoding: {raw_host}") from exc

    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise SSRFError("Invalid URL port") from exc

    if port not in allowed_ports:
        raise SSRFError(f"Port {port} is not in allowed ports {sorted(allowed_ports)}")

    # Reject literal non-standard IP encodings (decimal/octal/hex) if non-dotted numeric
    if ascii_host.startswith("0x") or (ascii_host.isdigit() and "." not in ascii_host):
        raise SSRFError(f"Numeric/hex IP hostnames are rejected: {raw_host}")

    # Direct IP literal check
    try:
        ipaddress.ip_address(ascii_host)
        if not is_public_ip(ascii_host):
            raise SSRFError(f"Target IP '{ascii_host}' is not a public IP")
        return ValidatedTarget(
            url=cleaned,
            scheme=scheme,
            hostname=ascii_host,
            port=port,
            resolved_ip=ascii_host,
        )
    except ValueError:
        pass

    resolve_fn = resolver or default_dns_resolver
    try:
        ips = await resolve_fn(ascii_host, port)
    except OSError as exc:
        raise SSRFError(f"DNS resolution failed for '{ascii_host}': {exc}") from exc

    if not ips:
        raise SSRFError(f"DNS resolution returned no addresses for '{ascii_host}'")

    for ip in ips:
        if not is_public_ip(ip):
            raise SSRFError(f"Hostname '{ascii_host}' resolved to non-public IP '{ip}'")

    return ValidatedTarget(
        url=cleaned,
        scheme=scheme,
        hostname=ascii_host,
        port=port,
        resolved_ip=ips[0],
    )
