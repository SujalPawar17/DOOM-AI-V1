# DOOM V14.11 — Real Activity Intelligence: Implementation Report

**Date:** 2026-10-09 · **Branch:** DOOM-V14-2 · **Base:** `62939e7` (`V14.10.1-FIX`)

## 1. Scope

Enrich the dashboard's Recent Activity feed, which previously only logged typed commands
client-side, with genuine, evidence-backed events from DOOM's existing canonical records —
without creating a second source of truth, without touching Current Work, and without any new
database, paid API, or duplicate store.

## 2. Audit findings (Phase 1)

A read-only audit inventoried every candidate source with file:line evidence, not assumption. Key,
load-bearing findings (several corrected an initial assumption after direct verification):

- **`core.task_engine`'s task history is NOT terminal-only.** `TaskEngine.create_task()` inserts a
  task into `_task_history` **immediately on creation** (status `CREATED`) and mutates the *same*
  object in place as it runs — `get_history_dicts()` therefore also contains the currently *active*
  task (already shown by the existing Active Task card). This was wrong in an earlier assumption and
  corrected by reading `core/task_engine.py` directly: filtering to terminal statuses only is
  **load-bearing**, not cosmetic — without it, the feed would duplicate the Active Task card and
  could show a stale, mid-transition status.
- **`Task.created_at`/`updated_at` are not usable timestamps.** They're formatted `"%H:%M:%S"` with
  no date component and cannot be converted back to a genuine absolute time. `start_time` (a real
  `time.time()` float) is used instead.
- **`list_hud_approvals()` never selects a creation timestamp** — only `valid_until` (expiry). Rather
  than modify that existing, tested function (used by the already-shipped `/api/proactive/approvals`
  route) a **new, separate, additive** method was added instead (`list_recent_approvals_for_activity`)
  — zero risk to the existing function or its callers/tests.
