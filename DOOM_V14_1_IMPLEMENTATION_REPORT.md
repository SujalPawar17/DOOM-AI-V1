# DOOM V14.1 — Production Security Hardening: Implementation Report

**Branch:** `DOOM-V14`, created from `DOOM-V13-FINAL` (`a63da614736da1cf2348a38cfba8b7db32fa2b6d`)
**Commits:** none · **Pushes:** none · **Tags:** none
**Scope:** security boundary only. No features; no V14.2–V14.5 work; voice, STT and V8/V10–V13 cognition untouched.

## 1. What V14.1 changes

### 1.1 Network boundary (both web apps)

**New shared module:** `core/v14/http_boundary.py` — `SecurityBoundaryMiddleware`, a **default-deny** layer on every `/api/*` and `/ws/*` path. Checks, in order:
1. **Origin** must be in an explicit allowlist. WebSockets must send an allowed Origin, because CORS does not apply to them. State-changing requests without an Origin must be same-origin per `Sec-Fetch-Site`.
2. A valid, unexpired, unrevoked **owner session**. This is the existing V6.2.6 ASK session: HttpOnly, SameSite=Strict, owner-scoped.
3. **CSRF** (`X-DOOM-CSRF` = the session token, constant-time compare) on every state-changing method.

The authenticated session row is placed in `request.state`. Handlers take identity **only** from it, never from request fields.

**Dashboard (`dashboard/server.py`)**
- CORS `allow_origins=["*"]` + credentials → explicit allowlist (`safe_origins` drops `*`, `null` and malformed entries).
- The boundary is installed with only 3 public read-only status routes (`/api/status`, `/api/clap/status`, `/api/proactive/status`).
- The 24 ASK-plane routes keep their own unchanged V6.2.6 checks (`skip_prefixes=ASK_PREFIXES`).
- `/ws/telemetry` now requires an allowed Origin and the owner session.

**IDE (`ide/server.py`)**
- Same boundary with its own origin allowlist (`DOOM_IDE_ALLOWED_ORIGINS`, default `http://127.0.0.1:8500`, `http://localhost:8500`).
- It shares the owner session issued by the dashboard unlock.
- New `GET /api/session` returns the CSRF token to the authenticated owner.

**Session cookie** (`dashboard/ask_session.py`)
- Path widened from `/api/proactive/` to `/` so the existing owner session authenticates every protected route.
- `load_session_from_raw()` was factored out of `load_session()`; behavior is unchanged.

**Bind address**
- New `bind_host()`: loopback (`127.0.0.1`) by default. A non-loopback host from `DOOM_DASHBOARD_HOST` / `DOOM_IDE_HOST` is honored only with `DOOM_ALLOW_NETWORK_BIND=1`.
- Applied in `dashboard/run_dashboard.py`, `dashboard/server.py __main__` and `ide/run_ide.py`. No `0.0.0.0` literal remains.

**Frontends**
- `dashboard/static/js/csrf_fetch.js` and `ide/static/csrf_fetch.js` attach the session CSRF token to same-origin state-changing `/api/` requests.
- Included by `dashboard/static/index.html`, the dashboard `/ide` page and `ide/static/index.html`.
- No other frontend code changed.

### 1.2 Dangerous routes

