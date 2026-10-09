# V14.14 — Dashboard Log Safety and Truthfulness Fix

**Branch:** DOOM-V14-2 · **Baseline:** `V14.13-FIX` (`37309c9`) · **Status:** FIXED, tagged `V14.14-FIX`

## Background

V14.11's audit of `dashboard/recent_activity.py` documented, but deliberately excluded from that
phase's scope, a sibling defect: `GET /api/logs` (`dashboard/server.py`) returned raw, unredacted
`user_command`/`response_text` straight from the `command_logs` table, and hardcoded
`"status": "SUCCESS"` for every single row. The follow-up read-only "Next Work Selection" audit
confirmed the same unredacted-free-text pattern also existed in `recent_activity.py`'s own
task/episode `title` construction (self-flagged in V14.11's own report, never fixed), and
recommended this as the single highest-value next task. The owner approved it as Candidate #1,
scoped to exactly: free-text redaction in both places, and honest handling of unknown command
status (never fabricated, never silently defaulted to either success or failure styling).

## What was found

1. `dashboard/server.py GET /api/logs` (lines ~417-440 pre-fix): `user_command` and
   `response_text` were returned to the browser completely unredacted. `"status": "SUCCESS"` was
   hardcoded for every row, even though the `command_logs` schema (confirmed via
   `database/postgres_db.py log_command(user_command, response_text, tools_used=None,
   latency_ms=0.0)` and its table DDL) has **no outcome column at all** — the field was never a
   lazy read-side shortcut, it was fabricated from nothing.
2. `dashboard/recent_activity.py`'s `_task_items()`/`_episode_items()` built the Recent Activity
   `"title"` field directly from free-text `goal`, with the same no-redaction gap.
3. `dashboard/static/js/app.js`'s `refreshAuditLogs()` derived `isSuccess` from
   `(l.status || '').toUpperCase() === 'SUCCESS'` — a binary split with no third state, so if the
   backend's fabricated `"SUCCESS"` were simply removed without a frontend change, every row would
   have silently flipped to the opposite fabrication (always red/ERROR) instead of becoming honest.

## Fix

**A. `dashboard/server.py`** — added `_redact_if_sensitive()`, applied to `user_command` and
`response_text` before they leave `GET /api/logs`; `"status": "SUCCESS"` replaced with
`"status": None`. No database migration, no schema change.

**B. `dashboard/recent_activity.py`** — added its own `_redact_if_sensitive()` (same pattern,
separate module so neither file imports dashboard-server internals), applied only to the `"title"`
field in `_task_items()` and `_episode_items()`. `_approval_items()` is untouched — its title is
built from structured `action_type`/`risk_class`, not free text, matching the approved scope.
`_normalize_goal()` (used for cross-source task/episode dedup matching) is still computed from the
**original**, pre-redaction `goal` — redacting before normalizing would make two different
sensitive goals both collapse to `"[redacted]"` and incorrectly collide as duplicates.

**C. `dashboard/static/js/app.js`** — `refreshAuditLogs()`'s status derivation now has a genuine
third branch: `hasStatus` (null/undefined/blank → false). A missing status renders neutral
`"Unknown"` with no `success`/`error` CSS class (falls back to the pre-existing default muted pill
styling already in `style.css`) and a neutral dot icon/color — never defaulted to either
success-green or error-red. Any status the backend actually records still renders exactly as
before. The status label is now also passed through `escapeHtml()` (previously it was not).

## Redaction mechanism and its limitation (stated plainly, not assumed complete)

Both modules reuse the existing, already-used
`orchestration/conversation/context.py:exclude_sensitive_text()` gate via a tiny local wrapper —
**not** `sanitize_context_text()`, which wraps the same gate with whitespace normalization and a
280-char truncation; reusing that would have silently changed `/api/logs`' existing untruncated
output beyond the approved "redact only" scope. The wrapper guards the gate's own quirk (blank
text is itself "excluded" by `exclude_sensitive_text()`) so an empty field is never mislabeled
`"[REDACTED]"`.

`exclude_sensitive_text()` is a **keyword/pattern-proximity filter** — `_EXCLUDE` (api_key,
bearer, password, cookie, csrf_token, session_id, authorization, `-----BEGIN`, etc.), `_SQLISH`
(SELECT/INSERT/UPDATE/DELETE...FROM), `_DB_IDISH` (memory_id/row_id/uuid=value). It is **not a
secret-VALUE-shape detector**: a standalone high-entropy string with no adjacent keyword (e.g. a
bare API key pasted with no `api_key=`/`Bearer` prefix) passes through unredacted. This is
verified directly by `test_4_documented_limitation_bare_secret_with_no_keyword_is_not_caught` and
`test_v821_continuous_context.py::test_13_secret_filtering` (existing, unmodified, indirect
coverage of the same gate) — not a regression introduced here, a standing property of the reused
utility.

