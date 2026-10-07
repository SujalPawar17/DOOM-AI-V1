# DOOM — Master Autonomous Development Specification

This file is the repository-resident source of truth for autonomous DOOM development. A fresh
Claude Code (or any agent) session must be able to continue the work from this file, `AGENTS.md`
and the Git history alone, without any earlier conversation.

**How to use:** read this file and `AGENTS.md`, inspect Git (`git status`, `git log`, current
branch, tags), determine the current phase (sections 4 and 14), and continue the approved roadmap
without waiting for phase-by-phase user instructions. Stop only for the owner-level conditions in
section 12.

Secrets policy: this file contains no credentials, tokens, grants, authorization IDs or enrollment
secrets, and must never be given any.

---

## 1. Mission and final architecture

DOOM is a Personal AI OS / personal assistant (not a chatbot): voice interaction, local speech
recognition, cognitive context, memory, user model, goals, reasoning, planning, verification,
orchestration, controlled tools/actions and durable personal context, operating under strict
safety, identity and cost boundaries.

Final intended architecture (V14):

```
trusted local identity (V14.2)
  -> input (voice / console / dashboard)
  -> Cognitive OS pipeline (V10/V11/V12 stack, DoomOS; opt-in DOOM_COGNITIVE_OS=1; V8 core is the default and the fallback)
       context -> goal -> memory/user model -> bounded reasoning -> plan -> risk classification
  -> Cost Guard -> authorization (canonical V14 approval store) -> approval if required
  -> bounded execution (V8 executor / V7.4 filesystem kernel) -> independent verification
  -> response (V9 voice/text, frozen) -> outcome / memory
```

Principles: local + free + offline; fail closed; one canonical approval system; the exact approved
subject is what executes; nothing is ever re-planned after approval.

## 2. Lineage and frozen checkpoints

Branch history (current branch `DOOM-V14-2`; no upstream configured; local tags only, nothing pushed):

| Version | Commit | Notes |
|---|---|---|
| V8 (V8.28) | `d70e0ed` | historical, frozen (branch DOOM-V8) |
| V9 | `fb8fac9` "V9 final voice architecture and acceptance" | FROZEN (voice) |
| V10 | `0fbbc5a` "V10 cognitive architecture complete" | frozen |
| V11 | `29c69b4` V11.10 final acceptance, tag `V11-FINAL-FREEZE` | frozen |
| V12 | `03fbbe5` (12.1) … `1550557` (12.7); tags `V12.1-FREEZE`…`V12.7-FREEZE` | frozen |
| Unified OS | `ebb45e0` tag `DOOM-UNIFIED-OS`; security audit `007c67f` (`DOOM-SECURITY-AUDIT`); performance `511b334` (`DOOM-PERFORMANCE-AUDIT`); final `0b87f11` (`DOOM-FINAL`) | frozen |
| V13 | `a63da61` "V13 production cognitive OS and safe interaction freeze", tag `DOOM-V13-FINAL` | frozen |
| V14.1 | `7d15931` production security hardening freeze | frozen |
| UI identity | `9303492` DOOM UI visual identity freeze | frozen |
| V14.2 | `54cec0c` trusted local identity freeze | frozen |
| V14.3.2 | `bf0e9f7` canonical approval consolidation freeze | frozen |
| V14.3.3 | `eae6844` approval execution and voice integration freeze | frozen |
| V14.4 | `181fd78` "V14.4 supervised Cognitive OS freeze", tag `V14.4-FREEZE` | frozen |
| V14.5 | `e2c06a8` "V14.5 state and lifecycle cleanup freeze", tag `V14.5-FREEZE` | frozen |
| V14.6 / V14 final | `268cee8` "DOOM V14 final production freeze", tag `DOOM-V14-FINAL` | frozen |
| V14.4.1 (post-freeze fix) | `a2d9883` "V14.4.1 supervision gate audit-noise fix", local tag `V14.4.1-FIX` | narrow fix after the final freeze; `DOOM-V14-FINAL` is not moved |

Verify the actual state with `git log --oneline` and `git tag`; never trust this table over Git.
Do not amend, rewrite or move any frozen commit or tag.

## 3. Current status

**The V14 roadmap is COMPLETE and frozen; an owner-authorized Cognitive OS readiness program (section 4b) follows it.** State at the time of writing (verify with Git):

