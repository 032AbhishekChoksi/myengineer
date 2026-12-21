# ADR 0018: Envelope Encryption, Sandbox v2, and Egress Proxy

## Status
Accepted

## Context
Static Fernet keys lacked rotation metadata, and production deployments require stronger container isolation and controlled egress.

## Decision
- **Envelope Encryption:** Per-secret 256-bit DEKs encrypted with AES-256-GCM, wrapped by a `KeyProvider` (`LocalKeyProvider` or `FakeKMSKeyProvider` / KMS extra), storing `key_id` with every ciphertext for zero-downtime `make rotate-keys`.
- **Sandbox v2:** Support `runc` (default), `runsc` (gVisor), and `kata` via `SANDBOX_RUNTIME`, paired with a custom `seccomp.json` profile, `nofile`/`nproc`/`core` ulimits, and an isolated `egress-proxy` sidecar enforcing a domain allowlist and public-IP-only DNS validation.
