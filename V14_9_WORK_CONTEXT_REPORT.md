# DOOM V14.9 — Work Context: Implementation Report

**Date:** 2026-10-08 · **Branch:** DOOM-V14-2 · **Base:** `fdead7c` (`V14.8.3-FIX`)

## 1. Problem

DOOM had no notion of "what is the owner actually doing right now." A question like "what am I
working on?" had no deterministic answer and would have gone to the local model, which can only
fabricate a plausible-sounding answer (exactly the class of risk V14.7.8's truthfulness guard exists
for, just one level higher up: inventing a *current task* instead of inventing a *completed action*).

## 2. What already existed and was reused (no parallel systems)

- **Git, read-only:** `core/v12/integrations/connectors.py:LocalGitConnector` (`status`/`current_branch`/
  `log`; `subprocess.run(shell=False, ...)`, 4 s timeout). All three actions are `risk="LOW"` and
  non-mutating, so `IntegrationGateway.invoke()`'s own rule (`needs_approval = action.mutates or risk
  >= MEDIUM`) means they run with **no approval prompt** — confirmed by reading `framework.py`, not
  assumed. `core/v14/work_context_git.py` is a thin, ~40-line wrapper that registers this connector
  against one resolved directory and shapes the answer; it adds no new git-execution path.
- **Context Fusion's existing extension point:** `fuse_context(..., context: Optional[Dict])` / V12's
  `compose_caller_context(primary, perceptual, learned)` already merge context sources by precedence
  (`primary` wins). Work Context is *not* wired into this in phase 1 (see Limitations) — the hook
  exists and was deliberately left for a follow-up once the dashboard/voice query surface is accepted.
- **Deterministic pre-model triage:** `core/v14/request_triage.py` already intercepts "what time is it"
  before any classifier/model from exactly two call sites. The same mechanism now also intercepts
  explicit work statements and work queries — never fabricated by the model.
- **DOOM's own "Cyber IDE" (`ide/server.py`)** is a separate, pre-existing, unrelated product (a
  custom browser editor) — not real VS Code, out of scope, untouched.

## 3. What was verified empirically before being relied on

- VS Code's `Code.exe` process family was enumerated on this machine: 21 processes running, 20 with an
  empty `MainWindowTitle` (renderer/GPU/utility/language-server/crashpad/copilot/tsserver children) and
  exactly **one** real top-level window, title `".env - DOOM - Visual Studio Code [Administrator]"`.
  This confirms, on real data, both the title format and that "exactly one titled window" is a safe
  signal to key off (zero or >1 titled windows is treated as ambiguous and yields nothing, never a
  guess).
- The full pipeline (IDE adapter -> workspace-name resolution against `DOOM_WORKSPACE_ROOT` -> git
  adapter) was run end to end against the real repository and returned `workspace="DOOM"`,
  `ide="VS Code"`, `current_file=".env"`, `repository="DOOM"`, `branch="DOOM-V14-2"` — all genuine,
  matching the actual machine state at the time, not fixtures.

## 4. Architecture implemented

```
core/v14/work_context.py        canonical WorkContext (frozen dataclass of TrackedField per field:
                                 value, source, confidence, updated_at) + bounded "recent" ring buffer
                                 (MAX_RECENT=20) + WorkContextStore (thread-safe; precedence-aware
                                 update_field(); set_user_task() rotates the outgoing task into recent)
core/v14/work_context_ide.py    IDEAdapter ABC; VSCodeProcessAdapter (the only adapter — Cursor/
                                 Antigravity NOT implemented, their title conventions are unverified)
core/v14/work_context_git.py    collect_git_evidence(path) -> {repository, branch} via LocalGitConnector
core/v14/request_triage.py      + TriageKind.WORK_SET / WORK_QUERY_CURRENT / WORK_QUERY_RECENT /
                                 WORK_QUERY_STATUS, added to DETERMINISTIC_KINDS (answered before any
                                 classifier/model, like TIME/BRIEFING/STANDUP)
dashboard/server.py             + GET /api/work_context (read-only; same V14.1 session/origin
                                 boundary as every other route; no CSRF needed — it is a GET)
