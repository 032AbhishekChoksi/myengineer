# Evaluation Integrity & Anti-Contamination

## Controls
- **Workspace Leakage Check (`evals/integrity.py`):** Scans agent-visible files for gold-patch added hunks (>=25 chars), hidden test filenames, and hidden test SHA-256 hashes before/after runs.
- **Prompt Lint (`myengineer-eval integrity-check`):** Fails CI if any prompt template under `app/prompts/` references benchmark names (`swe-bench`, `humaneval`, `mbpp`) or instance IDs.
- **Dev / Held-Out Discipline (`HeldOutTracker`):** Tuning and ablation commands refuse to execute on `held_out` splits; repeated `held_out` runs emit a threshold warning.
- **Production Parity:** `evals/runner.py:run_task` invokes the real `run_agent_loop` and `CommandPolicy` with `EvalPolicy` (auto-approve sandbox writes, auto-deny network/push/deploy/secrets).

## Residual Risks
- Base foundation models may have encountered public repositories or SWE-bench issues during pre-training.
- Local fixture validation (`validate_harness_on_fixture`) verifies patch application mechanics, not full Dockerized SWE-bench environment builds unless run with `--official`.
