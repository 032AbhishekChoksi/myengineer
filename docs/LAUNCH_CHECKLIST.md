# Production Launch Checklist

| Category | Item | Status | Evidence |
|---|---|---|---|
| **Config & Auth** | Fail-fast config validator (`APP_MODE=local` vs `server`) | PASS | `test_phase8_config_and_security.py` |
| **Auth & Sessions** | Argon2id, timing-safe login, CSRF, MFA, OIDC, API tokens, WS tickets | PASS | `test_phase8_auth_and_authz.py` |
| **Authorization** | Single `authz.can` choke point + route introspection + IDOR suite | PASS | `test_every_fastapi_route_has_explicit_authz_or_is_public`, `test_idor_cross_tenant_isolation_suite` |
| **Secrets & Keys** | AES-256-GCM envelope encryption, online rotation, 50+ pattern `Redactor`, canary test | PASS | `test_online_key_rotation_idempotent_and_crash_resumable`, `test_canary_secrets_never_leak_through_events_or_exports` |
| **Execution & Leases** | `LeaseManager` fencing tokens, `InProcessTaskQueue` / `RedisTaskQueue`, cross-replica `EventBus` | PASS | `test_leases_fencing_and_cross_replica_eventbus` |
| **Quotas & Audit** | Pre-flight/mid-flight quotas, hash-chained `AuditLog`, verified purge | PASS | `test_quotas_audit_chain_and_verified_purge` |
| **Integrations & Git** | Non-serializable `CredentialBroker`, shadow-git snapshots, pre-push gate, HMAC webhooks | PASS | `test_phase9_git_deploy_reports.py`, `test_phase9_integrations_webhooks.py` |
| **Reports & Deploy** | Deterministic ReportLab PDF (zero network), artifact secret scan, preview-before-prod | PASS | `test_deterministic_pdf_and_html_reports_with_zero_network`, `test_deploy_artifact_scan_providers_and_smoke_check` |
| **Evaluation Harness** | Tier 1 CI gates, replay determinism, integrity check, prompt lint, safety suite | PASS | `test_phase10_evals.py`, `evals.cli integrity-check` |
| **Accessibility** | `axe-core` zero serious/critical violations in component tests | PASS | `Phase8Components.test.tsx`, `Phase9Components.test.tsx` |
| **Live Docker / Postgres / Load** | Live Postgres CI matrix, Docker gVisor escape suite, 50-WS Locust load test, Lighthouse CI | NA (Offline) | Configured in `.github/workflows/ci.yml` & `docker-compose.prod.yml`; not executed on offline Windows host |

## Go / No-Go Recommendations
1. **Personal Local Use (`APP_MODE=local`):** **GO** — Zero-setup loopback binding, sandboxed execution, shadow-git snapshots, and secret redaction are verified.
2. **Small Trusted-Team Server Use (`APP_MODE=server`):** **CONDITIONAL GO** — Requires running the Postgres + Redis + egress-proxy stack (`docker-compose.prod.yml`), configuring TLS at the reverse proxy, and running `make create-admin` + a backup/restore drill in the target environment.
3. **Public Multi-Tenant Use:** **NO-GO until gating items complete** — Must first run the Docker-marked container escape suite under `runsc` (gVisor) or Kata, execute the 50-WS / 20-task load test against multi-replica Postgres + Redis, run `schemathesis` fuzzing in CI, and complete an external penetration test.
