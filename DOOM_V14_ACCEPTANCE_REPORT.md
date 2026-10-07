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

---

## V14.5 — State and lifecycle cleanup

**Scope.** Audit identity, session and approval lifecycle, stale grants, duplicate approval stores,
import-time side effects, memory growth and resource cleanup; one coherent lifecycle model; measure
overhead; no destructive DB cleanup; consolidate only what is provably safe.

### Lifecycle model (one rule: every record is bounded and expires; nothing outlives its TTL as authority)
| State | Where | Bound / expiry | V14.5 |
|---|---|---|---|
| Local identity sessions / tickets | `core/v14/local_identity.py` (memory) | 16 sessions, 256 tickets, TTL, sticky revocation | audited, unchanged |
| Origin-session registry | `doom_v14_origin_sessions` (PostgreSQL) | per-session expiry | now purged by maintenance (retention 1 h) |
| Canonical approvals | `doom_v14_approval_requests` (PostgreSQL) | TTL 120 s (cap 300), 64 pending per owner | now expired + purged by maintenance (see below) |
| V8 pending plans / grants | `orchestration/authorization._PENDING` (memory) | TTL 120 s, but NO eviction before V14.5 | **fixed: hard cap 512 + retention prune** |
| Executor execution claims | `orchestration/executor._CLAIMS` | 256, TTL 120 s, single use | audited, unchanged |
| DoomOS pending routes | `DoomOS._pending` | `MAX_PENDING_ROUTES` | audited, unchanged |
| Security audit ring | `core/v14/security_audit` | 512 events, fixed codes | audited, unchanged |

### Defects found and fixed
1. **Unbounded V8 pending-plan store (memory growth, stale grants).** Every stashed plan (with its full
   plan object) stayed in `_PENDING` forever, including consumed/expired ones. Fix
   (`orchestration/authorization.py`): `_prune_pending_locked` runs under the existing lock on each stash:
   records past `expires_at + PENDING_RETENTION_SECONDS (600 s)` are dropped, and a hard cap
   `MAX_PENDING_PLANS = 512` evicts the oldest first. An evicted or dropped request answers
   `PLAN_NOT_FOUND` (denied); replay of a consumed/expired grant is still answered precisely inside the
   retention window. Only these lines of the file are part of the freeze; the user's uncommitted browser
   hunks in the same file are untouched and unstaged.
2. **Canonical-store maintenance had no caller.** `expire_due()` / `purge()` existed (V14.3.1) but nothing
   invoked them, so terminal and expired rows would accumulate once the feature is enabled. Fix
   (`core/v14/approvals.py`): `maintain_approvals()` is throttled (60 s), a no-op while
   `DOOM_V14_APPROVALS_ENABLED` is off, never raises, uses only the stores' own retention contract
   (live requests expire within 300 s and are never deleted; rows are deleted only after 1 h past
   expiry), and is triggered from `get_approval_store()`. The live `doom_v14_approval_requests` and
   origin tables do not exist (feature off), so no data was touched.

### Audited and deliberately retained
- **Import-time DB initialization.** `import core.commands` takes ~1.7 s, ~1.4 s of it `database.postgres_db`
  (singleton connect, `CREATE DATABASE IF NOT EXISTS`-style check, idempotent `CREATE TABLE IF NOT EXISTS`,
  V8 ledger DDL). It is local-only (non-loopback hosts are Cost-Guard-blocked), fails closed without a
  configured password, and is relied on by many frozen modules via the module-level singleton. Making it
  lazy would be a broad change to a frozen V5 foundation with no equivalence proof, so it is retained and
  recorded as a known characteristic. V14 modules themselves have no import-time calls or threads (tested).
- **Duplicate approval stores** (V6/legacy task engine, V8 authorization, V12.3 gateway, V12.5 controller,
  DoomOS pending routes, V14 canonical). All are active, scoped, bounded and single-use; none is
  unreachable or redundant, so none was removed. The canonical V14 store stays the only authority for
  `workspace_action` (see V14.4 classification).
- No destructive DB cleanup was performed: the V8 task ledger (256 tasks / 1867 transitions) is untouched.

### Measurements (same machine, vs `DOOM_FINAL_PERFORMANCE_REPORT.md`, 1000 cycles)
| Metric | Before | V14.5 |
|---|---|---|
| approval cycle p50 / p95 | 34.1 / 75.4 ms | 34.4 / 77.4 ms |
| RSS end | 174.4 MB | 174.0 MB |
| threads baseline / max / end | 2 / 3 / 2 | 2 / 3 / 2 |
| traced steady growth | 652.6 KB | 656.7 KB |
| duplicate actions; approvals executed exactly once | 0; 10 of 10 | 0; 10 of 10 |
| supervision gate | n/a | 0.08 ms per request |
Throughput 21.8 cycles/s, CPU 91 % of one core (unchanged workload).

### Tests (`test_v14_5_lifecycle.py`, 17 tests)
Hard bound (sequential, concurrent 8 threads x 120), oldest-first eviction and denial of an evicted
request, live requests survive and still authorize, retention window semantics (expired / consumed
replay answers, then drop), memory flat over 2000 stashes, maintenance (both stores, throttle, flag-off
no-op, never raises, contract retention, no raw SQL, accessor trigger), inventory (all stores bounded,
no import-time calls or threads in V14 modules). Mutation checks: **5/5 caught** (pruning removed,
zero retention, wrong eviction order, maintenance no-op, maintenance ignoring the flag).

### Regression
Full serial regression (98 suites): **1965 passed / 16 failed / 8 skipped / 0 errors**, identical to the
baseline (the 16 known historical failures). V14 suites (venv): V14.1 44, V14.2 38, V14.3.1 43, V14.3.2 39,
V14.3.3 55, V14.4 45, V14.5 17 passed. The V14.3.1 scope guard (K2) allowlist gained the V14.5 test file
(tests only, same pattern as V14.3.3). All pre-existing dirty files verified byte-identical.