```

**Evidence precedence** (`core/v14/work_context.py`): `USER > {IDE, GIT} > DOOM_TASK > {MEMORY,
SYSTEM} > INFERENCE`, enforced in `WorkContextStore.update_field`: a source may refresh a field it
already holds, or a strictly higher-precedence source may overwrite it, but a lower-precedence source
is silently rejected (returns `False`) rather than clobbering a fresher, more-trusted fact. `project`
is deliberately left unset by everything implemented so far — nothing fabricates a project name.

**Explicit user statements** ("I'm working on the authentication module" / "I'm researching local AI
memory" / debugging/documenting/planning/writing/reviewing/investigating) are parsed by
`_WORK_SET`, mapped to an `ActivityType`, and call `set_user_task()` — the only call that is itself
`Evidence.USER` (rank 0, always wins). **Queries** ("What am I working on?" / "What did I work on
recently?" / "What's the status of X?") are separate, deliberately distinct TriageKinds so CURRENT and
RECENT can never be conflated, matching the task's explicit requirement.

**Progress is never fabricated:** `WORK_QUERY_STATUS`'s handler always appends "Progress unavailable"
and reports only fields it actually holds (current task, branch, workspace) — there is no commit-count-
to-percentage conversion anywhere in the code, and a test (`test_11_status_query_never_invents_a_
percentage`) asserts no `\d+%`-shaped text can appear in that response.

## 5. Testing

New file: **`test_v14_9_work_context.py`, 34 tests**, covering all 15 required scenarios (no active
project; explicit user task; active VS Code workspace; workspace change; project/task change with
rotation into recent; git branch change — including one test against the **real** git connector, not a
mock; current-file change; current-vs-recent separation and bounding; unknown/unavailable context from
both adapters; conflicting-evidence precedence in both directions; no fabricated progress; persistence/
restart behaviour — a fresh store has no memory of a previous one, by design; the module-level
singleton's within-process lifetime; the dashboard route's shape and the absence of hardcoded example
projects in its source; security boundaries — anonymous rejection, the IDE adapter's fixed/parameterless
script, the git connector's LOW/non-mutating actions, and that `work_context` is never referenced from
Cost Guard or authorization source; cross-process behaviour — a **real subprocess** confirms a fresh
process does not inherit the parent's in-memory state, and that git evidence is independently
reproducible from a fresh process).

**Manual mutation testing** (this project's established convention; no mutation-testing dependency
exists in the repo): 4 mutations applied, confirmed to break the relevant tests, then reverted and
re-verified green:

| # | Mutation | Result |
|---|---|---|
| 1 | Remove the precedence check in `update_field` | 1/34 failed (precedence test) |
| 2 | Remove the WORK_SET/WORK_QUERY_* branch from `classify()`'s ordering | 2/34 failed (classify + triage tests — strengthened the test suite itself here, since the first version of the test only caught WORK_SET, not the WORK_QUERY ordering; added `test_2_work_queries_classify_before_the_generic_question_catch_all` before re-mutating to confirm both) |
| 3 | Delete the `GET /api/work_context` route | 2/34 failed (dashboard-shape tests) |
| 4 | Remove the "ambiguous window count" guard in the IDE adapter | 1/34 failed (unknown/unavailable test) |

**Regression:** focused suite 34/34; `test_v14_8_triage_ui.py`, `test_v14_8_postfreeze.py`,
`test_v14_8_voice.py`, `test_v14_8_2_live_defects.py`, `test_v14_8_router_policy.py` (all consumers of
the shared `request_triage.py`/`dashboard/server.py` files) 201/201 + 41 subtests; `test_v14_6_
final_audit.py`'s one failure (`test_A2_v14_runtime_modules_are_tracked_and_clean_of_untracked_siblings`)
is expected and resolves once the three new `core/v14/*.py` files are staged (it specifically checks
for untracked `.py` siblings in `core/v14/`) — re-verified green after staging, before commit. Full
serial regression and the V14.1–V14.3/V14.7.8 suites: see section 6.

## 6. Full regression

`tools/serial_regression.py` (the authoritative gate):

```
TOTALS: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0} across 98 suites
(baseline: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0, 'suites': 98})
NEW FAILURES (0): []
FIXED KNOWN (0): []
```

Identical to the registered baseline — 0 new failures, 0 newly fixed; the 14 are the pre-existing,
registered ones (unrelated to this work). `tools/serial_regression.py` does not include `test_v14_*`
suites (run separately per `AGENTS.md`); those were run directly: `test_v14_1_security.py` (44),
`test_v14_2_identity.py` (38), `test_v14_3_1_approvals.py` (43), `test_v14_3_2_dashboard_approval.py`
(39), `test_v14_3_3_approval_execution.py` (55), `test_v14_4_supervised_cognitive_os.py` (49),
`test_v14_5_lifecycle.py` (17), `test_v14_7_1_os_approval_unification.py` (33),
`test_v14_7_2_os_observability.py` (21), `test_v14_7_3_feature_parity.py` (25 + 71 subtests),
`test_v12_1_response_intelligence.py` (23), `test_v14_7_8_truthfulness_hardening.py` (46),
`test_v14_6_final_audit.py` (16, re-verified green after staging the 3 new `core/v14/*.py` files —
its one failure before staging was the expected "no untracked v14 source" check), and the directly-
shared-file consumers `test_v14_8_triage_ui.py` / `test_v14_8_postfreeze.py` / `test_v14_8_voice.py` /
`test_v14_8_2_live_defects.py` / `test_v14_8_router_policy.py` (201 + 41 subtests) — all green, 0
regressions anywhere in the security/identity/approval/truthfulness/voice stack.

## 7. Security findings

- The IDE adapter takes no parameters (`collect(self)`), runs one fixed PowerShell literal with
  nothing interpolated into it (verified by source inspection in a test, not just by review), and is
  read-only process/window-title inspection — it cannot execute inside the IDE, send it input, or
  control it. It is unrelated to, and does not enable, the pre-existing (and still owner-gated, still
  default-OFF) IDE terminal in `ide/server.py`.
- The git adapter reuses an already-reviewed, non-mutating, LOW-risk connector; no new subprocess/git
  execution path was added.
- `GET /api/work_context` sits behind the same session+origin boundary as every other dashboard route
  (verified: anonymous request -> 401/403); being a GET it needs no CSRF, consistent with the file's
  existing GET routes (`/api/memory/episodes`, `/api/logs`, etc.).
- Grepped `core/cost_guard/guard.py` and `orchestration/authorization.py`: neither references
  `work_context` in any form. A WorkContext value cannot reach Cost Guard, authorization, approval or
  the executor — it is contextual awareness only, exactly as required.
- No new paid service, no new network egress, no new secrets. HARD $0 unaffected.

## 8. Limitations (honest, not hidden)

- **Not yet wired into Context Fusion/reasoning.** The extension point exists and was confirmed safe to
  use, but threading a new key through `process_cognitive_cycle(context=...)` touches the frozen V10/V12
  call sites and was left for an explicit follow-up once the query/update surface itself is accepted.
- **No persistence across a process restart.** `WorkContextStore` is in-memory and process-local, the
  same shape as `orchestration.authorization`'s pending-approval store. A `doom.py` console run and the
  dashboard server each have their own independent snapshot; recent activity does not survive a restart.
  This is a real, documented boundary, not an oversight (see `test_12`/`test_15`).
- **One IDE, one signal.** Only VS Code is supported, only via window-title inspection (workspace/file
  NAMES, not full paths, except where the name resolves against an owner-configured root). Cursor and
  Antigravity are not implemented — their title conventions were not available to verify on this
  machine, and the task explicitly forbids assuming unverified APIs.
- **"Project" is never set by anything implemented today** — only `current_task`/`workspace`/`ide`/
  `repository`/`branch`/`current_file` have real sources yet. This is intentional (no fabrication) but
  means a dashboard "project name" display would show nothing until either the owner states one or a
  future DOOM_TASK/goal-registry adapter is added.
- **Multiple VS Code windows is "unknown," not "pick one."** If the owner has two projects open at once,
  Work Context reports nothing rather than guessing which one is "current." A future version could use
  a different signal (e.g., focus/foreground window) to disambiguate, but that was not verified here.

## 9. Files changed

- New: `core/v14/work_context.py`, `core/v14/work_context_ide.py`, `core/v14/work_context_git.py`,
  `test_v14_9_work_context.py` (34 tests), `V14_9_WORK_CONTEXT_REPORT.md`.
- Modified: `core/v14/request_triage.py` (new TriageKinds + handlers), `dashboard/server.py` (one new
  GET route).
- Not touched: Context Fusion, Cost Guard, authorization/approval, the executor, V9 voice, STT, the
  dashboard UI/frontend, `ide/server.py`.
