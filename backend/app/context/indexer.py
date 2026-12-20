"""Incremental workspace indexer with secret hygiene, cancellation, and status tracking."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import anyio
from pydantic import BaseModel

from app.context.chunker import chunk_file
from app.context.scanner import (
    detect_language,
    is_secret_file,
    redact_secrets,
    scan_workspace_files,
)
from app.context.store import IndexStore
from app.context.symbols import parse_file_symbols
from app.context.tokenizer import TiktokenCounter, TokenCounter
from app.llm.gateway import LLMGateway


class IndexStatus(BaseModel):
    """Current state of a project's code index."""

    state: Literal["idle", "indexing", "error", "cancelled"] = "idle"
    files_total: int = 0
    files_done: int = 0
    last_error: str | None = None
    embedding_model: str = "off"
    stale_files: int = 0


class CodeIndexer:
    """Incremental, hash-based workspace indexer backed by IndexStore."""

    def __init__(
        self,
        *,
        store: IndexStore,
        gateway: LLMGateway | None = None,
        embedding_mode: str = "off",
        embedding_model: str = "fake/fake-embed",
        counter: TokenCounter | None = None,
    ) -> None:
        self.store = store
        self._gateway = gateway
        self.embedding_mode = embedding_mode
        self.embedding_model = embedding_model
        self._counter = counter or TiktokenCounter()
        self.status = IndexStatus(
            embedding_model=embedding_model if embedding_mode != "off" else "off"
        )
        self._cancel_event = asyncio.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    async def index_file(self, workspace_root: Path, rel_path: str) -> bool:
        """Index or update a single file if its content hash changed. Returns True if updated."""
        if is_secret_file(rel_path):
            return False
        abs_path = (workspace_root / rel_path).resolve()
        if not abs_path.is_file():
            self.store.remove_file(rel_path)
            return True

        raw_bytes = await anyio.to_thread.run_sync(abs_path.read_bytes)
        if b"\x00" in raw_bytes[:4096]:
            return False
        content_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]
        if self.store.get_file_hash(rel_path) == content_hash:
            return False

        raw_text = raw_bytes.decode("utf-8", errors="replace")
        safe_text = redact_secrets(raw_text)
        lang = detect_language(abs_path, safe_text[:400])

        symbols, refs, parse_ok = await anyio.to_thread.run_sync(
            parse_file_symbols, rel_path, safe_text, lang
        )
        chunks = await anyio.to_thread.run_sync(
            lambda: chunk_file(rel_path, safe_text, symbols, counter=self._counter)
        )

        embeddings: list[list[float]] | None = None
        eff_model = "off"
        if self.embedding_mode != "off" and self._gateway is not None and chunks:
            emb_res = await self._gateway.embed(
                [c.text for c in chunks], model=self.embedding_model
            )
            embeddings = emb_res.embeddings
            eff_model = self.embedding_model

        st = abs_path.stat()
        await anyio.to_thread.run_sync(
            lambda: self.store.upsert_file(
                rel_path=rel_path,
                content_hash=content_hash,
                mtime=st.st_mtime,
                size=st.st_size,
                language=lang,
                parse_status="ok" if parse_ok else "fallback",
                indexed_at=datetime.now(UTC).isoformat(),
                symbols=symbols,
                references=refs,
                chunks=chunks,
                embeddings=embeddings,
                embedding_model=eff_model,
            )
        )
        return True

    async def index_project(
        self,
        workspace_root: Path,
        *,
        priority_files: list[str] | None = None,
        force_rebuild: bool = False,
    ) -> IndexStatus:
        """Incrementally index all eligible workspace files, removing deleted files."""
        self._cancel_event.clear()
        rel_paths = [
            p.as_posix()
            for p in await anyio.to_thread.run_sync(scan_workspace_files, workspace_root)
        ]

        if priority_files:
            prio_set = set(priority_files)
            rel_paths.sort(key=lambda p: (0 if p in prio_set else 1, p))

        self.status = IndexStatus(
            state="indexing",
            files_total=len(rel_paths),
            files_done=0,
            embedding_model=self.embedding_model if self.embedding_mode != "off" else "off",
        )

        # Remove deleted files
        existing = set(self.store.list_indexed_paths())
        current_set = set(rel_paths)
        for deleted in existing - current_set:
            self.store.remove_file(deleted)

        try:
            for rel in rel_paths:
                if self._cancel_event.is_set():
                    self.status.state = "cancelled"
                    return self.status
                if force_rebuild:
                    self.store.remove_file(rel)
                await self.index_file(workspace_root, rel)
                self.status.files_done += 1
            self.status.state = "idle"
        except Exception as exc:
            self.status.state = "error"
            self.status.last_error = str(exc)
        return self.status
