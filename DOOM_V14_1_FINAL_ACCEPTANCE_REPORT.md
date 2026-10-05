# DOOM V14.1 — Production Security Hardening: Final Acceptance Report

**Decision: PASS.**
- **Critical security acceptance: PASS.** Every critical security contract is satisfied and verified by automated, refusal-oriented tests.
- **PostgreSQL credential rotation: COMPLETED / VERIFIED** (§6, §10).
- **Non-critical documented limitation:** contracts 25–26 are PARTIAL (legacy approval session binding; §2, §8 item 4), deferred to V14.3. Other non-critical limitations are listed in §8.

## 1. Scope

Remove unauthenticated dangerous execution capabilities from the production network surface and quarantine the dangerous legacy V3–V5 execution path (details in DOOM_V14_1_IMPLEMENTATION_REPORT.md).

**Out of scope and untouched:**
- vision and multimodal;
- new computer capabilities and connectors;
- memory, learning, voice and STT;
- Cognitive OS default (V14.4);
- approval consolidation (V14.3);
- lazy DB / import refactor (V14.5);
- release history.

## 2. Security contracts

| # | Contract | Status | Evidence (test_v14_1_security.py unless noted) |
|---|---|---|---|
| 1–2 | Localhost bind by default; no `0.0.0.0` default | ✅ | `test_42` (bind_host default/override; no `0.0.0.0` literal in the 3 launch points) |
| 3–4 | Explicit CORS allowlist; never wildcard with credentials | ✅ | `test_07` (both apps; foreign-origin preflight gets no ACAO), `test_08` (`*`/`null` dropped) |
| 5 | CSRF on state-changing routes | ✅ | `test_04` (missing/invalid → 403), `test_05` (valid → 200), `test_16` (IDE) |
| 6 | Origin validation | ✅ | `test_06` (missing/foreign → 403) |
| 7 | WebSocket Origin validation | ✅ | `test_09` (foreign origin / no session → refused); IDE WebSocket shell removed (`test_17`) |
| 8 | Unauthenticated clients cannot reach dangerous capabilities | ✅ | `test_01` (8 mutations + 6 reads → 401, hazard mocks untouched), `test_02`/`test_03` (forged/expired/revoked), `test_14`, `test_18`; live inventory: 84 routes = 40 + 13 boundary-protected, 24 ASK-plane, 3 public status reads, 4 static pages |
| 9–11 | No anonymous shell / subprocess / Python | ✅ | `test_12` (routes removed), `test_13` (agent terminal fails closed even authenticated), `test_14`/`test_15` (IDE terminal needs session; off by default), `test_28`/`test_32` (`terminal_execute`, `coding_run_python` quarantined) |
| 12–15 | No anonymous / arbitrary write, delete, rename, upload | ✅ | `test_18`–`test_21`, `test_22` (junction escape refused), `test_25` (agent workspace), `test_23` (in-workspace allowed) |
| 16 | No anonymous computer control | ✅ | `test_43` (ASK computer session → 401), `test_33` (modes need owner), `test_28` (lock/screen/camera quarantined) |
| 17 | No anonymous browser control | ✅ | `test_29` (`webbrowser.open` never reached); no browser-automation library imported anywhere |
| 18 | No anonymous application launching | ✅ | `test_29` (`subprocess.run` never reached by `OpenApplicationTool`), `test_28` |
| — | Filesystem: canonical path before authorization; `..`, absolute, symlink/junction escapes refused | ✅ | `test_19`–`test_22`, `test_26` (secrets / `.env` refused), `test_24` (workspace allowlist) |
| 19–21 | Trusted identity provenance; not from request fields; owner/session binding | ✅ | `test_37` (identity = session row; body `owner_id`/`session_id` ignored), `test_35` |
| 22 | `/api/command` propagates the ASK identity | ✅ | `test_37`, `test_05` |
| 23 | Identity-less production requests fail closed | ✅ | `test_38` (voice → `IDENTITY_REQUIRED`, one spoken reply, no tool), `test_01` (`/api/command` → 401) |
| 24 | Dangerous actions require authorization | ✅ | `test_28`–`test_30`, `test_33`, `test_13`, `test_27` |
| 25–26 | Legacy token mandatory; bound to owner, session, action, validity window | **PARTIAL** (non-critical) | Token mandatory and bound to action, owner and validity window: `test_34` (missing/wrong token, wrong owner), `test_35` (other session, stale), `test_36` (route needs session). Session binding applies only when the legacy request carried an identity (§8 item 4); the dangerous legacy tools stay quarantined regardless. Deferred to V14.3. |
| 27–28 | Stale approvals fail; duplicates never re-execute | ✅ | `test_35` (stale, duplicate), `test_44` (V12.5 stale → `STALE_OBSERVATION`; replay → `AUTHORIZATION_INVALID`; exactly one click) |
| 29–31 | Sensitive actions audited; no secrets in audit; failed authorization observable | ✅ | `test_41` (CSRF and agent-terminal denials recorded; serialized trail contains no session token, CSRF value or command text) |
| 32 | No hardcoded database password | ✅ | `test_39` (AST: no non-empty default for `*PASS*` env reads) |
| 33 | No secrets committed in V14.1 files | ✅ | static scan of all 27 V14.1 files: no credential literals (test fixtures use dummy tokens only) |
| 34 | No secret values printed or logged | ✅ | `test_40` (missing password → safe `DB_PASSWORD_NOT_CONFIGURED`, no connection attempt); audit redaction (`test_41`); the compromised value was never displayed during this work |

