"""Isolated Playwright Chromium browser-worker service with SSRF request interception."""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import os
import socket
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from fastapi import Depends, FastAPI, Header, HTTPException
from markdownify import markdownify as md_convert
from playwright.async_api import Browser, BrowserContext, Page, Route, async_playwright
from pydantic import BaseModel, Field

_WORKER_TOKEN = os.environ.get("BROWSER_WORKER_TOKEN", "dev-browser-token")
_SESSION_TTL_S = int(os.environ.get("BROWSER_SESSION_TTL_S", "300"))
_MAX_PAGES = int(os.environ.get("BROWSER_MAX_PAGES", "3"))
_CGNAT = ipaddress.IPv4Network("100.64.0.0/10")


def _is_public_ip(raw_ip: str) -> bool:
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
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT:
        return False
    return True


def validate_url_ssrf_sync(url: str) -> None:
    """Reject non-http(s), credentials, non-80/443 ports, and private/loopback/metadata IPs."""
    p = urlsplit(url.strip())
    scheme = p.scheme.lower()
    if scheme not in ("http", "https"):
        raise HTTPException(status_code=400, detail=f"Blocked scheme: {scheme}")
    if p.username or p.password or "@" in p.netloc:
        raise HTTPException(status_code=400, detail="URL userinfo blocked")
    host = p.hostname
    if not host:
        raise HTTPException(status_code=400, detail="Missing hostname")
    port = p.port or (443 if scheme == "https" else 80)
    if port not in (80, 443):
        raise HTTPException(status_code=400, detail=f"Blocked port: {port}")
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"DNS resolution failed: {exc}") from exc
    if not infos:
        raise HTTPException(status_code=400, detail="No DNS results")
    for _fam, _t, _pr, _cn, addr in infos:
        ip_str = str(addr[0]).split("%", 1)[0]
        if not _is_public_ip(ip_str):
            raise HTTPException(status_code=400, detail=f"SSRF blocked private IP: {ip_str}")


def verify_token(x_worker_token: str | None = Header(default=None)) -> None:
    if x_worker_token != _WORKER_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid worker token")


@dataclass
class BrowserSession:
    session_id: str
    context: BrowserContext
    page: Page
    created_at: float = field(default_factory=time.monotonic)
    elements: dict[int, dict[str, Any]] = field(default_factory=dict)


class OpenRequest(BaseModel):
    url: str


class ElementActionRequest(BaseModel):
    element_id: int
    confirm: bool = False


class TypeActionRequest(BaseModel):
    element_id: int
    text: str
    confirm: bool = False


class ScrollRequest(BaseModel):
    direction: Literal["up", "down"] = "down"


class InteractiveElement(BaseModel):
    id: int
    role: str
    label: str
    href: str | None = None
    is_password: bool = False
    is_submit: bool = False
    bbox: dict[str, float] = Field(default_factory=dict)


class SnapshotResponse(BaseModel):
    session_id: str
    url: str
    title: str
    markdown: str
    elements: list[InteractiveElement] = Field(default_factory=list)


_sessions: dict[str, BrowserSession] = {}
_playwright: Any = None
_browser: Browser | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _playwright, _browser
    _playwright = await async_playwright().start()
    _browser = await _playwright.chromium.launch(
        headless=True,
        args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
    )
    try:
        yield
    finally:
        for sid in list(_sessions.keys()):
            sess = _sessions.pop(sid, None)
            if sess:
                await sess.context.close()
        if _browser:
            await _browser.close()
        if _playwright:
            await _playwright.stop()


app = FastAPI(title="MyEngineer Browser Worker", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


async def _route_interceptor(route: Route) -> None:
    req_url = route.request.url
    try:
        await asyncio.to_thread(validate_url_ssrf_sync, req_url)
    except HTTPException:
        await route.abort("blockedbyclient")
        return
    await route.continue_()


async def _build_snapshot(sess: BrowserSession) -> SnapshotResponse:
    page = sess.page
    html = await page.content()
    title = await page.title()
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "iframe", "noscript"]):
        tag.decompose()
    main = soup.find("main") or soup.find("article") or soup.body or soup
    markdown = md_convert(str(main), heading_style="ATX").strip()

    raw_els = await page.evaluate(
        """() => {
            const nodes = document.querySelectorAll('a, button, input, select, textarea');
            const out = [];
            let idx = 1;
            for (const el of nodes) {
                const rect = el.getBoundingClientRect();
                if (rect.width <= 0 || rect.height <= 0) continue;
                const tag = el.tagName.toLowerCase();
                const type = (el.getAttribute('type') || '').toLowerCase();
                const role = el.getAttribute('role') || tag;
                const label = (
                    el.innerText || el.getAttribute('aria-label') ||
                    el.getAttribute('placeholder') || el.getAttribute('name') || ''
                ).trim().slice(0, 80);
                out.push({
                    id: idx++,
                    role,
                    label,
                    href: el.getAttribute('href') || null,
                    is_password: tag === 'input' && type === 'password',
                    is_submit: (tag === 'button' && type !== 'button') || (tag === 'input' && type === 'submit'),
                    bbox: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
                });
                if (idx > 60) break;
            }
            return out;
        }"""
    )
    sess.elements = {e["id"]: e for e in raw_els}
    return SnapshotResponse(
        session_id=sess.session_id,
        url=page.url,
        title=title,
        markdown=markdown,
        elements=[InteractiveElement(**e) for e in raw_els],
    )


