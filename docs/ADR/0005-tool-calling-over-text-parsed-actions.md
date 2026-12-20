# ADR 0005: Native Tool Calling over Text-Parsed Actions

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
The agent loop needs to invoke workspace tools (`read_file`, `write_file`, `run_command`, etc.) reliably across OpenAI, Anthropic, Gemini, and Ollama.

## Decision
Use provider-native structured tool/function calling (`LLMRequest.tools`, `ToolCall`, `ToolResultMessage`) rather than regex/XML parsing of free-form assistant text, and enforce `supports_tools` via `models.yaml`.

## Consequences
- Arguments are validated against Pydantic `args_model` JSON Schemas; malformed JSON/schema mismatches are returned to the model as `is_error=True` tool results without crashing the loop.
- Models without native tool support raise `LLMCapabilityError`.