| Route | V13 | V14.1 |
|---|---|---|
| `POST /api/ide/run` (`shell=True`), `POST /api/ide/write`, `GET /api/ide/read`, `GET /api/ide/files` | anonymous shell / any-path write / any-path read | **Removed.** Repo-wide search (tracked and untracked code, frontends, scripts, tests, configs) found no caller; the only other mention is a historical audit document. |
| `POST /api/agent/run_code_terminal` | anonymous shell | **Fails closed** (403, audited) even for the owner. There is no per-command approval channel yet (V14.3). |
| `POST /api/agent/write_code_file` | anonymous any-path write | Owner session + CSRF; confined to the agent workspace (`DOOM_AGENT_WORKSPACE`, default `~/Desktop/DOOM_AGENT_WORKSPACE`); audited |
| `GET /api/agent/read_file` | anonymous any-path read (incl. `.env`) | Owner session; confined to the DOOM workspace; secrets (`.env*`, keys, vault, `.git`, `.ssh`) refused; audited |
| `/api/dev/*` (3 routes) | anonymous | **Development-only:** 403 unless `DOOM_DEV_ENDPOINTS_ENABLED=1` (FastAPI dependency, evaluated before body parsing); scaffolder confined to the agent workspace |
| `POST /api/modes/{mode}` | anonymous; workstation lock / screenshot / editor launch | Owner session + CSRF; the explicit button press opens an audited `authorized_tool_scope` |
| `POST /api/tasks/{id}/approve` | anonymous; token optional | Owner session + CSRF; token **mandatory**; bound to owner + requesting session + action + 10-minute window; audited |
| `POST /api/command` | anonymous | Owner session + CSRF; `ExecutionIdentity` built by `identity_from_ask_session_row(session)` and passed to `DOOMCore.process_request(..., identity=…)`; body `owner_id`/`session_id` ignored |
| IDE `POST /api/terminal/run` | anonymous PowerShell | Owner session + CSRF; **off by default** (`DOOM_IDE_TERMINAL_ENABLED=1` to enable); argument vector (no `shell=True`); workspace-confined cwd; 45 s timeout; audited without the command text |
| IDE `/ws/terminal` | anonymous WebSocket shell (`create_subprocess_shell`) | **Removed** (no client used it) |
| IDE `/api/fs/{read,write,create,delete,rename,upload}`, `/api/fs/tree` | anonymous; absolute paths accepted | Owner session (+ CSRF on mutations); canonical-path workspace confinement (`core/v14/workspace.py`: realpath resolves `..`, symlinks and junctions **before** authorization); sensitive files refused and hidden from the tree; upload file names reduced to a base name and re-confined; workspace root cannot be deleted |
| IDE `POST /api/workspace/open` | any directory | Only inside `DOOM_IDE_WORKSPACE_ROOTS` (default: the DOOM project) |
| All other dashboard routes (memory, logs, profile, tasks, settings, TTS, chat, …) | anonymous | Owner session (+ CSRF on mutations) |

### 1.3 Legacy V3–V5 engine quarantine

- `core/v14/tool_quarantine.py` lists **17 legacy tools** whose code calls dangerous primitives (evidence: AST/regex inventory of `tools/*.py`):

| Category | Tools |
|---|---|
| Shell / app launch | `computer_open_app`, `terminal_execute`, `mode_code`, `system_lock_pc` |
| Python execution | `coding_run_python` |
| File writes | `coding_write_script`, `filesystem_write_file`, `developer_scaffold_project` |
| Input / browser | `computer_control_media` (pyautogui), `computer_stream_youtube` (webbrowser) |
| Camera | `vision_take_photo`, `vision_scan_gesture` |
| Process / workstation control | `computer_close_app` (process kill), `mode_lockdown` |
| Screen capture | `system_take_screenshot`, `vision_analyze_screen`, `screen_analyze_and_explain` |

- `tools/base.BaseTool.execute` is the single execution point used by the legacy bridge and all routes; it refuses these tools (`error="QUARANTINED"`, audited) unless called inside `authorized_tool_scope`.
- Only authenticated, explicit owner routes open a scope (workstation modes; scaffolder in dev mode). **The legacy engine never does**, so with or without `PROACTIVE_V8_ENABLED` it cannot execute any dangerous capability.
- `execute_with_timeout` now runs the worker in a copy of the caller's context, so an authorized scope reaches nested tool calls (`screen_analyze_and_explain` → `system_take_screenshot`).
- Read-only and Cost-Guard-gated tools are unchanged. The legacy engine is **not deleted**: conversation and read-only tools still work, which keeps the path open for later migration or removal.

### 1.4 Legacy approval (`core/task_engine.py`, `core/orchestrator.py`)

- Operation token: random-salted (unguessable) and bound to task + tool + args. **Mandatory**, constant-time compared.
- Approver must be the task owner. The HTTP route passes the authenticated session owner; an in-process caller defaults to the configured owner, preserving the V4.2 in-process contract.
- When the request came from a session, the approval must come from **that** session. `DOOMCore`'s legacy branch records the requesting identity via a context variable (`legacy_request_identity`).
- Existing staleness (10 min) and duplicate protection (status transition) are kept.
- Full approval consolidation remains V14.3.