- Branch `DOOM-V14-2`; the final production freeze is `268cee8` ("DOOM V14 final production freeze",
  local tag `DOOM-V14-FINAL`); a docs-only commit `212c91c` (records the tags in this file and `AGENTS.md`)
  follows it. Local tags `V14.4-FREEZE` (`181fd78`) and `V14.5-FREEZE` (`e2c06a8`). No upstream is configured
  and nothing has been pushed.
- V14.3.3 (`eae6844`): voice/console file request -> canonical approval request -> dashboard approval ->
  redeem (single use) -> execute the STORED subject -> verify independently; D1 (executor claim registry) closed.
- V14.4 (`181fd78`): D2/D3/D4 closed; supervised capability gate in front of the opt-in Cognitive OS; 45 tests,
  8/8 mutants caught.
- V14.5 (`e2c06a8`): bounded V8 pending plans, canonical-store maintenance, lifecycle model; 17 tests, 5/5 mutants.
- V14.6 (`268cee8`): final audit tests (15), canonical acceptance report with the release inventory.
- Post-freeze fix `a2d9883` (local tag `V14.4.1-FIX`): the gate's shell-quarantine probe reads the static
  registry instead of `tool_quarantine.check()` (which wrote 4 audit events per Cognitive OS request).
  One function, 4 new tests, 5/5 mutants caught, regression unchanged. Later docs-only commits may follow it.
- Regression at the V14 final freeze: 1965 passed / 16 failed / 8 skipped / 0 errors; after V14.7.6: 1967 / 14 / 8 / 0 (the 14 are the
  registered historical failures, section 7).
- The working tree also contains PRE-EXISTING user work (23 modified tracked files and about 148 untracked
  scratch/debug files). It is not part of any V14 phase and must stay untouched. See section 9.

## 4. Roadmap

1. **V14.3.3** — done (`eae6844`).
2. **V14.4 Supervised Cognitive OS** — enable the unified Cognitive OS only through a supervised
   capability gate, default fail-closed. Fix D2/D3/D4. Audit and classify every legacy approval path
   (V6, V8, V10, V11, V12.3, V12.5, DoomOS, legacy resume) as active / reachable / test-only /
   quarantined / deprecated / duplicated. Required matrix: read-only, low, medium, high, critical,
   denied, approved, rejected, expired approval, replay, plan mutation, identity revocation, session
   loss, execution failure, verification failure; then full regression. Freeze message:
   `V14.4 supervised Cognitive OS freeze`.
3. **V14.5 State and lifecycle cleanup** — audit identity, session and approval lifecycle; stale
   sessions, expired/revoked approvals, crash recovery, stale grants, duplicate approval stores,
   DB init, env loading, import-time side effects, memory growth, resource cleanup; one coherent
   lifecycle model; measure startup / request / identity / approval overhead, memory and CPU against
   earlier measurements. No destructive DB cleanup without evidence and owner authorization; only
   consolidate code that is unreachable/redundant/safely replaceable, with tests proving equivalence.
   Freeze message: `V14.5 state and lifecycle cleanup freeze`.
4. **V14.6 Final production acceptance** — no new features. Static + dynamic security audits
   (eval/exec/shell/subprocess/path traversal/file write/browser/computer/credentials, owner and
   session spoofing, replay, plan substitution, self-approval, CSRF, Origin/WS-origin, secrets),
   full regression, performance, controlled long-run (no duplicate executions, no authorization
   leakage, no memory/thread runaway, no stale grants/sessions), cost audit (HARD $0), canonical
   docs (including a stable V14 section in `AGENTS.md`), final release file-set inventory. Freeze
   message: `DOOM V14 final production freeze`. Then one comprehensive final report (architecture,
   capabilities, security/identity/approval/Cognitive-OS/voice/execution/verification/memory/provider
   models, browser/computer/shell restrictions, cost, test results, known historical failures,
   performance, final commit, branch/tag state, limitations, recommended next direction).
5. Do NOT start a speculative V15.

## 4b. Post-V14 Cognitive OS production-readiness program (owner-authorized)

The owner authorized autonomous, non-destructive work toward a production-default decision for the Cognitive OS
(see `DOOM_COGNITIVE_OS_TRIAL.md` and the owner decision report in the conversation history of 2026-10). Workflow
per milestone: AUDIT -> DESIGN -> IMPLEMENT -> FOCUSED TESTS -> SECURITY -> MUTATION -> CROSS-PROCESS -> FULL
REGRESSION -> PERFORMANCE/SOAK -> FIX -> RETEST -> ACCEPT -> DOCUMENT -> COMMIT/FREEZE (normal commit + new local tag
`V14.7.<n>-FREEZE`, message `V14.7.<n> <name> freeze`) -> continue. Do not push. Document each milestone as a section
in `DOOM_V14_ACCEPTANCE_REPORT.md`.