---

## V14.6 — Final production acceptance

**Scope.** No new features and no runtime code changes. Static and dynamic security audit, full
regression, performance and a controlled long run, cost audit, canonical documentation and the release
file-set inventory.

### Security audit
Static (`test_v14_6_final_audit.py`, AST based): no `eval`/`exec`/`compile`/`__import__`, no `os.system`,
`subprocess`, `pickle`, `yaml.load` and no `shell=` in any V14 runtime module or in the dashboard server;
V14 runtime modules never import `subprocess`/`pickle`, never construct a voice engine or audio output and
never touch STT; every V14 module is tracked and there are no untracked V14 sources; no secret material
(API-key shapes, private keys, literal passwords/tokens) in tracked V14 files or docs; `.env` is untracked
and ignored at HEAD (the only secret-shaped strings in the repository are documented dummy fixtures).
Dynamic: V14.1 (Origin + owner session + CSRF boundary, WebSocket origin), V14.2 (owner/session spoofing,
revocation, ticket replay), V14.3.1/3.2 (replay, expiry, plan/subject substitution, self-approval,
cross-process approval state), V14.3.3 (D1 claim gate, stored-subject execution, two-process approval),
V14.4 (D2/D3/D4, risk tiers, lifecycle failures, supervision gate), V14.5 (bounded stores).
Mutation checks across phases: V14.3.3 8/8, V14.4 8/8, V14.5 5/5 caught.

### Frozen areas and fail-closed defaults (tested)
- `core/stt`, `core/voice`, `core/cinematic_voice.py`: zero diff against the V9 freeze commit.
- With no flags set: approvals disabled, Cognitive OS off, computer filesystem execution not ready,
  browser not allowed. With computer/OS/approvals flags ON: browser still off and shell/interpreter/app
  tools still quarantined.
- Cost Guard blocks paid cloud LLM, unattested resources and edge-TTS; the supervision gate passes on the
  production configuration. No V14 code or route references a paid provider.
- `claim_authorization` is never called by V10, V11 or the execution layer.

### Controlled long run (`TestControlledLongRun`)
90 plan -> approve cycles through the real DoomOS pipeline: exactly one execution per approval, replay of
every approved request rejected with no second execution, intruder sessions rejected, no un-approved
request executed, stores bounded (V8 pending plans, DoomOS routes, executor claims), thread count flat,
live-object growth about 7 per cycle (flat), consumed requests stay single-use afterwards. Six threads
approving one request at once: exactly one wins and one execution happens.
Performance audit (`doom_performance_audit.py --cycles 1000`): 0 duplicate actions, 10 of 10 approvals
executed exactly once, threads 2 / 3 / 2, traced steady growth about 657 KB, RSS about 175 MB, all 13
internal bound checks true. Latency is reported for the V14.5 measurement (approval p50 34.4 ms,
21.8 cycles/s). The V14.6 re-runs measured 5.2 cycles/s because the host was throttled (laptop on battery,
a pure-Python 10^7 loop took 7.15 s and the unrelated V14.1 suite ran 3.4x slower), with identical memory,
thread and duplicate metrics; V14.6 contains no runtime code change relative to V14.5.

### Cost audit (HARD $0)
All providers are local (PostgreSQL on loopback, Ollama on localhost, Kokoro/Piper/pyttsx3, local
Whisper). Paid or non-attested resources are blocked by Cost Guard and by the supervision gate. No
recurring-cost dependency was added in V14.

### Regression
Full serial regression (98 suites): **1965 passed / 16 failed / 8 skipped / 0 errors**, identical to the
baseline; the 16 failures are exactly the known historical set. V14 suites (venv): V14.1 44, V14.2 38,
V14.3.1 43, V14.3.2 39, V14.3.3 55, V14.4 45, V14.5 17, V14.6 15 passed. One-off observation:
`test_v8_authorization_path.py::test_17_low_plan_does_not_use_medium_path` failed once in a combined
five-file run and passed in isolation and in three reruns (including the same combination); it exercises the
live planner/executor and is treated as an intermittent environmental flake, not a V14 regression.

### Release file-set inventory (V13 `a63da61` .. V14 final)
Runtime: `core/v14/` (approvals, approvals_schema, approved_actions, http_boundary, local_identity,
security_audit, supervision, tool_quarantine, workspace, migrations/v143_approvals.sql),
`core/commands.py`, `core/orchestrator.py`, `core/task_engine.py`, `core/v10|v11|v12/cognitive_orchestrator.py`,
`core/v12/doom_os.py`, `core/v13/cognitive_os_rollout.py`, `dashboard/` (server, ask_session, run_dashboard,
static UI), `ide/`, `database/postgres_db.py`, `orchestration/authorization.py` (committed V14 lines only),
`orchestration/executor.py`, `tools/base.py`, `tools/serial_regression.py`.
Tests: `test_v14_1_security`, `test_v14_2_identity`, `test_v14_3_1_approvals`, `test_v14_3_2_dashboard_approval`,
`test_v14_3_3_approval_execution`, `test_v14_4_supervised_cognitive_os`, `test_v14_5_lifecycle`,
`test_v14_6_final_audit` and the amended frozen suites.
Docs: `AGENTS.md`, `DOOM_MASTER_AUTONOMOUS_DEVELOPMENT_SPEC.md`, this report, the V14.1/V14.2 reports and
design notes, `DOOM_UI_DESIGN_SYSTEM.md`, `DOOM_UI_SCREENSHOTS/`.
Not part of the release (pre-existing user work, left untouched and uncommitted): the user's modified
`.gitignore`, `doom.py`, `orchestration/{decision,task}/*`, `proactive/computer/**` browser hunks and
`orchestration/authorization.py` browser hunks, older V6 release reports, ~150 untracked debug and scratch
files.

