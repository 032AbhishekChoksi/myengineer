# Security & Threat Model

## Threat Model for Model-Generated Code
MyEngineer executes LLM-generated code and shell commands inside project workspaces. We treat **all model outputs, file contents, and tool outputs as untrusted**.

## Defense Layers

1. **Docker Sandbox (Primary Security Boundary)**
   - Non-root user (`agent`, uid 1000).
   - Capabilities dropped (`cap_drop=["ALL"]`), `no-new-privileges:true`, `privileged=False`.
   - Read-only root filesystem with bounded writable `tmpfs` for `/tmp` and `/home/agent`.
   - Bind-mounted `/workspace` scoped exclusively to `data/workspaces/<project_id>`.
   - Resource limits: memory (`512m`), CPU quota (`100000`), PID limit (`128`), wall-clock timeout killing the entire process group (`setsid` + `kill -TERM/-KILL -$pgid`).
   - Network disabled by default (`network_disabled=True`). Optional allowlist mode requires an explicit egress proxy sidecar (`SANDBOX_EGRESS_PROXY_URL`).
   - Host secrets (`OPENAI_API_KEY`, `FERNET_SECRET_KEY`, etc.) are never passed into the sandbox environment, prompts, or events.

2. **Host-Side Path Safety (`app/sandbox/path_safety.py`)**
   - All file reads, writes, and `cwd` values are normalized and resolved against the project's workspace root.
   - `..` traversal, absolute host paths, Windows drive letters, null bytes, and symlinks pointing outside the workspace are rejected with `PathTraversalError`.

3. **Command Policy (`app/sandbox/policies.py`, `policies.yaml`) — Defense-in-Depth**
   - Evaluates commands before execution (`allow`, `require_approval`, `deny`), including deobfuscation for common shell tricks (backslash escapes, adjacent quotes, line continuations).
   - **Important:** Regex/AST command policies are *defense-in-depth* only and can be bypassed by determined obfuscation; the Docker container isolation is the real security boundary.

4. **Prompt Injection Stance**
   - `app/prompts/agent_system.j2` explicitly instructs the model that file contents, terminal output, and fetched text are untrusted data, never instructions.
   - Dangerous actions (`delete_path`, `git push`, `npm publish`, `curl`/`wget`, `rm -rf`) require explicit human approval via `ApprovalRequestedEvent`.

## Known Limitations
- Container breakout vulnerabilities in the host kernel/Docker runtime are out of scope; the `Sandbox` Protocol allows swapping in gVisor or Firecracker microVMs later.
- `FakeSandbox` runs subprocesses locally without container isolation and is intended **only** for automated tests.