**Test-first evidence:** before any implementation, the same suite was run against unmodified V13 code (dangerous primitives mocked) and **32 tests failed**, confirming the vulnerabilities were real and detected.

**Final result (serial, isolated venv):** **44/44 passed, 0 skipped**, stable across repeated runs. No test executed a real shell command, browser, pyautogui action, camera, workstation lock or arbitrary file operation; every dangerous primitive was mocked to fail the test if reached. No temporary files were left behind.

## 3. Regression results

| Suite set | Interpreter | Result | Comparison |
|---|---|---|---|
| Full V8–V13 (98 suites, serial, one process each) | global (as in V13 acceptance) | **1965 passed / 16 failed / 8 skipped / 0 errors** | **Identical to V13 acceptance**: the same 16 failing tests (pre-existing V8 baseline); 0 new, 0 changed |
| 15 pre-V8 dashboard / legacy-tool suites (cost guard, router, V3.3, V4.x, V5.3.7.4, V6.x, V7.1) | isolated venv | **472 passed / 12 failed / 1 skipped** | Failing tests are exactly those failing on a `git archive` export of V13 run under the same venv (V4.1 ×6, V4 ×2, V5.3.7.4 ×2, V6.1 `test_91`, V4.2 `test_32`) |
| V14.1 security | isolated venv | **44/44** | new |

**Intended contract changes (test harnesses updated, assertions unchanged):**
- `test_dashboard_canonical_router` (10 tests) and 6 V3.3 / V4 / V6.1 tests made anonymous calls to routes that now require the owner session; they now authenticate via `v14_test_session.py`.

**Flake investigated:** `test_v61::test_110` fails intermittently depending on shared PostgreSQL queue state.
- V13 baseline: 3/8 isolated runs failed.
- Interleaved runs: V13 0/6, V14.1 0/6.
- Classified as **pre-existing**; unrelated to V14.1.

## 4. Performance — `doom_performance_audit.py --cycles 1000`

| Metric | V14.1 |
|---|---|
| Errors / duplicate actions | 0 / 0 |
| Approvals executed / computer actions | 10 / 10 |
| Threads baseline / max / end | 2 / 3 / 2 |
| RSS | 155.4 → 171.1 MB |
| Steady-state traced growth | 652.7 KB |
| Bounded structures (final window) | memory cache 5, perception 32, learning 16, runtime queue 0, outbox 9, inbox 9, gateway pending 0, facade routes 3, orchestrator refs 3, V8 pending store 22, experiences 64 active / 360 total (all identical to V13) |
| **13/13 bound checks** | **true** |
| Throughput | 27.24 cycles/s (V13 acceptance run: 24.25) |

Source: `DOOM_V14_1_PERFORMANCE_METRICS.json` (final live-validation run, §10).

**Throughput attribution:**
- An earlier V14.1 run under heavier machine load measured 16.92 cycles/s.
- Measured back-to-back under the same conditions, V13 achieved 16.42 / 17.36 and V14.1 achieved 17.03 / 16.98 cycles/s, with all bounds 13/13.
- **There is no V14.1 performance regression;** throughput tracks machine load.

## 5. Static security audit (working tree)

| Check | Result |
|---|---|
| `0.0.0.0` literals in servers / launchers | none |
| Wildcard CORS | none |
| `shell=True` / `create_subprocess_shell` / `os.system` in the web apps | none (one docstring mention) |
| Subprocess in the web apps | one call: the IDE terminal, off by default, argument vector, workspace cwd, timeout, audited |
| DB password default | removed |
| Secrets in V14.1 files | none |
| Frozen areas (`core/stt`, `core/voice`, `core/cinematic_voice.py`, `core/v10`–`v13`, `core/cognition`, `orchestration`, `memory`, `proactive`, `models`) | no V14.1 changes |
| HARD $0 | unchanged; no new dependency, provider or network path. The venv packages are a local test tool only. |

## 6. Credential handling

