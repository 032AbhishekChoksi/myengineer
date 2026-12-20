"""Interface-first Sandbox Protocol and execution result types."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Literal, Protocol

from pydantic import BaseModel

Stream = Literal["stdout", "stderr"]


class ExecResult(BaseModel):
    """Normalized result from executing a command inside a sandbox."""

    exit_code: int
    stdout: str = ""
    stderr: str = ""
    duration_ms: int = 0
    timed_out: bool = False
    truncated: bool = False


class Sandbox(Protocol):
    """Pluggable execution sandbox interface (Docker, Firecracker, gVisor, Fake)."""

    async def start(self) -> None:
        """Ensure the sandbox environment is running and ready."""
        ...

    async def exec(
        self,
        cmd: str,
        *,
        cwd: str = "/workspace",
        timeout_s: int = 60,
        env: dict[str, str] | None = None,
        on_output: Callable[[Stream, bytes], Awaitable[None]] | None = None,
    ) -> ExecResult:
        """Execute a command in a fresh shell with streaming output and timeout."""
        ...

    async def read_file(self, path: str) -> bytes:
        """Read a file inside the workspace."""
        ...

    async def write_file(self, path: str, data: bytes) -> None:
        """Write a file inside the workspace, creating parent directories if needed."""
        ...

    async def stop(self, *, remove: bool = False) -> None:
        """Stop (and optionally remove) the sandbox."""
        ...

    async def health(self) -> bool:
        """Return True if the sandbox is healthy and responsive."""
        ...
