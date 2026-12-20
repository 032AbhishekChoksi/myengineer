"""SandboxManager: per-project sandbox lifecycle and idle-container reaper."""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from pathlib import Path

import structlog

from app.config import Settings
from app.sandbox.base import Sandbox
from app.sandbox.docker_sandbox import DockerSandbox
from app.sandbox.fake_sandbox import FakeSandbox

logger = structlog.get_logger("app.sandbox.manager")


class SandboxManager:
    """Manages per-project Sandbox instances and reaps idle sandboxes after TTL."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._sandboxes: dict[uuid.UUID, Sandbox] = {}
        self._last_used: dict[uuid.UUID, float] = {}
        self._reaper_task: asyncio.Task[None] | None = None

    def get_sandbox(
        self,
        project_id: uuid.UUID,
        workspace_root: Path,
        *,
        network_allowlist: bool = False,
    ) -> Sandbox:
        """Return an existing sandbox for the project or create a new one."""
        self._last_used[project_id] = time.monotonic()
        existing = self._sandboxes.get(project_id)
        if existing is not None:
            return existing

        sandbox: Sandbox
        if self._settings.sandbox_backend == "fake":
            sandbox = FakeSandbox(
                workspace_root=workspace_root,
                max_output_bytes=self._settings.sandbox_max_output_bytes,
            )
        else:
            sandbox = DockerSandbox(
                project_id=project_id,
                workspace_root=workspace_root,
                image=self._settings.sandbox_image,
                memory_limit=self._settings.sandbox_memory_limit,
                cpu_quota=self._settings.sandbox_cpu_quota,
                pids_limit=self._settings.sandbox_pids_limit,
                max_output_bytes=self._settings.sandbox_max_output_bytes,
                network_allowlist=network_allowlist,
                egress_proxy_url=self._settings.sandbox_egress_proxy_url,
            )
        self._sandboxes[project_id] = sandbox
        return sandbox

    def touch(self, project_id: uuid.UUID) -> None:
        """Update last-used timestamp for a project sandbox."""
        self._last_used[project_id] = time.monotonic()

    async def reap_idle(self) -> int:
        """Stop any sandboxes that have been idle longer than sandbox_idle_ttl_s."""
        ttl = self._settings.sandbox_idle_ttl_s
        if ttl <= 0:
            return 0
        now = time.monotonic()
        to_stop = [pid for pid, last in list(self._last_used.items()) if (now - last) >= ttl]
        stopped = 0
        for pid in to_stop:
            sb = self._sandboxes.pop(pid, None)
            self._last_used.pop(pid, None)
            if sb is not None:
                try:
                    await sb.stop(remove=False)
                    stopped += 1
                    logger.info("sandbox_reaped_idle", project_id=str(pid))
                except Exception:
                    logger.exception("sandbox_reap_failed", project_id=str(pid))
        return stopped

    def start_reaper(self, interval_s: float = 60.0) -> None:
        """Start the background idle-container reaper loop."""
        if self._reaper_task is not None:
            return

        async def _loop() -> None:
            while True:
                await asyncio.sleep(interval_s)
                await self.reap_idle()

        self._reaper_task = asyncio.create_task(_loop())

    async def shutdown(self) -> None:
        """Stop the reaper and all active sandboxes."""
        if self._reaper_task is not None:
            self._reaper_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reaper_task
            self._reaper_task = None

        for pid, sb in list(self._sandboxes.items()):
            try:
                await sb.stop(remove=False)
            except Exception:
                logger.exception("sandbox_stop_failed", project_id=str(pid))
        self._sandboxes.clear()
        self._last_used.clear()
