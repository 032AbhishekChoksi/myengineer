"""Unit tests for Phase 7 Context Engine: symbols, indexing, secrets, repomap, assembler, memory."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import FastAPI

from app.context.assembler import ContextBlock, assemble_context_v2
from app.context.indexer import CodeIndexer
from app.context.memory import add_memory_entry, format_memory_block, list_project_memory
from app.context.repomap import build_repo_map
from app.context.retrieval import RetrievalQuery, retrieve_code
from app.context.store import IndexStore
from app.context.symbols import parse_file_symbols, resolve_references
from app.context.tokenizer import TiktokenCounter
from app.llm.gateway import LLMGateway
from app.llm.providers.fake_provider import FakeProvider
from app.llm.types import ChatMessage, ToolResultMessage
from app.llm.usage import UsageService
from app.sandbox.fake_sandbox import FakeSandbox
from app.services.credential_service import CredentialService
from app.tools.base import ToolContext
from app.tools.context_tools import (
    FindReferencesArgs,
    FindReferencesTool,
    FindSymbolArgs,
    FindSymbolTool,
    OutlineArgs,
    OutlineTool,
    RecallResultArgs,
    RecallResultTool,
    RepoMapArgs,
    RepoMapTool,
    SearchCodeArgs,
    SearchCodeTool,
)


def test_multilanguage_symbol_extraction_and_fallback() -> None:
    py_s, py_r, ok1 = parse_file_symbols(
        "app.py",
        "import os\nclass User:\n    def greet(self):\n        return os.getcwd()\n",
        "python",
    )
    assert ok1 and {s.name for s in py_s} >= {"User", "greet"}
    assert any(r.kind == "import" for r in py_r)

    ts_s, _, ok2 = parse_file_symbols(
        "client.ts",
        "export interface Auth { token: string }\nexport function login(u: string) { return u; }\n",
        "typescript",
    )
    assert ok2 and {s.name for s in ts_s} >= {"Auth", "login"}

    go_s, _, ok3 = parse_file_symbols(
        "main.go", "package main\nfunc Compute(x int) int { return x }\n", "go"
    )
    assert ok3 and any(s.name == "Compute" for s in go_s)

    rs_s, _, ok4 = parse_file_symbols(
        "lib.rs", "pub struct Engine {}\npub fn run_it() {}\n", "rust"
    )
    assert ok4 and {s.name for s in rs_s} >= {"Engine", "run_it"}

    java_s, _, ok5 = parse_file_symbols(
        "Main.java", "public class Main { public void start() {} }\n", "java"
    )
    assert ok5 and {s.name for s in java_s} >= {"Main", "start"}

    # Parse error degrades gracefully
    _, _, ok_bad = parse_file_symbols("broken.py", "def bad(:\n    pass\n", "python")
    assert ok_bad is False

    resolved = resolve_references(py_s, py_r)
    assert len(resolved) == len(py_r)


async def test_incremental_indexing_secret_hygiene_and_privacy(
    app: FastAPI, tmp_path: Path
) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / ".env").write_text("OPENAI_API_KEY=sk-1234567890abcdef1234567890\n", encoding="utf-8")
    (ws / "private.pem").write_text("-----BEGIN RSA PRIVATE KEY-----\nABC\n", encoding="utf-8")
    (ws / "auth.py").write_text(
        'API_KEY = "sk-secretsecretsecretsecret1234"\n'
        "def verify_token(tok: str) -> bool:\n    return len(tok) > 3\n",
        encoding="utf-8",
    )
    (ws / "service.py").write_text(
        "from auth import verify_token\n"
        "def handle_login(t: str) -> bool:\n    return verify_token(t)\n",
        encoding="utf-8",
    )

    store = IndexStore(tmp_path / "idx.db")
    try:
        # 1. Privacy gate: embedding_mode='off' makes zero embed calls
        class _SpyFake(FakeProvider):
            embed_calls = 0

            async def embed(
                self, texts: list[str], *, model: str = "fake-embed"
            ) -> list[list[float]]:
                _SpyFake.embed_calls += 1
                return await super().embed(texts, model=model)

        spy = _SpyFake()
        async with app.state.session_factory() as session:
            gw = LLMGateway(
                settings=app.state.settings,
                registry=app.state.model_registry,
                credentials=CredentialService(
                    session, app.state.settings, app.state.model_registry
                ),
                usage_service=UsageService(session),
                provider_overrides={"fake": spy},
            )
            idx_off = CodeIndexer(store=store, gateway=gw, embedding_mode="off")
            st = await idx_off.index_project(ws)
            assert st.files_done == 2 and spy.embed_calls == 0

            # Secret files and inline secrets never appear
            assert ".env" not in store.list_indexed_paths()
            assert "private.pem" not in store.list_indexed_paths()
            hits = await retrieve_code(
                query=RetrievalQuery(text="sk-secretsecretsecretsecret1234"), store=store
            )
            assert hits == []

            # 2. Local/fake embedding mode works and removes deleted files
            idx_on = CodeIndexer(
                store=store, gateway=gw, embedding_mode="local", embedding_model="fake/fake-embed"
            )
            await idx_on.index_project(ws, force_rebuild=True)
            assert spy.embed_calls >= 1

            (ws / "service.py").unlink()
            await idx_on.index_project(ws)
            assert "service.py" not in store.list_indexed_paths()
            assert store.find_symbols("handle_login") == []

            # 3. Tools + repo map
            rmap1 = build_repo_map(
                workspace_root=ws, store=store, focus_files=["auth.py"], budget_tokens=200
            )
            rmap2 = build_repo_map(
                workspace_root=ws, store=store, focus_files=["auth.py"], budget_tokens=200
            )
            assert rmap1 == rmap2 and TiktokenCounter().count(rmap1) <= 200

            ctx = ToolContext(
                sandbox=FakeSandbox(ws),
                workspace_root=ws,
                task_id=uuid.uuid4(),
                step=1,
                index_store=store,
            )
            assert (
                "verify_token"
                in (await SearchCodeTool().run(SearchCodeArgs(query="verify_token"), ctx)).content
            )
            assert (
                "verify_token"
                in (await FindSymbolTool().run(FindSymbolArgs(name="verify_token"), ctx)).content
            )
            assert (
                "verify_token"
                in (await OutlineTool().run(OutlineArgs(path="auth.py"), ctx)).content
            )
            assert (
                "auth.py" in (await RepoMapTool().run(RepoMapArgs(budget_tokens=300), ctx)).content
            )
            _ = await FindReferencesTool().run(
                FindReferencesArgs(symbol_or_name="verify_token"), ctx
            )
    finally:
        store.close()


async def test_assembler_budget_observation_masking_and_60_step_regression() -> None:
    tok = TiktokenCounter()
    recall_store: dict[str, str] = {}
    blocks = [
        ContextBlock(
            name="system",
            priority=100,
            min_tokens=10,
            max_tokens=200,
            stable=True,
            content="System rules.",
        ),
        ContextBlock(
            name="goal",
            priority=95,
            min_tokens=10,
            max_tokens=200,
            stable=False,
            content="Fix bug",
            role="user",
        ),
        ContextBlock(
            name="extra",
            priority=10,
            min_tokens=0,
            max_tokens=500,
            stable=False,
            content="noise " * 300,
        ),
    ]
    # Build a 60-step scripted message history
    msgs: list[ChatMessage | ToolResultMessage] = []
    for i in range(60):
        msgs.append(ChatMessage(role="assistant", content=f"Step {i} reasoning"))
        msgs.append(
            ToolResultMessage(tool_call_id=f"c{i}", content=("output line\n" * 40) + f"step={i}")
        )

    assembled, report = assemble_context_v2(
        blocks=blocks,
        task_messages=msgs,
        context_window=8000,
        reserve_output_tokens=1000,
        keep_recent_turns=6,
        recall_store=recall_store,
        counter=tok,
    )
    assert report.total_tokens <= report.available_budget
    assert report.masked_tool_results > 0
    assert any("System rules." in m.text_content() for m in assembled)
    assert len(recall_store) > 0

    first_id = next(iter(recall_store))
    ctx = ToolContext(
        sandbox=FakeSandbox(Path(".")),
        workspace_root=Path("."),
        task_id=uuid.uuid4(),
        recall_store=recall_store,
    )
    recalled = await RecallResultTool().run(RecallResultArgs(id=first_id), ctx)
    assert not recalled.is_error and "output line" in recalled.content


async def test_project_memory_v2_secret_redaction_and_trust(app: FastAPI, tmp_path: Path) -> None:
    async with app.state.session_factory() as session:
        from app.db.models import Project

        proj = Project(name="mem-proj", workspace_path=str(tmp_path))
        session.add(proj)
        await session.commit()
        await session.refresh(proj)

        e1 = await add_memory_entry(
            session,
            project_id=proj.id,
            kind="decision",
            text="Use pytest with key sk-1234567890abcdef1234567890",
            provenance={"task_id": "t1"},
            trusted=True,
        )
        e2 = await add_memory_entry(
            session,
            project_id=proj.id,
            kind="convention",
            text="Untrusted web note",
            provenance={"source": "web"},
            trusted=False,
        )
        entries = await list_project_memory(session, proj.id)
        assert len(entries) == 2
        assert "[REDACTED_SECRET]" in e1.text
        trusted_block = format_memory_block(entries, trusted_only=True)
        assert "Untrusted web note" not in trusted_block and e2.text not in trusted_block


def test_assembler_dedup_part_masking_and_repomap_fallback(tmp_path: Path) -> None:
    from app.llm.types import ToolResultPart

    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    fallback_map = build_repo_map(workspace_root=tmp_path, store=None, budget_tokens=200)
    assert "a.py" in fallback_map

    same_file = "\n".join(f"{i:4d} | line {i}" for i in range(1, 35))
    msgs: list[ChatMessage | ToolResultMessage] = [
        ToolResultMessage(tool_call_id="r1", content=same_file),
        ToolResultMessage(tool_call_id="r2", content=same_file),
        ChatMessage(
            role="user",
            content=[ToolResultPart(tool_call_id="r3", content="x " * 200)],
        ),
        ChatMessage(role="assistant", content="latest"),
    ]
    recall: dict[str, str] = {}
    _, report = assemble_context_v2(
        blocks=[ContextBlock(name="system", priority=100, content="sys")],
        task_messages=msgs,
        context_window=6000,
        keep_recent_turns=1,
        recall_store=recall,
    )
    assert report.deduped_files == 1
    assert report.masked_tool_results >= 1
    assert len(recall) >= 1
