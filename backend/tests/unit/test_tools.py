"""Unit tests for ToolRegistry and all built-in tools."""

from __future__ import annotations

import uuid
from pathlib import Path

from app.sandbox.fake_sandbox import FakeSandbox
from app.tools.base import FileChangeRecord, ToolContext
from app.tools.builtin import (
    DeletePathArgs,
    DeletePathTool,
    EditFileArgs,
    EditFileTool,
    FinishArgs,
    FinishTool,
    GrepArgs,
    GrepTool,
    ListDirArgs,
    ListDirTool,
    ReadFileArgs,
    ReadFileTool,
    RunCommandArgs,
    RunCommandTool,
    WriteFileArgs,
    WriteFileTool,
)
from app.tools.registry import create_default_registry


def _make_ctx(ws: Path, changes: list[FileChangeRecord] | None = None) -> ToolContext:
    sb = FakeSandbox(ws)

    async def _record(rec: FileChangeRecord) -> None:
        if changes is not None:
            changes.append(rec)

    return ToolContext(
        sandbox=sb,
        workspace_root=ws,
        task_id=uuid.uuid4(),
        step=1,
        on_file_change=_record,
    )


def test_tool_registry_allowlist_and_specs() -> None:
    reg = create_default_registry()
    all_specs = reg.to_specs()
    assert len(all_specs) == 28
    filtered = reg.to_specs(allowlist=["read_file", "finish"])
    assert [s.name for s in filtered] == ["read_file", "finish"]


async def test_list_dir_and_read_file(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / ".git").mkdir(parents=True)
    (ws / ".git" / "config").write_text("x", encoding="utf-8")
    (ws / "src").mkdir()
    (ws / "src" / "main.py").write_text("line1\nline2\nline3\n", encoding="utf-8")
    (ws / "bin.dat").write_bytes(b"\x00\x01\x02\x03")

    ctx = _make_ctx(ws)
    res_dir = await ListDirTool().run(ListDirArgs(path=".", depth=2), ctx)
    assert not res_dir.is_error
    assert ".git" not in res_dir.content
    assert "src/" in res_dir.content
    assert "main.py" in res_dir.content

    res_read = await ReadFileTool().run(
        ReadFileArgs(path="src/main.py", start_line=2, end_line=3), ctx
    )
    assert not res_read.is_error
    assert "2: line2" in res_read.content
    assert "3: line3" in res_read.content

    res_bin = await ReadFileTool().run(ReadFileArgs(path="bin.dat"), ctx)
    assert res_bin.is_error
    assert "binary" in res_bin.content.lower()


async def test_write_and_edit_file_ambiguity_and_not_found(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    changes: list[FileChangeRecord] = []
    ctx = _make_ctx(ws, changes)

    # Create
    w_res = await WriteFileTool().run(
        WriteFileArgs(path="app/hello.py", content="x = 1\ny = 1\n"), ctx
    )
    assert not w_res.is_error
    assert changes[-1].kind == "create"

    # Refuse overwrite without overwrite=True
    w_dup = await WriteFileTool().run(WriteFileArgs(path="app/hello.py", content="z = 2\n"), ctx)
    assert w_dup.is_error
    assert "overwrite=true" in w_dup.content

    # Ambiguous edit fails with count and no partial write
    e_amb = await EditFileTool().run(
        EditFileArgs(path="app/hello.py", old_str="= 1", new_str="= 2"), ctx
    )
    assert e_amb.is_error
    assert "2 times" in e_amb.content
    assert (ws / "app" / "hello.py").read_text(encoding="utf-8") == "x = 1\ny = 1\n"

    # Missing old_str fails
    e_miss = await EditFileTool().run(
        EditFileArgs(path="app/hello.py", old_str="not_here", new_str="z"), ctx
    )
    assert e_miss.is_error

    # Exact edit succeeds
    e_ok = await EditFileTool().run(
        EditFileArgs(path="app/hello.py", old_str="x = 1", new_str="x = 42"), ctx
    )
    assert not e_ok.is_error
    assert (ws / "app" / "hello.py").read_text(encoding="utf-8") == "x = 42\ny = 1\n"
    assert changes[-1].kind == "modify"
    assert "-x = 1" in changes[-1].diff_text
    assert "+x = 42" in changes[-1].diff_text


async def test_grep_delete_run_command_and_finish(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "foo.py").write_text("def target_fn():\n    return 1\n", encoding="utf-8")
    changes: list[FileChangeRecord] = []
    ctx = _make_ctx(ws, changes)

    g_res = await GrepTool().run(GrepArgs(pattern="target_fn", path=".", glob="*.py"), ctx)
    assert not g_res.is_error
    assert "foo.py" in g_res.content

    c_res = await RunCommandTool().run(RunCommandArgs(command="echo ok_cmd", timeout_s=10), ctx)
    assert not c_res.is_error
    assert "ok_cmd" in c_res.content

    d_res = await DeletePathTool().run(DeletePathArgs(path="foo.py"), ctx)
    assert not d_res.is_error
    assert not (ws / "foo.py").exists()
    assert changes[-1].kind == "delete"

    f_res = await FinishTool().run(FinishArgs(summary="All done"), ctx)
    assert not f_res.is_error
    assert f_res.content == "All done"
