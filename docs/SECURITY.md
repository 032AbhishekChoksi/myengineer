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

## Web-Content Threat Model (Phase 5)
All web pages, search snippets, PDFs, and browser DOM content are treated as **hostile, untrusted input**.

### Mitigated Threats
1. **Prompt Injection & Tool Hijacking**
   - **Distill-before-use (`app/agents/researcher.py`)**: Raw fetched pages never reach the planner or executor in default research mode. Pages are converted to Markdown and distilled by a **tool-less LLM call (`tools=None`)** into schema-validated `PageNotes`, so injected instructions have no tools to invoke.
   - **Heuristic Injection Scanner (`app/research/extract/scanner.py`)**: Flags instruction-override phrases, tool-call syntax, zero-width/bidi control characters, hidden HTML elements, and Markdown image/link exfiltration patterns (`untrusted_content_flagged` event), down-weighting flagged sources.
   - **Untrusted Delimiters**: When `read_page` returns raw text in explicit browse mode, content is wrapped in `<untrusted_content>` delimiters.
2. **SSRF & DNS Rebinding (`app/research/fetch/ssrf.py`, `fetcher.py`)**
   - Only `http`/`https` on allowlisted ports (`80`, `443` by default) are permitted; userinfo credentials in URLs are rejected.
   - DNS is resolved host-side; loopback, RFC1918 private, link-local (including cloud metadata `169.254.169.254`), CGNAT, multicast, unspecified, and IPv6/IPv4-mapped equivalents are rejected.
   - Validated IPs are **pinned** to prevent DNS rebinding, and every redirect hop (max 5) is re-validated.
   - `SafeFetcher` enforces streaming response size caps (default 5 MB), decompression-bomb limits, content-type allowlists, `robots.txt` compliance, and per-domain rate limits.
3. **Browser Isolation (`browser-worker/`)**
   - Runs Playwright/Chromium in a separate container with a non-root user, read-only rootfs + tmpfs, CPU/memory/PID limits, **no shared volumes**, and no access to workspace files, stored credentials, or the Docker socket.
   - Request interception applies SSRF checks to all document, XHR, redirect, and subresource requests, and blocks `file:`, `chrome:`, `data:`, downloads, popups, and sensitive browser permissions.
   - Form submission and password fields trigger `require_approval`; stored credentials are never auto-filled.
4. **Data Exfiltration & Tracking**
   - Search queries are screened against stored secret patterns and workspace identifiers before leaving the backend.
   - Frontend `SanitizedMarkdown.tsx` (`rehype-sanitize`) strips dangerous HTML/scripts and blocks auto-loading remote images/media; `SourcesPanel.tsx` uses letter avatars instead of fetching third-party favicons; external links include `rel="noopener noreferrer"`.

### Residual Risks
- **Heuristic scanner bypass**: Novel or paraphrased prompt injections can evade regex/heuristic detection; the tool-less distiller and human approval gates remain the primary defense.
- **Browser-worker network isolation**: In environments without custom Docker network egress rules (e.g., running `browser-worker` outside Compose), Playwright relies on application-level request interception rather than kernel-level firewalling.
- **Sandbox & browser zero-days**: Host kernel or Chromium/container runtime escapes are out of scope.

## Known Limitations
- Container breakout vulnerabilities in the host kernel/Docker runtime are out of scope; the `Sandbox` Protocol allows swapping in gVisor or Firecracker microVMs later.
- `FakeSandbox` runs subprocesses locally without container isolation and is intended **only** for automated tests.

## Verification, Background Processes & Context Engine Threat Model (Phases 6–7)
- **Test Execution & Background Processes:** Verification commands and background servers run inside the sandbox; `http_check` is restricted to loopback (`127.0.0.1`/`localhost`) and processes are bounded per task and terminated on task exit.
- **Test-Tampering Guard:** Diffs deleting tests, adding `skip`/`xfail`/`.only`, weakening assertions, or inserting `# noqa`/`# type: ignore`/`eslint-disable` raise `IntegrityFlag`s and block completion until reviewed.
- **Repository-Content & Memory Injection:** Code chunks and `ProjectMemory` entries are delimited as reference data (`<project_memory_data>`), never instructions; entries derived from untrusted web/repo sources are marked `trusted=false` and excluded from instruction-level prompts.
- **Embedding Data Exposure & Secret Hygiene:** Default `embedding_mode` is `local` (when installed) or `off` (zero external embedding calls). `.env*`, private keys, and inline secret patterns (`sk-...`, `AIza...`, `ghp_...`, `AKIA...`) are excluded from indexing, embeddings, repo maps, and memory.
- **Residual Risks:** Tree-sitter reference resolution is best-effort (name/import heuristic) and may miss dynamic dispatch; determined obfuscated secrets or novel prompt injections in repo files remain subject to sandbox & approval boundaries.


---

## Phase 8–10 STRIDE Threat Model & Residual Risks
- **Spoofing:** Mitigated via Argon2id timing-safe login, opaque hashed sessions, TOTP MFA, OIDC PKCE+JWKS (`SafeFetcher`), and short-lived one-time `WsTicket`s.
- **Tampering:** Mitigated via `AuditLog` SHA-256 hash chaining, `WorkerLease` fencing tokens, `ShadowSnapshotManager` isolated `--git-dir`, and `validate_checkout_tree` symlink neutralization.
- **Repudiation:** Mitigated via append-only redacted `AuditLog` (`make verify-audit`).
- **Information Disclosure:** Mitigated via single-choke-point `authz.can`, tenant-scoped 404s (IDOR suite), AES-256-GCM envelope encryption, `Redactor`, `CredentialLease` non-serialization, and `scan_artifact_dir`.
- **Denial of Service:** Mitigated via pre-flight/mid-flight `QuotaService`, atomic Redis/in-memory `RateLimiter`, and archive zip-bomb caps.
- **Elevation of Privilege:** Mitigated via CI route-introspection test, `seccomp.json` + `runsc`/`kata` runtime support, `egress-proxy` allowlist, and pre-push protected-branch/workflow-file gates.
- **Residual Risks:** Plain `runc` provides weaker kernel isolation than `runsc`/Kata; multi-host worker scaling assumes shared workspace storage (`worker_affinity`); base LLMs may have pre-training exposure to public benchmarks.
