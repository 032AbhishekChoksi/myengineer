"""Docker-backed hardened Sandbox implementation."""

from __future__ import annotations

import asyncio
import shlex
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import anyio
import docker
from docker.errors import APIError, NotFound

from app.sandbox.base import ExecResult, Stream
from app.sandbox.output_cap import truncate_head_tail
from app.sandbox.path_safety import resolve_workspace_path, to_container_path


class DockerSandbox:
    """Hardened Docker container sandbox bound to a project's workspace directory."""

    def __init__(
        self,
        *,
        project_id: uuid.UUID | str,
        workspace_root: Path,
        org_id: uuid.UUID | str | None = None,
        image: str = "myengineer-sandbox:latest",
        runtime: str = "runc",
        seccomp_profile: Path | None = None,
        memory_limit: str = "512m",
        cpu_quota: int = 100000,
        pids_limit: int = 128,
        max_output_bytes: int = 1024 * 1024,
        network_allowlist: bool = False,
        egress_proxy_url: str | None = None,
        docker_client: docker.DockerClient | None = None,
    ) -> None:
        self.project_id = str(project_id)
        self.org_id = str(org_id) if org_id else "default"
        self.workspace_root = workspace_root.resolve()
        self.container_name = f"myengineer-{self.org_id}-{self.project_id}"
        self._image = image
        self._runtime = runtime
        self._seccomp_profile = seccomp_profile
        self._memory_limit = memory_limit
        self._cpu_quota = cpu_quota
        self._pids_limit = pids_limit
        self._max_output_bytes = max_output_bytes
        self._network_allowlist = network_allowlist
        self._egress_proxy_url = egress_proxy_url
        self._client = docker_client
        self._lock = asyncio.Lock()

    def _get_client(self) -> docker.DockerClient:
        if self._client is None:
            self._client = docker.from_env()
        return self._client

    def _ensure_container_sync(self) -> Any:
        client = self._get_client()
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        try:
            container = client.containers.get(self.container_name)
            if container.status != "running":
                container.start()
            return container
        except NotFound:
            pass

        # Network policy: disabled by default; allowlist requires an egress proxy sidecar
        network_disabled = True
        env: dict[str, str] = {"HOME": "/home/agent", "TERM": "xterm-256color"}
        security_opts = ["no-new-privileges:true"]
        if self._seccomp_profile and self._seccomp_profile.is_file():
            security_opts.append(f"seccomp={self._seccomp_profile.read_text(encoding='utf-8')}")

        run_kwargs: dict[str, Any] = {
            "image": self._image,
            "name": self.container_name,
            "command": ["sleep", "infinity"],
            "detach": True,
            "user": "1000:1000",
            "working_dir": "/workspace",
            "volumes": {str(self.workspace_root): {"bind": "/workspace", "mode": "rw"}},
            "cap_drop": ["ALL"],
            "security_opt": security_opts,
            "read_only": True,
            "tmpfs": {
                "/tmp": "rw,nosuid,noexec,size=256m",  # noqa: S108  # nosec B108
                "/home/agent": "rw,nosuid,size=256m",
            },
            "pids_limit": self._pids_limit,
            "mem_limit": self._memory_limit,
            "cpu_quota": self._cpu_quota,
            "ulimits": [
                docker.types.Ulimit(name="nofile", soft=1024, hard=2048),
                docker.types.Ulimit(name="nproc", soft=self._pids_limit, hard=self._pids_limit),
                docker.types.Ulimit(name="core", soft=0, hard=0),
            ],
            "privileged": False,
            "environment": env,
            "labels": {
                "myengineer.project_id": self.project_id,
                "myengineer.org_id": self.org_id,
            },
        }
        if self._runtime and self._runtime != "runc":
            run_kwargs["runtime"] = self._runtime

        if self._network_allowlist and self._egress_proxy_url:
            network_disabled = False
            env["HTTP_PROXY"] = self._egress_proxy_url
            env["HTTPS_PROXY"] = self._egress_proxy_url
            env["http_proxy"] = self._egress_proxy_url
            env["https_proxy"] = self._egress_proxy_url
            run_kwargs["network_mode"] = "myengineer-egress"
        else:
            run_kwargs["network_disabled"] = network_disabled

        return client.containers.run(**run_kwargs)

    async def start(self) -> None:
        """Lazily create and start the hardened project container."""
        async with self._lock:
            await anyio.to_thread.run_sync(self._ensure_container_sync)

    def _kill_pgid_sync(self, container_id: str, pgid_file: str) -> None:
        client = self._get_client()
        kill_script = (
            f"if [ -f {shlex.quote(pgid_file)} ]; then "
            f"pgid=$(cat {shlex.quote(pgid_file)}); "
            "kill -TERM -$pgid 2>/dev/null || true; "
            "sleep 0.2; "
            "kill -KILL -$pgid 2>/dev/null || true; "
            f"rm -f {shlex.quote(pgid_file)}; "
            "fi"
        )
        try:
            exec_id = client.api.exec_create(
                container_id,
                ["/bin/sh", "-c", kill_script],
                user="1000:1000",
            )["Id"]
            client.api.exec_start(exec_id, detach=False)
        except APIError:
            pass

    async def exec(
        self,
        cmd: str,
        *,
        cwd: str = "/workspace",
        timeout_s: int = 60,
        env: dict[str, str] | None = None,
        on_output: Callable[[Stream, bytes], Awaitable[None]] | None = None,
    ) -> ExecResult:
        """Execute a command in a fresh shell inside the container."""
        container = await anyio.to_thread.run_sync(self._ensure_container_sync)
        container_cwd = to_container_path(self.workspace_root, cwd)
        token = uuid.uuid4().hex[:12]
        pgid_file = f"/tmp/.pgid_{token}"  # noqa: S108  # nosec B108
        wrapped = (
            f"echo $$ > {shlex.quote(pgid_file)}; trap 'rm -f {shlex.quote(pgid_file)}' EXIT; {cmd}"
        )
        shell_cmd = ["setsid", "/bin/sh", "-c", wrapped]

        client = self._get_client()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[Stream, bytes] | None] = asyncio.Queue()

        def _create_exec() -> str:
            res = client.api.exec_create(
                container.id,
                shell_cmd,
                workdir=container_cwd,
                environment=env or {},
                user="1000:1000",
                stdout=True,
                stderr=True,
            )
            return str(res["Id"])

        exec_id = await anyio.to_thread.run_sync(_create_exec)
        started_at = time.perf_counter()

        def _stream_exec() -> None:
            try:
                gen = client.api.exec_start(exec_id, stream=True, demux=True)
                for out_chunk, err_chunk in gen:
                    if out_chunk:
                        loop.call_soon_threadsafe(queue.put_nowait, ("stdout", out_chunk))
                    if err_chunk:
                        loop.call_soon_threadsafe(queue.put_nowait, ("stderr", err_chunk))
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        stdout_buf = bytearray()
        stderr_buf = bytearray()
        stream_future = loop.run_in_executor(None, _stream_exec)

        async def _consume() -> None:
            while True:
                item = await queue.get()
                if item is None:
                    break
                stream_name, chunk = item
                if stream_name == "stdout":
                    stdout_buf.extend(chunk)
                else:
                    stderr_buf.extend(chunk)
                if on_output is not None:
                    await on_output(stream_name, chunk)

        timed_out = False
        consumer_task = asyncio.create_task(_consume())
        try:
            await asyncio.wait_for(asyncio.gather(stream_future, consumer_task), timeout=timeout_s)
        except TimeoutError:
            timed_out = True
            await anyio.to_thread.run_sync(self._kill_pgid_sync, container.id, pgid_file)
            consumer_task.cancel()
            await asyncio.gather(consumer_task, return_exceptions=True)
        except asyncio.CancelledError:
            await anyio.to_thread.run_sync(self._kill_pgid_sync, container.id, pgid_file)
            consumer_task.cancel()
            await asyncio.gather(consumer_task, return_exceptions=True)
            raise

        def _inspect_exit() -> int:
            if timed_out:
                return -1
            info = client.api.exec_inspect(exec_id)
            code = info.get("ExitCode")
            return int(code) if code is not None else 0

        exit_code = await anyio.to_thread.run_sync(_inspect_exit)
        duration_ms = int((time.perf_counter() - started_at) * 1000)

        out_bytes, out_trunc = truncate_head_tail(bytes(stdout_buf), self._max_output_bytes)
        err_bytes, err_trunc = truncate_head_tail(bytes(stderr_buf), self._max_output_bytes)

        return ExecResult(
            exit_code=exit_code,
            stdout=out_bytes.decode("utf-8", errors="replace"),
            stderr=err_bytes.decode("utf-8", errors="replace"),
            duration_ms=duration_ms,
            timed_out=timed_out,
            truncated=out_trunc or err_trunc,
        )

    async def read_file(self, path: str) -> bytes:
        """Read a workspace file after host-side path safety validation."""
        target = resolve_workspace_path(self.workspace_root, path)
        if not target.is_file():
            raise FileNotFoundError(f"File not found: {path}")
        return await anyio.to_thread.run_sync(target.read_bytes)

    async def write_file(self, path: str, data: bytes) -> None:
        """Write a workspace file after host-side path safety validation."""
        target = resolve_workspace_path(self.workspace_root, path)
        await anyio.to_thread.run_sync(lambda: target.parent.mkdir(parents=True, exist_ok=True))
        await anyio.to_thread.run_sync(target.write_bytes, data)

    async def stop(self, *, remove: bool = False) -> None:
        """Stop and optionally remove the project container."""

        def _stop_sync() -> None:
            client = self._get_client()
            try:
                container = client.containers.get(self.container_name)
                if container.status == "running":
                    container.stop(timeout=5)
                if remove:
                    container.remove(force=True)
            except NotFound:
                pass

        async with self._lock:
            await anyio.to_thread.run_sync(_stop_sync)

    async def health(self) -> bool:
        """Check whether the project container is running."""

        def _health_sync() -> bool:
            client = self._get_client()
            try:
                container = client.containers.get(self.container_name)
                return bool(container.status == "running")
            except Exception:
                return False

        return await anyio.to_thread.run_sync(_health_sync)
