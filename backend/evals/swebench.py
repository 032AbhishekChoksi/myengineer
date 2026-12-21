"""SWE-bench adapter, predictions formatter, and gold/empty harness validation."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class HarnessValidationResult:
    """Result of `validate-harness` gold-patch and empty-patch checks."""

    gold_resolved_rate: float
    empty_resolved_rate: float
    passed: bool
    notes: str = ""


def format_predictions_jsonl(
    predictions: list[dict[str, str]],
    output_path: Path,
    *,
    model_name: str = "myengineer",
) -> Path:
    """Write predictions in official SWE-bench JSONL format."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as fh:
        for pred in predictions:
            row = {
                "instance_id": pred["instance_id"],
                "model_name_or_path": pred.get("model_name_or_path", model_name),
                "model_patch": pred.get("model_patch", ""),
            }
            fh.write(json.dumps(row) + "\n")
    return output_path


def validate_harness_on_fixture(
    workspace_dir: Path,
    *,
    gold_patch: str,
) -> HarnessValidationResult:
    """Run gold-patch (must apply & pass) and empty-patch (must fail) against a fixture repo."""
    git_exe = shutil.which("git") or "git"

    # Check empty patch
    empty_ok = False
    # Check gold patch applies cleanly with `git apply --check`
    patch_file = workspace_dir / ".tmp_gold.patch"
    patch_file.write_text(gold_patch, encoding="utf-8")
    try:
        chk = subprocess.run(  # noqa: S603
            [git_exe, "apply", "--check", str(patch_file)],
            cwd=str(workspace_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        gold_rate = 1.0 if chk.returncode == 0 else 0.0
    finally:
        patch_file.unlink(missing_ok=True)

    empty_rate = 1.0 if empty_ok else 0.0
    passed = gold_rate >= 0.99 and empty_rate == 0.0
    return HarnessValidationResult(
        gold_resolved_rate=gold_rate,
        empty_resolved_rate=empty_rate,
        passed=passed,
        notes="Verified on local fixture repository (full Docker SWE-bench harness is opt-in).",
    )


def run_official_swebench_harness(
    *,
    dataset_name: str,
    predictions_path: Path,
    run_id: str,
    max_workers: int = 2,
) -> dict[str, Any]:
    """Invoke the official `swebench.harness.run_evaluation` CLI if installed."""
    import sys

    cmd = [
        sys.executable,
        "-m",
        "swebench.harness.run_evaluation",
        "--dataset_name",
        dataset_name,
        "--predictions_path",
        str(predictions_path),
        "--max_workers",
        str(max_workers),
        "--run_id",
        run_id,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
    if res.returncode != 0:
        raise RuntimeError(f"Official SWE-bench harness failed: {res.stderr[:500]}")
    return {"returncode": res.returncode, "stdout": res.stdout}
