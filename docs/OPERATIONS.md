# Operations Runbook

## Deployment Modes
- **`APP_MODE=local`** (default): Single implicit user, SQLite + `InProcessTaskQueue`, binds only to loopback unless `ALLOW_INSECURE_REMOTE=true`.
- **`APP_MODE=server`**: Requires PostgreSQL (`postgresql+psycopg://`), Redis (`REDIS_URL`), `SESSION_COOKIE_SECURE=true`, non-wildcard `CORS_ORIGINS`, `APP_ENV=production`, and `MASTER_KEY` / KMS. Startup fails fast on any insecure combination.

## Production Stack (`docker-compose.prod.yml`)
```bash
docker compose -f docker-compose.prod.yml up -d --build
```
Services: `postgres`, `redis`, `egress-proxy`, `browser-worker`, `api`, `worker`, `frontend`.

## Bootstrap & Key Rotation
- **Create initial admin:** `make create-admin` (or `python -m app.cli create-admin --email ...`)
- **Rotate encryption keys online:** `make rotate-keys` (idempotent, resumable, zero downtime)
- **Verify audit log chain:** `make verify-audit`

## Backup & Restore
1. **PostgreSQL:** `pg_dump -Fc "$DATABASE_URL" > backup_$(date +%F).dump`
2. **Workspaces & Key Material:** Archive `workspaces_data` volume and `MASTER_KEY` / `key_records` metadata.
3. **Restore Drill:** Restore dump into a fresh Postgres instance (`pg_restore`), run `alembic upgrade head`, and verify `/readyz` returns `200 OK`.

## Incident Runbooks & Alerts
- **Lease-loss spike (`myengineer_lease_losses_total`):** Check worker OOM/CPU saturation and Redis/Postgres latency. Tasks recover per `WORKER_RECOVERY_POLICY` (`interrupt` or `resume_from_last_step`).
- **Auth failure spike (`myengineer_auth_failures_total`):** Inspect `/api/admin/audit` for brute-force IPs; rate limiter enforces exponential backoff and `429 Retry-After`.
- **Kill switches:** Use `POST /api/admin/orgs/{org_id}/kill-switch` or `POST /api/admin/projects/{project_id}/kill-switch` to immediately block a tenant or project.
