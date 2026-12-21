"""Deterministic LLM record/replay cache wrapper for CI and regression testing."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from app.llm.base import LLMProvider
from app.llm.types import LLMRequest, LLMResponse, ModelInfo, StreamChunk
from evals.schemas import ReplayMode


class ReplayCacheMissError(RuntimeError):
    """Raised loudly in replay mode when a request is not found in the cache."""


def compute_request_hash(request: LLMRequest) -> str:
    """Compute a deterministic SHA-256 key from normalized model, params, messages, and tools."""
    canonical = {
        "model": request.model,
        "temperature": request.temperature,
        "max_tokens": request.max_tokens,
        "messages": [m.model_dump(mode="json") for m in request.messages],
        "tools": [t.model_dump(mode="json") for t in (request.tools or [])],
        "response_schema": request.response_schema,
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class ReplayGatewayProvider(LLMProvider):
    """Wraps an LLMProvider with record/replay/passthrough filesystem caching."""

    name = "replay"

    def __init__(
        self,
        *,
        inner: LLMProvider | None,
        cache_dir: Path,
        mode: ReplayMode = "passthrough",
    ) -> None:
        self._inner = inner
        self._cache_dir = cache_dir
        self._mode = mode
        self._cache_dir.mkdir(parents=True, exist_ok=True)

    def _entry_path(self, key: str) -> Path:
        return self._cache_dir / f"{key}.json"

    async def complete(self, request: LLMRequest) -> LLMResponse:
        key = compute_request_hash(request)
        path = self._entry_path(key)

        if self._mode == "replay":
            if not path.is_file():
                raise ReplayCacheMissError(f"Replay cache miss for key {key}")
            data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            return LLMResponse.model_validate(data)

        if self._inner is None:
            raise RuntimeError("Inner LLMProvider is required when mode != 'replay'")

        resp = await self._inner.complete(request)
        if self._mode == "record":
            path.write_text(resp.model_dump_json(indent=2), encoding="utf-8")
        return resp

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamChunk]:
        resp = await self.complete(req)
        if resp.text:
            yield StreamChunk(delta=resp.text)
        yield StreamChunk(
            usage=resp.usage,
            finish_reason=resp.finish_reason,
        )

    async def list_models(self) -> list[ModelInfo]:
        if self._inner is not None:
            return await self._inner.list_models()
        return []

    async def health_check(self) -> bool:
        return True
