# ADR 0010: Router Guardrails and Typed, Versioned Plans

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
Unplanned ReAct loops waste tokens on trivial chat/explain requests and drift on multi-step builds.

## Decision
Add `RouterAgent` (fast role, temperature 0) wrapped in deterministic guardrails (`config/intents.yaml` tool allowlists, confidence threshold, empty-workspace downgrade) and `PlannerAgent` producing immutable versioned `Plan` rows validated by `validate_plan` (DAG acyclicity, step bounds, acceptance criteria, verify step).

## Consequences
- Plan revisions (by user or replanner) create new immutable `Plan` versions while preserving completed steps verbatim.
- `Router` never invents tool names; `tool_allowlist` is strictly config-driven.
