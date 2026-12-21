"""CLI entrypoint `myengineer-eval`."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from evals.integrity import lint_prompts_for_contamination
from evals.runner import EvalRunner
from evals.schemas import RunConfig, SplitName
from evals.suites import HeldOutTracker, list_suites, load_suite
from evals.swebench import validate_harness_on_fixture


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="myengineer-eval")
    parser.add_argument("--runs-dir", default="evals/runs")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="List available evaluation suites")

    p_est = sub.add_parser("estimate", help="Estimate cost for a suite")
    p_est.add_argument("--suite", required=True)
    p_est.add_argument("--split", default="dev")

    p_run = sub.add_parser("run", help="Run an evaluation suite")
    p_run.add_argument("--run-id", required=True)
    p_run.add_argument("--suite", required=True)
    p_run.add_argument("--split", default="dev")
    p_run.add_argument("--max-cost-usd", type=float, default=5.0)
    p_run.add_argument("--repeats", type=int, default=1)
    p_run.add_argument("--tune", action="store_true")

    p_res = sub.add_parser("resume", help="Resume an interrupted run")
    p_res.add_argument("--run-id", required=True)

    p_rep = sub.add_parser("report", help="Generate Markdown and JSON report")
    p_rep.add_argument("--run-id", required=True)

    p_cmp = sub.add_parser("compare", help="Compare two runs with McNemar & bootstrap CI")
    p_cmp.add_argument("run_a")
    p_cmp.add_argument("run_b")

    p_val = sub.add_parser("validate-harness", help="Validate SWE-bench harness on fixture")
    p_val.add_argument("--workspace", required=True)
    p_val.add_argument("--gold-patch-file", required=True)

    p_int = sub.add_parser("integrity-check", help="Run prompt lint for contamination")
    p_int.add_argument("--prompts-dir", default="app/prompts")

    args = parser.parse_args(argv)
    runner = EvalRunner(Path(args.runs_dir))

    if args.cmd == "list":
        for name in list_suites():
            print(name)
        return 0

    if args.cmd == "estimate":
        cases = load_suite(args.suite, split=args.split)
        est_usd = round(len(cases) * 0.05, 2)
        print(json.dumps({"suite": args.suite, "cases": len(cases), "estimated_cost_usd": est_usd}))
        return 0

    if args.cmd == "run":
        split: SplitName = args.split
        if args.tune:
            HeldOutTracker.assert_tuning_allowed(split)
        cfg = RunConfig(
            suite=args.suite,
            split=split,
            max_cost_usd=args.max_cost_usd,
            repeats=args.repeats,
        )
        asyncio.run(runner.execute_run(run_id=args.run_id, config=cfg))
        _, summary = runner.generate_report(args.run_id)
        print(json.dumps(summary, indent=2))
        return 0

    if args.cmd == "resume":
        manifest_path = runner.run_dir(args.run_id) / "manifest.json"
        from evals.schemas import Manifest

        m = Manifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
        asyncio.run(runner.execute_run(run_id=args.run_id, config=m.config))
        return 0

    if args.cmd == "report":
        md, _ = runner.generate_report(args.run_id)
        print(md)
        return 0

    if args.cmd == "compare":
        print(json.dumps(runner.compare_runs(args.run_a, args.run_b), indent=2))
        return 0

    if args.cmd == "validate-harness":
        gold = Path(args.gold_patch_file).read_text(encoding="utf-8")
        res = validate_harness_on_fixture(Path(args.workspace), gold_patch=gold)
        print(json.dumps(res.__dict__, indent=2))
        return 0 if res.passed else 1

    if args.cmd == "integrity-check":
        rep = lint_prompts_for_contamination(Path(args.prompts_dir))
        print(json.dumps({"ok": rep.ok, "violations": rep.violations}, indent=2))
        return 0 if rep.ok else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
