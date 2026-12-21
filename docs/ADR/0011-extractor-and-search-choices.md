# ADR 0011: HTML/PDF Extractor and Search Provider Choices

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
Web research requires clean HTML-to-Markdown conversion (preserving code blocks, tables, headings), PDF extraction, and pluggable search backends.

## Decision & Benchmark Evidence
We evaluated two HTML extractors on a 7-page fixture corpus (`tests/unit/test_extractor_benchmark.py`: docs, blog, forum, GitHub README, news, API reference, JS SPA shell):
- **`bs4` + `lxml` + `markdownify` (chosen default):** `6/6` static content hits in `14.86 ms`, preserves `<pre><code class="language-*">` fences and Markdown tables deterministically after stripping `<script>`, `<style>`, hidden `display:none` elements, and boilerplate (`nav`/`header`/`footer`/`aside`).
- **`trafilatura` (optional engine):** `6/6` static content hits in `35.10 ms` (2.4x slower; strips some code-block language hints).
- **PDF:** `pypdf` with `[Page N]` markers and empty-text detection for scanned PDFs.
- **Search:** `SearchProvider` ABC with `SearXNGSearchProvider` (self-hosted), `DuckDuckGoLiteSearchProvider` (keyless using `selectolax.lexbor`), `GoogleSearchProvider` (Google Custom Search JSON API), `BraveSearchProvider`, `TavilySearchProvider`, and `FakeSearchProvider`.