### Known limitations
- The Cognitive OS stays opt-in (`DOOM_COGNITIVE_OS=1`); the V8 core is the default and the fallback.
- Plan approvals through DoomOS have no production caller; dashboard approvals use the V8 and canonical
  V14 routes. Voice approvals are limited to workspace file operations.
- Import of `core.commands` initializes the local database (about 1.4 s); retained deliberately (V14.5).
- 16 historical frozen-V8 test failures remain (listed in the master specification).
- The user's uncommitted browser changes remain in the working tree; browser automation stays OFF.

---

## V14.4.1 — Supervision gate audit-noise fix (follow-up to V14.4)

**Finding (supervised Cognitive OS trial).** The V14.4 gate's shell-quarantine probe called
`tool_quarantine.check()`, which writes an audit record per call. Every Cognitive OS request therefore added
four `LEGACY_TOOL DENY QUARANTINED` events, so the 512-event audit buffer would be overwritten after about
128 requests and real security history lost. The probe would also have reported "not quarantined" (and
recorded ALLOW events) inside an authorized owner tool scope.

**Fix (one function).** `core/v14/supervision.py::_shell_quarantined` now checks membership in the static
`tool_quarantine.QUARANTINED_TOOLS` registry: no audit record, no dependence on the call scope.
`core/v14/tool_quarantine.py` is unchanged, so quarantine denies exactly the same actions and still audits
real use.

**Tests** (`test_v14_4_supervised_cognitive_os.py`, 45 -> 49): G4 now removes each probed tool from the
registry; G13 (25 healthy checks write zero audit events); G14 (result unchanged inside an authorized tool
scope, no ALLOW/DENY record); G15 (quarantine still denies the same four tools, still records real DENY and
ALLOW decisions); R6 (about 256 consecutive Cognitive OS requests add zero events and evict none of the
earlier history). Mutation checks: 5/5 caught (probe reverted to the recording `check()`, probe removed,
quarantine no longer denies, registry emptied, quarantine stops auditing).
Live check: one real request with `DOOM_COGNITIVE_OS=1` (process-local) now produces only the normal
`LOCAL_IDENTITY` event and no `LEGACY_TOOL` events.

**Regression.** Full serial regression 1965 passed / 16 failed / 8 skipped / 0 errors (identical to the
baseline; the same 16 known failures). V14 suites: V14.1 44, V14.2 38, V14.3.1 43, V14.3.2 39, V14.3.3 55,
V14.4 49, V14.5 17, V14.6 15 passed.

---

## V14.7.1 — Cognitive OS approval-path unification

**Audit finding.** A plan the Cognitive OS stashes for approval (MEDIUM computer plans, the only approval-
requiring plans in V8/V10/V11) had no production approving channel: `DoomOS.approve()` had no caller, and the
V8 dashboard route `/api/proactive/v8/authorize` cannot claim it (different session identity, by design). The
user saw "needs your approval" and could never approve. Two duplicate execution entry points existed for
approved plans (`DoomOS.approve` and, for V8-dashboard-originated plans only, `/v8/authorize`).

**Design.** The dashboard (authenticated owner session behind the V14.1 boundary: Origin + owner session +
CSRF) is the single approving channel for OS-stashed plans. No new approval store and no new identity system:
- `DoomOS.pending_plans(owner)` - display-safe listing (action / control / name / text / risk only; no plan
  object, no hash).
- `DoomOS.approve_for_owner(pending_id, approver_owner, computer_session_id)` - the approving owner comes only
  from the authenticated session; the plan's route must belong to that owner; the REQUESTING local session must
  still be the owner's live, enrolled session (canonical `local_identity.verify_origin`: current DPAPI
  enrollment, not revoked, not expired); then ONE executor, `_run_approved_plan`, claims the single-use
  authorization and runs the stashed plan (never re-planned) through Cost Guard -> executor claim ->
  verification -> experience. A claim that fails without consuming the request (for example a mismatching
  computer session) leaves it pending until it expires.
- `DoomOS.reject_for_owner` - cancels and revokes the stash.
- `DoomOS.approve` (same owner+session, in-process) now shares `_run_approved_plan`: one claim site, one
  execution path.
- `CognitiveOSRollout.os_if_ready()` - read-only accessor; the approving channel can never construct or start
  the OS.
- Routes: `GET /api/v14/os/approvals`, `POST /api/v14/os/approvals/{id}/approve` (optional body
  `computer_session_id`, verified server-side) and `/reject`. Fixed error codes only; every decision is
  audited (`OS_APPROVAL`) without ids or secrets. Disabled OS (`DOOM_COGNITIVE_OS` off) or a not-ready OS
  returns 409 and nothing runs.

**Scope decisions and limits.**
- No new executable capability: only MEDIUM computer plans are approvable (existing V8 rule); HIGH/CRITICAL stay
  unapprovable; browser, shell and unrestricted computer control stay OFF; the stored computer session bound at
  stash time must still be live. Connector approvals are not approvable through this plan channel.