| # | Milestone | Status |
|---|---|---|
| 1 | V14.7.1 approval-path unification (dashboard = single approving channel for OS-stashed plans) | DONE (tag `V14.7.1-FREEZE`) |
| 2 | V14.7.2 Cognitive OS observability (rollout state, fallback counts, latency, audit, pending approvals panel) | DONE (tag `V14.7.2-FREEZE`) |
| 3 | V14.7.3 feature-parity audit and golden-prompt tests against the V8 core (+ capability bridge for system status / memory save) | DONE (tag `V14.7.3-FREEZE`) |
| 4 | V14.7.4 latency characterization and safe latency/timeout behaviour | DONE (tag `V14.7.4-FREEZE`) |
| 5 | V14.7.5 supervised soak / evidence framework (the owner's multi-day run is still to be done) | DONE (tag `V14.7.5-FREEZE`) |
| 6 | V14.7.6 triage of the 16 historical V8 failures and known flakes (2 fixed, 14 explained in `tools/known_failures.json`) | DONE (tag `V14.7.6-FREEZE`) |
| 7 | V14.7.7 readiness reassessment (the production-default decision itself is an OWNER decision) | DONE: verdict NOT YET, keep opt-in (tag `V14.7.7-FREEZE`) |
| 8 | computer-action policy change | not needed for opt-in use; only on an explicit owner decision |
| 9 | V14.7.8 truthfulness detector hardening + deterministic response guard (owner-requested, scoped maintenance; real-model probes found the V14.7.5 "0 truthfulness violations" result was a false PASS — see `V14_7_8_TRUTHFULNESS_HARDENING_REPORT.md`) | DONE (tag `V14.7.8-FREEZE`) |

**Program status:** all engineering milestones are DONE. What remains is owner-generated evidence (a real-model, multi-day soak, procedure in
`DOOM_V14_ACCEPTANCE_REPORT.md` section V14.7.7 and `DOOM_COGNITIVE_OS_TRIAL.md` section 6) and the owner decisions listed there. V14.7.8 was a
narrow, owner-requested fix to the truthfulness detector/guard, not a new milestone in this sequence's own right. A fresh session should NOT
invent more milestones: verify the repository, report the state, and act on the owner's soak verdict if one is provided.

Current status of each row is authoritative in `git log --oneline` and the tags `V14.7.<n>-FREEZE`; this table
lists intent. Owner-decision boundary for this program: enabling the Cognitive OS as the production default;
capabilities beyond the approved scope (browser, computer, shell); frozen security contract changes; paid/cloud
services; new secrets; destructive cleanup; modifying user work; pushing; a new product direction. Keep the
Cognitive OS opt-in until that decision. The same Hard constraints (section 5), Git protection rules (section 9)
and STOP conditions (section 12) apply.

## 5. Hard constraints (never relax)

- **HARD $0 recurring cost.** Local + free + offline. No paid APIs, cloud inference, paid TTS/STT,
  hidden recurring services. Never weaken or bypass `core/cost_guard/`. Never add Cost Guard entries
  to make a test pass.
- **Browser automation: permanently OFF.** Do not enable, work around, or add browser drivers or
  execution paths. `proactive.computer.policy.browser_allowed()` must stay False. A browser action
  must not become executable merely because it is marked approvable.
- **Unrestricted computer control: OFF.** CLICK/TYPE etc. are never voice-approvable and need a
  computer session that voice does not have.
- **Unrestricted shell: OFF.** `terminal_execute`, `coding_run_python` and similar stay quarantined
  (`core/v14/tool_quarantine.py`). No arbitrary shell, subprocess, eval/exec, or arbitrary
  network/system action is introduced anywhere.
- **STT is frozen** (`core/stt/local_whisper.py`, local Whisper/faster-whisper). Do not touch it.
- **V9 voice architecture is frozen**, including the original "tactical" voice identity (Kokoro
  `bm_george` + tactical DSP). Never clone or imitate JARVIS, Tony Stark's JARVIS, Robert Downey Jr.,
  Ultron, Marvel's Doctor Doom or any real person's voice. Prosody stays deterministic.
- V8/V9/V10/V11/V12/V13 frozen architecture is changed only by a compatibility-preserving
  integration inside the active phase scope. Reuse existing foundations; no parallel systems.

## 6. Security architecture

### 6.1 Trusted local identity (V14.2, `core/v14/local_identity.py`)
- Owner identity derives only from a DPAPI-protected local enrollment, a per-process HMAC grant and a
  single-use ticket; session observers; `OriginSession`; `verify_origin`; `local_session_info`.
- Entry `core.commands.submit_user_input` obtains the identity via `identity_for_local_request(source)`;
  without a valid local identity the request fails closed.
- NEVER trust a request-supplied `owner_id`, `session_id`, channel, client-provided authorization,
  plan hash or approval state. A revoked identity invalidates its authorizations.

### 6.2 Canonical approval (V14.3.1–V14.3.3, `core/v14/approvals.py`, `core/v14/approved_actions.py`)
- PostgreSQL table `doom_v14_approval_requests` (+ `doom_v14_origin_sessions`). States
  PENDING -> APPROVED -> CONSUMED, plus REJECTED / REVOKED / EXPIRED / INVALIDATED.
- One-time 256-bit grant (only its SHA-256 is stored), row-locked compare-and-set, TTL 120 s (cap 300),
  single use. Feature flag `DOOM_V14_APPROVALS_ENABLED` must equal exactly `1` (default off).
- Subject kind `workspace_action`: CREATE_DIRECTORY, WRITE_FILE, COPY_FILE only. MOVE_FILE and
  DELETE_FILE are excluded. Approve -> redeem -> `execute_redeemed` executes ONLY the stored,
  re-validated subject, then verifies independently (never trusting the kernel's own success).
- The dashboard approves through the trusted-origin route; knowing a hash or grant is never
  authorization.
- There is exactly one authoritative approval system. Legacy paths must integrate with it or stay
  quarantined; do not add a competing authorization system.

### 6.3 Voice-approvable scope (owner decision)
Voice/console may queue approvals only for workspace file operations (create directory, write/create
file, copy). NOT voice-approvable: browser, computer CLICK/TYPE, shell/terminal, external/network,
system-level actions, anything needing a computer session voice lacks. Filesystem execution goes through
the V7.4 kernel `proactive/computer/fs/kernel.py::execute_fs_action` (flag gates, Cost Guard, approval
state, mandatory allowed roots, canonical absolute paths, escape/symlink checks, secret filenames,
64 KB write cap, atomic writes). Capability env flags (`PROACTIVE_COMPUTER_ENABLED`,
`PROACTIVE_COMPUTER_FILESYSTEM_ENABLED`, `PROACTIVE_COMPUTER_FS_ALLOWED_ROOTS`) are never set by code;
tests set them only with `patch.dict`.

### 6.4 Executor claim gate (D1, `orchestration/executor.py`)
`register_execution_claim`, `_consume_execution_claim`, `_test_hooks_engaged`, `_CLAIMS` (bounded 256,
TTL 120 s). A bare plan hash no longer authorizes a MEDIUM+ plan unless `claim_authorization`
(`orchestration/authorization.py`) registered a claim, or execution runs inside
`use_test_execution_hooks`. `test_v8_end_to_end_computer` pins the source lines
`approval_ok = str(authorized_plan_hash) == plan.plan_hash` and
`if _policy_needs_approval(plan) and not approval_ok:`; keep them verbatim.

### 6.5 The four defects (D1–D4)
- **D1** (closed, V14.3.3): a bare plan hash authorized execution. Fixed by the claim registry.
- **D2** (V14.4): `DoomOS.approve()` re-planned after approval. Fix: `approve()` passes the claimed plan
  as `approved_plan` into `process_cognitive_cycle`; Stage 7 uses a `PlanningResult` for that exact plan,
  guarded by `plan_hash == authorized_plan_hash`, owner and session; a mismatch gives
  `APPROVED_PLAN_MISMATCH`.
- **D3** (V14.4): the V10 orchestrator self-approved (`claim_authorization` on its own plan). Fix: V10
  never claims; it stashes a pending approval and reports `APPROVAL_REQUIRED`.
- **D4** (V14.4): legacy `task_engine.resume_task` re-approval had no token and no requester binding.
  Fix: one constructor `_new_pending_approval(...)` yields a bound, tokenized pending call; the
  dashboard `resume_task` route runs under `legacy_request_identity`.

### 6.6 Pipeline invariants (V11/V12)
- Cost Guard runs BEFORE the V8 executor; one request per plan-step capability mapped onto existing
  attestations; unattested capabilities (browser, world_act) are blocked fail-closed.
- Non-plan / planning-failure / cost-blocked cycles carry no execution IDs, never claim execution and
  never create experience records.
- APPROVAL_REQUIRED stashes via `orchestration.authorization`; `authorized_plan_hash` +
  `computer_session_id` must reach the V8 executor.
- Caller context is lowest precedence, scalar-only, privacy-filtered, bounded; it can never inject
  identity/auth/approval/cost keys. V11 never auto-completes goals. V11/V12 derive V9 delivery/prosody
  metadata with V9 pure functions only and never construct VoiceEngine or audio outputs.
- V12 extends V11 only via `_compose_response` / `process_cognitive_cycle` overrides; V10/V11 never
  import V12. Only the V12.3 gateway calls connectors; only the V12.5 controller drives a UI backend;
  only `core.v11.execution_layer` calls the V8 executor. Proactive behaviour only suggests.
- Connectors register only for explicitly configured local paths (`DOOM_WORKSPACE_ROOT`,
  `DOOM_GIT_REPO`, `DOOM_SQLITE_DB`); cloud connectors stay disabled and Cost-Guard-blocked.

### 6.7 Approval and lifecycle rules
Explicit approval where required, single use; the exact approved subject executes; never re-plan after
approval; never substitute an approved action; verify independently; verification failure fails closed;
never silently retry a failed authorized action; expired authorization must not execute; cross-process
approval state uses the canonical store; identity/session/origin binding is respected.

### 6.8 Supervised capability gate (V14.4, `core/v14/supervision.py`)
The Cognitive OS (opt-in `DOOM_COGNITIVE_OS=1`, routed by `core/v13/cognitive_os_rollout.py`) runs only
while cheap deterministic probes hold: execution-claim gate present, browser off, shell tools
quarantined, Cost Guard blocks an unattested and a paid probe, and (when an identity is supplied) it is
complete. Any violation routes that request to the V8 core (`v8_fallback`, error `SUPERVISION:<code>`);
nothing ran in the OS, so no action can be duplicated. The gate never enables anything. The default
stays fail-closed for dangerous actions.

### 6.9 Secrets and logging
Never expose or log credentials, cookies, CSRF tokens, approval grants, authorization IDs, enrollment
secrets or `DOOM_ASK_UNLOCK`. Never commit `.env`. Security audit events
(`core/v14/security_audit.py`) carry fixed codes only.

## 7. Testing and regression requirements

Every meaningful implementation needs focused tests, regression tests, architecture verification,
security/cost verification, mutation/adversarial checks and a final report. Never weaken, skip or delete
tests to get green; never modify historical tests merely to pass; investigate every failure and
distinguish known baseline failures from regressions; do not modify unrelated baseline behaviour.

- Full serial regression: `python tools/serial_regression.py <out.json>` (one pytest process per suite,
  never concurrent; tracked V8–V13 suites plus `test_doom_*`). Use `PYTHONDONTWRITEBYTECODE=1
  PYTHONIOENCODING=utf-8` and `-p no:cacheprovider`.
- Dashboard-dependent suites (V14.1, V14.2, V14.3.x, V14.4) run with `.venv/Scripts/python.exe` (the
  global Starlette/FastAPI versions mismatch; documented, pre-existing).
- V14 suites: `test_v14_1_security.py`, `test_v14_2_identity.py`, `test_v14_3_1_approvals.py`,
  `test_v14_3_2_dashboard_approval.py`, `test_v14_3_3_approval_execution.py`, `test_v14_4_supervised_cognitive_os.py`, `test_v14_5_lifecycle.py`, `test_v14_6_final_audit.py`.
- Other key suites: `test_v8_authorization_path.py`, `test_v8_end_to_end_computer.py`,
  `test_v86_task_state.py`, `test_v87_task_ledger.py`, `test_doom_unified_os.py`,
  `test_v13_1_production_os.py`, `test_v13_5_unified_integration.py`, `test_doom_security_audit.py`,
  plus the V11/V12 commands listed in `AGENTS.md`.
- **Authoritative baseline (since V14.7.6): 1967 passed / 14 failed / 8 skipped / 0 errors (98 suites)**; it was 1965 / 16 / 8 / 0 until the two
  importlib audit failures were fixed. Every phase must reproduce exactly this (new V14 suites only add passes, never failures).
- The 14 remaining failures are explained one by one in `tools/known_failures.json` (stale tests, behaviour drift, the owner's
  uncommitted browser files, one model-dependent flake). `tools/serial_regression.py` ends with `NEW FAILURES` (anything not in
  that registry = a regression to investigate) and `FIXED KNOWN`. Do not "fix" V8 or edit frozen tests to hide a registered entry;
  fix real code defects, and record every status change in the registry.
- Also pre-existing and outside the runner: `test_v4_cognitive.py::test_12_capability_preserving_model_routing`
  and `::test_24_websocket_cognitive_events`.
- Frozen suites run the real rollout under executor test hooks; supervision must not break them.
- Known test-isolation issue (pre-existing): `test_doom_unified_os.py` followed by `test_v13_1_production_os.py` in ONE
  pytest process fails `test_on_routes_to_cognitive_os_with_single_voice_response`; the serial runner (one process per
  suite) is unaffected. Always run suites separately or via `tools/serial_regression.py`.
- Live V8 task ledger: `doom_v8_tasks` and `doom_v8_task_transitions` are real user data; never clean,
  truncate or rewrite them (owner approval required). Test isolation must not write there.

## 8. Entry points

- `python doom.py`: desktop/voice (do NOT use blindly in automated live testing; it activates voice/STT).
- `python .\run_dashboard.py`: dashboard. `python tools/doom_safe_test_window.py`: safe test window
  (identifiers `DOOM_TEST_BUTTON`, `DOOM_TEST_INPUT`; READY -> CLICKED).
- Production routing: `core.commands.submit_user_input` -> V8 core by default; the unified OS is opt-in
  via `DOOM_COGNITIVE_OS=1`. Feature flags live in the local `.env` (never commit it).

### Environment prerequisites (a fresh checkout needs these; none are in the repository)
- Windows 10/11 with Git Bash/PowerShell; Python virtualenv at `.venv/` (`.venv/Scripts/python.exe`; dashboard
  and V14 suites need it) and a global `python` for the serial runner. Install dependencies from the project's
  requirements into the venv; never add paid services.
- Local PostgreSQL on loopback (database `Doom`, created automatically on first import of
  `database.postgres_db`). Credentials come ONLY from a local `.env` (copy `.env.example`, set `DB_PASSWORD`
  and the other `DB_*` values). Without `DB_PASSWORD` database features are disabled (fail closed) and
  DB-backed tests fail or skip. `.env` is git-ignored: never commit it, never print its values.
- Optional local model: Ollama (`OLLAMA_URL`, `OLLAMA_MODEL`, llama3) for live-model tests; they skip without it.
- The trusted-identity enrollment is DPAPI-based and per Windows user; tests use in-memory test enrollment.
- Feature flags are set only in `.env` or by tests via `patch.dict`; code never sets capability flags.
- Use a scratch directory outside the repository for temporary files and run output.

## 9. Git protection rules

- Never: force push, history rewrite, `git reset --hard`, `git clean`, `git restore .`,
  `git checkout -- .`, `git stash` of user work, `rm -rf` on unknown directories, `git add .` / `-A` / `-u`.
- Never overwrite or delete the user's uncommitted work. The working tree intentionally holds
  pre-existing modified files (e.g. `.gitignore`, `doom.py`, `orchestration/*`, `proactive/computer/*`,
  older release reports) and many untracked debug/scratch files. They are NOT part of any phase.
- `orchestration/authorization.py` carries the user's uncommitted browser hunks in addition to the
  committed V14 lines. Stage only the V14 lines (build the blob from HEAD plus the exact change, verify
  with `git show :path`), never the user's hunks. Same for any file that mixes my changes and the user's.
- Before every freeze: inspect `git status`, the staged file list and the staged diff; verify only
  intended files are staged and the pre-existing work is byte-identical (hash the dirty set before and
  after). Test the exported committed tree (`git checkout-index -a --prefix=<scratch>/commit_tree/`, plus
  a copied `.env`).
- Commit only at a phase freeze, with the exact phase message, using specific paths. Do not amend frozen
  commits. Do not push or tag unless separately authorized.
- End commit messages with the Co-Authored-By trailer the harness specifies.

## 10. Autonomous phase loop

For each phase: AUDIT -> ARCHITECT -> IMPLEMENT -> FOCUSED TESTS -> INTEGRATION -> SECURITY ->
MUTATION/ADVERSARIAL -> CROSS-PROCESS -> FULL REGRESSION -> PERFORMANCE/LONG-RUN -> FAILURE ANALYSIS ->
SAFE FIX -> RETEST -> ACCEPTANCE -> GIT FREEZE -> NEXT PHASE. Do not stop between successful phases and
do not wait for "start the next phase". Do not stop for progress updates. Maintain one canonical
acceptance document, `DOOM_V14_ACCEPTANCE_REPORT.md`, with one section per phase (including a
retroactive V14.3.3 section); keep `AGENTS.md` for stable rules only.

## 11. Failure recovery rules

Fix ordinary defects automatically: diagnose the root cause, make the smallest safe fix inside the phase
scope, retest focused then full. Distinguish new failures from the registered known ones (`tools/known_failures.json`). If a frozen test pins a
source line or behaviour, adapt the implementation, not the test. If Claude Code restarts: re-read this
file and `AGENTS.md`, inspect Git, determine HEAD and the last frozen phase, and resume without redoing
completed work. Do not delete data to make tests pass. No destructive DB migration or cleanup.

## 12. Owner-level STOP conditions

Stop (and only then) when: a frozen contract must change; user work would be deleted or overwritten;
history rewrite or force push is needed; paid infrastructure is required; secrets would be exposed;
browser, unrestricted computer control or unrestricted shell would have to be enabled; HARD $0 would be
changed; frozen V9/STT would have to change; destructive DB cleanup is needed; two equally valid
architectures cannot be disambiguated from the repository; a security requirement conflicts with an owner
decision; something cannot be done safely. Report: exact blocker, evidence, files, impact, options,
recommended decision.

## 13. Final DOOM V14 production acceptance criteria

1. Full serial regression equals the baseline (or only improves with new V14 passes); 0 errors.
2. All V14 suites green, including V14.4–V14.6; mutation checks catch every planted defect.
3. D1–D4 closed with tests; no legacy path can self-authorize, replay, or execute without the canonical
   approval; no second competing authorization system.
4. Identity/session/origin spoofing, replay, plan substitution, self-approval, CSRF, Origin/WS-origin
   checks all pass; static scans find no eval/exec/shell/subprocess/browser/credential/path-traversal
   exposure in V14 paths; no secrets in tracked files.
5. Browser, unrestricted computer and shell remain OFF; Cost Guard HARD $0 verified; STT and V9 untouched.
6. Controlled long-run: no duplicate executions, no authorization leakage, no memory/thread runaway, no
   stale grants/sessions; performance not worse than prior measurements.
7. Docs canonical and accurate; release file-set inventory complete; pre-existing user work untouched.
8. Freeze commit `DOOM V14 final production freeze`, then the comprehensive final report.

## 14. Determining the current phase

Run `git log --oneline -8`, `git tag` and `git status`. The newest commit message of the form
`V14.x ... freeze` / `DOOM V14 final production freeze` is the last frozen phase.

- If a phase in section 4 is not yet frozen: that phase is current. Uncommitted new files of that phase
  (a `core/v14/*.py` module or a `test_v14_<phase>*.py`) mean it is in progress: inspect them, finish, test,
  run the full regression, freeze with the exact message from section 4.
- If the V14 roadmap is complete (section 3) AND the owner-authorized program in section 4b has pending
  milestones: continue with the first pending milestone of section 4b (check the `V14.7.<n>-FREEZE` tags).
- If the V14 roadmap is complete and section 4b has no pending milestone (or is absent): there is NO next phase. Do not invent a V15
  or any speculative work. Verify the repository against section 3 (HEAD, tags, regression baseline), report
  the exact state, and wait for an owner-scoped request. Optional follow-ups the owner may authorize
  (all need an explicit request): publish (push / push tags), a supervised trial of `DOOM_COGNITIVE_OS=1`,
  lazy database initialization at import, a decision on the owner's uncommitted browser files that break 9 registered tests, a production caller
  for DoomOS plan approvals, repository housekeeping of the untracked scratch files.
- `tools/serial_regression.py` runs the full serial regression; section 7 lists the V14 suites.

*Last updated after the V14 final production freeze and the freeze-tag documentation commit.*
