"""BrowserService HTTP client talking to the isolated browser-worker container."""

from __future__ import annotations

from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field

from app.errors import AppError


class BrowserWorkerError(AppError):
    """Raised when the isolated browser-worker returns an error or is unreachable."""

    def __init__(self, message: str) -> None:
        super().__init__(code="browser_worker_error", message=message, status_code=502)


class BrowserElement(BaseModel):
    """Interactive element from a browser snapshot."""

    id: int
    role: str
    label: str
    href: str | None = None
    is_password: bool = False
    is_submit: bool = False


class BrowserSnapshot(BaseModel):
    """Snapshot returned by browser-worker."""

    session_id: str
    url: str
    title: str = ""
    markdown: str = ""
    elements: list[BrowserElement] = Field(default_factory=list)


class PageProvider(Protocol):
    """Common interface for static SafeFetcher and rendered BrowserService."""

    async def get_page_markdown(self, url: str) -> tuple[str, str, str]:
        """Return (final_url, title, markdown) for a URL."""
        ...


class BrowserService:
    """Async client for the isolated browser-worker service."""

    def __init__(
        self,
        *,
        base_url: str = "http://localhost:8001",
        token: str = "dev-browser-token",  # noqa: S107 - local dev fallback only
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            timeout=25.0,
            transport=self._transport,
            headers={"X-Worker-Token": self._token},
        )

    async def open(self, url: str) -> BrowserSnapshot:
        """Open a URL in a fresh ephemeral browser context."""
        try:
            async with self._client() as client:
                resp = await client.post("/sessions/open", json={"url": url})
                resp.raise_for_status()
                return BrowserSnapshot.model_validate(resp.json())
        except httpx.HTTPError as exc:
            raise BrowserWorkerError(f"Browser open failed: {exc}") from exc

    async def snapshot(self, session_id: str) -> BrowserSnapshot:
        """Fetch current snapshot for an open browser session."""
        try:
            async with self._client() as client:
                resp = await client.get(f"/sessions/{session_id}/snapshot")
                resp.raise_for_status()
                return BrowserSnapshot.model_validate(resp.json())
        except httpx.HTTPError as exc:
            raise BrowserWorkerError(f"Browser snapshot failed: {exc}") from exc

    async def click(
        self, session_id: str, element_id: int, *, confirm: bool = False
    ) -> dict[str, Any]:
        """Click an interactive element by snapshot ID."""
        try:
            async with self._client() as client:
                resp = await client.post(
                    f"/sessions/{session_id}/click",
                    json={"element_id": element_id, "confirm": confirm},
                )
                resp.raise_for_status()
                return dict(resp.json())
        except httpx.HTTPError as exc:
            raise BrowserWorkerError(f"Browser click failed: {exc}") from exc

    async def type_text(
        self, session_id: str, element_id: int, text: str, *, confirm: bool = False
    ) -> dict[str, Any]:
        """Type text into an interactive element by snapshot ID."""
        try:
            async with self._client() as client:
                resp = await client.post(
                    f"/sessions/{session_id}/type",
                    json={"element_id": element_id, "text": text, "confirm": confirm},
                )
                resp.raise_for_status()
                return dict(resp.json())
        except httpx.HTTPError as exc:
            raise BrowserWorkerError(f"Browser type failed: {exc}") from exc

    async def scroll(self, session_id: str, direction: str = "down") -> BrowserSnapshot:
        """Scroll the active page up or down."""
        try:
            async with self._client() as client:
                resp = await client.post(
                    f"/sessions/{session_id}/scroll", json={"direction": direction}
                )
                resp.raise_for_status()
                return BrowserSnapshot.model_validate(resp.json())
        except httpx.HTTPError as exc:
            raise BrowserWorkerError(f"Browser scroll failed: {exc}") from exc

    async def screenshot(self, session_id: str) -> tuple[str, str]:
        """Return (image_b64, url) for the active page."""
        try:
            async with self._client() as client:
                resp = await client.get(f"/sessions/{session_id}/screenshot")
                resp.raise_for_status()
                data = resp.json()
                return str(data.get("image_b64", "")), str(data.get("url", ""))
        except httpx.HTTPError as exc:
            raise BrowserWorkerError(f"Browser screenshot failed: {exc}") from exc

    async def close(self, session_id: str) -> None:
        """Close and destroy the ephemeral browser context."""
        try:
            async with self._client() as client:
                await client.post(f"/sessions/{session_id}/close")
        except httpx.HTTPError:
            pass

    async def get_page_markdown(self, url: str) -> tuple[str, str, str]:
        """PageProvider implementation: open, snapshot, and immediately close."""
        snap = await self.open(url)
        try:
            return snap.url, snap.title, snap.markdown
        finally:
            await self.close(snap.session_id)
