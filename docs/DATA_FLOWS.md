# Data Flows & Third-Party Sharing

This document records exactly what data leaves the platform under each configuration.

| Feature / Setting | Destination | Data Sent | Safeguards |
|---|---|---|---|
| **LLM Completion / Chat** | Configured LLM provider (`openai`, `anthropic`, `gemini`, `ollama`) | System prompt, selected context chunks, tool schemas, user goal | `Redactor` masks stored secrets/tokens; `LOG_LLM_PAYLOADS=false` in server mode |
| **Embeddings (`embedding_mode=provider`)** | Configured embedding provider | Codebase text chunks (secret files excluded by `scanner.py`) | `.env`, `*.key`, `*.pem` excluded by `is_secret_file()` |
| **Web Research (`research_enabled=true`)** | Search provider (`duckduckgo`, `google`, `searxng`, `brave`, `tavily`) & target URLs | Search queries, HTTP GET via `SafeFetcher` | Secret screening on queries; SSRF IP-pinning; `robots.txt`; tool-less distiller |
| **GitHub Integration** | `api.github.com` / `github.com` | Clone requests, PR title/body, issue reads | Host-side `CredentialBroker`; pre-push secret scan; no credentials in `.git/config` |
| **Deployment (`netlify` / `vercel`)** | Provider deploy API | Built static artifact files | `scan_artifact_dir()` blocks `.env`, keys, `.git`, and secrets; explicit approval |
| **Outbound Webhooks** | User-configured HTTPS URL | Redacted event summary | Delivered via `SafeFetcher` (SSRF-guarded) with HMAC-SHA256 signature |
| **Evaluation (`myengineer-eval`)** | Configured LLM provider (unless `replay` mode) | Benchmark problem statements & repo context | Network/push/deploy/secrets denied by `EvalPolicy` |
