# ADR 0003: Own Provider Adapters vs Third-Party Wrapper Library

## Status
Accepted

## Context
Third-party multi-provider wrapper libraries (e.g., LiteLLM) can introduce heavy transitive dependencies, global mutable state, and opaque retry/error-mapping behavior.

## Decision
Implement a minimal `LLMProvider` ABC (`complete`, `stream`, `list_models`, `health_check`) with thin adapters around official SDKs (`openai`, `anthropic`, `google-genai`) and `httpx` for Ollama, controlled centrally by `LLMGateway`.

## Consequences
- Full control over timeouts, `asyncio.CancelledError` propagation, retry policy, error normalization, and `LLMUsage` accounting.
- OpenAI-compatible endpoints (Groq, Mistral, OpenRouter, LM Studio, vLLM) are supported declaratively via `models.yaml` profiles without duplicating adapter code.
