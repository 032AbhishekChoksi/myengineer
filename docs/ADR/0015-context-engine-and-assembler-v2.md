# ADR-0015: Embedded Index Store, Privacy-First Embeddings, Repo Map, and Assembler v2

## Context
Phase 7 requires zero-extra-service hybrid code retrieval, privacy-by-default embeddings, a deterministic repo map, and strict token-budgeted context assembly.

## Decision
- **Embedded Vector & Lexical Store (`app/context/store.py`):** Use per-project SQLite databases combining FTS5 (`bm25` with identifier splitting) and `sqlite-vec` / `numpy` cosine similarity, avoiding external vector DB services.
- **Privacy Defaults (`app/context/indexer.py`, `scanner.py`):** Default `embedding_mode` is `local` if installed else `off` (`0` external calls); `.env*`, key files, and secret patterns are never indexed or embedded.
- **Repo Map Ranking (`app/context/repomap.py`):** Build a `networkx` file-reference graph and rank with personalized PageRank, binary-searching rendered file/symbol counts to fit exact token budgets deterministically.
- **Assembler v2 (`app/context/assembler.py`):** Priority-based `ContextBlock` budgeting orders stable blocks first (prompt-cache friendly), applies observation masking (`recall_result`) and file-read deduplication, and emits an `AssemblyReport`.
