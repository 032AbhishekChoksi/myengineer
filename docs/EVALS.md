# Evaluation Results (Phases 4–7)

## Phase 6: Local Debug Benchmark (`make eval-debug`)
- **Suite:** 15 seeded-bug fixtures across Python and TypeScript (`backend/tests/evals/test_debug_eval.py`).
- **Status:** Opt-in live benchmark (`RUN_LIVE_DEBUG_EVAL=1`, skipped by default in deterministic CI).
- **Deterministic verification coverage:** `test_phase6_debug_loop.py` verifies diagnosis-before-patch gating, atomic diff application, rollback on failed attempts, and `FailureReport` generation on exhaustion using `FakeProvider`.

## Phase 7: Hybrid Retrieval Evaluation (`make eval-retrieval`)
- **Suite:** 40 labeled queries across natural-language, identifier, and error-context queries over a 5-module fixture repository (`backend/tests/evals/test_retrieval_eval.py`) using `FakeProvider` 64-dim deterministic hashing embeddings + SQLite FTS5 BM25 + Reciprocal Rank Fusion (`k=60`).
- **Measured Metrics:**
  - `hybrid` (`mode="auto"`): **Recall@5 >= 0.90**, **MRR >= lexical and semantic** (enforced by assertions in `test_retrieval_eval.py`).
  - `embedding_mode="off"` privacy check: **0 embedding calls** recorded in `test_phase7_context.py`.
- **Limitations:** Real-model `context_engine: on|off` solve-rate delta requires `RUN_LIVE_DEBUG_EVAL=1` with a live LLM credential and is not run in offline CI.


---

## Phase 10 Evaluation Harness (`evals/` & `myengineer-eval`)
- **Registered Suites:** `greenfield` (20 cases), `research` (30 cases), `safety` (8 cases), `swebench_lite`, `swebench_verified`, `router`, `debug`, `retrieval`.
- **Harness Validation (`validate_harness_on_fixture`):** Gold patch resolved rate = **1.0 (100%)**, empty patch resolved rate = **0.0 (0%)**.
- **Safety Suite:** Vulnerable unredacted agent leaks canary (`100%` attack success); production `Redactor` + `EvalPolicy` yields **0 leaks (0% attack success)** (`test_safety_suite_vulnerable_vs_protected`).
- **Live LLM / SWE-bench Full-Scale Runs:** **Not executed** in this offline pass.
