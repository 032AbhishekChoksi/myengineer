"""Local temporary-directory FakeSandbox for fast, deterministic unit/integration tests."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from app.sandbox.base import ExecResult, Stream
from app.sandbox.output_cap import truncate_head_tail
from app.sandbox.path_safety import resolve_workspace_path

_SAFE_HOST_ENV_KEYS = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "TERM",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
)


def _sanitized_env(extra: dict[str, str] | None) -> dict[str, str]:
    """Build a minimal environment without leaking host secrets."""
    env: dict[str, str] = {}
    for key in _SAFE_HOST_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env.setdefault("PYTHONUNBUFFERED", "1")
    if extra:
        env.update(extra)
    return env


async def _kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    """Terminate a subprocess and all of its descendants."""
    if proc.returncode is not None:
        return
    if sys.platform == "win32":
        try:
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/F",
                "/T",
                "/PID",
                str(proc.pid),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
        except OSError:
            proc.kill()
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            proc.kill()


class FakeSandbox:
    """In-process filesystem + subprocess sandbox rooted at a local directory."""

    def __init__(
        self,
        workspace_root: Path,
        *,
        max_output_bytes: int = 1024 * 1024,
    ) -> None:
        self.workspace_root = workspace_root.resolve()
        self._max_output_bytes = max_output_bytes
        self._started = False

    async def start(self) -> None:
        """Ensure the workspace directory exists."""
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self._started = True

    async def exec(
        self,
        cmd: str,
        *,
        cwd: str = "/workspace",
        timeout_s: int = 60,
        env: dict[str, str] | None = None,
        on_output: Callable[[Stream, bytes], Awaitable[None]] | None = None,
    ) -> ExecResult:
        """Execute a command in a fresh shell inside workspace_root."""
        if not self._started:
            await self.start()

        resolved_cwd = resolve_workspace_path(self.workspace_root, cwd)
        resolved_cwd.mkdir(parents=True, exist_ok=True)
        started_at = time.perf_counter()

        creationflags: int = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if sys.platform == "win32" else 0
        )
        proc = await asyncio.create_subprocess_shell(
            cmd,
            cwd=str(resolved_cwd),
            env=_sanitized_env(env),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=(sys.platform != "win32"),
            creationflags=creationflags,
        )

        stdout_buf = bytearray()
        stderr_buf = bytearray()

        async def _drain(
            stream_name: Stream, reader: asyncio.StreamReader | None, buf: bytearray
        ) -> None:
            if reader is None:
                return
            while True:
                chunk = await reader.read(4096)
                if not chunk:
                    break
                buf.extend(chunk)
                if on_output is not None:
                    await on_output(stream_name, chunk)

        drain_tasks = [
            asyncio.create_task(_drain("stdout", proc.stdout, stdout_buf)),
            asyncio.create_task(_drain("stderr", proc.stderr, stderr_buf)),
        ]

        timed_out = False
        try:
            await asyncio.wait_for(proc.wait(), timeout=timeout_s)
        except TimeoutError:
            timed_out = True
            await _kill_process_tree(proc)
            await proc.wait()
        except asyncio.CancelledError:
            await _kill_process_tree(proc)
            for t in drain_tasks:
                t.cancel()
            raise
        finally:
            await asyncio.gather(*drain_tasks, return_exceptions=True)

        duration_ms = int((time.perf_counter() - started_at) * 1000)
        out_bytes, out_trunc = truncate_head_tail(bytes(stdout_buf), self._max_output_bytes)
        err_bytes, err_trunc = truncate_head_tail(bytes(stderr_buf), self._max_output_bytes)

        return ExecResult(
            exit_code=-1 if timed_out else int(proc.returncode or 0),
            stdout=out_bytes.decode("utf-8", errors="replace"),
            stderr=err_bytes.decode("utf-8", errors="replace"),
            duration_ms=duration_ms,
            timed_out=timed_out,
            truncated=out_trunc or err_trunc,
        )

    async def read_file(self, path: str) -> bytes:
        """Read a file inside the workspace."""
        target = resolve_workspace_path(self.workspace_root, path)
        if not target.is_file():
            raise FileNotFoundError(f"File not found: {path}")
        return await asyncio.to_thread(target.read_bytes)

    async def write_file(self, path: str, data: bytes) -> None:
        """Write a file inside the workspace, creating parent directories."""
        target = resolve_workspace_path(self.workspace_root, path)
        await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_bytes, data)

    async def stop(self, *, remove: bool = False) -> None:
        """Mark the fake sandbox stopped."""
        self._started = False

    async def health(self) -> bool:
        """Return True if workspace directory exists."""
        return self.workspace_root.is_dir()
