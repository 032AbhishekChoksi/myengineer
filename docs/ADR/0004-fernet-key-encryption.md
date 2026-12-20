# ADR 0004: Fernet Encryption for Provider API Keys

## Status
Accepted

## Context
Users configure API keys for OpenAI, Anthropic, and Gemini through the web UI. Storing plaintext keys in SQLite risks accidental exposure.

## Decision
Encrypt provider API keys at rest using `cryptography.fernet.Fernet`. On first run, generate a random key into `SECRET_KEY_FILE` (`chmod 600`), or read `FERNET_SECRET_KEY` from the environment. Keys are write-only in the REST API (returning only `configured: bool` and the last 4 characters) and redacted in `structlog` processors.

## Consequences
- Simple, audited symmetric authenticated encryption with zero external KMS dependency.
- Rotating `SECRET_KEY_FILE` invalidates previously encrypted DB rows, which can be re-entered in Settings.
