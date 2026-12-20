"""Unit tests for context assembly, budgets, and git snapshots."""

from __future__ import annotations

from pathlib import Path

from app.core.budget import BudgetTracker, TaskBudgets
from app.core.context import assemble_context, build_compact_tree, render_system_prompt
from app.core.snapshots import commit_step_snapshot, ensure_git_repo, rollback_to_step
from app.llm.types import ChatMessage, ToolResultMessage


def test_render_system_prompt_contains_untrusted_data_rule() -> None:
    prompt = render_system_prompt()
    assert "untrusted data" in prompt.lower()
    assert "/workspace" in prompt


def test_context_assembly_enforces_token_budget(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "main.py").write_text("print(1)\n", encoding="utf-8")
    tree = build_compact_tree(ws)

    history = [ChatMessage(role="user", content="old message " * 100) for _ in range(15)]
    huge_tool_out = "LOG LINE\n" * 4000
    task_msgs: list[ChatMessage | ToolResultMessage] = [
        ToolResultMessage(tool_call_id="c1", content=huge_tool_out),
        ChatMessage(role="assistant", content="Recent step A"),
        ToolResultMessage(tool_call_id="c2", content="Recent result B"),
    ]

    assembled = assemble_context(
        system_prompt="SYS",
        goal="Build primes",
        workspace_tree=tree,
        history_messages=history,
        task_messages=task_msgs,
        context_window=3000,
        model="gpt-4.1",
        reserve_output_tokens=1976,
        keep_recent_messages=2,
        max_tool_result_chars=500,
    )
    # System prompt and goal must always be present
    assert assembled[0].role == "system"
    assert any("Goal: Build primes" in m.text_content() for m in assembled)
    # Recent messages kept
    assert any("Recent step A" in m.text_content() for m in assembled)
    assert any("Recent result B" in m.text_content() for m in assembled)
    # History dropped to fit budget
    assert len(assembled) < 2 + len(history) + len(task_msgs)


def test_budget_tracker_limits() -> None:
    tracker = BudgetTracker(
        TaskBudgets(max_steps=5, max_tokens=100, max_cost_usd=0.5, max_consecutive_errors=2)
    )
    tracker.steps = 4
    warn = tracker.check()
    assert not warn.exceeded
    assert warn.warning is not None

    tracker.steps = 5
    assert tracker.check().exceeded

    t2 = BudgetTracker(TaskBudgets(max_steps=10, max_tokens=50))
    t2.record_usage(30, 25, 0.0)
    assert t2.check().exceeded

    t3 = BudgetTracker(TaskBudgets(max_steps=10, max_cost_usd=0.01))
    t3.record_usage(10, 10, 0.02)
    assert t3.check().exceeded

    t4 = BudgetTracker(TaskBudgets(max_steps=10, max_consecutive_errors=2))
    t4.consecutive_errors = 2
    assert t4.check().exceeded


async def test_git_snapshots_and_rollback(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    await ensure_git_repo(ws)

    (ws / "a.txt").write_text("v1\n", encoding="utf-8")
    sha1 = await commit_step_snapshot(ws, 1, "write a.txt")
    assert sha1 is not None

    (ws / "a.txt").write_text("v2\n", encoding="utf-8")
    sha2 = await commit_step_snapshot(ws, 2, "edit a.txt")
    assert sha2 is not None and sha2 != sha1

    rolled = await rollback_to_step(ws, 1)
    assert rolled == sha1
    assert (ws / "a.txt").read_text(encoding="utf-8") == "v1\n"
