# ADR 0001: SQLite-First Database Strategy

## Status
Accepted

## Context
MyEngineer is designed to run locally out-of-the-box with zero external infrastructure while remaining deployable in multi-user or container environments.

## Decision
Use SQLite (`sqlite+aiosqlite`) by default with `PRAGMA journal_mode=WAL` and `PRAGMA foreign_keys=ON` enabled on every connection, while authoring all models in SQLModel/SQLAlchemy 2.x and managing schema exclusively through Alembic migrations using standard portable column types (`Uuid`, `DateTime(timezone=True)`, `JSON`, `Text`).

## Consequences
- Zero-config local startup (`./data/myengineer.db`).
- Concurrent reads during streaming writes are safe under WAL mode.
- Migrating to PostgreSQL only requires changing `DATABASE_URL` to `postgresql+asyncpg://...`.
