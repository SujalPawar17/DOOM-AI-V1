# DOOM V14 — Canonical Acceptance Report

One document, one section per V14 phase. Earlier per-phase reports
(`DOOM_V14_1_*`, `DOOM_V14_2_*`) remain as historical records. Governing specification:
`DOOM_MASTER_AUTONOMOUS_DEVELOPMENT_SPEC.md`.

Regression baseline (authoritative): **1965 passed / 16 failed / 8 skipped / 0 errors** (98 suites,
`tools/serial_regression.py`). The 16 failures are the known historical frozen-V8 failures listed in
the master spec.

---

## V14.3.3 — Approval execution and voice integration (frozen `eae6844`)

Retroactive section.

**Delivered.** Voice/console file request -> canonical approval request -> dashboard approval ->
single-use redeem -> execution of the STORED subject -> independent verification. New
`core/v14/approved_actions.py` (grammar, workspace path resolution, subject build/validate,
`queue_workspace_request`, `execute_redeemed`, `approve_and_execute`); hook in
`core.commands.submit_user_input`; dashboard approve route returns `executed/verified/outcome`;
approvals UI messages. Actions: CREATE_DIRECTORY, WRITE_FILE, COPY_FILE only (MOVE/DELETE excluded);
allowed roots mandatory; execution via the V7.4 filesystem kernel.

**D1 closed.** `orchestration/executor.py` claim registry: a bare plan hash no longer authorizes a
MEDIUM+ plan; only a claim registered by `claim_authorization` (single use, bound to plan/owner/session,
TTL 120 s) or the test-hook context does.

**Evidence.** 55 tests (`test_v14_3_3_approval_execution.py`) including a real two-process test and
HTTP route tests; 8/8 mutants caught; full serial regression identical to baseline.

---

## V14.4 — Supervised Cognitive OS

**Scope.** Enable the unified Cognitive OS only through a supervised capability gate; default stays
fail-closed; close D2, D3, D4; classify legacy approval paths; no second authorization system.

### Defects closed
| ID | Defect | Fix |
|---|---|---|
| D2 | `DoomOS.approve()` re-planned after approval | `approve()` passes `approved_plan=claim.plan`; V11 Stage 7 executes exactly that plan, guarded by `plan_hash == authorized_plan_hash` and owner/session match (else `APPROVED_PLAN_MISMATCH`, nothing runs). Files: `core/v11/cognitive_orchestrator.py`, `core/v12/cognitive_orchestrator.py`, `core/v12/doom_os.py` |
| D3 | V10 orchestrator claimed its own authorization | V10 stashes and reports `APPROVAL_REQUIRED`; never claims (`core/v10/cognitive_orchestrator.py`). Source tests assert `claim_authorization` appears only in `core/v12/doom_os.py` |
| D4 | Legacy `resume_task` re-approval had no token / requester binding | single constructor `TaskEngine._new_pending_approval` (random nonce token, requester owner/session, timestamp) used by `require_user_approval` and `resume_task`; dashboard `resume_task` route runs under `legacy_request_identity` (`core/task_engine.py`, `dashboard/server.py`) |

### Supervised capability gate (`core/v14/supervision.py`, wired in `core/v13/cognitive_os_rollout.py`)
Per request, before the OS is touched: execution-claim gate present; browser OFF; shell/interpreter tools
quarantined; Cost Guard blocks an unattested probe and a paid-cloud probe; a supplied identity is
complete. Any violation -> V8 core handles the request (`v8_fallback`, detail `SUPERVISION:<code>`);
nothing ran in the OS so nothing can duplicate. Probes are inert (no network, DB, state change; no
eval/exec/subprocess), about milliseconds each. A strict mode also detects executor test hooks; it is not
enforced in the rollout because the frozen V11/V13 suites run the real rollout under those hooks.
Identity-less calls (direct programmatic callers only; the production entry refuses them earlier) keep
DoomOS's environment defaults, unchanged from V13.

### Legacy approval-path classification
| Path | Class | Disposition |
|---|---|---|
| V14 canonical store (`core/v14/approvals.py`) | active, authoritative | unchanged |
| V8 `orchestration/authorization.py` + executor claim | active (dashboard `/api/proactive/v8/*`, DoomOS) | D1 claim gate; single-use |
| V6/legacy `task_engine` pending tool call + `approve_task_action` | active | D4 hardened; token + requester binding mandatory (V14.1) |
| V10 orchestrator self-claim | defective, no production importer | removed (D3) |
| DoomOS `approve()` plan route | reachable only with `DOOM_COGNITIVE_OS=1`; no production caller | D2 fixed |
| V12.3 gateway approvals / V12.5 controller approvals | active inside the OS, scoped to connectors / UI backend | unchanged; single-use, owner+session bound |
| V11 execution layer | active inside the OS | unchanged (Cost Guard first) |
| Plan approvals from voice sessions | unapprovable by design (computer actions are not voice-approvable) | unchanged |

No competing authorization system was added.

### Tests (`test_v14_4_supervised_cognitive_os.py`, 45 tests)
D2 (planner runs once; substituted re-plan cannot change the executed step; hash/owner/session mismatch
runs nothing), D3 (AST), D4, risk tiers (read-only, low, medium, high, critical, Cost-Guard denied,
browser blocked), lifecycle (approved, replay, rejected/unknown, expired, wrong owner/session, session
loss, forged computer session, execution failure with no retry, verification failure, plan mutation,
identity revocation), gate (each probe, fail-closed on probe error, inertness, cost, audit), rollout
(healthy, violation fallback with the OS untouched, off-mode, incomplete identity).
Mutation checks: **8/8 caught** (re-plan, guard bypass, gate never denies, each blind probe, tokenless
pending, empty probe set).

### Regression
Full serial regression (`tools/serial_regression.py`, 98 suites): **1965 passed / 16 failed / 8 skipped /
0 errors**, identical to the baseline; the 16 failures are exactly the known historical set. V14 suites
(venv): V14.1 44, V14.2 38, V14.3.1 43, V14.3.2 39, V14.3.3 55, V14.4 45 passed. V13.1 / V13.5 rollout
suites pass with the gate in place. All 171 pre-existing dirty/untracked files verified byte-identical.

### Limitations
- Plan approvals through DoomOS have no production caller (the dashboard approves through the V8 and
  canonical V14 routes); the Cognitive OS stays opt-in (`DOOM_COGNITIVE_OS=1`).
- The gate's executor-test-hook probe is strict-mode only (frozen suites run the rollout under hooks).