### 1.5 Credentials (`database/postgres_db.py`)

- The hardcoded default `DB_PASSWORD` was removed. The value was never printed, logged or written to any report.
- Without `DB_PASSWORD` the manager **fails closed**: `config_error="DB_PASSWORD_NOT_CONFIGURED"`, no connection attempt, database features disabled, and a safe message with no credential content.
- `.env` is loaded by the module itself, so the production configuration keeps working.
- **Credential rotation: COMPLETED / VERIFIED.** The removed literal remains in published git history (public repository), which V14.1 may not rewrite, so the owner rotated the PostgreSQL password.
  - The new credential is active; the compromised value is rejected.
  - `.env` was updated; the application connects.
  - Neither value appears in source, reports or logs (see the acceptance report, §6 and §10).

### 1.6 Security audit (`core/v14/security_audit.py`)

- Bounded in-process trail (512 entries) plus the `doom.security` logger.
- Records:
  - every boundary denial (origin / unauthenticated / CSRF);
  - allowed state-changing requests;
  - quarantine allow/deny;
  - legacy approvals;
  - agent read/write;
  - IDE filesystem and terminal actions;
  - dev-mode denials.
- Fields whose names suggest secrets or payloads (password, token, cookie, csrf, session, key, auth, command, content, body) are dropped; values are truncated.
- The frozen V8 audit enums were not modified.

## 2. Files

**New (9):**
- `core/v14/__init__.py`, `core/v14/http_boundary.py`, `core/v14/security_audit.py`, `core/v14/tool_quarantine.py`, `core/v14/workspace.py`
- `dashboard/static/js/csrf_fetch.js`, `ide/static/csrf_fetch.js`
- `test_v14_1_security.py`, `v14_test_session.py`

**Modified source (11):**
- `dashboard/server.py`, `dashboard/ask_session.py`, `dashboard/run_dashboard.py`, `dashboard/static/index.html`
- `ide/server.py`, `ide/run_ide.py`, `ide/static/index.html`
- `tools/base.py`, `core/task_engine.py`, `core/orchestrator.py`, `database/postgres_db.py`

**Modified tests (4):** each now calls protected routes as the authenticated owner, with every original assertion unchanged.
- `test_dashboard_canonical_router.py`
- `test_v61_proactive_foundation.py` (4 HUD tests)
- `test_v4_cognitive.py` (`test_25`)
- `test_v33_reliability.py` (`test_12`)

**Evidence / reports (3):** `DOOM_V14_1_PERFORMANCE_METRICS.json`, this report, `DOOM_V14_1_FINAL_ACCEPTANCE_REPORT.md`.

**Not modified:**
- `core/stt`, `core/voice`, `core/cinematic_voice.py`
- `core/v10`–`core/v13`, `core/cognition`, `orchestration`, `memory`, `proactive`, `models`
- all 23 pre-existing modified files (byte-identical) and all 152 pre-existing untracked files

## 3. Test and runtime environment note

- The machine's global Python has FastAPI 0.104.1 with **Starlette 1.6.0** (pulled in by `mcp` → `sse-starlette`), an incompatible pair: `dashboard.server` / `ide.server` cannot be imported with the global interpreter. This pre-existing mismatch was **not** fixed globally, and the V13 dashboard test also failed for this reason.
- DOOM runs through the compatible, git-ignored project `.venv` (FastAPI 0.104.1 + Starlette 0.27.0 + httpx 0.27.2). The dashboard runs there, localhost-only at `127.0.0.1:8000`, and V14.1 live validation used it.
- With your approval, HTTP-level tests ran in an isolated scratchpad virtualenv: FastAPI 0.104.1 + Starlette 0.27.0 + httpx 0.27.2 pinned; your other packages are reused read-only.
- Your global and user environments were **not** changed.
- The V8–V13 regression used the global interpreter, exactly as in V13 acceptance.