## Tests

`test_v14_14_dashboard_log_safety.py` — 21 tests:
- Redaction helper unit tests (both modules): sensitive text redacted, ordinary text passes
  through unchanged, blank text stays blank, the bare-secret limitation is demonstrated (not
  hidden).
- Dedup-correctness: task/episode title redacted but `_goal_norm` is not; two distinct sensitive
  goals never collide after redaction; `_approval_items()` confirmed untouched.
- Route-level (`/api/logs`, `/api/activity/recent`): sensitive content redacted, ordinary content
  readable, `status` never fabricated, no new secret-bearing field introduced, anonymous requests
  rejected on both routes (the existing, unmodified `SecurityBoundaryMiddleware` default-deny
  boundary — confirmed untouched).
- Frontend: a real Node execution of the actual shipped `refreshAuditLogs()` derivation lines
  (verbatim string-extracted from `app.js`, not reimplemented) against synthetic `status` values —
  `null`/`undefined`/`''` all produce the neutral `Unknown` branch with no CSS class; `'SUCCESS'`
  and any other recorded value still produce the original success/error branches unchanged.

**Mutation check:** backed up the pre-fix `server.py`/`recent_activity.py`/`app.js`, restored them,
re-ran the 21 new tests → **7 failures + 18 errors** (both genuine behavioral regressions and
`AttributeError`s from the missing `_redact_if_sensitive` helpers). Restored the fix → `diff`
confirmed byte-identical to the pre-mutation fixed copies, tests green again.

## Validation

- New focused tests: 21/21 pass (re-run fresh multiple times across this session, including once
  immediately before this release).
- Named suites — `test_v14_11_recent_activity.py` (28), `test_v14_1_security.py` (44),
  `test_v14_2_identity.py` (38), `test_v14_3_1_approvals.py` (43),
  `test_v14_3_2_dashboard_approval.py` (39), `test_v14_3_3_approval_execution.py` (55),
  `test_v14_4_supervised_cognitive_os.py` (49), `test_v14_6_final_audit.py` (16),
  `test_v14_7_8_truthfulness_hardening.py` (46), `test_v14_10_dashboard_intelligence.py` (20),
  `test_v14_10_1_dashboard_runtime_diagnosis.py` (15), `test_v14_12_task_safe_projection.py` (22),
  `test_v14_13_model_indicator_consistency.py` (7) — all green, re-run fresh.
- `tools/serial_regression.py`: **1967 passed / 14 failed / 8 skipped / 0 errors** across 98
  suites, identical to baseline, **0 new failures, 0 fixed known** — run twice during this work,
  most recently immediately before this release with no file changes in between.

## Scope discipline and repository preservation

`dashboard/server.py` and `dashboard/static/js/app.js` each carried a pre-existing, separately
uncommitted hunk unrelated to this phase — the owner's Groq→NVIDIA provider-priority wording swap
(two lines in `server.py`'s `get_agent_models()` docstring/`desc`, one comment line in `app.js`).
Both hunks are in different, non-adjacent locations from this phase's own changes. Staged via the
same hash-object/update-index blob-construction technique established in V14.13: the exact intended
commit content (HEAD plus only this phase's edits, verified by diff to contain nothing else) was
written directly into the git object store and the index pointed at it, leaving the working-tree
files — which still carry both this fix and the owner's wording, correctly coexisting — completely
untouched. `core/model_router.py` and `core/v14/provider_policy.py` (the owner's unrelated
Groq/NVIDIA routing work) were not opened or modified at all. `core/voice/` — no changes (frozen
V9 untouched). `V14.13-FIX` — commit hash unmoved.

## Not fixed / explicitly out of scope

- The keyword-proximity redaction limitation itself (bare secrets with no adjacent keyword) is not
  closed by this phase — closing it would require a value-shape (entropy/format) detector, a
  materially larger change than "redact only" approved here.
- Command logs still have no real per-row outcome captured at write time; this phase stops
  fabricating a false one, it does not add new outcome tracking (would need a schema migration and
  `core/orchestrator.py` changes — explicitly out of scope per the approved boundaries).
