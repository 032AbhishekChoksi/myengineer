"""HTML and PDF extraction, Markdown conversion, quality scoring, and heading chunking."""

from __future__ import annotations

import io
import re
from typing import Literal

import trafilatura
from bs4 import BeautifulSoup, Comment
from markdownify import markdownify as md_convert
from pydantic import BaseModel, Field
from pypdf import PdfReader

from app.llm.usage import estimate_tokens
from app.research.extract.scanner import scan_untrusted_content, strip_invisible_chars

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)
_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")
_JS_REQUIRED_RE = re.compile(
    r"(?:enable\s+javascript|please\s+turn\s+on\s+javascript|javascript\s+is\s+required)",
    re.IGNORECASE,
)


class ExtractedPage(BaseModel):
    """Normalized extracted document returned by HTML/PDF extractors."""

    url: str
    title: str = ""
    byline: str | None = None
    published_at: str | None = None
    markdown: str = ""
    headings: list[str] = Field(default_factory=list)
    word_count: int = 0
    links: list[str] = Field(default_factory=list)
    quality_score: float = 0.0
    flags: list[str] = Field(default_factory=list)
    no_extractable_text: bool = False


def _sanitize_html_soup(raw_html: str) -> tuple[BeautifulSoup, str]:
    soup = BeautifulSoup(raw_html, "lxml")
    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    for tag in soup(["script", "style", "iframe", "noscript", "svg", "canvas"]):
        tag.decompose()
    for comment in soup.find_all(string=lambda t: isinstance(t, Comment)):
        comment.extract()
    # Drop hidden elements
    for el in soup.find_all(style=True):
        style = str(el.get("style", "")).lower().replace(" ", "")
        if "display:none" in style or "visibility:hidden" in style or "font-size:0" in style:
            el.decompose()
    return soup, title


def _compute_quality_score(markdown: str, raw_html_len: int) -> float:
    words = len(markdown.split())
    if words == 0:
        return 0.0
    length_score = min(1.0, words / 250.0)
    ratio = len(markdown) / max(1, raw_html_len)
    ratio_score = min(1.0, ratio * 4.0)
    link_chars = sum(len(m.group(0)) for m in _LINK_RE.finditer(markdown))
    link_density = link_chars / max(1, len(markdown))
    penalty = 0.4 if link_density > 0.65 else 0.0
    return round(max(0.0, min(1.0, 0.6 * length_score + 0.4 * ratio_score - penalty)), 3)


def _normalize_markdown(text: str) -> str:
    cleaned = strip_invisible_chars(text)
    cleaned = _MULTI_BLANK_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def extract_html(
    url: str,
    raw_bytes: bytes,
    *,
    engine: Literal["trafilatura", "bs4_markdownify"] = "bs4_markdownify",
) -> ExtractedPage:
    """Sanitize HTML, extract main content to Markdown, and scan for injection patterns."""
    raw_html = raw_bytes.decode("utf-8", errors="replace")
    flags = scan_untrusted_content(raw_html)
    soup, title = _sanitize_html_soup(raw_html)

    # Remove boilerplate nav/header/footer/aside for main-content extraction
    main_soup = BeautifulSoup(str(soup), "lxml")
    for bp in main_soup(["nav", "header", "footer", "aside"]):
        bp.decompose()

    markdown = ""
    byline: str | None = None
    published_at: str | None = None

    if engine == "trafilatura":
        extracted_md = trafilatura.extract(
            str(soup),
            output_format="markdown",
            include_links=True,
            include_tables=True,
            include_formatting=True,
        )
        meta = trafilatura.extract_metadata(raw_html)
        if meta is not None:
            title = meta.title or title
            byline = meta.author
            published_at = meta.date
        if extracted_md:
            markdown = extracted_md

    if not markdown:
        target_node = (
            main_soup.find("main") or main_soup.find("article") or main_soup.body or main_soup
        )
        markdown = md_convert(
            str(target_node),
            heading_style="ATX",
            code_language_callback=lambda el: next(
                (
                    c.removeprefix("language-")
                    for c in (el.get("class") or [])
                    if isinstance(c, str) and c.startswith("language-")
                ),
                "",
            ),
        )

    markdown = _normalize_markdown(markdown)
    flags.extend(f for f in scan_untrusted_content("", markdown) if f not in flags)

    headings = [m.group(2).strip() for m in _HEADING_RE.finditer(markdown)]
    links = list(dict.fromkeys(m.group(2) for m in _LINK_RE.finditer(markdown)))
    word_count = len(markdown.split())
    quality_score = _compute_quality_score(markdown, len(raw_html))

    return ExtractedPage(
        url=url,
        title=title,
        byline=byline,
        published_at=published_at,
        markdown=markdown,
        headings=headings,
        word_count=word_count,
        links=links,
        quality_score=quality_score,
        flags=flags,
    )


def extract_pdf(url: str, raw_bytes: bytes, *, max_pages: int = 50) -> ExtractedPage:
    """Extract text with [Page N] markers from a PDF, detecting image-only PDFs."""
    reader = PdfReader(io.BytesIO(raw_bytes))
    pages_text: list[str] = []
    for idx, page in enumerate(reader.pages[:max_pages], 1):
        txt = (page.extract_text() or "").strip()
        if txt:
            pages_text.append(f"## Page {idx}\n\n{txt}")

    if not pages_text:
        return ExtractedPage(
            url=url,
            title="PDF Document",
            markdown="No extractable text found (scanned or image-only PDF).",
            word_count=0,
            quality_score=0.0,
            no_extractable_text=True,
        )

    markdown = _normalize_markdown("\n\n".join(pages_text))
    flags = scan_untrusted_content(markdown)
    return ExtractedPage(
        url=url,
        title=str((reader.metadata.title if reader.metadata else None) or "PDF Document"),
        markdown=markdown,
        headings=[f"Page {i}" for i in range(1, len(pages_text) + 1)],
        word_count=len(markdown.split()),
        quality_score=0.85,
        flags=flags,
    )


def should_escalate_to_browser(page: ExtractedPage, raw_html: str = "") -> bool:
    """Return True if static extraction indicates a JS-rendered or empty shell page."""
    if page.no_extractable_text:
        return False
    if _JS_REQUIRED_RE.search(raw_html) or _JS_REQUIRED_RE.search(page.markdown):
        return True
    return page.word_count < 30 or page.quality_score < 0.2


def chunk_markdown(markdown: str, *, target_tokens: int = 1600) -> list[str]:
    """Split Markdown along heading boundaries into ~1.5-2k token chunks."""
    if not markdown.strip():
        return []

    sections: list[str] = []
    current: list[str] = []
    for line in markdown.splitlines():
        if line.startswith(("# ", "## ", "### ")) and current:
            sections.append("\n".join(current).strip())
            current = [line]
        else:
            current.append(line)
    if current:
        sections.append("\n".join(current).strip())

    chunks: list[str] = []
    buf: list[str] = []
    buf_tokens = 0
    for sec in sections:
        sec_tokens = estimate_tokens(sec, "gpt-4.1")
        if buf and (buf_tokens + sec_tokens) > target_tokens:
            chunks.append("\n\n".join(buf))
            buf = [sec]
            buf_tokens = sec_tokens
        else:
            buf.append(sec)
            buf_tokens += sec_tokens
    if buf:
        chunks.append("\n\n".join(buf))
    return chunks
