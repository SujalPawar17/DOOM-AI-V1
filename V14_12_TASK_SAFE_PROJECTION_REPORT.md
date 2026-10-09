# DOOM V14.12 — Task API Safe Projection & Approval Secret Isolation: Implementation Report

**Date:** 2026-10-09 · **Branch:** DOOM-V14-2 · **Base:** `aed0068` (`V14.11-FREEZE`)

## 1. Scope

Narrowly scoped security-hardening release. Closes the defense-in-depth gap identified during
V14.11's follow-up audit: dashboard task APIs serialized internal `Task`/`TaskStep` objects without
field filtering, including (when a task is paused awaiting approval) the live `operation_token`
`approve_task_action()` validates via `hmac.compare_digest`. The task engine and approval
architecture themselves are untouched.

## 2. Exposure paths found (4, not 2)

The brief named two routes; the audit found two more by tracing every call site of
`task_engine.get_active_task_dict()`/`get_history_dicts()`/`get_resumable_tasks()`/`get_task_by_id()`
in `dashboard/server.py`:

1. `GET /api/tasks` — `active_task` + `history`, both raw `Task.to_dict()`.
2. `GET /api/tasks/{task_id}` — raw `Task.to_dict()`.
3. `GET /api/tasks/resumable` — list of raw `Task.to_dict()` (confirmed: no frontend consumer exists
   today for this route at all, but the exposure was real regardless).
4. **`WS /ws/telemetry`** — broadcasts `active_task: task_engine.get_active_task_dict()` **every
   1.5 seconds** to every connected, authenticated session. This is the most severe of the four: for
   the entire duration a task stays `WAITING_FOR_APPROVAL`, the live `operation_token` would be
   retransmitted roughly once every 1.5s.

## 3. Exact fields exposed vs. filtered

Confirmed by reading `core/task_engine.py` directly (not assumed from field names):

- **`pending_tool_call`** (only present while `WAITING_FOR_APPROVAL`): `{name, args, operation_id,
  operation_token, timestamp, requester_owner, requester_session}` — `operation_token` is the exact
  secret `approve_task_action()` checks via `hmac.compare_digest` (`core/task_engine.py:451-454`).
  Reachable from real production code, not just tests: `core/cognition/bridge.py:237` calls
  `task_engine.require_user_approval(...)`.
- **`plan`/`checkpoint`** — internal execution/resume state, arbitrary dicts.
- **`TaskStep.tool_args`/`tool_output`/`artifacts`** — can carry real user content (file paths, file
  contents, command text, and in the worst case other credentials a tool call happened to touch).
