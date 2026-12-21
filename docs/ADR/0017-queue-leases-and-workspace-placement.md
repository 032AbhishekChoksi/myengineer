# ADR 0017: Task Queue, Worker Leases, and Workspace Placement

## Status
Accepted

## Context
Server mode separates API replicas from worker processes and requires crash recovery without zombie-worker state corruption.

## Decision
- **Queue:** `TaskQueue` protocol with `InProcessTaskQueue` (`local`) and `RedisTaskQueue` (`server`) using per-tenant round-robin lists and distributed `SET NX EX` project locks, avoiding heavy Celery/Kombu dependencies.
- **Leases & Fencing:** `WorkerLease` table with monotonic `fencing_token` checked atomically on `Task` updates (`LeaseManager.fenced_task_update`).
- **Workspace Placement:** Workspaces reside on a shared volume (`workspaces_data` in `docker-compose.prod.yml`) with `Project.worker_affinity` recorded for sticky scheduling. Multi-node scaling across hosts without shared storage is bounded by this choice.
