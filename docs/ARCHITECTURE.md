# Architecture Overview

## Module Boundaries

```mermaid
flowchart LR
    UI["Frontend (React + Zustand)"] -->|REST / SSE| API["FastAPI Routers (app/api/)"]
    API --> DI["DI Container (app/deps.py)"]
    DI --> PS["ProjectService"]
    DI --> MS["MessageService"]
    DI --> CS["CredentialService (Fernet)"]
    DI --> GW["LLMGateway (app/llm/gateway.py)"]
    GW --> REG["ModelRegistry (models.yaml)"]
    GW --> RET["RetryPolicy + Error Normalizer"]
    GW --> USG["UsageService (tiktoken + cost)"]
    GW --> PROV["LLMProvider Adapters"]
    PROV --> OAI["OpenAI / Groq / Mistral / OpenRouter / vLLM"]
    PROV --> ANT["Anthropic"]
    PROV --> GEM["Google Gemini"]
    PROV --> OLL["Ollama"]
    PROV --> FAKE["FakeProvider"]
    PS & MS & CS & USG --> DB["SQLite (WAL + FK) / Postgres via SQLModel + Alembic"]
```

## Request Flow: `POST /api/projects/{id}/chat`

1. **Validation & Persistence**: `stream_project_chat` verifies the project exists via `ProjectService`, then immediately persists the incoming user `Message` to the database.
2. **Context Assembly**: Recent project messages are loaded via `MessageService` and converted into provider-agnostic `ChatMessage` objects inside an `LLMRequest`.
3. **Gateway Routing**: `LLMGateway.stream()` resolves either the explicit `provider/model` or the configured `role` (`reasoning`, `coding`, `fast`) via `ModelRegistry` and `CredentialService`.
4. **Adapter Execution & SSE Streaming**: The selected `LLMProvider.stream()` yields `StreamChunk` deltas. The router emits `event: delta` SSE frames to the client.
5. **Cancellation & Disconnect Handling**: If the client clicks **Stop** (`AbortController.abort()`), `request.is_disconnected()` or `asyncio.CancelledError` triggers upstream `aclose()`, cancels the provider stream, records an `LLMUsage` row with `status="cancelled"`, and persists any partial assistant text with `is_partial=True`.
6. **Completion & Usage**: On normal completion, `LLMGateway` computes cost (estimating tokens with `tiktoken` if the provider omitted usage), records `LLMUsage`, emits `event: usage`, persists the assistant `Message`, and emits `event: done`.
