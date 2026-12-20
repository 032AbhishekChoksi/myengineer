# Architecture Overview

## Module Boundaries

```mermaid
flowchart LR
    U["User Goal / Note"] --> R["RouterAgent (fast)"]
    R --> P["PlannerAgent (reasoning)"]
    P --> E["Executor (agent_loop per step)"]
    E --> V["VerificationRunner & Debug Loop"]
    V --> G["Final Gate & SelfReviewAgent"]
    G --> S["SummarizerAgent & Memory v2"]
```

## Phase 6 & 7: Debug Loop & Context Engine

```mermaid
stateDiagram-v2
    [*] --> Reproduce
    Reproduce --> Diagnose: failure confirmed
    Diagnose --> Patch: submit_diagnosis unlocked
    Patch --> Verify: edit_file / apply_patch + syntax check
    Verify --> Fixed: passed & no regressions
    Verify --> RollbackOrKeep: still failing
    RollbackOrKeep --> Diagnose: next attempt (under cap)
    RollbackOrKeep --> FailureReport: exhausted / oscillating
```

```mermaid
flowchart LR
    WS["Workspace Files"] --> SC["Scanner + Secret Hygiene"]
    SC --> TS["Tree-sitter Symbols & Chunker"]
    TS --> ST["SQLite FTS5 + Vector Store"]
    ST --> RET["Hybrid RRF Retrieval + PageRank RepoMap"]
    RET --> ASM["Context Assembler v2 (Priority + Observation Masking)"]
```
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

## Phase 2 & 3: Agent Loop, Sandbox, Tools, and Event Streaming

```mermaid
flowchart TB
    UI["Workspace UI (React + xterm + Monaco)"] <-->|WS /api/ws/tasks/{id}| WS["WebSocket Router (app/api/ws.py)"]
    UI -->|REST /api/projects/{id}/tasks| TM["TaskManager (app/core/task_manager.py)"]
    TM --> LOOP["Agent Loop (app/core/agent_loop.py)"]
    LOOP --> CTX["Context Assembly (app/core/context.py)"]
    LOOP --> BDG["Budget & Stagnation (app/core/budget.py)"]
    LOOP --> GW["LLMGateway (Tool Calling)"]
    LOOP --> POL["CommandPolicy (policies.yaml)"]
    LOOP --> REG["ToolRegistry (app/tools/)"]
    REG --> SB["Sandbox Protocol (DockerSandbox / FakeSandbox)"]
    LOOP --> SNAP["Git Snapshots (app/core/snapshots.py)"]
    LOOP --> BUS["EventBus (50ms delta coalescing)"]
    BUS --> DB["SQLite / Postgres (tasks, events, file_changes, approvals)"]
    BUS --> WS
```

### Event Replay-then-Live Flow

```mermaid
sequenceDiagram
    participant C as Client (TaskSocket)
    participant W as WS /api/ws/tasks/{id}
    participant B as EventBus
    participant D as DB (events)

    C->>W: Connect ?after_seq=N
    W->>B: subscribe(task_id) [buffer live events]
    W->>D: SELECT events WHERE seq > N
    D-->>W: Persisted batch
    W-->>C: Send persisted frames (track last_sent_seq)
    loop Live Stream
        B-->>W: Queued EventEnvelope
        W->>W: Dedupe (skip if seq <= last_sent_seq)
        W-->>C: Send JSON frame {v:1, seq, type, ts, payload}
    end
```

## Phase 4 & 5: Orchestrator State Machine & Research Pipeline

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> routing
    routing --> waiting_user: low confidence / ambiguous
    waiting_user --> routing
    routing --> planning: requires_plan=true
    routing --> executing: explain (no plan)
    routing --> summarizing: chat
    planning --> awaiting_plan_approval: require_approval
    planning --> executing: auto
    awaiting_plan_approval --> executing: approved
    awaiting_plan_approval --> cancelled: rejected
    executing --> waiting_approval: dangerous tool
    waiting_approval --> executing
    executing --> waiting_user: ask_user
    waiting_user --> executing
    executing --> replanning: step failed / propose_plan_change
    replanning --> executing
    executing --> summarizing: all steps done
    summarizing --> completed
```

```mermaid
flowchart LR
    U["User Goal / Note"] --> R["RouterAgent (fast)"]
    R --> P["PlannerAgent (reasoning)"]
    P --> E["Executor (agent_loop per step)"]
    E --> V["VerificationRunner & Debug Loop"]
    V --> G["Final Gate & SelfReviewAgent"]
    G --> S["SummarizerAgent & Memory v2"]
```

## Phase 6 & 7: Debug Loop & Context Engine

```mermaid
stateDiagram-v2
    [*] --> Reproduce
    Reproduce --> Diagnose: failure confirmed
    Diagnose --> Patch: submit_diagnosis unlocked
    Patch --> Verify: edit_file / apply_patch + syntax check
    Verify --> Fixed: passed & no regressions
    Verify --> RollbackOrKeep: still failing
    RollbackOrKeep --> Diagnose: next attempt (under cap)
    RollbackOrKeep --> FailureReport: exhausted / oscillating
```

```mermaid
flowchart LR
    WS["Workspace Files"] --> SC["Scanner + Secret Hygiene"]
    SC --> TS["Tree-sitter Symbols & Chunker"]
    TS --> ST["SQLite FTS5 + Vector Store"]
    ST --> RET["Hybrid RRF Retrieval + PageRank RepoMap"]
    RET --> ASM["Context Assembler v2 (Priority + Observation Masking)"]
```
    Q["Research Question"] --> QG["Query Gen (fast, no tools)"]
    QG --> SS["SearchService (dedupe, domain filter, cache)"]
    SS --> SF["SafeFetcher (SSRF + IP pin + robots.txt)"]
    SF -->|static ok| EX["Extractor (bs4+markdownify / pypdf)"]
    SF -->|JS shell| BW["Isolated Browser Worker (Playwright + SSRF route)"]
    BW --> EX
    EX --> DIS["Tool-less Distiller (fast, tools=None)"]
    DIS --> SYN["Synthesizer (reasoning, tools=None)"]
    SYN --> CV["Citation Validator (substring/fuzzy check)"]
```
