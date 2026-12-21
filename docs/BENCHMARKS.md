# Benchmark Reporting Standard

Every published benchmark number MUST include:
1. **Dataset & Version/Hash:** Exact dataset name, split (`dev` vs `held_out`), and sample count `N`.
2. **Platform & Harness Versions:** Git SHA, dirty flag, harness version, and official `swebench` version.
3. **Model & Policy:** Exact provider model IDs, `RunConfig` hash, `EvalPolicy` version, `PROMPT_VERSION`s, and whether hints or web access were enabled.
4. **Statistical Uncertainty:** `pass@1` resolved rate with 95% Wilson score CI, total USD cost, and failure taxonomy breakdown.
5. **No Cherry-Picking:** Every `held_out` run must be reported. Infrastructure failures count as unresolved unless retried under a disclosed policy (max 2 retries).
6. **No Extrapolation:** If a benchmark was not run at full scale, report the exact subset `N` run and never extrapolate.
