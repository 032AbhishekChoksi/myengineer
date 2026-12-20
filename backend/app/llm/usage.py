"""Token estimation, cost calculation, and LLMUsage persistence."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime
from typing import Any

import tiktoken
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.db.models import LLMUsage, utcnow
from app.llm.types import ModelInfo


def estimate_tokens(text: str, model: str = "gpt-4o") -> int:
    """Estimate token count using tiktoken with a deterministic fallback."""
    if not text:
        return 0
    try:
        try:
            enc = tiktoken.encoding_for_model(model)
        except KeyError:
            enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except Exception:
        return max(1, len(text) // 4)


def calculate_cost_usd(
    input_tokens: int,
    output_tokens: int,
    model_info: ModelInfo | None,
) -> float:
    """Compute USD cost from token counts and per-1M-token catalog rates."""
    if model_info is None:
        return 0.0
    in_cost = (max(0, input_tokens) / 1_000_000.0) * model_info.input_cost_per_1m
    out_cost = (max(0, output_tokens) / 1_000_000.0) * model_info.output_cost_per_1m
    return round(in_cost + out_cost, 8)


class UsageService:
    """Service for recording and querying LLM usage rows."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(
        self,
        *,
        project_id: uuid.UUID | None,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        latency_ms: int,
        status: str,
        estimated: bool = False,
        error_code: str | None = None,
    ) -> LLMUsage:
        """Persist an LLMUsage row."""
        row = LLMUsage(
            project_id=project_id,
            provider=provider,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            status=status,
            estimated=estimated,
            error_code=error_code,
            created_at=utcnow(),
        )
        self._session.add(row)
        await self._session.commit()
        await self._session.refresh(row)
        return row

    async def summarize(
        self,
        *,
        project_id: uuid.UUID | None = None,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
    ) -> dict[str, object]:
        """Return aggregated token counts, cost, and breakdown by model and day."""
        stmt = select(LLMUsage)
        if project_id is not None:
            stmt = stmt.where(LLMUsage.project_id == project_id)
        if from_dt is not None:
            stmt = stmt.where(LLMUsage.created_at >= from_dt)
        if to_dt is not None:
            stmt = stmt.where(LLMUsage.created_at <= to_dt)

        result = await self._session.execute(stmt)
        rows = list(result.scalars().all())

        total_input = 0
        total_output = 0
        total_cost = 0.0
        grouped: dict[tuple[str, str, str], dict[str, Any]] = defaultdict(
            lambda: {
                "date": "",
                "provider": "",
                "model": "",
                "calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cost_usd": 0.0,
            }
        )

        for row in rows:
            total_input += row.input_tokens
            total_output += row.output_tokens
            total_cost += row.cost_usd
            day = row.created_at.date().isoformat()
            key = (day, row.provider, row.model)
            bucket = grouped[key]
            bucket["date"] = day
            bucket["provider"] = row.provider
            bucket["model"] = row.model
            bucket["calls"] = int(bucket["calls"]) + 1
            bucket["input_tokens"] = int(bucket["input_tokens"]) + row.input_tokens
            bucket["output_tokens"] = int(bucket["output_tokens"]) + row.output_tokens
            bucket["cost_usd"] = round(float(bucket["cost_usd"]) + row.cost_usd, 8)

        breakdown = sorted(
            grouped.values(),
            key=lambda item: (str(item["date"]), str(item["model"])),
            reverse=True,
        )
        return {
            "total_calls": len(rows),
            "total_input_tokens": total_input,
            "total_output_tokens": total_output,
            "total_cost_usd": round(total_cost, 8),
            "breakdown": breakdown,
        }