- **`core.task_engine`'s raw dict already leaks `pending_tool_call`** (containing an approval
  `operation_token` and raw tool args) to the browser today via `/api/tasks`/`/api/tasks/{id}`
  (`asdict()`, no redaction). This is a **pre-existing issue, out of this phase's scope to fix**
  (touching `/api/tasks` itself wasn't requested and carries its own risk) — flagged here, not
  silently carried forward: this phase's own projection never re-exposes that field; it reads only
  `task_id`/`goal`/`status`/`start_time` from the history dicts.
- **Proactive Approvals (the "V8 Ask" plane) is feature-flagged off by default**
  (`PROACTIVE_ASK_ENABLED`, default `False`) — confirmed live against this environment: the new
  route genuinely reports `"approvals": "disabled"` here, not an error.
- **Neither `core.task_engine`'s `Task` nor the `episodic_memory` table has an owner column at all**
  — same pre-existing single-owner pattern as their existing routes (`/api/tasks`,
  `/api/memory/episodes`). Only `world_approval_requests` (proactive approvals) is genuinely
  owner-scoped at the SQL layer.
- **`orchestration/task/*` and `orchestration/audit/*`** are architecturally the cleanest candidates
  (owner-scoped by construction, redacted at write time, a dedicated owner-filtered query module
  already exists) but are **entirely inert under default configuration** (three separate feature
  flags, all default off) and not wired into the dashboard anywhere — excluded; documented as a
  future option if those systems are ever turned on, not built on top of an inactive system now.
- **Conversation history** has no persistence (in-process only, lost on restart) and no existing read
  API at all — building one would be new work end-to-end, not an enrichment of an existing read path;
  excluded.
- **Command logs** (`/api/logs`) return fully unredacted raw command/response text, have no owner
  column, and hardcode `"status": "SUCCESS"` regardless of outcome — the single riskiest existing
  source surveyed; excluded, not built upon.

## 3. Source-of-truth decisions (Phase 2/4)

Included: **task history** (terminal statuses only), **episodic memory**, **proactive approvals**
(when enabled). A unified, read-only projection — never a second source of truth; every field is
read straight from an existing store.

```
{id, category: "task"|"approval"|"episode", status: <honest lifecycle label>,
 title: <truncated, real text>, timestamp: <real epoch float>, source: <which store>}
```

No progress percentages, no invented descriptions, no project associations — only fields the real
record actually supports.

## 4. Architecture and deduplication strategy (Phase 3)

- `dashboard/recent_activity.py` (new): per-source extraction functions, each defensively filtering
  out any record missing a genuine, real timestamp or a genuine terminal status — **never
  fabricating** a time or a status.
- A stale `PENDING` approval (its own `valid_until` already in the past) is relabeled `Expired` —
  derived from the record's *own* field, never guessed, addressing "avoid presenting stale records
  as active" directly.
- **Deduplication**: if a task and an episode share the same normalized goal text within 10 seconds,
  the task entry (richer, more precise status) is kept and the episode dropped. Deliberately
  conservative — a similar goal *outside* the time window is treated as a genuinely separate, repeated
  action and never silently merged.
- **Partial-failure isolation**: each of the three sources is fetched in its own `try/except`; one
  failing source is reported `"unavailable"` in the response without breaking the others.
- Route: `GET /api/activity/recent` (`dashboard/server.py`), gated by the same
  `SecurityBoundaryMiddleware` as every other dashboard API (not the separate ASK-plane check) —
  consistent with `/api/work_context`/`/api/tasks`/`/api/memory/episodes`.
- Frontend: `loadRecentActivity()` (`dashboard/static/js/app.js`) fetches **exactly once**, at
  initial page load — deliberately **not** re-fetched on every Home-view-switch (unlike
  `loadWorkContext()`), since this function only ever appends rows and repeated fetches would
  duplicate them; task/approval/episode history also doesn't change moment-to-moment the way live
  IDE/git state does. The pre-existing, untouched `addHomeActivity()` client-side mechanism keeps
  prepending newly-typed commands above these rows, since a just-typed command is always more recent
  than any historical backend record.

## 5. Security and correctness findings (Phase 3/Phase 6 security review)

- No new authorization/execution path: verified live (patched `stash_pending_plan`/`execute_plan` to
  raise; neither fired across a real request to the new route).
- No secret-shaped content in the response: verified (`csrf`, `param_hash`, `binding_hash`,
  `decision_session_id`, `action_hash`, `operation_token`, `pending_tool_call`, `session_id_hash`,
  `password`, `secret` all absent).
- `list_recent_approvals_for_activity()` returns an even narrower field set than the existing,
  already-filtered `/api/proactive/approvals` route (no `param_hash`/`binding_hash`/
  `csrf_binding_id`/`decision_session_id`/`action_hash`/`owner_id` at all).
- Owner isolation: genuine for approvals (SQL `WHERE owner_id = %s`, verified via `TestClient` that
  the real authenticated owner_id reaches the query); documented, not silently hidden, as absent for
  task history and episodic memory (no owner column exists upstream — same pre-existing limitation as
  their existing routes).
- No authorization bypass, no approval creation, no execution, no shell/IDE/browser automation, no new
  background polling (fetched once, on load).
- Current Work (`core/v14/work_context.py`) is never imported by `dashboard/recent_activity.py`
  (verified via AST inspection, not a substring check) — the two concepts stay fully separate.

## 6. Tests and mutation results (Phase 5)

New file: **`test_v14_11_recent_activity.py`, 28 tests** covering: genuine activity with accurate
lifecycle labels (1), exclusion of non-terminal task statuses — the real bug the audit found (2);
missing-timestamp/missing-goal defensive skipping for all three sources (3-4, 6-7, 11); stale-PENDING
relabeling to Expired, and a still-valid PENDING staying Pending (9-10); duplicate-event handling in
both directions — same-goal-close-in-time merges, same-goal-far-apart and different-goal-close-in-time
both preserved (12-14); chronological ordering, genuinely empty activity, one source failing without
breaking the others, approvals' default-disabled state reported honestly, and limit bounding (15-19);
authenticated vs. anonymous, real owner_id reaching the approvals query, no secret leakage, and no
execution/approval side effects (20-24); Current Work/Recent Activity separation via AST import check
(25); frontend wiring — exactly one fetch call (not per Home-switch), no fabricated row on a
locked/failed fetch, and `addHomeActivity()` left completely untouched (26-28).

**3 manual mutations**, each applied, confirmed to break exactly its target test, reverted and
re-verified byte-identical:

| # | Mutation | Result |
|---|---|---|
| 1 | Remove the terminal-status filter (reproduce the active-task leak) | 1 failed (exactly the test pinning this real bug) |
| 2 | Disable deduplication entirely | 1 failed (exactly the same-goal-close-in-time test) |
| 3 | Remove the stale-PENDING-expiry relabeling | 1 failed (exactly the targeted test) |

**Regression**: touched dashboard/Work-Context suites re-run together — 101 passed, 0 failed. Named
V14 security/identity/approval/truthfulness/voice suites plus `test_v86_task_state.py`/
`test_v87_task_ledger.py` (confirming the deliberately-untouched, inert `orchestration/task/*` system
is unaffected) and `test_v51_memory.py` — all green; `test_dashboard_canonical_router.py`'s 3
pre-existing, unrelated failures (confirmed in V14.10/V14.10.1, untouched by this diff) are unchanged.

**Full regression** (`tools/serial_regression.py`):
```
TOTALS: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0} across 98 suites
(baseline: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0, 'suites': 98})
NEW FAILURES (0): []
FIXED KNOWN (0): []
```
Identical to the established baseline.

## 7. Real local verification (Phase 6)

Real, non-mocked verification at two levels:

1. **Real code execution (Node)**: the actual, shipped `loadRecentActivity()` function body was
   extracted verbatim (not reimplemented) and executed in a Node `vm` sandbox with a mocked DOM/
   `fetch`, confirming genuine output for three real scenarios: populated (correct dot-tone classes,
   text, and time formatting), genuinely empty (empty-state placeholder survives, 0 fabricated rows),
   and ASK-locked/401 (same — no error row invented).
2. **Real server process**: a second, independent instance of `dashboard.server:app` was started on
   `127.0.0.1:8771` (not the owner's port, no browser opened) — confirmed anonymous
   `GET /api/activity/recent` is rejected (403, origin boundary) and the new static JS/CSS serve
   correctly from disk on a real running process. Shut down immediately after; the owner's own
   `dashboard\run_dashboard.py` instance (PID unchanged throughout, confirmed via `Get-NetTCPConnection`
   before and after) was never touched.
3. **Real database**: the authenticated-route `TestClient` tests ran against the actual local
   Postgres instance (not a mock), returning genuine pre-existing `episodic_memory` rows.

No pixel-rendered screenshot was taken — no such tool is available to this agent, and launching a
browser on the owner's desktop for an unattended check remains out of scope (same documented
position as V14.10).

## 8. Remaining limitations

- Task history and episodic memory have no owner isolation at the data layer (pre-existing,
  documented, not introduced here).
- `core.task_engine`'s `/api/tasks`/`/api/tasks/{id}` routes still leak `pending_tool_call` (including
  an approval token) to the browser today — a real, pre-existing issue, out of this phase's scope,
  flagged for a future justified fix.
