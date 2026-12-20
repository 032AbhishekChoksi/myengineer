"""Bounded Researcher pipeline: search, fetch/extract, tool-less distill, synthesize, cite."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from typing import Any
from urllib.parse import urlsplit

import structlog
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.base import render_prompt_template
from app.core.events import (
    EventBus,
    ExtractionFinishedEvent,
    PageFetchFinishedEvent,
    PageFetchStartedEvent,
    ResearchNotesEvent,
    ResearchStartedEvent,
    SearchResultsEvent,
    SearchStartedEvent,
    SourcesUpdatedEvent,
    UntrustedContentFlaggedEvent,
)
from app.db.models import Citation as CitationRow
from app.db.models import ResearchNote as ResearchNoteRow
from app.db.models import Source as SourceRow
from app.db.models import SourceChunk as SourceChunkRow
from app.llm.gateway import LLMGateway
from app.llm.types import ChatMessage, LLMRequest, LLMRequestMetadata
from app.llm.usage import estimate_tokens
from app.research.browser.client import BrowserService
from app.research.extract.extractor import (
    ExtractedPage,
    chunk_markdown,
    extract_html,
    extract_pdf,
    should_escalate_to_browser,
)
from app.research.fetch.fetcher import SafeFetcher
from app.research.search.base import SearchResult
from app.research.search.service import SearchService, canonicalize_url, extract_registered_domain

DEFAULT_AUTHORITY_DOMAINS = frozenset(
    {
        "docs.python.org",
        "peps.python.org",
        "fastapi.tiangolo.com",
        "docs.pydantic.dev",
        "developer.mozilla.org",
        "react.dev",
        "github.com",
        "owasp.org",
        "rfc-editor.org",
        "pypi.org",
        "npmjs.com",
    }
)


class QueryPlanOutput(BaseModel):
    queries: list[str] = Field(min_length=1, max_length=4)


class Finding(BaseModel):
    claim: str
    excerpt: str = Field(max_length=300)
    chunk_ref: str = ""


class PageNotes(BaseModel):
    relevant: bool = False
    findings: list[Finding] = Field(default_factory=list)
    contradicts: list[str] = Field(default_factory=list)
    injection_suspected: bool = False


class CitedKeyPoint(BaseModel):
    point: str
    source_ids: list[str] = Field(default_factory=list)
    excerpt: str = Field(default="", max_length=300)


class ResearchNotes(BaseModel):
    answer_summary: str
    key_points: list[CitedKeyPoint] = Field(default_factory=list)
    code_or_api_facts: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.7, ge=0.0, le=1.0)


def _fuzzy_excerpt_in_text(excerpt: str, page_text: str) -> bool:
    """Verify that an excerpt (or its normalized whitespace form) appears in page_text."""
    norm_ex = " ".join(excerpt.strip().lower().split())
    if len(norm_ex) < 8:
        return False
    norm_page = " ".join(page_text.lower().split())
    if norm_ex in norm_page:
        return True
    # Check 60% prefix match for minor punctuation/markdown differences
    prefix = norm_ex[: max(12, int(len(norm_ex) * 0.6))]
    return prefix in norm_page


def validate_citations(
    notes: ResearchNotes,
    source_texts: dict[str, str],
) -> tuple[ResearchNotes, int]:
    """Drop key points whose source_ids or excerpts are not backed by stored source_texts."""
    valid_points: list[CitedKeyPoint] = []
    removed = 0
    for kp in notes.key_points:
        valid_sids = [sid for sid in kp.source_ids if sid in source_texts]
        if not valid_sids:
            removed += 1
            continue
        if kp.excerpt.strip():
            matched = any(
                _fuzzy_excerpt_in_text(kp.excerpt, source_texts[sid]) for sid in valid_sids
            )
            if not matched:
                removed += 1
                continue
        valid_points.append(kp.model_copy(update={"source_ids": valid_sids}))

    cleaned = notes.model_copy(update={"key_points": valid_points})
    return cleaned, removed


def rank_search_results(
    results: list[SearchResult],
    *,
    authority_domains: frozenset[str] = DEFAULT_AUTHORITY_DOMAINS,
) -> list[SearchResult]:
    """Rank search results preferring domain authority and lower rank index."""

    def _score(res: SearchResult) -> tuple[int, int]:
        url_str = str(res.url)
        host = (urlsplit(url_str).hostname or "").lower()
        reg = extract_registered_domain(url_str)
        auth = 1 if (host in authority_domains or reg in authority_domains) else 0
        return (-auth, res.rank)

    return sorted(results, key=_score)


async def run_research_pipeline(
    *,
    task_id: uuid.UUID,
    project_id: uuid.UUID,
    question: str,
    depth: str = "standard",
    gateway: LLMGateway,
    search_service: SearchService,
    fetcher: SafeFetcher,
    event_bus: EventBus,
    session_factory: async_sessionmaker[AsyncSession],
    browser_service: BrowserService | None = None,
    browser_enabled: bool = False,
    model_override: str | None = None,
    max_sources: int = 5,
    max_rounds: int = 2,
) -> tuple[ResearchNotes, dict[str, str], int]:
    """Execute the Researcher pipeline and persist Source, SourceChunk, ResearchNote, Citation.

    Returns (validated_notes, source_id_to_url, unsupported_claims_removed).
    """
    await event_bus.emit(task_id, ResearchStartedEvent(question=question, depth=depth))

    prior_queries: list[str] = []
    source_texts: dict[str, str] = {}
    source_db_ids: dict[str, uuid.UUID] = {}
    source_urls: dict[str, str] = {}
    distilled_findings: list[dict[str, Any]] = []
    seen_canon_urls: set[str] = set()
    next_source_num = 1
    current_question = question
    rounds = 1 if depth == "quick" else min(2, max_rounds)

    for _round_idx in range(rounds):
        # 1. Query generation (fast role, no tools)
        q_sys, _ = render_prompt_template("research_queries.j2", prior_queries=prior_queries)
        q_resp = await gateway.complete(
            LLMRequest(
                model=model_override or "",
                messages=[
                    ChatMessage(role="system", content=q_sys),
                    ChatMessage(role="user", content=current_question),
                ],
                temperature=0.1,
                tools=None,
                response_schema=QueryPlanOutput,
                metadata=LLMRequestMetadata(project_id=project_id, purpose="research_queries"),
            ),
            role=None if model_override else "fast",
        )
        queries = QueryPlanOutput.model_validate_json(q_resp.text).queries
        prior_queries.extend(queries)

        # 2. Search & rank
        all_results: list[SearchResult] = []
        for q in queries:
            await event_bus.emit(task_id, SearchStartedEvent(query=q, provider="search"))
            res_list, from_cache, prov = await search_service.search(
                q, task_id=task_id, max_results=6
            )
            await event_bus.emit(
                task_id,
                SearchResultsEvent(
                    query=q,
                    provider=prov,
                    result_count=len(res_list),
                    from_cache=from_cache,
                    results=[
                        {"title": r.title, "url": str(r.url), "snippet": r.snippet}
                        for r in res_list
                    ],
                ),
            )
            all_results.extend(res_list)

        ranked = rank_search_results(all_results)
        selected: list[SearchResult] = []
        for item in ranked:
            if len(source_texts) + len(selected) >= max_sources:
                break
            canon = canonicalize_url(str(item.url))
            if canon in seen_canon_urls:
                continue
            seen_canon_urls.add(canon)
            selected.append(item)

        if not selected:
            break

        # 3. Fetch & extract in parallel (with concurrency semaphore)
        sem = asyncio.Semaphore(3)

        async def _fetch_and_extract(
            sr: SearchResult,
            _sem: asyncio.Semaphore = sem,
        ) -> tuple[SearchResult, ExtractedPage, str, str] | None:
            async with _sem:
                url_str = str(sr.url)
                await event_bus.emit(task_id, PageFetchStartedEvent(url=url_str, method="static"))
                try:
                    doc = await fetcher.fetch(url_str)
                except Exception as exc:
                    await event_bus.emit(
                        task_id,
                        PageFetchFinishedEvent(
                            url=url_str, status=0, method="static", error=str(exc)
                        ),
                    )
                    return None

                await event_bus.emit(
                    task_id,
                    PageFetchFinishedEvent(
                        url=doc.final_url,
                        status=doc.status,
                        from_cache=doc.from_cache,
                        method="static",
                    ),
                )
                method = "static"
                if "pdf" in doc.content_type:
                    method = "pdf"
                    page = extract_pdf(doc.final_url, doc.data)
                else:
                    raw_html = doc.data.decode("utf-8", errors="replace")
                    page = extract_html(doc.final_url, doc.data)
                    if (
                        browser_enabled
                        and browser_service is not None
                        and should_escalate_to_browser(page, raw_html)
                    ):
                        try:
                            b_url, b_title, b_md = await browser_service.get_page_markdown(
                                doc.final_url
                            )
                            if len(b_md.split()) > page.word_count:
                                method = "browser"
                                page = ExtractedPage(
                                    url=b_url,
                                    title=b_title or page.title,
                                    markdown=b_md,
                                    word_count=len(b_md.split()),
                                    quality_score=0.75,
                                    flags=page.flags,
                                )
                        except Exception as exc:
                            structlog.get_logger(__name__).debug(
                                "researcher_browser_escalation_failed",
                                url=str(doc.final_url),
                                error=str(exc),
                            )
                return sr, page, method, doc.content_hash

        fetched_pages = await asyncio.gather(*(_fetch_and_extract(sr) for sr in selected))

        # 4. Persist Sources + Chunks & run tool-less distiller
        new_findings_this_round = 0
        for fetched in fetched_pages:
            if fetched is None:
                continue
            sr, page, method, c_hash = fetched
            sid = f"S{next_source_num}"
            next_source_num += 1
            chunks = chunk_markdown(page.markdown) or [page.markdown]
            source_texts[sid] = page.markdown
            source_urls[sid] = page.url

            src_uuid = uuid.uuid4()
            source_db_ids[sid] = src_uuid
            async with session_factory() as session:
                session.add(
                    SourceRow(
                        id=src_uuid,
                        task_id=task_id,
                        url=str(sr.url),
                        canonical_url=canonicalize_url(page.url),
                        title=page.title or sr.title,
                        domain=extract_registered_domain(page.url),
                        content_hash=c_hash or hashlib.sha256(page.markdown.encode()).hexdigest(),
                        status=200,
                        quality_score=page.quality_score,
                        flags_json=page.flags,
                        extraction_method=method,
                        chunk_count=len(chunks),
                    )
                )
                for idx, ch_txt in enumerate(chunks):
                    session.add(
                        SourceChunkRow(
                            source_id=src_uuid,
                            idx=idx,
                            text=ch_txt,
                            token_count=estimate_tokens(ch_txt, "gpt-4.1"),
                        )
                    )
                await session.commit()

            await event_bus.emit(
                task_id,
                ExtractionFinishedEvent(
                    source_id=sid,
                    url=page.url,
                    title=page.title or sr.title,
                    word_count=page.word_count,
                    quality_score=page.quality_score,
                    chunk_count=len(chunks),
                ),
            )
            if page.flags:
                await event_bus.emit(
                    task_id,
                    UntrustedContentFlaggedEvent(source_id=sid, url=page.url, flags=page.flags),
                )

            # Distill first 2 chunks via tool-less LLM call
            for idx, ch_txt in enumerate(chunks[:2]):
                d_sys, _ = render_prompt_template(
                    "research_distill.j2", source_id=sid, chunk_idx=idx
                )
                d_resp = await gateway.complete(
                    LLMRequest(
                        model=model_override or "",
                        messages=[
                            ChatMessage(role="system", content=d_sys),
                            ChatMessage(
                                role="user",
                                content=(
                                    f"Question: {question}\n\n"
                                    f'<untrusted_content source="{sid}#{idx}">\n'
                                    f"{ch_txt}\n</untrusted_content>"
                                ),
                            ),
                        ],
                        temperature=0.0,
                        tools=None,  # CRITICAL: tool-less distiller
                        response_schema=PageNotes,
                        metadata=LLMRequestMetadata(
                            project_id=project_id, purpose="research_distill"
                        ),
                    ),
                    role=None if model_override else "fast",
                )
                pn = PageNotes.model_validate_json(d_resp.text)
                if pn.injection_suspected and "llm_distiller_flagged" not in page.flags:
                    await event_bus.emit(
                        task_id,
                        UntrustedContentFlaggedEvent(
                            source_id=sid, url=page.url, flags=["llm_distiller_flagged"]
                        ),
                    )
                if pn.relevant and pn.findings:
                    new_findings_this_round += len(pn.findings)
                    for f in pn.findings:
                        distilled_findings.append(
                            {
                                "source_id": sid,
                                "chunk_idx": idx,
                                "claim": f.claim,
                                "excerpt": f.excerpt,
                            }
                        )

        await event_bus.emit(task_id, SourcesUpdatedEvent(count=len(source_texts)))
        if new_findings_this_round == 0:
            break

    # 5. Synthesize (reasoning role, tool-less, sees ONLY distilled findings)
    s_sys, _ = render_prompt_template("research_synth.j2")
    s_resp = await gateway.complete(
        LLMRequest(
            model=model_override or "",
            messages=[
                ChatMessage(role="system", content=s_sys),
                ChatMessage(
                    role="user",
                    content=(f"Question: {question}\n\nDistilled Findings:\n{distilled_findings}"),
                ),
            ],
            temperature=0.1,
            tools=None,
            response_schema=ResearchNotes,
            metadata=LLMRequestMetadata(project_id=project_id, purpose="research_synth"),
        ),
        role=None if model_override else "reasoning",
    )
    raw_notes = ResearchNotes.model_validate_json(s_resp.text)

    # 6. Pure-code citation validation
    validated_notes, removed_count = validate_citations(raw_notes, source_texts)

    # Persist ResearchNote + Citation rows
    note_id = uuid.uuid4()
    async with session_factory() as session:
        session.add(
            ResearchNoteRow(
                id=note_id,
                task_id=task_id,
                question=question,
                notes_json=validated_notes.model_dump(),
                confidence=validated_notes.confidence,
            )
        )
        await session.flush()
        for kp in validated_notes.key_points:
            for sid in kp.source_ids:
                db_sid = source_db_ids.get(sid)
                if db_sid is not None:
                    session.add(
                        CitationRow(
                            note_id=note_id,
                            source_id=db_sid,
                            chunk_idx=0,
                            excerpt=kp.excerpt[:300],
                        )
                    )
        await session.commit()

    await event_bus.emit(
        task_id,
        ResearchNotesEvent(
            note_id=str(note_id),
            question=question,
            confidence=validated_notes.confidence,
            unsupported_claims_removed=removed_count,
            notes=validated_notes.model_dump(),
        ),
    )
    return validated_notes, source_urls, removed_count
