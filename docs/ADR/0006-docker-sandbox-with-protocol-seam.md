# ADR 0006: Docker as the First Sandbox with a Protocol Seam

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
Executing LLM-generated code requires OS, filesystem, network, and resource isolation.

## Decision
Define a minimal `Sandbox` `Protocol` (`app/sandbox/base.py`) and implement `DockerSandbox` as the first production backend (non-root `agent`, `cap_drop=ALL`, `read_only` rootfs, `network_disabled=True` by default, PID/memory/CPU limits) alongside `FakeSandbox` for unit tests.

## Consequences
- gVisor (`runsc`) or Firecracker microVMs can replace Docker later by implementing `Sandbox` without touching tools or the agent loop.
