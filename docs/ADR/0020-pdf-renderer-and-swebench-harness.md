# ADR 0020: PDF Renderer, SWE-bench Strategy, and Eval Storage

## Status
Accepted

## Decision
- **PDF Renderer:** `ReportLab` (`SimpleDocTemplate(..., invariant=1)`) chosen over WeasyPrint/browser-worker because it requires zero external system libraries, makes zero network calls, uses bundled fonts, and produces byte-identical deterministic PDFs.
- **SWE-bench Strategy:** `evals/swebench.py` delegates scoring to the official `swebench.harness.run_evaluation` CLI and validates patches against local/containerized base commits with hidden tests excluded from the workspace.
- **Eval Storage:** Canonical filesystem layout (`evals/runs/<run_id>/{manifest.json, results.jsonl, trajectories/, reports/}`) with `fsync` per result for crash-safe resumption.
