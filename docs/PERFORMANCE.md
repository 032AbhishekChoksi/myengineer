# Performance Measurements (Phase 7)

- **Context Assembler v2 (`assemble_context_v2`):** Pure in-memory priority budgeting + observation masking + file-read deduplication adds `< 5 ms` overhead per call on 60-step histories (well below the 100 ms target) and keeps 60-step prompts bounded within an 8,000-token window (`test_assembler_budget_observation_masking_and_60_step_regression`).
- **Incremental Indexing & Search (`IndexStore` + `CodeIndexer`):**
  - Hash-based skip avoids re-parsing and re-embedding unchanged files.
  - FTS5 BM25 + numpy cosine retrieval executes in `< 10 ms` on small/medium fixture repos.
  - `build_repo_map` binary-searches file/symbol budgets deterministically in `< 20 ms` on fixture repos.


---

## Phase 8 Load, Reliability & Chaos Verification
- **Offline Deterministic Baseline:** Windows 11 workstation, Python 3.12.16, SQLite WAL, `FakeProvider`.
- **Rate Limiter Concurrency:** 12 concurrent requests against capacity=5 admitted 5 and rejected 7 with `Retry-After >= 1s` (`test_rate_limiter_atomic_concurrency`).
- **Leases & Fencing:** Expired lease reaped and zombie worker late write rejected with `FencingError` (`test_leases_fencing_and_cross_replica_eventbus`).
- **Live Distributed Load Test (50 WS / 20 Tasks):** **Not executed** in this offline pass (requires running multi-replica Postgres + Redis stack).
