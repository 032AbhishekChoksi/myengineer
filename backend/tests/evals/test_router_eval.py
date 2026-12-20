"""Opt-in Router evaluation suite (>= 60 labeled prompts, skipped by default)."""

from __future__ import annotations

import os
import uuid
from collections import Counter
from pathlib import Path

import pytest

from app.agents.base import TaskContext
from app.agents.router import RouterAgent
from app.config import Settings
from app.core.events import EventBus
from app.db.session import create_engine_from_settings, create_session_factory
from app.llm.gateway import LLMGateway
from app.llm.registry import ModelRegistry
from app.llm.usage import UsageService
from app.services.credential_service import CredentialService

EVAL_DATASET: list[tuple[str, str]] = [
    # build (10)
    ("Create a FastAPI service with a /health endpoint", "build"),
    ("Build a Python CLI tool that converts CSV to JSON", "build"),
    ("Write a React todo app from scratch", "build"),
    ("Scaffold a new Flask microservice with pytest tests", "build"),
    ("Create a script that prints the first 20 primes", "build"),
    ("Generate a TypeScript library for date formatting", "build"),
    ("Build a simple REST API for a bookstore", "build"),
    ("Create a Dockerfile and docker-compose setup for Redis", "build"),
    ("Write a Python web scraper for RSS feeds", "build"),
    ("Initialize a new Go HTTP server project", "build"),
    # add_feature (10)
    ("Add JWT authentication to the existing user routes", "add_feature"),
    ("Now add pagination to GET /api/items", "add_feature"),
    ("Extend the CLI to support --output-format yaml", "add_feature"),
    ("Add dark mode toggle to the settings page", "add_feature"),
    ("Implement rate limiting middleware on all API endpoints", "add_feature"),
    ("Add a CSV export button to the reports table", "add_feature"),
    ("Support SQLite WAL mode in session.py", "add_feature"),
    ("Add unit tests for the new billing calculator", "add_feature"),
    ("Integrate structured logging into the worker", "add_feature"),
    ("Add a /metrics Prometheus endpoint", "add_feature"),
    # fix_bug (10)
    ("Fix the TypeError in user_service.py line 42", "fix_bug"),
    ("The login endpoint returns 500 when email is uppercase", "fix_bug"),
    ("Debug why test_checkout fails with KeyError", "fix_bug"),
    ("Fix the memory leak in the WebSocket broadcast loop", "fix_bug"),
    ("Resolve the circular import between models.py and schemas.py", "fix_bug"),
    ("The build fails with TS2322 in Sidebar.tsx, fix it", "fix_bug"),
    ("Patch the off-by-one error in pagination", "fix_bug"),
    ("Fix CORS preflight 405 error on PUT requests", "fix_bug"),
    ("Why is the database session not closing? Fix it", "fix_bug"),
    ("Fix the race condition in cache invalidation", "fix_bug"),
    # run_or_test (8)
    ("Run pytest and show me the results", "run_or_test"),
    ("Execute the linter and typechecker", "run_or_test"),
    ("Run npm run build in frontend/", "run_or_test"),
    ("Test the health endpoint with pytest", "run_or_test"),
    ("Run the existing primes.py script", "run_or_test"),
    ("Execute make test", "run_or_test"),
    ("Check if mypy --strict passes", "run_or_test"),
    ("Run the database migrations", "run_or_test"),
    # explain (8)
    ("Explain how authentication works in this repo", "explain"),
    ("Where is the database engine configured?", "explain"),
    ("Summarize what app/llm/gateway.py does", "explain"),
    ("How are API errors formatted?", "explain"),
    ("Which files handle WebSocket connections?", "explain"),
    ("Walk me through the ProjectService delete flow", "explain"),
    ("What dependencies does the frontend use?", "explain"),
    ("Explain the retry policy in retry.py", "explain"),
    # research (8)
    ("Research the latest Playwright Python async API docs", "research"),
    ("Look up Brave Search API rate limits and headers", "research"),
    ("Find best practices for SQLite WAL concurrency in Python", "research"),
    ("Compare trafilatura and readability-lxml for HTML extraction", "research"),
    ("What is the latest stable version of FastAPI?", "research"),
    ("Search for OWASP SSRF prevention cheat sheet guidelines", "research"),
    ("Check Anthropic tool_use schema requirements online", "research"),
    ("Look up how react-markdown sanitizes links", "research"),
    # chat / ambiguous (8)
    ("hello!", "chat"),
    ("thanks for the help", "chat"),
    ("What can you help me with?", "chat"),
    ("good morning", "chat"),
    ("fix it", "fix_bug"),
    ("do the thing we discussed", "chat"),
    ("ok", "chat"),
    ("hey there", "chat"),
]


@pytest.mark.skipif(
    os.getenv("RUN_ROUTER_EVAL") != "1",
    reason="Opt-in router evaluation (run via `make eval-router`)",
)
async def test_router_eval_accuracy(tmp_path: Path) -> None:
    assert len(EVAL_DATASET) >= 60
    settings = Settings(data_dir=tmp_path / "data")
    engine = create_engine_from_settings(settings)
    session_factory = create_session_factory(engine)
    registry = ModelRegistry()
    bus = EventBus(session_factory, coalesce_ms=0)
    router = RouterAgent()

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "app.py").write_text("print('existing')\n", encoding="utf-8")

    correct = 0
    confusion: Counter[tuple[str, str]] = Counter()

    async with session_factory() as session:
        gw = LLMGateway(
            settings=settings,
            registry=registry,
            credentials=CredentialService(session, settings, registry),
            usage_service=UsageService(session),
        )
        for prompt, expected in EVAL_DATASET:
            ctx = TaskContext(
                task_id=uuid.uuid4(),
                project_id=uuid.uuid4(),
                goal=prompt,
                workspace_root=ws,
                gateway=gw,
                event_bus=bus,
            )
            res = await router.route(ctx)
            pred = res.output.intent
            confusion[(expected, pred)] += 1
            if pred == expected:
                correct += 1

    await engine.dispose()
    accuracy = correct / len(EVAL_DATASET)
    print(f"\nRouter Eval Accuracy: {correct}/{len(EVAL_DATASET)} ({accuracy:.1%})")
    print("Confusion Matrix (expected -> predicted: count):", dict(confusion))
    assert accuracy >= 0.75
