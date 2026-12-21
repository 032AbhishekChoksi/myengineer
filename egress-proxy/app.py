"""Minimal allowlist-enforcing HTTP/HTTPS CONNECT egress proxy sidecar."""

from __future__ import annotations

import asyncio
import ipaddress
import os
import socket
import struct
import time
from urllib.parse import urlsplit

_DEFAULT_ALLOWLIST = frozenset(
    {
        "pypi.org",
        "files.pythonhosted.org",
        "registry.npmjs.org",
        "crates.io",
        "proxy.golang.org",
        "deb.debian.org",
        "security.debian.org",
        "archive.ubuntu.com",
    }
)


def is_public_ip(ip_str: str) -> bool:
    """Reject loopback, private, link-local, CGNAT, multicast, and unspecified IPs."""
    ip = ipaddress.ip_address(ip_str)
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def resolve_and_validate_host(host: str, allowlist: frozenset[str]) -> str:
    """Ensure host is in allowlist and resolves strictly to public IP(s)."""
    cleaned = host.strip().lower().rstrip(".")
    if cleaned not in allowlist and not any(cleaned.endswith(f".{d}") for d in allowlist):
        raise PermissionError(f"Domain '{cleaned}' not in egress allowlist")
    infos = socket.getaddrinfo(cleaned, None, type=socket.SOCK_STREAM)
    if not infos:
        raise PermissionError(f"DNS resolution returned no addresses for '{cleaned}'")
    for info in infos:
        addr = str(info[4][0])
        if not is_public_ip(addr):
            raise PermissionError(f"Blocked non-public IP '{addr}' for '{cleaned}'")
    return str(infos[0][4][0])


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> int:
    total = 0
    try:
        while chunk := await reader.read(65536):
            total += len(chunk)
            writer.write(chunk)
            await writer.drain()
    except Exception:
        pass
    finally:
        writer.close()
    return total


async def handle_client(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    allowlist: frozenset[str],
) -> None:
    started = time.monotonic()
    target_host = "-"
    decision = "deny"
    bytes_tx = 0
    try:
        req_line = await asyncio.wait_for(client_reader.readline(), timeout=10.0)
        if not req_line:
            return
        parts = req_line.decode("ascii", errors="replace").strip().split(" ")
        if len(parts) < 2:
            return
        method, target = parts[0].upper(), parts[1]

        # Drain headers
        while True:
            hdr = await client_reader.readline()
            if not hdr or hdr in (b"\r\n", b"\n"):
                break

        if method == "CONNECT":
            host, _, port_s = target.partition(":")
            port = int(port_s or "443")
        else:
            parsed = urlsplit(target)
            host = parsed.hostname or ""
            port = parsed.port or 80

        target_host = host
        if port not in (80, 443):
            raise PermissionError(f"Port {port} not allowed")

        resolved_ip = resolve_and_validate_host(host, allowlist)
        remote_reader, remote_writer = await asyncio.wait_for(
            asyncio.open_connection(resolved_ip, port), timeout=10.0
        )
        decision = "allow"
        if method == "CONNECT":
            client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await client_writer.drain()
        else:
            remote_writer.write(req_line + b"\r\n")
            await remote_writer.drain()

        b1, b2 = await asyncio.gather(
            _pipe(client_reader, remote_writer),
            _pipe(remote_reader, client_writer),
        )
        bytes_tx = b1 + b2
    except PermissionError as exc:
        client_writer.write(f"HTTP/1.1 403 Forbidden\r\n\r\n{exc}\n".encode("utf-8"))
        await client_writer.drain()
    except Exception:
        pass
    finally:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        print(
            f'{{"event":"egress_connection","host":"{target_host}","decision":"{decision}","bytes":{bytes_tx},"ms":{elapsed_ms}}}',
            flush=True,
        )
        client_writer.close()


async def main() -> None:
    raw_allow = os.environ.get("EGRESS_ALLOWLIST", "")
    allowlist = (
        frozenset(d.strip().lower() for d in raw_allow.split(",") if d.strip())
        if raw_allow.strip()
        else _DEFAULT_ALLOWLIST
    )
    port = int(os.environ.get("EGRESS_PROXY_PORT", "3128"))
    server = await asyncio.start_server(
        lambda r, w: handle_client(r, w, allowlist),
        "0.0.0.0",  # noqa: S104
        port,
    )
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    _ = struct  # keep lint clean
    asyncio.run(main())
