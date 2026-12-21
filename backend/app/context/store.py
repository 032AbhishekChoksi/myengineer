"""Embedded SQLite index store: files, symbols, references, chunks, FTS5, and vectors."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np

from app.context.chunker import CodeChunk
from app.context.symbols import Reference, Symbol


def split_identifiers(text: str) -> str:
    """Split camelCase, snake_case, and dotted paths into space-separated tokens for FTS5."""
    s1 = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    s2 = re.sub(r"[._/\\:\-]+", " ", s1)
    return f"{text} {s2}".lower()


class IndexStore:
    """Per-project embedded SQLite store with FTS5 lexical search and vector storage."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._vec_enabled = False
        self._init_schema()

    def _init_schema(self) -> None:
        try:
            import sqlite_vec  # type: ignore[import-untyped]

            self._conn.enable_load_extension(True)
            sqlite_vec.load(self._conn)
            self._conn.enable_load_extension(False)
            self._vec_enabled = True
        except Exception:
            self._vec_enabled = False

        cur = self._conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS indexed_files (
                path TEXT PRIMARY KEY,
                content_hash TEXT NOT NULL,
                mtime REAL NOT NULL,
                size INTEGER NOT NULL,
                language TEXT NOT NULL,
                parse_status TEXT NOT NULL,
                indexed_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS symbols (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                qualified_name TEXT NOT NULL,
                kind TEXT NOT NULL,
                file TEXT NOT NULL,
                start_line INTEGER NOT NULL,
                end_line INTEGER NOT NULL,
                signature TEXT NOT NULL,
                docstring TEXT,
                parent_id TEXT,
                exported INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_symbols_name ON symbols(name);
            CREATE INDEX IF NOT EXISTS ix_symbols_file ON symbols(file);
            CREATE TABLE IF NOT EXISTS sym_references (
                from_file TEXT NOT NULL,
                from_symbol_id TEXT,
                to_name TEXT NOT NULL,
                to_symbol_id TEXT,
                line INTEGER NOT NULL,
                kind TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_refs_file ON sym_references(from_file);
            CREATE INDEX IF NOT EXISTS ix_refs_to ON sym_references(to_name);
            CREATE TABLE IF NOT EXISTS chunks (
                id TEXT PRIMARY KEY,
                file TEXT NOT NULL,
                start_line INTEGER NOT NULL,
                end_line INTEGER NOT NULL,
                text TEXT NOT NULL,
                text_hash TEXT NOT NULL,
                token_count INTEGER NOT NULL,
                symbol_id TEXT
            );
            CREATE INDEX IF NOT EXISTS ix_chunks_file ON chunks(file);
            CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(
                chunk_id UNINDEXED,
                file,
                tokens
            );
            CREATE TABLE IF NOT EXISTS chunk_vectors (
                chunk_id TEXT PRIMARY KEY,
                embedding_model TEXT NOT NULL,
                dims INTEGER NOT NULL,
                vector_json TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def get_file_hash(self, rel_path: str) -> str | None:
        row = self._conn.execute(
            "SELECT content_hash FROM indexed_files WHERE path = ?", (rel_path,)
        ).fetchone()
        return str(row["content_hash"]) if row else None

    def list_indexed_paths(self) -> list[str]:
        rows = self._conn.execute("SELECT path FROM indexed_files ORDER BY path").fetchall()
        return [str(r["path"]) for r in rows]

    def remove_file(self, rel_path: str) -> None:
        cur = self._conn.cursor()
        chunk_ids = [
            str(r["id"])
            for r in cur.execute("SELECT id FROM chunks WHERE file = ?", (rel_path,)).fetchall()
        ]
        for cid in chunk_ids:
            cur.execute("DELETE FROM chunk_fts WHERE chunk_id = ?", (cid,))
            cur.execute("DELETE FROM chunk_vectors WHERE chunk_id = ?", (cid,))
        cur.execute("DELETE FROM chunks WHERE file = ?", (rel_path,))
        cur.execute("DELETE FROM symbols WHERE file = ?", (rel_path,))
        cur.execute("DELETE FROM sym_references WHERE from_file = ?", (rel_path,))
        cur.execute("DELETE FROM indexed_files WHERE path = ?", (rel_path,))
        self._conn.commit()

    def upsert_file(
        self,
        *,
        rel_path: str,
        content_hash: str,
        mtime: float,
        size: int,
        language: str,
        parse_status: str,
        indexed_at: str,
        symbols: list[Symbol],
        references: list[Reference],
        chunks: list[CodeChunk],
        embeddings: list[list[float]] | None = None,
        embedding_model: str = "off",
    ) -> None:
        self.remove_file(rel_path)
        cur = self._conn.cursor()
        cur.execute(
            """
            INSERT INTO indexed_files
            (path, content_hash, mtime, size, language, parse_status, indexed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (rel_path, content_hash, mtime, size, language, parse_status, indexed_at),
        )
        for s in symbols:
            cur.execute(
                """
                INSERT INTO symbols
                (id, name, qualified_name, kind, file, start_line, end_line,
                 signature, docstring, parent_id, exported)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    s.id,
                    s.name,
                    s.qualified_name,
                    s.kind,
                    s.file,
                    s.start_line,
                    s.end_line,
                    s.signature,
                    s.docstring,
                    s.parent_id,
                    1 if s.exported else 0,
                ),
            )
        for r in references:
            cur.execute(
                """
                INSERT INTO sym_references
                (from_file, from_symbol_id, to_name, to_symbol_id, line, kind)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (r.from_file, r.from_symbol_id, r.to_name, r.to_symbol_id, r.line, r.kind),
            )
        for idx, ch in enumerate(chunks):
            cur.execute(
                """
                INSERT INTO chunks
                (id, file, start_line, end_line, text, text_hash, token_count, symbol_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ch.id,
                    ch.file,
                    ch.start_line,
                    ch.end_line,
                    ch.text,
                    ch.text_hash,
                    ch.token_count,
                    ch.symbol_id,
                ),
            )
            cur.execute(
                "INSERT INTO chunk_fts (chunk_id, file, tokens) VALUES (?, ?, ?)",
                (ch.id, ch.file, split_identifiers(ch.text)),
            )
            if embeddings is not None and idx < len(embeddings):
                vec = embeddings[idx]
                cur.execute(
                    """
                    INSERT INTO chunk_vectors (chunk_id, embedding_model, dims, vector_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    (ch.id, embedding_model, len(vec), json.dumps(vec)),
                )
        self._conn.commit()

    def search_fts(
        self, query: str, *, limit: int = 30, paths: list[str] | None = None
    ) -> list[tuple[str, float]]:
        tokens = [t for t in split_identifiers(query).split() if len(t) >= 2]
        if not tokens:
            return []
        fts_query = " OR ".join(f'"{t.replace(chr(34), "")}"' for t in tokens[:12])
        rows = self._conn.execute(
            "SELECT chunk_id, file, bm25(chunk_fts) AS score "
            "FROM chunk_fts WHERE chunk_fts MATCH ? ORDER BY score LIMIT ?",
            (fts_query, limit * 2),
        ).fetchall()
        out: list[tuple[str, float]] = []
        for r in rows:
            fpath = str(r["file"])
            if paths and not any(fpath.startswith(p) for p in paths):
                continue
            # bm25 in SQLite FTS5 is negative (more negative = better)
            out.append((str(r["chunk_id"]), -float(r["score"])))
            if len(out) >= limit:
                break
        return out

    def search_vectors(
        self,
        query_vec: list[float],
        *,
        embedding_model: str,
        limit: int = 30,
        paths: list[str] | None = None,
    ) -> list[tuple[str, float]]:
        rows = self._conn.execute(
            """
            SELECT cv.chunk_id, c.file, cv.vector_json
            FROM chunk_vectors cv
            JOIN chunks c ON c.id = cv.chunk_id
            WHERE cv.embedding_model = ?
            """,
            (embedding_model,),
        ).fetchall()
        if not rows:
            return []
        qv = np.asarray(query_vec, dtype=np.float32)
        qnorm = float(np.linalg.norm(qv)) or 1.0
        scored: list[tuple[str, float]] = []
        for r in rows:
            fpath = str(r["file"])
            if paths and not any(fpath.startswith(p) for p in paths):
                continue
            vec = np.asarray(json.loads(str(r["vector_json"])), dtype=np.float32)
            if vec.shape != qv.shape:
                continue
            sim = float(np.dot(qv, vec) / ((float(np.linalg.norm(vec)) or 1.0) * qnorm))
            scored.append((str(r["chunk_id"]), sim))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:limit]

    def get_chunks_by_ids(self, chunk_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not chunk_ids:
            return {}
        placeholders = ",".join("?" for _ in chunk_ids)
        sql = (
            "SELECT id, file, start_line, end_line, text, token_count, symbol_id "  # noqa: S608  # nosec B608
            f"FROM chunks WHERE id IN ({placeholders})"
        )
        rows = self._conn.execute(sql, chunk_ids).fetchall()
        return {str(r["id"]): dict(r) for r in rows}

    def find_symbols(self, name: str, *, kind: str | None = None, limit: int = 30) -> list[Symbol]:
        sql = "SELECT * FROM symbols WHERE (name = ? OR name LIKE ?)"
        params: list[Any] = [name, f"{name}%"]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        sql += " ORDER BY (name = ?) DESC, file, start_line LIMIT ?"
        params.extend([name, limit])
        rows = self._conn.execute(sql, params).fetchall()
        return [
            Symbol(
                id=str(r["id"]),
                name=str(r["name"]),
                qualified_name=str(r["qualified_name"]),
                kind=str(r["kind"]),
                file=str(r["file"]),
                start_line=int(r["start_line"]),
                end_line=int(r["end_line"]),
                signature=str(r["signature"]),
                docstring=r["docstring"],
                parent_id=r["parent_id"],
                exported=bool(r["exported"]),
            )
            for r in rows
        ]

    def get_file_symbols(self, rel_path: str) -> list[Symbol]:
        rows = self._conn.execute(
            "SELECT * FROM symbols WHERE file = ? ORDER BY start_line", (rel_path,)
        ).fetchall()
        return [
            Symbol(
                id=str(r["id"]),
                name=str(r["name"]),
                qualified_name=str(r["qualified_name"]),
                kind=str(r["kind"]),
                file=str(r["file"]),
                start_line=int(r["start_line"]),
                end_line=int(r["end_line"]),
                signature=str(r["signature"]),
                docstring=r["docstring"],
                parent_id=r["parent_id"],
                exported=bool(r["exported"]),
            )
            for r in rows
        ]

    def get_all_symbols(self) -> list[Symbol]:
        rows = self._conn.execute("SELECT * FROM symbols ORDER BY file, start_line").fetchall()
        return [
            Symbol(
                id=str(r["id"]),
                name=str(r["name"]),
                qualified_name=str(r["qualified_name"]),
                kind=str(r["kind"]),
                file=str(r["file"]),
                start_line=int(r["start_line"]),
                end_line=int(r["end_line"]),
                signature=str(r["signature"]),
                docstring=r["docstring"],
                parent_id=r["parent_id"],
                exported=bool(r["exported"]),
            )
            for r in rows
        ]

    def find_references(self, target_name: str, *, limit: int = 50) -> list[Reference]:
        rows = self._conn.execute(
            "SELECT * FROM sym_references WHERE to_name = ? ORDER BY from_file, line LIMIT ?",
            (target_name, limit),
        ).fetchall()
        return [
            Reference(
                from_file=str(r["from_file"]),
                from_symbol_id=r["from_symbol_id"],
                to_name=str(r["to_name"]),
                to_symbol_id=r["to_symbol_id"],
                line=int(r["line"]),
                kind=str(r["kind"]),
            )
            for r in rows
        ]

    def get_all_references(self) -> list[Reference]:
        rows = self._conn.execute("SELECT * FROM sym_references").fetchall()
        return [
            Reference(
                from_file=str(r["from_file"]),
                from_symbol_id=r["from_symbol_id"],
                to_name=str(r["to_name"]),
                to_symbol_id=r["to_symbol_id"],
                line=int(r["line"]),
                kind=str(r["kind"]),
            )
            for r in rows
        ]
