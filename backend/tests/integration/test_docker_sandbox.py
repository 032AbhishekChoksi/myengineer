"""Docker sandbox integration tests (skipped automatically if Docker/image unavailable)."""

from __future__ import annotations

import uuid
from pathlib import Path

import docker
import pytest

from app.errors import PathTraversalError
from app.sandbox.docker_sandbox import DockerSandbox


def _docker_available() -> bool:
    try:
        client = docker.from_env()
        client.ping()
        client.images.get("myengineer-sandbox:latest")
        return True
    except Exception:
        return False


pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(
        not _docker_available(),
        reason="Docker daemon or myengineer-sandbox:latest image is not available",
    ),
]


async def test_docker_sandbox_hardening_timeout_truncation_and_path_safety(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    sb = DockerSandbox(
        project_id=uuid.uuid4(),
        workspace_root=ws,
        memory_limit="256m",
        pids_limit=64,
        max_output_bytes=256,
    )
    try:
        await sb.start()
        assert await sb.health() is True

        # Non-root user check
        res_id = await sb.exec("id -u && whoami")
        assert res_id.exit_code == 0
        assert "1000" in res_id.stdout
        assert "agent" in res_id.stdout

        # Network disabled by default
        net_cmd = (
            'python3 -c "import urllib.request; '
            "urllib.request.urlopen('http://1.1.1.1', timeout=2)\""
        )
        res_net = await sb.exec(net_cmd, timeout_s=5)
        assert res_net.exit_code != 0

        # Output truncation
        res_big = await sb.exec("python3 -c \"print('Z' * 2000)\"")
        assert res_big.truncated is True
        assert len(res_big.stdout.encode()) <= 256

        # Timeout kills runaway process & grandchildren
        res_to = await sb.exec("sh -c 'sleep 30 & wait'", timeout_s=1)
        assert res_to.timed_out is True

        # Path traversal rejected
        with pytest.raises(PathTraversalError):
            await sb.read_file("../../etc/passwd")
    finally:
        await sb.stop(remove=True)