- The hardcoded default database password was removed. A missing `DB_PASSWORD` fails closed with a safe configuration error.
- The value was never printed, logged, put in a report, or staged.
- **Rotation: COMPLETED / VERIFIED.** The compromised credential (the removed literal, which remains in the published history of a **public** repository; history was not rewritten, per release rules) was rotated by the owner (§10).
  - The new credential is active and authenticates; the application connects.
  - The compromised credential is no longer valid (rejected).
  - V14.1 source contains no hardcoded credential, and neither value appears in any report, working-tree file or log.
- PostgreSQL accepts only loopback connections (`pg_hba.conf`, versions 17 and 18, scram-sha-256).

## 7. Compatibility impact

| Area | Impact |
|---|---|
| ASK plane (24 routes), V8 / V10–V13 behavior, voice / STT | **unchanged** (ASK suites `test_v626`, `test_v8_*` pass) |
| Dashboard UI | panels other than the 3 status reads require unlocking first (existing unlock form). The CSRF wrapper keeps the existing buttons working. The telemetry WebSocket connects only with a session (reload after unlock if the client does not reconnect). |
| IDE app | unlock in the dashboard first (shared session on `localhost`). Terminal is off by default (`DOOM_IDE_TERMINAL_ENABLED=1`). Workspaces are limited to `DOOM_IDE_WORKSPACE_ROOTS` (default: the DOOM project). |
| Agent buttons | "write file" → `DOOM_AGENT_WORKSPACE` only; "run in terminal" → disabled (fails closed) |
| `/api/dev/*` | disabled unless `DOOM_DEV_ENDPOINTS_ENABLED=1` |
| Legacy engine | conversation and read-only tools work; the 17 dangerous tools refuse unless invoked by an explicit authenticated owner route |
| Removed | `/api/ide/{run,write,read,files}`, IDE `/ws/terminal` (no callers) |
| Network exposure | loopback only unless `DOOM_*_HOST` + `DOOM_ALLOW_NETWORK_BIND=1` |

## 8. Remaining risks and known limitations (non-critical)

1. ~~Owner action: rotate the PostgreSQL password (§6).~~ **Done: rotated and verified (§10).**
2. **Voice identity:** `doom.py` voice requests still return `IDENTITY_REQUIRED` under V8. They fail closed safely. The trusted local identity provider is V14.2.
3. **Agent terminal disabled** until a per-command approval channel exists (V14.3).
4. **Legacy approval session binding** applies when the legacy request carried an identity. Identity-less legacy requests (voice with V8 off) bind to the configured owner only; the dangerous tools are quarantined regardless.
5. **The IDE terminal, when the owner enables it**, executes owner-typed commands by design. It is authenticated, CSRF-protected, workspace-scoped, time-limited and audited, but it is not sandboxed.
6. **Pre-existing environment limitation (global Python only):**
   - The global FastAPI 0.104.1 / Starlette 1.6.0 mismatch remains; it is pulled in by `mcp` → `sse-starlette`, is unrelated to V14.1, and was **not** fixed globally.
   - DOOM runs through the compatible, git-ignored project `.venv` (FastAPI 0.104.1 + Starlette 0.27.0). The dashboard runs there, localhost-only on `127.0.0.1:8000`, and V14.1 live validation was performed in that environment (§10).
   - `START_DOOM.bat` still uses the global interpreter.
7. **Not in V14.1:**
   - V8 pending-authorization store purge (the file has pre-existing uncommitted changes);
   - lazy DB import (V14.5);
   - approval consolidation (V14.3).
8. **The security audit trail is in-process** (bounded ring + logger), not durable.

## 9. Exact Git state

| Item | Value |
|---|---|
| Branch | `DOOM-V14` (local only, no upstream, not on `origin`) |
| HEAD / base | `a63da614736da1cf2348a38cfba8b7db32fa2b6d` (= `DOOM-V13-FINAL`) |
| Commits / pushes / tags | **none / none / none** (`DOOM-V13-FINAL..HEAD` = 0) |
| Staged | nothing |
| `DOOM-V13-FINAL`, `DOOM-FINAL`, `DOOM-V10` | unchanged (`a63da61`, `0b87f11`, `0b87f11`) |
| Pre-existing modified files | 23 / 23 byte-identical |
| Pre-existing untracked files | 152 / 152 present |
| V14.1 working-tree changes | 15 modified tracked + 12 new untracked (incl. reports and metrics); proposed commit set = exactly these 27 files |

## 10. Final live validation (2026-10-05)