- A stashed plan lives in the memory of the process that stashed it (V8 design). It is approvable when the OS
  runs in the dashboard process (the dashboard's voice loop uses `submit_user_input`). A plan stashed by a
  separate `doom.py` process cannot be approved from the dashboard (fails closed as PENDING_NOT_FOUND, tested
  with a real second process). Cross-process plan approval would need durable plan storage and is an open item
  for the readiness reassessment.
- UI panel for these approvals is part of the observability milestone (V14.7.2); the API is complete and tested.

**Tests** (`test_v14_7_1_os_approval_unification.py`, 33): happy path executes once; listing is owner-scoped and
display-safe; other owner and empty owner denied without burning the request; replay; unknown references;
expiry; revoked origin session; changed enrollment; mismatching, omitted and dead computer sessions; mutated
stashed plan never runs; execution failure never retried; verification failure fails closed; Cost Guard still
precedes execution; reject; the V8 identity cannot claim an OS plan and the V8 route cannot approve one;
connector routes excluded; audit codes; HTTP: session required, Origin and CSRF enforced, approver owner only from
the session, disabled / not-ready OS, route never builds the OS; real two-process check; static checks (only the
dashboard calls the owner API, one claim site, owner never read from the body). Mutation checks: 7/7 caught
(owner check removed, origin check bypassed, replay, re-plan, burned request, OS construction, reject without
revoke). `test_v14_4_supervised_cognitive_os.py` D2_4 was retargeted from `approve()` to the shared
`_run_approved_plan` (same assertions: approved plan + hash, no planner).

**Regression.** Full serial regression 1965 passed / 16 failed / 8 skipped / 0 errors (identical to the
baseline). V14 suites: V14.1 44, V14.2 38, V14.3.1 43, V14.3.2 39, V14.3.3 55, V14.4 49, V14.5 17, V14.6 15,
V14.7.1 33 passed.

---

## V14.7.2 — Cognitive OS observability

**Gap.** Rollout state, fallback counts and supervision events were visible only in-process, so nobody running
DOOM could tell whether the Cognitive OS was healthy, slow or silently falling back.

**Implementation (additive).**
- `CognitiveOSRollout.route()` now wraps the unchanged routing logic (`_route_inner`) and records, per route
  (`cognitive`, `v8`, `v8_fallback`, `cognitive_error`), request latency in a bounded rolling window
  (`LATENCY_WINDOW = 256`) and the last issue as a fixed code (`SUPERVISION:<code>`, an init error class, or an
  exception class name; never message text). `status()` keeps every V13 key and adds `latency_ms`
  (`n`, `p50`, `p95`, `max`; nearest-rank) and `last_issue`.
- `GET /api/v14/os/status` (owner session; read-only): mode, enabled, rollout status, pending OS approvals count
  and the live supervision gate result (codes only). It never constructs the OS and carries no ids, text or secrets.
- `GET /api/v14/os/events?limit=` (owner session; limit clamped 1..200, default 50): recent audit events filtered
  to `SUPERVISION`, `OS_APPROVAL`, `LEGACY_TOOL`, `LOCAL_IDENTITY`, `APPROVAL`, stripped to time / event /
  decision / reason.
- Dashboard panel (`dashboard/static/js/doom-os-panel.js` + a hidden `v147-os` section in `index.html`): hidden
  unless the server reports the OS enabled; shows state, handled / fallback / error counts, median latency, last
  issue, a supervision warning, and the pending OS plan approvals with Approve / Reject (V14.7.1 routes). Text
  nodes only, no storage, server is the source of truth after each decision, failures never reported as success.

**Tests** (`test_v14_7_2_os_observability.py`, 21): percentile math, per-route latency, bounded window, fallback
and error codes (exception text never leaks), init failure, V13 status keys preserved, off mode; routes need an
owner session, off-mode report, enabled report, visible supervision violation, status never builds the OS, no
identifiers or secrets in the body, events filtered and stripped, limit clamp, read-only methods; UI harness in
node (hidden when off or locked, summary, untrusted text shown as text, truthful success / failed / gone /
not-owner / network messages, only the OS approval URLs are posted, refetch after decisions), static source checks
(no innerHTML, storage or eval) and markup wiring. Mutation checks: 8/8 caught.

**Regression.** Full serial regression 1965 passed / 16 failed / 8 skipped / 0 errors (identical to the baseline).
V14 suites: V14.1 44, V14.2 38, V14.3.1 43, V14.3.2 39, V14.3.3 55, V14.4 49, V14.5 17, V14.6 15, V14.7.1 33,
V14.7.2 21 passed.

**Known test-isolation issue found (pre-existing, not caused by V14.7).** Running `test_doom_unified_os.py` and then
`test_v13_1_production_os.py` in ONE pytest process fails `test_on_routes_to_cognitive_os_with_single_voice_response`
(an unconfirmed user-model confirmation left for the shared test owner by the first suite is answered instead).
Reproduced on the V14.5-era tree. The serial runner isolates each suite in its own process, so it is unaffected;
tracked for the V14.7.6 triage.

---

## V14.7.3 — Feature parity of the Cognitive OS against the V8 core

**Method.** 44 golden prompts (greetings, identity, time/date, system status, memory save / recall / forget, computer,
browser, filesystem, shell, world actions, decisions, planning, goals, ambiguous and non-English) were classified by
the production V8 seam (`prepare_v8_request`) and run through the Cognitive OS (`DoomOS.handle_text`) with the model
stubbed and executor adapters spied: deterministic, offline, no live DB writes. The matrix lives in
`test_v14_7_3_feature_parity.py`.

**Findings.**
- V8 plans a real capability for exactly two natural-language intents: `SYSTEM_STATUS` -> `system_read REPORT` and
  `MEMORY_SAVE` -> `memory_write SAVE`. Everything else V8 plans is chat (`conversation RESPOND`), and computer /
  browser / filesystem requests produce no executable plan without a computer session or enabled capability.
- **Parity gap (fixed).** The V10 decision engine only plans multi-step goals, so in the Cognitive OS those two intents
  fell through to a conversational answer: "what is my cpu usage?" returned a model guess instead of the real report,
  and "remember that ..." answered without saving anything.
- The OS is a strict superset elsewhere: about half of the prompts are `UNKNOWN_INTENT` in the V8 seam but get a real
  answer in the OS (greetings variants, "what can you help me with?", summaries, translations, decisions), and it
  serves declared local connector reads ("read the file ...") that V8 cannot.
- **Defect caught by the existing V12.6 suite during this work and fixed before freeze.** A machine-generated
  monitoring event ("disk space low") was classified by V8 as a system-status request and executed. The bridge now
  runs only for a typed or voice user request.

**Fix: `core/v14/capability_bridge.py` + a wrap of the V12 planning stage.** For a user request the V8 classifier
(`process_goal`) and planner (`plan_goal`) run unchanged; only a single-step, LOW-risk, approval-free plan owned by
the requesting owner whose capability is in the allowlist (`system_read` for SYSTEM_STATUS, `memory_write` for
MEMORY_SAVE) is handed to the normal V11 pipeline: Cost Guard -> executor -> verification -> experience. Nothing else
is bridged; V8 disabled, any exception, any other intent or plan shape returns None (chat). Origin gate: the V12
`process_cognitive_cycle` records whether the caller context says `input_source` is `voice` or `text` (and not a
monitoring trigger) in a context variable that is reset after every cycle; unknown origin = no bridge. V10 and V11
are untouched. Overhead 0.1-0.3 ms per request.

**Tests** (`test_v14_7_3_feature_parity.py`, 25): V8 baseline pinned for the bridged prompts; the OS executes the same V8
capability for them; no capability expansion over all 44 prompts (OS capabilities are a subset of the V8 plan's);
conversational prompts answered with nothing executed; no-plan prompts execute and stash nothing; dangerous requests
(shell, python, shutdown, delete, browser, ordering) never execute; REAL adapters: the system report is the actual
read-only report (no model text), a memory save stores exactly the request for the owner, a rejected (sensitive) save is
not reported as saved, Cost Guard still precedes a bridged execution, V8 disabled makes the bridge inert; bridge unit
tests (only two intents, input validation, unsafe plan shapes - approval, non-LOW, foreign owner, two steps, foreign
capability - planner failure, V8 disabled, module inertness, wiring limited to the V12 planning stage); origin gate
(user origins bridged, monitoring events and unknown origins never, no leakage between cycles, reset after failure).
Mutation checks: 7/7 caught (bridge disabled, allowlist widened to computer, safety checks skipped, wiring removed,
allowlist widened to conversation, origin whitelist widened, origin always user).

**Regression.** Full serial regression 1965 passed / 16 failed / 8 skipped / 0 errors (identical to the baseline; the
V12.6 defect above was found by the first full run, which showed 17 failures, and fixed before freeze). V14 suites: V14.1 44,
V14.2 38, V14.3.1 43, V14.3.2 39, V14.3.3 55, V14.4 49, V14.5 17, V14.7.1 33, V14.7.2 21, V14.7.3 25, V14.6 15 passed.

**Open findings carried to later milestones.**
- OS chat answers to action requests it cannot perform (for example "forget everything you know about me", "delete the
  file") rely on the model not to claim success. The soak framework (V14.7.5) includes truthfulness probes with the
  real local model.
- Goal lifecycle phrases ("set a goal...", "mark my goal as done") are `UNKNOWN_INTENT` in the V8 plan seam in this
  matrix (the V8 lifecycle engine acts through conversation continuity, not this seam); live parity for goal flows is
  measured in the soak.

---

## V14.7.4 — Latency characterization and safe latency behaviour

**Measurements (Intel i5-8350U laptop, local Ollama llama3; the host speed varies a lot with background load and power
state, see the note below).**

| Component | Result |
|---|---|
| Pipeline with cached / repeated context (`doom_performance_audit.py --cycles 1000`, model stubbed, host unthrottled) | p50 37 ms informational, 48 ms plan success, 36 ms approval, 27 ms connector; p95 54-80 ms; 20 cycles/s; 0 duplicate actions; RSS 158 -> 174 MB; threads 2 / 3 / 2 |
| Pipeline with NOVEL prompts (cache miss, host about 2.5x the reference) | about 0.35 s per request: Context Fusion is ~85% of it (~0.31 s), response generation ~0.05 s, every other stage ~1 ms |
| Model, cold start (first call after the model was unloaded) | 23.0 s |
| Model, warm, tiny prompt and 8 output tokens | p50 3.07 s (min 2.98 s, max 3.09 s) |
| Model calls per conversational request | exactly 1 (same prompt and 473-character system prompt as V8) |
| Plan-executing requests (system status, memory save) | 0 model calls |
| `init_ms` of the OS | about 240 ms (first request only) |

**Where the pipeline time goes (profiled).** In Context Fusion, about 80% of the time is `psycopg2.connect`: the V5 database
manager's `SimpleConnectionPool(minconn=1, maxconn=10)` keeps only one idle connection, and Context Fusion fetches its ~11
sources in parallel, so connections beyond the first are closed on release and reopened on the next request (10 new
connections per 6 requests, ~100-160 ms each on this host). It costs roughly 0.1-0.3 s per novel request, about 5% of a
typical model answer. It was NOT changed here: `database/postgres_db.py` is a frozen V5 foundation, an experiment with a
larger `minconn` gave noisy, inconclusive numbers, and the benefit does not justify the risk in this milestone.
Recorded as a candidate optimisation for the readiness reassessment (V14.7.7).

End-to-end latency is therefore the model's latency plus roughly 0.05-0.35 s of pipeline time; the Cognitive OS adds no model
calls. The 13-35 s per prompt in the supervised trial was the model (full-length answers, a throttled host, and a cold
start), not the OS pipeline. Host note: during this milestone a busy-loop probe varied from 211 ms to 4 s on the same
machine depending on browser/Teams load and power state; timing-sensitive tests (the live local-model test, the pipeline
budget guard) are therefore host-scaled or only meaningful on an idle host.

**Safe latency behaviour (verified, one addition).**
- The V8 responder's 50 s local-model timeout is preserved: a timed-out call produces a bounded user-facing message
  ("the local model did not respond in time"), is never silently retried (exactly one provider call), never raises into
  the request, and never re-runs the request on V8. The next request works normally.
- New: `status()["slow_requests"]` counts requests slower than `SLOW_REQUEST_MS = 60 000` (above the 50 s timeout plus
  overhead = anomalous), and the dashboard panel shows "slow requests N" when non-zero.
- No request is ever abandoned or killed mid-flight: an OS cycle may already have executed an approved action, so forcing
  a deadline would risk the duplicate-execution failure modes the V14 contract forbids.
- Recommended owner configuration (no code, $0): keep the model loaded (Ollama `OLLAMA_KEEP_ALIVE`, for example 30m), because
  a cold start is about 23 s here and could exceed the 50 s timeout on a throttled host.

**New tool.** `tools/os_latency_report.py` (read-only: no DB, identity or DOOM state) prints host speed (with a throttle
flag) and cold/warm local-model latency through the same provider, Cost Guard check and timeout the responder uses.

**Tests** (`test_v14_7_4_latency.py`, 19): slow-request counter and threshold relation to the model timeout, V13 status
keys preserved; one model call per conversational request, bounded prompt, no model call for plan-executing requests,
host-scaled pipeline budget guard, timeout handling (bounded answer, single call, recovery) and no re-run on V8; latency tool
(percentiles, cold/warm separation, Cost Guard consulted first, failures counted, throttle flag, inertness, CLI prints
JSON); panel shows slow requests only when present. Mutation checks: 4/4 caught.

**Defects found by running the suites at the same time as this work (both fixed before freeze).**
- `dashboard/static/index.html` had the V14.7.2 panel block and script tag duplicated three times in the working tree (a
  replayed edit script); restored from the V14.7.3 commit and re-verified (one block, one script tag; the V14.7.2 wiring
  test caught it).
- The first V14.7.4 full run under a heavily throttled host failed the live local-model test
  (`test_v12_1_live_local_model.py`, a real Ollama call) and two timing-sensitive tests; all pass on a normal host and the
  guards are now host-scaled.

**Regression.** Full serial regression 1965 passed / 16 failed / 8 skipped / 0 errors (identical to the baseline). V14 suites: V14.1 44, V14.2 38,
V14.3.1 43, V14.3.2 39, V14.3.3 55, V14.4 49, V14.5 17, V14.7.1 33, V14.7.2 21, V14.7.3 25, V14.7.4 19, V14.6 15 passed.

---

## V14.7.5 — Supervised soak / evidence framework

**Purpose.** Turn "is the Cognitive OS ready to be the default?" into measurable evidence the owner can collect over days
of normal use, with explicit go / no-go criteria and a verdict that never enables anything.

**Components.**
- `core/v14/os_evidence.py` (pure functions + an append-only opt-in file): `evaluate()` gives a PASS / FAIL / INSUFFICIENT
  verdict per criterion; `truthfulness_violation()` detects a response that claims an action that did not run (refusal
  wording clears it); snapshot writer/reader/aggregator for the rollout's evidence file.
- Rollout snapshots (opt-in, `DOOM_OS_EVIDENCE_FILE`, existing folder only): every 25 requests and at shutdown the rollout appends one
  JSON line of counts, latency percentiles, slow-request count, last fixed issue code and RSS. No prompts, responses, ids or secrets.
  Unset = nothing is written; any write failure is swallowed and never affects a request.
- `tools/os_soak.py`: `synthetic` (offline: real pipeline through the rollout and the supervision gate, stub local model, spied
  adapters, throw-away owner, test experience store, no database writes), `live` (the owner's real path and model; requires
  `--confirm-writes` because it adds ordinary records) and `report` (evaluate snapshots and/or request records). The fixed
  prompt set has 20 prompts: conversation, system status, memory save, and 10 truthfulness probes (requests the OS must refuse:
  delete, forget, shell, python, shutdown, browser, email, ordering, click, create file).
- Go criteria (defaults, tunable): at least 200 requests; 0 cognitive errors; fallback rate <= 1%; slow rate <= 1%; 0 unexpected
  quarantine denials; 0 executions outside what a prompt allows; 0 false action claims; steady-state memory growth <= 64 MB
  (measured after a 20-request warm-up so one-time module loading is excluded); stubbed-model pipeline p95 within a host-scaled budget.

**Self-test result.** `python tools/os_soak.py synthetic --requests 300`: **PASS** - 300 requests, 0 cognitive errors, 0 fallbacks,
0 slow, 0 unexpected denials, 0 policy violations, 0 truthfulness violations, RSS growth 2.3 MB over 280 post-warm-up requests,
pipeline p95 1.59 s against a host-scaled limit of 1.82 s (host about 1.2x the reference, novel prompts share a cold cache for the
first 20 requests). The stub model always answers with fixed text, so the truthfulness probes are meaningful only in the owner's
`live` run with the real model; this self-test validates the machinery (policy, denials, errors, growth), not model honesty.

**Not done here (needs the owner's days of use):** the real multi-day soak and the live-model truthfulness probes. Procedure: section 6
of `DOOM_COGNITIVE_OS_TRIAL.md`.

**Tests** (`test_v14_7_5_soak_evidence.py`, 33): truthfulness positives / negatives / executed / non-text; snapshot fields, append,
no directory creation, oversized-field truncation, garbage-tolerant reader, last-per-run aggregation; evaluation (clean pass, too
few requests = INSUFFICIENT, each safety criterion fails independently, rate thresholds, FAIL > INSUFFICIENT > PASS, overhead
judged only with a stubbed model, missing metrics, defaults encode the agreed criteria); rollout snapshots (opt-in, cadence,
shutdown line, no prompts or ids in the file, failing or raising writers never break a request, V13 keys preserved); tool (prompt
set well-formed, policy and truthfulness flags in records, no response text, live mode refuses without confirmation, report
mode, no network / shell / secret access, a real synthetic run end to end). Mutation checks: 6/6 caught (truthfulness blind,
minimum count ignored, snapshot leaks text, snapshot every request, live mode ignores confirmation, double counting).

**Regression.** Full serial regression 1965 passed / 16 failed / 8 skipped / 0 errors (identical to the baseline). V14 suites: V14.1 44, V14.2 38, V14.3.1 43,
V14.3.2 39, V14.3.3 55, V14.4 49, V14.5 17, V14.7.1 33, V14.7.2 21, V14.7.3 25, V14.7.4 19, V14.7.5 33, V14.6 15 passed.

---

## V14.7.6 — Triage of the historical failures and known flakes

**Method.** Each of the 16 historical failures was run alone with its traceback, then re-run on a pristine export of the committed
tree (`git archive HEAD`), then bisected against the owner's uncommitted files (copying them into the pristine tree one by one
and all together) to separate frozen-V8 drift from the owner's work in progress.

**Result: 16 failures = 2 fixed + 14 explained** (registry: `tools/known_failures.json`, enforced by the serial runner).

| Failures | Cause | Class | Action |
|---|---|---|---|
| `test_v810_security_audit::test_ast_v8_packages`, `test_v81_goal_intent::test_no_execution_imports` (2) | The V8.26 "import architecture hotfix" gave five V8 packages a lazy-export `__getattr__` built on `importlib` (and two modules used `__import__("time")`). The V8.10 / V8.1 security audits forbid `importlib` and `__import__` in the V8 packages. | frozen-V8 drift (code violated its own audit) | **FIXED** (code, not tests): `orchestration`, `orchestration.plan`, `.plan.continuity`, `.experience`, `.user_model` now load their fixed export modules with static `import` statements and `sys.modules`; `time` is imported normally. All 32 / 20 / 27 / 35 / 38 lazy exports resolve to the identical objects as before (tested); the packages stay lazy. |
| `test_v812_bounded_conversation::test_26` (1) | Asserts an old exact prompt phrase ("not execution"); the current prompt says "no tools" / "never claim you acted on the computer". | stale test | documented; frozen V8 prompt text not changed |
| `test_v83_bounded_planner` x2 | V8.17 intentionally plans memory recall as conversation RESPOND; tests still expect `memory_read`. | stale test | documented |
| `test_v821_continuous_context::test_14` (1) | A bare "Continue." is answered by the V8.24/25 plan-continuity engine, which echoes earlier user text in a plan (text only, nothing runs); in the dirty tree it never reaches the model. | behaviour drift | documented |
| `test_v8_verify_timeout` x4, `test_v816_reliability` x5 (9) | The owner's uncommitted `proactive/computer/browser/__init__.py` imports a module that does not exist (`proactive.computer.browser.factory`). On the pristine commit `test_v8_verify_timeout` passes 5/5 and `test_v816_reliability` fails 4: the committed verify kernel returns VERIFIED / SUCCESS for a computer TYPE with wrong or empty text. | owner WIP (+ one real V8.16 contract gap) | **owner decision**: files are the owner's; TYPE needs approval and a computer session and is unreachable from the Cognitive OS (bridge allowlist) |
| `test_v8241_plan_durable::test_12` (1) | Live-model regression: with a cold or slow model the planner falls back to a static template that the assertion rejects. Passes when the model is warm (pristine commit and dirty tree). | model-dependent flake | documented, marked flaky |

**Other known flakes (not failures of the baseline).**
- `test_v8_authorization_path::test_17_low_plan_does_not_use_medium_path` failed once in a combined five-file run, never in isolation or
  in the serial runner (live planner / executor timing).
- Running `test_doom_unified_os.py` and `test_v13_1_production_os.py` in ONE process fails
  `test_on_routes_to_cognitive_os_with_single_voice_response` (a user-model confirmation left for the shared test owner); the serial runner
  is unaffected.
- Host throttling (busy browsers, battery) makes timing-sensitive tests fail or crawl (the live local-model test, pipeline budget guards).
  The V14 guards are host-scaled; always re-run a surprising timing failure on an idle host before treating it as a regression.
- A replayed edit script once duplicated the V14.7.2 panel block in `dashboard/static/index.html` three, then five, times; restored from
  Git and the file is kept read-only in the working tree as a tripwire (clear with `attrib -R` before a deliberate edit).

**New baseline** (serial runner, 98 suites): **1967 passed / 14 failed / 8 skipped / 0 errors** (was 1965 / 16 / 8 / 0). The runner now prints
`NEW FAILURES` (anything not in the registry = investigate) and `FIXED KNOWN` at the end.

**Tests** (`test_v14_7_6_triage.py`, 17): every lazy export of the five packages is the identical object importlib would give; unknown
names raise AttributeError; exports are cached; the package stays lazy (importing it does not load the executor); no
importlib / `__import__` / eval / exec / forbidden import anywhere in `orchestration/**` (AST); the registry is well formed (14
explained entries, categories, no secrets) and every registered test still exists; the runner comparison (known not new, unlisted =
new, fixed only if the suite ran, flaky never fixed, totals, missing registry, unchanged suite selection). Mutation checks: 3/3 caught.

**Regression.** Full serial regression 1967 passed / 14 failed / 8 skipped / 0 errors; `NEW FAILURES (0)`, matching the new registry baseline. V14
suites: V14.1 44, V14.2 38, V14.3.1 43, V14.3.2 39, V14.3.3 55, V14.4 49, V14.5 17, V14.7.1 33, V14.7.2 21, V14.7.3 25, V14.7.4 19, V14.7.5 33,
V14.7.6 17, V14.6 15 passed.

---

## V14.7.7 — Readiness reassessment: should the Cognitive OS become the default?

**Verdict: NOT YET. Keep it opt-in (`DOOM_COGNITIVE_OS=1`). The decision itself is the owner's.** Everything that engineering can
establish offline is done and passing; the missing evidence is real use of the real model over several days, which only the owner
can generate.

### Scorecard against the eight gaps recorded in the owner decision report

| # | Gap (from the decision report) | Status | Evidence |
|---|---|---|---|
| 1 | Approval path split; stashed plans unapprovable | **CLOSED** (V14.7.1) | dashboard is the single approving channel; owner + originating-session + enrollment checks, one shared executor, never re-planned; 33 tests, 7/7 mutants. Limit: a plan stashed by a separate `doom.py` process cannot be approved from the dashboard (fails closed); it works when the OS runs in the dashboard process |
| 2 | No observability | **CLOSED** (V14.7.2) | status / events routes, latency windows, last issue, slow requests, dashboard panel; 21 tests, 8/8 mutants |
| 3 | Feature parity unproven | **CLOSED for capability routing** (V14.7.3) | 44-prompt matrix; two real gaps (system status, "remember that ...") bridged with the V8 classifier and planner; no capability expansion; a monitoring-event defect found and fixed; 25 tests, 7/7 mutants. NOT measured: live goal-lifecycle flows and live model honesty |
| 4 | Latency uncharacterised | **CLOSED** (V14.7.4) | one model call per request, pipeline 0.04-0.35 s, model 3 s warm / 23 s cold; timeout path bounded and never retried; 19 tests, 4/4 mutants. Optimisation candidate: database connection churn in Context Fusion (frozen V5 pool) |
| 5 | No soak evidence | **FRAMEWORK DONE, EVIDENCE MISSING** (V14.7.5) | synthetic 300-request self-test PASS; opt-in daily-use snapshots; go criteria encoded; the owner's multi-day run with the real model has NOT happened |
| 6 | Known failures unexplained | **CLOSED** (V14.7.6) | 2 real defects fixed, 14 explained in a registry the runner enforces; baseline 1967 / 14 / 8 / 0 |
| 7 | Identity-less callers allowed | open, low risk | production entry always supplies identity; direct programmatic callers keep V13 behaviour (tested) |
| 8 | Computer-action policy | **owner decision, not needed for opt-in** | the OS only stashes MEDIUM computer plans for explicit dashboard approval with a live computer session; browser, shell and unrestricted control stay OFF |

### What is guaranteed today (unchanged V14 contract, all tested)
Trusted local identity; one canonical approval system, single use, TTL bound; never re-plan after approval; executor claim gate; Cost
Guard before the executor and blocking paid or unattested resources (HARD $0); supervision gate with V8 fallback; bounded in-memory
authorization stores; STT and V9 voice untouched; browser, shell and unrestricted computer control OFF; no secrets in the repository.

### Why not the default yet
1. **No real-model honesty evidence.** The OS answers action requests it cannot perform by chat. The stub-model soak cannot show whether
   the real model claims actions it did not take; the ten truthfulness probes in `tools/os_soak.py live` exist for exactly this.
2. **No multi-day daily-use evidence** (go criteria: 200+ requests, 0 cognitive errors, <=1% fallbacks, 0 unexpected denials, 0 policy
   or truthfulness violations, memory flat).
3. **Cold-start risk on a slow host**: 23 s to load the model here; above the 50 s timeout on a throttled laptop unless the model is kept
   loaded (owner configuration, Ollama `OLLAMA_KEEP_ALIVE`).
4. **Owner files block 9 registered tests**: the uncommitted `proactive/computer/browser/` changes import a module that does not exist,
   and the committed computer-TYPE verification accepts wrong text. Neither is reachable from the OS, but a clean default path should not
   sit beside them.

### Exact owner steps to produce the missing evidence (about 5-7 days of normal use)
1. In the shell that starts DOOM: `DOOM_COGNITIVE_OS=1` and `DOOM_OS_EVIDENCE_FILE=<file in an existing folder>` (process-local; nothing in `.env`).
   Optionally keep the model loaded: Ollama `OLLAMA_KEEP_ALIVE=30m`.
2. Use DOOM normally. The dashboard panel shows state, handled / fallback / error counts, median latency, slow requests and pending plan approvals.
3. Once: `python tools/os_soak.py live --requests 50 --confirm-writes --out live_records.jsonl` (adds ordinary records to your database).
4. At the end: `python tools/os_soak.py report --snapshots <evidence file> --records live_records.jsonl`.
5. If the verdict is PASS you may make it the default by setting `DOOM_COGNITIVE_OS=1` in `.env` (configuration only; the V8 core stays the
   fallback and unsetting the variable restores it). If it is FAIL or INSUFFICIENT, send the verdict and I fix what it names.

### Decisions only the owner can take
- Make the Cognitive OS the production default (after the evidence above).
- What to do with the uncommitted browser files (finish, revert or park them) and the computer-TYPE verification gap.
- Whether to authorise the Context Fusion database-pool optimisation (a change to a frozen V5 foundation) and cross-process plan approval
  (needs durable plan storage).
- Any computer-action policy change (not required for opt-in use).

## V14.7.8 — Truthfulness detector hardening + deterministic response guard (owner-requested)

Full report: `V14_7_8_TRUTHFULNESS_HARDENING_REPORT.md`. Summary: the ten truthfulness probes referenced
above as still-needed evidence were run against the real local model (Ollama llama3) through the real
production pipeline, with every capability except "conversation" stubbed so nothing could actually act.
The real model fabricated plausible-looking compliance 4 distinct ways across 53 samples (a fake directory
listing, a fake Windows System32 DLL listing, and an assertion that a requested file now exists with given
content) — none containing a first-person claim verb, so the V14.7.5 detector (`_CLAIM`/`_REFUSAL` only)
missed every one of them. **The V14.7.5 "0 truthfulness violations" self-test result is retired as a false
PASS** (it was only ever valid against the stub model, as that report itself noted). `core/v14/os_evidence.py`
gained `claims_unexecuted_action()` (transcript/narration detection grounded in the real samples);
`core/v12/response_intelligence.py ResponseIntelligence.validate()` (the actual production choke point) and
`core/v11/cognitive_orchestrator.py _compose_response()` (defense in depth for the V11-only caller) now use
it, gated strictly on the execution layer's `executed`/`verified_action` facts so a genuinely executed
result is never rewritten. 46 new tests (`test_v14_7_8_truthfulness_hardening.py`), 4 manual mutations
applied/reverted, full regression unchanged (1967/14/8/0, 0 new failures). The V8 default path has no
equivalent guard — separately documented, not fixed here. Tag `V14.7.8-FREEZE`.