- Proactive Approvals only contributes when `PROACTIVE_ASK_ENABLED=1` is set by the owner (default
  off) — reported honestly as `"disabled"`, not fabricated as empty-but-healthy.
- `orchestration/task/*`/`orchestration/audit/*` remain unused by this feed (inert by default,
  undocumented future option if ever enabled).
- Deduplication is a best-effort, conservative heuristic (goal-text + 10s window), not a guaranteed
  exact match — documented, not hidden.

## 9. Files changed

- New: `dashboard/recent_activity.py`, `test_v14_11_recent_activity.py`,
  `V14_11_REAL_ACTIVITY_INTELLIGENCE_REPORT.md`.
- Modified (staged via `git add -p`, owner's unrelated Groq/NVIDIA wording hunks in `dashboard/
  server.py` and `dashboard/static/js/app.js` left exactly as uncommitted as before): `dashboard/
  server.py` (new `GET /api/activity/recent` route only), `dashboard/static/js/app.js`
  (`loadRecentActivity()` + 2 call-site wiring lines only).
- Modified (fully this phase's own work): `proactive/store.py` (new, additive
  `list_recent_approvals_for_activity()` — `list_hud_approvals()` itself untouched), `dashboard/
  static/css/style.css` (3 new `.hai-dot-*` tone rules, existing tokens only).
- Not touched: `core/v14/work_context.py`, `core/task_engine.py`, `core/v14/http_boundary.py`,
  `dashboard/ask_session.py`, `orchestration/task/*`, `orchestration/audit/*`, Cost Guard,
  authorization, the executor, V9 voice, STT, `core/model_router.py`, `core/v14/provider_policy.py`.
