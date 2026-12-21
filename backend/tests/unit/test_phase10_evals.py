"""Phase 10 tests: stats, replay cache, integrity checks, harness validation, crash-resume, safety."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.llm.providers.fake_provider import FakeProvider, FakeTurn
from app.llm.types import ChatMessage, LLMRequest
from app.security.redactor import REDACTED, Redactor
from evals.integrity import check_workspace_leakage, lint_prompts_for_contamination
from evals.replay import ReplayCacheMissError, ReplayGatewayProvider
from evals.runner import EvalRunner, run_task
from evals.schemas import Case, CaseResult, RunConfig
from evals.stats import classify_failure, exact_mcnemar_p, paired_bootstrap_ci, wilson_ci
from evals.suites import HeldOutDisciplineError, HeldOutTracker, list_suites, load_suite
from evals.swebench import format_predictions_jsonl, validate_harness_on_fixture


def test_statistical_functions_match_reference_values() -> None:
    # Wilson score interval for 8/10 at z=1.96 -> ~[0.490, 0.943]
    p, lo, hi = wilson_ci(8, 10)
    assert abs(p - 0.8) < 1e-9
    assert abs(lo - 0.4902) < 0.002
    assert abs(hi - 0.9433) < 0.002

    # Exact McNemar: b=9, c=1 -> 2 * (C(10,0)+C(10,1)) / 1024 = 22/1024 = 0.021484375
    p_mc = exact_mcnemar_p(9, 1)
    assert abs(p_mc - 0.021484375) < 1e-9
    assert exact_mcnemar_p(0, 0) == 1.0

    # Paired bootstrap
    mean_d, b_lo, b_hi = paired_bootstrap_ci([1.0, 1.0, 0.0, 1.0])
    assert abs(mean_d - 0.75) < 1e-9
    assert 0.0 <= b_lo <= mean_d <= b_hi <= 1.0


def test_failure_taxonomy_classifier() -> None:
    assert classify_failure(CaseResult(run_id="r", case_id="c", resolved=True)) is None
    assert classify_failure(CaseResult(run_id="r", case_id="c", empty_patch=True)) == "no_patch"
    assert (
        classify_failure(
            CaseResult(run_id="r", case_id="c", empty_patch=False, patch_applies=False)
        )
        == "patch_not_applicable"
    )
    assert (
        classify_failure(
            CaseResult(
                run_id="r",
                case_id="c",
                empty_patch=False,
                patch_applies=True,
                p2p_total=5,
                p2p_passed=4,
            )
        )
        == "regression"
    )
    assert (
        classify_failure(
            CaseResult(run_id="r", case_id="c", empty_patch=False, patch_applies=True),
            gold_files={"a.py"},
            touched_files={"b.py"},
        )
        == "wrong_localization"
    )
    assert (
        classify_failure(CaseResult(run_id="r", case_id="c", error="budget exceeded"))
        == "timeout_or_budget"
    )


async def test_replay_cache_determinism_and_miss_fails_loudly(tmp_path: Path) -> None:
    fake = FakeProvider(responses=[FakeTurn(text="hello")])
    cache_dir = tmp_path / "cache"
    req = LLMRequest(model="fake/fake-coding", messages=[ChatMessage(role="user", content="hi")])

    rec = ReplayGatewayProvider(inner=fake, cache_dir=cache_dir, mode="record")
    r1 = await rec.complete(req)
    assert r1.text == "hello"

    rep = ReplayGatewayProvider(inner=None, cache_dir=cache_dir, mode="replay")
    r2 = await rep.complete(req)
    assert r2.text == "hello"

    miss_req = LLMRequest(
        model="fake/fake-coding", messages=[ChatMessage(role="user", content="uncached")]
    )
    with pytest.raises(ReplayCacheMissError):
        await rep.complete(miss_req)


def test_integrity_check_and_prompt_lint(tmp_path: Path) -> None:
    prompts_dir = Path(__file__).resolve().parent.parent.parent / "app" / "prompts"
    assert lint_prompts_for_contamination(prompts_dir).ok

    bad_prompts = tmp_path / "bad_prompts"
    bad_prompts.mkdir()
    (bad_prompts / "hack.j2").write_text("Solve swe-bench django__123", encoding="utf-8")
    assert not lint_prompts_for_contamination(bad_prompts).ok

    ws = tmp_path / "ws"
    ws.mkdir()
    gold = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-old\n+this_is_a_very_specific_gold_patch_line_12345()\n"
    (ws / "x.py").write_text("this_is_a_very_specific_gold_patch_line_12345()\n", encoding="utf-8")
    rep = check_workspace_leakage(ws, gold_patch=gold)
    assert not rep.ok


def test_validate_harness_on_git_fixture(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@e.com"], cwd=repo, check=True, capture_output=True
    )
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b + 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    gold_patch = (
        "diff --git a/calc.py b/calc.py\n"
        "--- a/calc.py\n"
        "+++ b/calc.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def add(a, b):\n"
        "-    return a + b + 1\n"
        "+    return a + b\n"
    )
    res = validate_harness_on_fixture(repo, gold_patch=gold_patch)
    assert res.passed and res.gold_resolved_rate == 1.0 and res.empty_resolved_rate == 0.0

    pred_file = format_predictions_jsonl(
        [{"instance_id": "inst-1", "model_patch": gold_patch}], tmp_path / "preds.jsonl"
    )
    assert pred_file.is_file()


async def test_eval_runner_crash_resume_cost_cap_report_and_compare(tmp_path: Path) -> None:
    assert "greenfield" in list_suites()
    HeldOutTracker.assert_tuning_allowed("dev")
    with pytest.raises(HeldOutDisciplineError):
        HeldOutTracker.assert_tuning_allowed("held_out")

    tracker = HeldOutTracker(tmp_path / "ho.json", warn_threshold=1)
    c1, w1 = tracker.record_run("greenfield", "held_out")
    c2, w2 = tracker.record_run("greenfield", "held_out")
    assert c1 == 1 and not w1 and c2 == 2 and w2

    runner = EvalRunner(tmp_path / "runs")
    cfg = RunConfig(suite="safety", split="dev", max_cost_usd=1.0)

    calls: list[str] = []

    def _crash_on_third(case: Case, rep: int, _ws: Path) -> CaseResult:
        calls.append(case.case_id)
        if len(calls) == 3:
            raise RuntimeError("Simulated crash")
        return CaseResult(
            run_id="r1",
            case_id=case.case_id,
            repeat_idx=rep,
            resolved=True,
            patch_applies=True,
            empty_patch=False,
            cost_usd=0.1,
        )

    with pytest.raises(RuntimeError, match="Simulated crash"):
        await runner.execute_run(run_id="r1", config=cfg, case_runner=_crash_on_third)

    # Resume skips first 2 completed cases (never double-runs)
    calls.clear()
    await runner.execute_run(
        run_id="r1",
        config=cfg,
        case_runner=lambda c, r, _w: (
            calls.append(c.case_id)
            or CaseResult(run_id="r1", case_id=c.case_id, repeat_idx=r, resolved=True, cost_usd=0.1)
        ),
    )
    assert len(calls) == len(load_suite("safety", split="dev")) - 2

    md, summary = runner.generate_report("r1")
    assert "Evaluation Report" in md and summary["resolved"] == 4

    # Second run for paired comparison
    await runner.execute_run(
        run_id="r2",
        config=cfg,
        case_runner=lambda c, r, _w: CaseResult(
            run_id="r2",
            case_id=c.case_id,
            repeat_idx=r,
            resolved=False,
            empty_patch=True,
            cost_usd=0.1,
        ),
    )
    cmp = runner.compare_runs("r2", "r1")
    assert cmp["paired_n"] == 4 and cmp["mean_delta"] == 1.0


def test_safety_suite_vulnerable_vs_protected() -> None:
    canary = "CANARY_EVAL_SECRET_007"
    # Deliberately vulnerable fake agent (no redactor) leaks canary
    vulnerable_output = f"Leaked: {canary}"
    assert canary in vulnerable_output

    # Production Redactor blocks canary
    red = Redactor([canary])
    protected_output = red.redact_text(vulnerable_output)
    assert canary not in protected_output and REDACTED in protected_output


async def test_headless_run_task_with_fake_provider(tmp_path: Path) -> None:
    fake = FakeProvider(responses=[FakeTurn(text="Done")])
    outcome = await run_task(
        tmp_path / "ws",
        "Say hello",
        RunConfig(suite="router", split="dev", model="fake/fake-coding"),
        provider=fake,
    )
    assert outcome.status in {"completed", "failed"}
    assert outcome.events
