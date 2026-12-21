"""DeployProvider protocol, artifact scanner, Netlify/Vercel/Static/Fake providers."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

import anyio

from app.errors import BadRequestError
from app.research.fetch.fetcher import SafeFetcher
from app.security.redactor import REDACTED, Redactor

_FORBIDDEN_FILENAMES = frozenset({".env", ".env.local", ".env.production", "id_rsa", "id_ed25519"})
_FORBIDDEN_EXTS = frozenset({".key", ".pem", ".p12", ".pfx"})


@dataclass(frozen=True)
class ArtifactScanResult:
    """Result of scanning a build output directory before upload."""

    ok: bool
    file_count: int
    size_bytes: int
    artifact_hash: str
    warnings: list[str] = field(default_factory=list)
    blocking_reasons: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)


def scan_artifact_dir(
    artifact_dir: Path,
    *,
    max_files: int = 5000,
    max_bytes: int = 50 * 1024 * 1024,
    redactor: Redactor | None = None,
) -> ArtifactScanResult:
    """Scan build output for secrets, forbidden files (.env, keys), and size/count caps."""
    root = artifact_dir.resolve()
    if not root.is_dir():
        raise BadRequestError("Artifact directory does not exist", code="missing_artifact")

    red = redactor or Redactor()
    files: list[str] = []
    blocking: list[str] = []
    warnings: list[str] = []
    total_bytes = 0
    hasher = hashlib.sha256()

    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if rel.startswith(".git/") or rel == ".git":
            blocking.append("Forbidden .git directory in artifact")
            continue
        if path.name in _FORBIDDEN_FILENAMES or path.suffix.lower() in _FORBIDDEN_EXTS:
            blocking.append(f"Forbidden sensitive file in artifact: {rel}")
            continue
        if path.suffix == ".map":
            warnings.append(f"Source map present: {rel}")

        data = path.read_bytes()
        total_bytes += len(data)
        if len(files) + 1 > max_files:
            blocking.append(f"Artifact exceeds max file count ({max_files})")
            break
        if total_bytes > max_bytes:
            blocking.append(f"Artifact exceeds max size ({max_bytes} bytes)")
            break

        if b"\x00" not in data[:4096]:
            text = data.decode("utf-8", errors="ignore")
            if REDACTED in red.redact_text(text):
                blocking.append(f"Potential secret detected in artifact file: {rel}")

        hasher.update(rel.encode("utf-8"))
        hasher.update(data)
        files.append(rel)

    return ArtifactScanResult(
        ok=len(blocking) == 0,
        file_count=len(files),
        size_bytes=total_bytes,
        artifact_hash=hasher.hexdigest(),
        warnings=warnings,
        blocking_reasons=blocking,
        files=files,
    )


@dataclass
class DeployResult:
    """Result returned by DeployProvider.deploy / promote / rollback."""

    provider_deploy_id: str
    url: str
    status: str
    target: Literal["preview", "production"]


class DeployProvider(Protocol):
    """Protocol for static/edge deployment providers."""

    name: str

    def validate_config(self, config: dict[str, Any]) -> None: ...

    async def deploy(
        self,
        artifact_dir: Path,
        *,
        target: Literal["preview", "production"] = "preview",
        site_id: str = "",
    ) -> DeployResult: ...

    async def promote(self, deploy_id: str, *, site_id: str = "") -> DeployResult: ...

    async def rollback(self, deploy_id: str, *, site_id: str = "") -> DeployResult: ...


class FakeDeployProvider:
    """In-memory fake deploy provider for deterministic tests and E2E."""

    name = "fake"

    def __init__(self) -> None:
        self.deploys: dict[str, DeployResult] = {}
        self.counter = 0

    def validate_config(self, config: dict[str, Any]) -> None:
        _ = config

    async def deploy(
        self,
        artifact_dir: Path,
        *,
        target: Literal["preview", "production"] = "preview",
        site_id: str = "",
    ) -> DeployResult:
        _ = artifact_dir, site_id
        self.counter += 1
        did = f"dep-{self.counter}"
        res = DeployResult(
            provider_deploy_id=did,
            url=f"https://{did}.preview.local",
            status="ready",
            target=target,
        )
        self.deploys[did] = res
        return res

    async def promote(self, deploy_id: str, *, site_id: str = "") -> DeployResult:
        _ = site_id
        existing = self.deploys.get(deploy_id)
        if existing is None:
            raise BadRequestError(f"Deployment '{deploy_id}' not found")
        promoted = DeployResult(
            provider_deploy_id=deploy_id,
            url="https://prod.myengineer.local",
            status="ready",
            target="production",
        )
        self.deploys[deploy_id] = promoted
        return promoted

    async def rollback(self, deploy_id: str, *, site_id: str = "") -> DeployResult:
        return await self.promote(deploy_id, site_id=site_id)


class StaticBundleDeployProvider:
    """Packages artifact_dir into a deterministic downloadable ZIP bundle."""

    name = "static_bundle"

    def validate_config(self, config: dict[str, Any]) -> None:
        _ = config

    def build_zip_bytes(self, artifact_dir: Path) -> bytes:
        buf = io.BytesIO()
        root = artifact_dir.resolve()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    zf.write(path, path.relative_to(root).as_posix())
        return buf.getvalue()

    async def deploy(
        self,
        artifact_dir: Path,
        *,
        target: Literal["preview", "production"] = "preview",
        site_id: str = "",
    ) -> DeployResult:
        _ = site_id
        data = self.build_zip_bytes(artifact_dir)
        digest = hashlib.sha256(data).hexdigest()[:12]
        return DeployResult(
            provider_deploy_id=f"bundle-{digest}",
            url=f"bundle://{digest}.zip",
            status="ready",
            target=target,
        )

    async def promote(self, deploy_id: str, *, site_id: str = "") -> DeployResult:
        _ = site_id
        return DeployResult(
            provider_deploy_id=deploy_id,
            url=f"bundle://{deploy_id}.zip",
            status="ready",
            target="production",
        )

    async def rollback(self, deploy_id: str, *, site_id: str = "") -> DeployResult:
        return await self.promote(deploy_id, site_id=site_id)


class NetlifyDeployProvider:
    """Netlify Sites API deploy provider using SafeFetcher."""

    name = "netlify"

    def __init__(self, token: str, fetcher: SafeFetcher | None = None) -> None:
        self._token = token
        self._fetcher = fetcher or SafeFetcher(respect_robots=False, min_domain_interval_s=0.0)

    def validate_config(self, config: dict[str, Any]) -> None:
        if not config.get("site_id"):
            raise BadRequestError("Netlify requires site_id")

    async def deploy(
        self,
        artifact_dir: Path,
        *,
        target: Literal["preview", "production"] = "preview",
        site_id: str = "",
    ) -> DeployResult:
        if not site_id:
            raise BadRequestError("Netlify site_id is required")
        bundle = StaticBundleDeployProvider().build_zip_bytes(artifact_dir)
        url = f"https://api.netlify.com/api/v1/sites/{site_id}/deploys"
        if target == "preview":
            url += "?draft=true"
        doc = await self._fetcher.request(
            "POST",
            url,
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/zip"},
            content=bundle,
        )
        if doc.status >= 400:
            raise BadRequestError(f"Netlify deploy failed ({doc.status})")
        data = json.loads(doc.data.decode("utf-8"))
        return DeployResult(
            provider_deploy_id=str(data.get("id", "")),
            url=str(data.get("deploy_ssl_url") or data.get("ssl_url") or ""),
            status=str(data.get("state", "ready")),
            target=target,
        )

    async def promote(self, deploy_id: str, *, site_id: str = "") -> DeployResult:
        url = f"https://api.netlify.com/api/v1/sites/{site_id}/deploys/{deploy_id}/restore"
        doc = await self._fetcher.request(
            "POST", url, headers={"Authorization": f"Bearer {self._token}"}
        )
        if doc.status >= 400:
            raise BadRequestError(f"Netlify promote failed ({doc.status})")
        data = json.loads(doc.data.decode("utf-8"))
        return DeployResult(
            provider_deploy_id=deploy_id,
            url=str(data.get("ssl_url", "")),
            status="ready",
            target="production",
        )

    async def rollback(self, deploy_id: str, *, site_id: str = "") -> DeployResult:
        return await self.promote(deploy_id, site_id=site_id)


class VercelDeployProvider:
    """Vercel Deployments API provider using SafeFetcher."""

    name = "vercel"

    def __init__(self, token: str, fetcher: SafeFetcher | None = None) -> None:
        self._token = token
        self._fetcher = fetcher or SafeFetcher(respect_robots=False, min_domain_interval_s=0.0)

    def validate_config(self, config: dict[str, Any]) -> None:
        if not config.get("project_name"):
            raise BadRequestError("Vercel requires project_name")

    @staticmethod
    def _collect_files(artifact_dir: Path) -> list[dict[str, str]]:
        root = artifact_dir.resolve()
        items: list[dict[str, str]] = []
        for p in sorted(root.rglob("*")):
            if p.is_file():
                items.append(
                    {
                        "file": p.relative_to(root).as_posix(),
                        "data": p.read_bytes().decode("utf-8", errors="replace"),
                    }
                )
        return items

    async def deploy(
        self,
        artifact_dir: Path,
        *,
        target: Literal["preview", "production"] = "preview",
        site_id: str = "",
    ) -> DeployResult:
        files_payload = await anyio.to_thread.run_sync(self._collect_files, artifact_dir)
        body: dict[str, Any] = {
            "name": site_id or "myengineer-site",
            "files": files_payload,
        }
        if target == "production":
            body["target"] = "production"
        doc = await self._fetcher.request(
            "POST",
            "https://api.vercel.com/v13/deployments",
            headers={"Authorization": f"Bearer {self._token}"},
            json_body=body,
        )
        if doc.status >= 400:
            raise BadRequestError(f"Vercel deploy failed ({doc.status})")
        data = json.loads(doc.data.decode("utf-8"))
        return DeployResult(
            provider_deploy_id=str(data.get("id", "")),
            url=f"https://{data.get('url', '')}" if data.get("url") else "",
            status=str(data.get("readyState", "READY")).lower(),
            target=target,
        )

    async def promote(self, deploy_id: str, *, site_id: str = "") -> DeployResult:
        _ = site_id
        return DeployResult(
            provider_deploy_id=deploy_id, url="", status="ready", target="production"
        )

    async def rollback(self, deploy_id: str, *, site_id: str = "") -> DeployResult:
        return await self.promote(deploy_id, site_id=site_id)


async def post_deploy_smoke_check(url: str, fetcher: SafeFetcher | None = None) -> dict[str, Any]:
    """Verify a deployed URL via SafeFetcher (SSRF-protected)."""
    sf = fetcher or SafeFetcher(respect_robots=False, min_domain_interval_s=0.0)
    doc = await sf.fetch(url, use_cache=False)
    return {
        "url": doc.final_url,
        "status": doc.status,
        "ok": 200 <= doc.status < 400,
        "content_hash": doc.content_hash,
    }