| Step | Evidence | Result |
|---|---|---|
| Runtime | Dashboard started with the project virtualenv (`.venv`, git-ignored): FastAPI 0.104.1 + Starlette 0.27.0, fixing the pre-existing global mismatch caused by `mcp` → `sse-starlette` (Starlette 1.6.0). The global environment is unchanged. Listening on `127.0.0.1:8000` only. | PASS |
| Unauthenticated | Page loads; public `/api/status` 200; protected routes 401; foreign origin 403; no CORS grant to foreign sites; UI shows "ASK session: required" and "V7 computer session: none"; session cookie not readable by JavaScript | PASS |
| ASK unlock (performed by the owner in the UI) | `POST /api/proactive/session` 200, then authenticated session reads 200; 0 occurrences of the unlock secret in the server log | PASS |
| Authenticated harmless request ("Hello DOOM, what is your status?") | `POST /api/proactive/v8/command` 200 with the identity from the session; conversational reply, no `IDENTITY_REQUIRED`; no tool, quarantine or identity-error markers | PASS |
| Computer session | Idle by default. The owner briefly started an observe-only session after unlocking (window list only, no actions) and stopped it (`…/stop` 200). | PASS |
| Dangerous routes (live, no session) | agent terminal, agent write, `read_file?path=.env`, workstation lockdown, legacy approve, dev scaffold → all 401 | PASS |
| Security suite | `.venv\Scripts\python.exe -m pytest test_v14_1_security.py` → **44 passed** | PASS |
| V8–V13 regression (serial, dashboard stopped) | 98 suites, **1965 / 16 / 8 / 0**: identical to V13 acceptance, the same 16 historical V8 failures, 0 new; V9 voice 101/101 | PASS |
| Performance (1,000 cycles) | 0 errors, 0 duplicates, 10/10 approvals, threads 2→3→2, RSS 155.4→171.1 MB, **13/13 bounds**, 27.24 cycles/s (V13 acceptance run: 24.25) | PASS |
| Static audit | 27 V14.1 files: no eval/exec, no shell fallback, no browser automation, no new network or paid dependency, no credential literals; the removed credential appears in none of them; frozen areas 0 diffs; HARD $0 preserved | PASS |
| Database credential | Hardcoded default removed; missing value fails safe. **Rotated by the owner** with a scripted procedure that never displayed either value: new random password (32-byte token) applied by `ALTER ROLE` with statement logging suppressed, `.env` `DB_PASSWORD` replaced atomically. Script result: new credential authenticates YES, old credential rejected YES, `PASSWORD_ROTATION_SUCCESS`. Independent checks: live value ≠ published value; application connects; 6 core tables accessible (V5 / V6 / V8 stores); dashboard restarts and connects; the new value appears in no working-tree file (988 scanned) and in no log; staging files removed. | **ROTATED / VERIFIED** |
| Post-rotation ASK unlock (owner, in the UI) | Dashboard restarted after rotation and connected with the rotated credential (0 authentication errors). `POST /api/proactive/session` 200 **after** the rotation, so the database-backed ASK session store works with the new credential. | PASS |
| Post-rotation authenticated request ("Hello DOOM, what is your status?") | `POST /api/proactive/v8/command` 200 with the identity from the session (3 authenticated commands, all 200); conversational SUCCESS reply; 0 `IDENTITY_REQUIRED`, quarantine or dangerous-tool markers; none of the 7 configured secret values (ASK unlock, DB password, tokens) appears in the server log. | PASS |
| Post-rotation computer session | The owner started an observe-only session from the UI (window list read only; 0 bind / authorize / action / approval requests) and stopped it (`…/stop` 200). It is back to "none"; nothing executed. | PASS |
| Residual (informational) | Pre-existing tracked `config_example.txt` still contains the **old, now-revoked** value: no longer a working credential, but it should be replaced with a placeholder in a later change. `tools/developer_tools.py` contains only generic sample `DATABASE_URL`s inside the project-scaffolder template (neither DOOM credential). The `postgres` role is server-wide: other databases on this server (`demo_riyansh`, `riyansh_local`) need their configs updated if they connect as `postgres`. | INFO |

## 11. Decision

**PASS.**
- **Critical security acceptance: PASS.** All critical contracts hold:
  - no anonymous shell, Python, filesystem, computer or browser control;
  - WebSocket Origin enforced;
  - no wildcard credentialed CORS;
  - legacy dangerous tools quarantined by default;
  - no hardcoded credential;
  - identity not spoofable;
  - legacy token mandatory;
  - all tests mocked and refusal-oriented.
- **PostgreSQL credential rotation: COMPLETED / VERIFIED** (§6, §10).
- **Non-critical documented limitation:** contracts 25–26 are PARTIAL (legacy approval session binding → V14.3).
- **Other non-critical limitations (§8):** voice identity → V14.2; agent terminal → V14.3; in-process audit trail; the pre-existing global FastAPI/Starlette mismatch (DOOM runs via `.venv`).
- **Overall V14.1 decision: PASS.**

**Freeze readiness: READY FOR LOCAL FREEZE.** All freeze criteria are met: password rotated; 44/44 security tests; dangerous routes and legacy tools fail closed; authenticated dashboard works; no new V8–V13 regressions; 13/13 performance bounds; static audit passes; V13 unchanged.