@app.post("/sessions/open", response_model=SnapshotResponse, dependencies=[Depends(verify_token)])
async def open_session(payload: OpenRequest) -> SnapshotResponse:
    assert _browser is not None
    await asyncio.to_thread(validate_url_ssrf_sync, payload.url)
    ctx = await _browser.new_context(accept_downloads=False, permissions=[])
    await ctx.route("**/*", _route_interceptor)
    ctx.on("page", lambda p: asyncio.create_task(p.close()) if len(ctx.pages) > _MAX_PAGES else None)

    page = await ctx.new_page()
    page.on("popup", lambda p: asyncio.create_task(p.close()))
    await page.goto(payload.url, wait_until="domcontentloaded", timeout=15000)

    sid = uuid.uuid4().hex
    sess = BrowserSession(session_id=sid, context=ctx, page=page)
    _sessions[sid] = sess
    return await _build_snapshot(sess)


def _get_session(sid: str) -> BrowserSession:
    sess = _sessions.get(sid)
    if sess is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if time.monotonic() - sess.created_at > _SESSION_TTL_S:
        raise HTTPException(status_code=410, detail="Session expired")
    return sess


@app.get("/sessions/{sid}/snapshot", response_model=SnapshotResponse, dependencies=[Depends(verify_token)])
async def get_snapshot(sid: str) -> SnapshotResponse:
    return await _build_snapshot(_get_session(sid))


@app.post("/sessions/{sid}/click", dependencies=[Depends(verify_token)])
async def click_element(sid: str, payload: ElementActionRequest) -> dict[str, Any]:
    sess = _get_session(sid)
    el = sess.elements.get(payload.element_id)
    if el is None:
        raise HTTPException(status_code=404, detail="Element id not found in snapshot")
    if el.get("is_submit") and not payload.confirm:
        return {"requires_approval": True, "reason": "Form submission requires user approval"}
    bbox = el["bbox"]
    await sess.page.mouse.click(bbox["x"] + bbox["width"] / 2, bbox["y"] + bbox["height"] / 2)
    await sess.page.wait_for_load_state("domcontentloaded", timeout=5000)
    snap = await _build_snapshot(sess)
    return {"requires_approval": False, "snapshot": snap.model_dump()}


@app.post("/sessions/{sid}/type", dependencies=[Depends(verify_token)])
async def type_element(sid: str, payload: TypeActionRequest) -> dict[str, Any]:
    sess = _get_session(sid)
    el = sess.elements.get(payload.element_id)
    if el is None:
        raise HTTPException(status_code=404, detail="Element id not found in snapshot")
    if el.get("is_password") and not payload.confirm:
        return {"requires_approval": True, "reason": "Password field input requires user approval"}
    bbox = el["bbox"]
    await sess.page.mouse.click(bbox["x"] + bbox["width"] / 2, bbox["y"] + bbox["height"] / 2)
    await sess.page.keyboard.type(payload.text)
    snap = await _build_snapshot(sess)
    return {"requires_approval": False, "snapshot": snap.model_dump()}


@app.post("/sessions/{sid}/scroll", response_model=SnapshotResponse, dependencies=[Depends(verify_token)])
async def scroll_page(sid: str, payload: ScrollRequest) -> SnapshotResponse:
    sess = _get_session(sid)
    dy = 600 if payload.direction == "down" else -600
    await sess.page.mouse.wheel(0, dy)
    return await _build_snapshot(sess)


@app.get("/sessions/{sid}/screenshot", dependencies=[Depends(verify_token)])
async def screenshot_page(sid: str) -> dict[str, str]:
    sess = _get_session(sid)
    raw = await sess.page.screenshot(type="jpeg", quality=60, full_page=False)
    return {"image_b64": base64.b64encode(raw).decode("ascii"), "url": sess.page.url}


@app.post("/sessions/{sid}/close", dependencies=[Depends(verify_token)])
async def close_session(sid: str) -> dict[str, str]:
    sess = _sessions.pop(sid, None)
    if sess is not None:
        await sess.context.close()
    return {"status": "closed"}
