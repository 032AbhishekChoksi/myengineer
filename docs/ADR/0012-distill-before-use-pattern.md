# ADR 0012: Distill-Before-Use Pattern for Untrusted Web Content

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
Web pages frequently contain prompt-injection payloads attempting to hijack tool-using agents.

## Decision
Raw web HTML/Markdown never enters the planner or executor context by default. Every fetched chunk is processed by a **tool-less** distiller (`tools=None`) wrapped in `<untrusted_content>` tags, synthesized into `ResearchNotes`, and checked by `validate_citations` before reaching the planner/executor.

## Consequences
- Even if an attacker injects instructions into a web page, the distiller has zero tools to invoke.
- Fabricated citations or quotes not present in stored page text are automatically dropped.
