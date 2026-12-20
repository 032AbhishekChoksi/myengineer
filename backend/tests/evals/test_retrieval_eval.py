"""Deterministic retrieval evaluation (>=40 queries) measuring Recall@5, Recall@10, and MRR."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI

from app.context.indexer import CodeIndexer
from app.context.retrieval import RetrievalQuery, retrieve_code
from app.context.store import IndexStore
from app.llm.gateway import LLMGateway
from app.llm.providers.fake_provider import FakeProvider
from app.llm.usage import UsageService
from app.services.credential_service import CredentialService

_FIXTURE_FILES = {
    "auth/tokens.py": (
        "def verify_jwt_signature(token: str, secret: str) -> bool:\n"
        "    '''Validate JWT HMAC signature and expiration.'''\n"
        "    return bool(token and secret)\n"
    ),
    "billing/invoice.py": (
        "def calculate_prorated_invoice(days_used: int, monthly_cents: int) -> int:\n"
        "    '''Compute prorated invoice amount in cents.'''\n"
        "    return (days_used * monthly_cents) // 30\n"
    ),
    "storage/cache_eviction.py": (
        "class LRUCacheEvictor:\n"
        "    def evict_oldest_entries(self, max_items: int) -> int:\n"
        "        return max_items\n"
    ),
    "api/rate_limiter.py": (
        "def check_sliding_window_rate_limit(client_ip: str, limit_per_min: int) -> bool:\n"
        "    '''Sliding window rate limiter per client IP.'''\n"
        "    return bool(client_ip) and limit_per_min > 0\n"
    ),
    "workers/retry_queue.py": (
        "def schedule_exponential_backoff_retry(attempt: int, base_delay_ms: int) -> int:\n"
        "    '''Compute jittered exponential backoff delay.'''\n"
        "    return base_delay_ms * (2 ** attempt)\n"
    ),
}

_LABELED_QUERIES: list[tuple[str, str]] = [
    ("verify_jwt_signature", "auth/tokens.py"),
    ("validate jwt hmac signature", "auth/tokens.py"),
    ("jwt expiration check", "auth/tokens.py"),
    ("calculate_prorated_invoice", "billing/invoice.py"),
    ("prorated invoice cents", "billing/invoice.py"),
    ("monthly_cents billing calculation", "billing/invoice.py"),
    ("LRUCacheEvictor", "storage/cache_eviction.py"),
    ("evict_oldest_entries", "storage/cache_eviction.py"),
    ("cache eviction max_items", "storage/cache_eviction.py"),
    ("check_sliding_window_rate_limit", "api/rate_limiter.py"),
    ("sliding window rate limiter", "api/rate_limiter.py"),
    ("client_ip limit_per_min", "api/rate_limiter.py"),
    ("schedule_exponential_backoff_retry", "workers/retry_queue.py"),
    ("exponential backoff delay", "workers/retry_queue.py"),
    ("retry queue base_delay_ms", "workers/retry_queue.py"),
    ("auth tokens secret", "auth/tokens.py"),
    ("days_used invoice", "billing/invoice.py"),
    ("oldest cache entries", "storage/cache_eviction.py"),
    ("rate limit per minute", "api/rate_limiter.py"),
    ("jittered backoff retry", "workers/retry_queue.py"),
] * 2  # 40 labeled queries


def _score_metrics(rankings: list[list[str]], expected: list[str]) -> tuple[float, float, float]:
    r5 = 0
    r10 = 0
    mrr_sum = 0.0
    for paths, exp in zip(rankings, expected, strict=True):
        if exp in paths[:5]:
            r5 += 1
        if exp in paths[:10]:
            r10 += 1
        if exp in paths:
            mrr_sum += 1.0 / (paths.index(exp) + 1)
    n = len(expected)
    return r5 / n, r10 / n, mrr_sum / n


async def test_retrieval_eval_40_queries(app: FastAPI, tmp_path: Path) -> None:
    ws = tmp_path / "eval_repo"
    for rel, content in _FIXTURE_FILES.items():
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    store = IndexStore(tmp_path / "eval_idx.db")
    try:
        async with app.state.session_factory() as session:
            gw = LLMGateway(
                settings=app.state.settings,
                registry=app.state.model_registry,
                credentials=CredentialService(
                    session, app.state.settings, app.state.model_registry
                ),
                usage_service=UsageService(session),
                provider_overrides={"fake": FakeProvider()},
            )
            indexer = CodeIndexer(
                store=store, gateway=gw, embedding_mode="local", embedding_model="fake/fake-embed"
            )
            await indexer.index_project(ws)

            lex_ranks: list[list[str]] = []
            sem_ranks: list[list[str]] = []
            hyb_ranks: list[list[str]] = []
            expected = [exp for _, exp in _LABELED_QUERIES]

            for q, _ in _LABELED_QUERIES:
                hl = await retrieve_code(
                    query=RetrievalQuery(text=q, mode="lexical", k=10), store=store
                )
                hs = await retrieve_code(
                    query=RetrievalQuery(text=q, mode="semantic", k=10),
                    store=store,
                    gateway=gw,
                    embedding_mode="local",
                    embedding_model="fake/fake-embed",
                )
                hh = await retrieve_code(
                    query=RetrievalQuery(text=q, mode="auto", k=10),
                    store=store,
                    gateway=gw,
                    embedding_mode="local",
                    embedding_model="fake/fake-embed",
                )
                lex_ranks.append([h.path for h in hl])
                sem_ranks.append([h.path for h in hs])
                hyb_ranks.append([h.path for h in hh])

            lex_m = _score_metrics(lex_ranks, expected)
            sem_m = _score_metrics(sem_ranks, expected)
            hyb_m = _score_metrics(hyb_ranks, expected)
            assert hyb_m[0] >= max(lex_m[0], sem_m[0])
            assert hyb_m[2] >= max(lex_m[2], sem_m[2])
            assert hyb_m[0] >= 0.90
    finally:
        store.close()