- **Severity, precisely stated**: `approve_task_action()` independently binds `approver_owner`/
  `approver_session` to the task's own `requester_owner`/`requester_session` (re-verified unchanged,
  `test_v14_1_security.py`), so in today's single-owner deployment this was not a cross-privilege
  exploit — only the legitimate owner's own session could ever read the token. It remains a genuine
  defense-in-depth violation (the project's own stated principle elsewhere: "knowing an approval
  hash/grant is never authorization") and a real risk if DOOM ever supports multiple owners or a
  session is ever read by something other than its legitimate owner.

**Public allowlist** (`core/task_engine.py`, new `PUBLIC_TASK_FIELDS`): `task_id, goal, status,
progress, current_step, created_at, start_time, duration_ms, result, error, tools_used` plus `steps`
reduced to `PUBLIC_TASK_STEP_FIELDS`: `index, description, status`. Validated against real schema
*and* real, current frontend usage (`dashboard/static/js/app.js`'s `loadTasksView()` and the WS
`active_task` handler) — every field the existing UI actually reads is present; nothing extra was
added "just in case."

## 4. Architecture

`task_dict_to_public_dict()`/`task_step_to_public_dict()` (new, `core/task_engine.py`) are an
**explicit allowlist, never a blocklist** — they only ever read the named fields out of an
already-serialized dict, so a field added to `Task`/`TaskStep` in the future is excluded by default
rather than leaked by default (this is what makes required test #13 — "future fields cannot leak" —
provable by construction, not by enumeration).

`Task.to_dict()`/`asdict()` and `TaskEngine`'s existing `get_active_task_dict()`/
`get_history_dicts()`/`get_resumable_tasks()`/`get_task_by_id()` are **entirely unchanged** — other
internal callers (`approve_task_action()`, the legacy approval/resume path, existing tests) keep
receiving the full internal shape they already depended on. Only the four dashboard-facing call
sites in `dashboard/server.py` now pass their output through the new projection before it reaches a
response body. This is deliberately NOT implemented by filtering inside `task_engine.py`'s existing
methods, to avoid any risk to their other callers.

## 5. Approval semantics — verified unchanged, not just "not edited"

`approve_task_action()`, token generation (`_new_pending_approval`), owner/session binding, and
`require_user_approval()` were not touched. Verified directly (not just by diffing): a fresh
`TaskEngine` instance, a real `require_user_approval()` call, and `approve_task_action()` with the
real token still succeeds; wrong token, missing token, and token reuse after first consumption are
all still rejected exactly as before.

## 6. Tests and mutation results

New file: **`test_v14_12_task_safe_projection.py`, 22 tests**, covering all 13 required scenarios:
safe fields present on a normal task (1); `operation_token` absent from a `WAITING_FOR_APPROVAL` task
(2); `pending_tool_call` absent entirely, not merely redacted (3); raw `plan`/`checkpoint` never
serialized (4), including nested step-level `tool_args`/`tool_output`/`artifacts` (4b); an unknown
future field injected into an already-serialized dict is never passed through, and the allowlist
itself is pinned as a fixed tuple independent of a dict's own keys (5); all four call sites
(`/api/tasks`, `/api/tasks/{id}`, `/api/tasks/resumable`, the WS broadcast) verified end-to-end
through the real route/middleware code to never leak the token (6-7c); unauthenticated rejection
re-verified (8); a full real approval flow (valid token succeeds; wrong token, missing token, reused
token, and owner/session-mismatch binding all still rejected, (10-11d); the exact fields the real
frontend consumes are a verified subset of the new allowlist (12-12b); a simulated future `Task`
field cannot leak through the projection by construction (13); `None`/missing-key inputs handled
without raising.

**2 manual mutations**, each applied, confirmed to break the test, reverted, re-verified
byte-identical:

| # | Mutation | Result |
|---|---|---|
| 1 | Make `task_dict_to_public_dict` a passthrough (reintroduce raw serialization) | 10 tests failed, across every exposure path and the future-field guard |
| 2 | Filter top-level task fields but pass through raw `steps` unfiltered | 1 test failed (exactly the nested-step-secrets test) |

**Regression investigation, two apparent failures, both confirmed pre-existing by direct
reproduction** (not dismissed without evidence):
- `test_v42_hardening.py::test_32_no_duplicate_orchestrator` and 9 failures across
  `test_v33_reliability.py`/`test_v41_production_integration.py`/`test_v4_cognitive.py` — both
  `core/task_engine.py` and `dashboard/server.py` were reverted to their exact `HEAD` content and the
  identical failures reproduced with zero changes applied. Confirmed pre-existing, unrelated to this
  phase. My actual edits were then restored and verified byte-identical via `diff`.
- `test_v62_emitters.py::test_lifecycle_flag_off_no_signal` — failed once in a sequential background
  run (with a Postgres query hint in the output), then passed cleanly on an immediate re-run of the
  same file with zero code changes in between. Confirmed as pre-existing test flakiness (the file's
  own docstring: "Real TaskEngine / lifecycle / PostgreSQL path") tied to shared local database state
  across this session's many test invocations, not to this diff — I neither modified `TaskEngine`'s
  behavior nor anything `proactive/emitters.py` depends on.

**Named V14 suites** (`.venv/Scripts/python.exe`, individually): `test_v14_1_security.py` (44+47),
`test_v14_2_identity.py` (38+10), `test_v14_3_1_approvals.py` (43+59),
`test_v14_3_2_dashboard_approval.py` (39+24), `test_v14_3_3_approval_execution.py` (55+38),
`test_v14_4_supervised_cognitive_os.py` (49+9), `test_v14_6_final_audit.py` (16),
`test_v14_7_8_truthfulness_hardening.py` (46), `test_v14_8_voice.py` (31),
`test_v820_dashboard_audio_controls.py` (11), `test_v86_task_state.py`/`test_v87_task_ledger.py`
(confirming the separate, inert `orchestration/task/*` system is unaffected) — all green.

**Full regression** (`tools/serial_regression.py`):
```
TOTALS: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0} across 98 suites
(baseline: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0, 'suites': 98})
NEW FAILURES (0): []
FIXED KNOWN (0): []
```
Identical to the established baseline.

## 7. Real local verification

1. **Real WebSocket payload inspection (not mocked business logic)**: the actual,
   unmodified `websocket_telemetry_endpoint()` coroutine was invoked directly against a worst-case
   task — `WAITING_FOR_APPROVAL`, a real `operation_token`, a `plan`, a `checkpoint`, and a step
   carrying raw `tool_args`/`tool_output`/`artifacts` with embedded fake secrets. The genuine
   transmitted payload (printed in full) contains none of: `pending_tool_call`, `operation_token`,
   `plan`, `checkpoint`, `tool_args`, `tool_output`, `artifacts`, `requester_owner`/`session`, or any
   of the embedded secret strings.
2. **Real frontend compatibility**: the actual, unmodified `loadTasksView()` function body
   (`dashboard/static/js/app.js`, untouched by this phase) was extracted and executed in a Node `vm`
   sandbox against the new safe-projected response shape — both the active-task card and the history
   grid render correctly, with no `undefined`/missing-field artifacts.
3. Both used the real, shipped code — not a reimplementation of either side.

## 8. Security verification

- No authorization/execution path added or changed; `approve_task_action()` and its owner/session
  binding independently re-verified intact.
- `core/v14/http_boundary.py`, `dashboard/ask_session.py`, `core/v14/approvals.py`, and
  `proactive/store.py`'s approval tables are entirely untouched.
- Token generation (`secrets.token_hex` + SHA-256), single-use consumption, and
  `hmac.compare_digest` comparison are unchanged.
- No secret value appears anywhere in this report, the test file, or any log produced during
  verification (test fixtures use clearly-synthetic placeholder strings).

## 9. Files changed

- Modified: `core/task_engine.py` (new, additive `task_dict_to_public_dict()`/
  `task_step_to_public_dict()`/`PUBLIC_TASK_FIELDS`/`PUBLIC_TASK_STEP_FIELDS` — no existing method
  changed), `dashboard/server.py` (4 call sites updated to use the projection; staged via `git add -p`,
  owner's unrelated Groq/NVIDIA wording hunks left exactly as uncommitted as before).
- New: `test_v14_12_task_safe_projection.py` (22 tests), `V14_12_TASK_SAFE_PROJECTION_REPORT.md`.
- Not touched: `core/v14/approvals.py`, `core/v14/http_boundary.py`, `dashboard/ask_session.py`,
  `proactive/store.py`, `orchestration/task/*`, `orchestration/audit/*`, `core/model_router.py`,
  `core/v14/provider_policy.py`, `dashboard/static/js/app.js`, Cost Guard, the executor, V9 voice, STT.

## 10. Remaining limitations

- `/api/tasks/resumable` has no current frontend consumer; it was still safe-projected for
  consistency and because the route is reachable regardless.
- The underlying single-owner limitation (no owner column on `Task`/task history) is unchanged —
  this phase closes the *field-exposure* gap, not the pre-existing lack of row-level owner isolation
  on this legacy subsystem (same caveat already documented in V14.11's report for the same data).
