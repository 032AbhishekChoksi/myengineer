# ADR 0013: Browser Worker Isolation Model and Data Retention Policy

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
JS-heavy pages require a real browser, and cached web pages/chunks accumulate storage and third-party text over time.

## Decision
1. Run Playwright Chromium in a separate `browser-worker` container (`read_only` rootfs, `cap_drop=ALL`, `no-new-privileges`, no shared volumes, ephemeral contexts, downloads/popups blocked) with SSRF validation on both `open` and Playwright `context.route("**/*", ...)` interception.
2. Purge `SearchCache`, `PageCache`, and `SourceChunk` text older than 7 days (`purge_expired_research_data`), while keeping validated `Citation` excerpts capped at 300 characters.
