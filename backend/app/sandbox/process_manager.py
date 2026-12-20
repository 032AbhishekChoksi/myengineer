"""Background process manager for verifying servers/apps inside a workspace."""

from __future__ import annotations

import asyncio
import contextlib
import re
import sys
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from app.core.events import EventBus, ProcessLogDeltaEvent, ProcessStartedEvent, ProcessStoppedEvent
from app.sandbox.base import Sandbox

_PORT_RE = re.compile(r"(?:localhost|127\.0\.0\.1|0\.0\.0\.0):(\d{2,5})")


@dataclass
class ManagedProcess:
    name: str
    command: str
    proc: asyncio.subprocess.Process
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=500))
    port: int | None = None
    reader_task: asyncio.Task[None] | None = None
    started_at: float = field(default_factory=time.monotonic)


class SandboxProcessManager:
    """Manages bounded background processes per task with live log streaming and cleanup."""

    def __init__(
        self,
        *,
        task_id: uuid.UUID,
        workspace_root: Path,
        event_bus: EventBus | None = None,
        max_processes: int = 3,
    ) -> None:
        self._task_id = task_id
        self._workspace_root = workspace_root
        self._bus = event_bus
        self._max_processes = max_processes
        self._procs: dict[str, ManagedProcess] = {}

    async def start(
        self,
        *,
        name: str,
        command: str,
        ready_pattern: str | None = None,
        timeout_s: int = 15,
    ) -> tuple[bool, str, int | None]:
        if name in self._procs and self._procs[name].proc.returncode is None:
            return False, f"Process '{name}' is already running.", self._procs[name].port
        running_count = sum(1 for p in self._procs.values() if p.proc.returncode is None)
        if running_count >= self._max_processes:
            return False, f"Max concurrent processes ({self._max_processes}) reached.", None

        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=str(self._workspace_root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        mp = ManagedProcess(name=name, command=command, proc=proc)
        self._procs[name] = mp
        ready_event = asyncio.Event()
        compiled_pat = re.compile(ready_pattern) if ready_pattern else None

        async def _pump() -> None:
            assert proc.stdout is not None
            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                mp.logs.append(line)
                if mp.port is None:
                    pm = _PORT_RE.search(line)
                    if pm:
                        mp.port = int(pm.group(1))
                if compiled_pat and compiled_pat.search(line):
                    ready_event.set()
                if self._bus is not None:
                    await self._bus.emit(
                        self._task_id,
                        ProcessLogDeltaEvent(name=name, stream="stdout", delta=line + "\n"),
                    )
            rc = await proc.wait()
            if self._bus is not None:
                await self._bus.emit(
                    self._task_id,
                    ProcessStoppedEvent(name=name, exit_code=rc),
                )

        mp.reader_task = asyncio.create_task(_pump())

        if ready_pattern:
            try:
                await asyncio.wait_for(ready_event.wait(), timeout=timeout_s)
            except TimeoutError:
                await self.stop(name)
                return (
                    False,
                    f"Process '{name}' timed out waiting for ready pattern '{ready_pattern}'.",
                    None,
                )
        else:
            await asyncio.sleep(0.25)
            if proc.returncode is not None:
                tail = "\n".join(list(mp.logs)[-10:])
                return (
                    False,
                    f"Process '{name}' exited immediately ({proc.returncode}): {tail}",
                    None,
                )

        if self._bus is not None:
            await self._bus.emit(
                self._task_id,
                ProcessStartedEvent(name=name, command=command, port=mp.port),
            )
        return True, f"Process '{name}' started (pid={proc.pid}, port={mp.port}).", mp.port

    def read_logs(self, name: str, tail: int = 50) -> tuple[bool, str]:
        mp = self._procs.get(name)
        if mp is None:
            return False, f"Process '{name}' not found."
        lines = list(mp.logs)[-tail:]
        status = "running" if mp.proc.returncode is None else f"exited({mp.proc.returncode})"
        return True, f"[{name} | {status}]\n" + "\n".join(lines)

    async def stop(self, name: str) -> tuple[bool, str]:
        mp = self._procs.get(name)
        if mp is None:
            return False, f"Process '{name}' not found."
        if mp.proc.returncode is None:
            mp.proc.terminate()
            try:
                await asyncio.wait_for(mp.proc.wait(), timeout=3.0)
            except TimeoutError:
                mp.proc.kill()
                await mp.proc.wait()
        if mp.reader_task is not None:
            if not mp.reader_task.done():
                mp.reader_task.cancel()
            with contextlib.suppress(BaseException):
                await asyncio.wait_for(mp.reader_task, timeout=1.0)
        return True, f"Process '{name}' stopped (exit_code={mp.proc.returncode})."

    def list_processes(self) -> list[dict[str, object]]:
        return [
            {
                "name": mp.name,
                "command": mp.command,
                "status": "running" if mp.proc.returncode is None else "stopped",
                "exit_code": mp.proc.returncode,
                "port": mp.port,
            }
            for mp in self._procs.values()
        ]

    async def stop_all(self) -> None:
        for name in list(self._procs):
            await self.stop(name)


async def run_loopback_http_check(
    *,
    sandbox: Sandbox,
    url: str,
    expect_status: int = 200,
) -> tuple[bool, str]:
    """Perform an in-container loopback-only HTTP smoke check."""
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in ("localhost", "127.0.0.1", "::1"):
        return False, f"http_check only allows loopback URLs (localhost/127.0.0.1), got '{url}'."

    from app.sandbox.fake_sandbox import FakeSandbox

    py_exe = sys.executable if isinstance(sandbox, FakeSandbox) else "python"
    py_cmd = (
        f'"{py_exe}" -c "import urllib.request; '
        f"r = urllib.request.urlopen({url!r}, timeout=5); "
        "print(r.status); print(r.read(512).decode('utf-8', 'replace'))\""
    )
    res = await sandbox.exec(py_cmd, timeout_s=10)
    if res.exit_code != 0:
        return False, f"HTTP check failed: {res.stderr or res.stdout}"
    first_line = (res.stdout.splitlines()[0] if res.stdout.splitlines() else "").strip()
    try:
        code = int(first_line)
    except ValueError:
        return False, f"Unexpected HTTP check output: {res.stdout[:200]}"
    if code != expect_status:
        return False, f"Expected HTTP {expect_status}, got {code}: {res.stdout[:300]}"
    return True, f"HTTP {code} OK: {res.stdout[:300]}"
