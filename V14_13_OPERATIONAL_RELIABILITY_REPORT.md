# DOOM V14.13 — Operational Reliability & End-to-End Acceptance: Implementation Report

**Date:** 2026-10-09 · **Branch:** DOOM-V14-2 · **Base:** `de74773` (`V14.12-FIX`)

## 1. Baseline (Phase 1)

Branch `DOOM-V14-2`, HEAD `de74773430b91315d1915b6094959a27660ff2dd`, tag `V14.12-FIX`, 184
pre-existing dirty/untracked lines — confirmed matching the handoff exactly before any work began.
Regression baseline: `1967 passed / 14 failed / 8 skipped / 0 errors` across 98 suites
(`tools/known_failures.json`). The owner's pre-existing, uncommitted Groq/NVIDIA provider-priority
reorder in `core/model_router.py`/`core/v14/provider_policy.py`/wording in `dashboard/server.py`/
`dashboard/static/js/app.js` was confirmed present and untouched going in.

## 2. Audit method

A dedicated read-only subagent investigated Voice (C) and Model-Routing failure/fallback (B) with
file:line evidence, since this session had the least existing context there. Identity/ASK (A),
Tasks/Approvals (D — already exhaustively audited in V14.12), Work Context/Dashboard (E — V14.9–
V14.11), and Failure recovery (F) were re-verified directly, reusing this session's deep existing
context plus fresh, targeted checks (the ASK-status refresh-cadence trace in particular).

## 3. Findings — confirmed defects vs. hypothetical concerns

### 3a. FIXED: dashboard model-indicator inconsistency (concrete, reproducible)

- **Files/functions**: `dashboard/server.py:1862` `get_agent_models()` (drives Home's "MODEL"
  telemetry chip and Chat's "Routed Model" sidebar — both from the same single fetch, confirmed by
  `app.js`'s own comment) vs. `dashboard/server.py:1536` `get_system_intelligence()` (drives System's
  "Intelligence Providers Matrix").
- **Reproducible contradiction**: the two routes computed "what's the active model right now"
  differently. `get_agent_models()` derived it from `model_router.get_intelligence_matrix()`'s static,
  health-check-based `is_enabled_for_routing` flag; `get_system_intelligence()` called the real
  `model_router.route("general")` selection, which additionally consults the provider circuit breaker
  and a live Cost Guard runtime authorization that the static matrix never checks. When a provider's
  circuit breaker is open, or Cost Guard currently blocks it at request time, while its health check
  still passes, the two endpoints could report genuinely different active providers — Home/Chat
  showing one answer, System showing another, for the same real moment.
- **Severity**: real, user-visible truthful-state-reporting defect; not a security issue (no
  authorization/approval logic involved).
- **Existing protections**: `test_v14_8_router_policy.py::test_D4` already asserted the provider
  *list* matched between the two endpoints, but never asserted the *active* value did — a genuine,
  confirmed test-coverage gap, not just a code gap.
- **Fix**: `get_agent_models()` now calls `model_router.route("general").name` — the exact same real
  selection `get_system_intelligence()` already used — instead of re-deriving "active" from the
  matrix alone. No change to `ModelRouter`, the circuit breaker, Cost Guard, or the owner's pending
  Groq/NVIDIA priority work.
- **Frozen contract implicated?** No — this only changes which already-existing, already-correct
  function one route calls; routing policy, eligibility rules, and priority order are untouched.

### 3b. CONFIRMED, documented, NOT fixed (low severity or frozen-contract-blocked)

| Finding | File(s) | Why not fixed this phase |
|---|---|---|
| ASK identity chip can show stale "ASK ACTIVE" after the real session silently expires, until the user's next command | `dashboard/static/js/app.js:1457-1495` `refreshAskStatus()` (called once at load, once per command, never periodically) | Self-correcting: `executeGoal()` → `postTrustedV8Command()` re-validates fresh on every actual command, so no action is ever taken on a stale belief. A real fix would need either new polling (against this project's own established anti-polling discipline from V14.9–V14.11) or conflating WS-disconnect with session-expiry (which would produce false "locked" claims on ordinary network blips — worse, not better). Low severity, correctly self-heals exactly when it matters. |
| Mic/voice-out state has no backend→frontend reconciliation; multiple tabs or a stale `localStorage` value can drift from the server's real, shared state | `app.js`'s `syncClapSensor()`/`syncVoiceMute()` vs. `core/v14/dashboard_voice.py`'s process-wide singleton | By the code's own explicit comment, this is deliberate: "UI gating only — not security." Real but cosmetic; reconciling it would require either polling or a push mechanism, out of scope for "smallest justified increment." |
| Clap-pipeline STT failure ("no speech heard") and "STT broken" (missing weights/blocked) are indistinguishable to the owner — both just say "Standing by, Boss." | `core/listen.py:112-125`, `dashboard/server.py:246-256` `on_dashboard_clap()` | Fails safely (no crash, no hang, bounded 8s timeout) — only reduces debuggability, not safety or truthfulness about what DOOM *did*. |
| A narrow generation-token race between `stop()` and `speak_with_delivery()` can silently drop a just-queued utterance | `core/voice/engine.py:518-521, 597-646` | **Frozen V9 voice architecture.** Per AGENTS.md: "Do NOT redesign V9... Future changes should normally belong in V10 or a later version unless explicitly authorized as maintenance." Not touched — reported per the explicit instruction to stop and explain rather than modify a frozen contract. |
| `speak_with_delivery` is defined twice in the same class (second silently shadows the first); one line of dead/unreachable code in `_synthesize_request` | `core/voice/engine.py:381-428, 597-646, 236` | Same frozen-V9 reason. Not a live behavioral bug (Python always uses the second, working definition) — a code-quality finding, not a reliability defect, and still inside the frozen file. |
| pyttsx3's non-interruptible `runAndWait()` fallback path (when the SAPI driver doesn't expose `WaitUntilDone`) makes `stop()` a no-op until the utterance finishes naturally | `core/voice/backends/pyttsx3_backend.py:65-67, 131-133` | This file has one precedent of authorized V9 maintenance (the V14.6-pinned thread-affinity fix), but this is a *different*, new concern, and a real interrupt-reliability fix here would need non-trivial, platform-specific work — judged too large for this phase's "smallest increment," and still voice-architecture-adjacent. Documented, not fixed. |
| "Fallback" is a deterministic, non-LLM rule-engine (`models/fallback_provider.py`), not Ollama specifically, when zero providers are routable | `core/model_router.py:220` | **Not a defect** — re-verified the dashboard already shows this honestly today ("NO ELIGIBLE MODEL" / `LOCAL_FALLBACK`, never fabricating a real model name). A terminology clarification, not a bug. |
| `/api/dev/generate_types` silently returns empty code on `NoCapableProviderError` with no error surfaced | `dashboard/server.py:1822-1843` | Gated behind `Depends(_require_dev_mode)` — a dev-only, low-traffic diagnostic route, not part of normal dashboard use. Low severity; out of scope for this pass. |

### 3c. Re-verified, confirmed correct (no gap)

- Session expiration/invalidation/revocation: re-confirmed via the same `load_session_from_raw()`
  checks already verified in V14.10.1/V14.12 — unchanged, still correct.
- WebSocket authentication: confirmed unchanged and correct (V14.12's own live-payload verification
  stands).
- Clap-sensor echo prevention (DOOM not re-triggering on its own voice): the subagent found this to be
  a thoughtfully built, already well-tested mechanism (`DashboardVoice.is_busy()`'s `_busy_until`
  deadline specifically closes the "speak queued but not yet audible" race) — confirmed robust, not a
  gap.
- Task/approval safe projection, owner/session binding, single-use tokens: re-confirmed intact
  (V14.12, unchanged by this phase).
- Work Context staleness-clearing, Current-Work/Recent-Activity separation, per-source failure
  isolation: re-confirmed intact (V14.9–V14.11, unchanged by this phase).
- Provider request-time failure cascade (`ModelRouter.generate()`'s per-provider try/except and
  circuit-breaker fallover): confirmed correct and already well-tested
  (`test_v14_8_router_policy.py` P2-P5).

## 4. Tests and mutation results

New file: **`test_v14_13_model_indicator_consistency.py`, 7 tests.** Written and run against the
**unfixed** code first — exactly the 2 tests targeting the real bug failed
(`test_2_agent_models_agrees_with_system_intelligence_on_the_same_underlying_state`,
`test_3_the_models_fetch_calls_route_general_not_just_the_matrix`), the other 5 (normal-agreement
case, already-honest zero-provider case, auth, no-side-effects) already passed — confirming the test
suite isolates precisely this one defect before any fix was applied. After the fix: all 7 pass.

**1 mutation** (revert to the matrix-only `active` derivation): reproduced exactly the same 2 original
failures; reverted and re-verified byte-identical via `diff`.

**Regression**: `test_v14_8_router_policy.py` (model-routing policy, directly relevant) and all prior
dashboard-phase suites (V14.9–V14.12, 153 tests) re-run together — all pass except the same,
already-confirmed-unrelated 3 failures in `test_dashboard_canonical_router.py` (`provider_override`
routing, present and unchanged since before V14.10). Named V14 security/identity/approval/
truthfulness/voice/dashboard suites (`test_v14_1` through `test_v14_8_voice.py`,
`test_v820_dashboard_audio_controls.py`, `test_v820_situational.py`,
`test_v820_unknown_intent_diagnosis.py`) — all green.

**Full regression** (`tools/serial_regression.py`):
```
TOTALS: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0} across 98 suites
(baseline: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0, 'suites': 98})
NEW FAILURES (0): []
FIXED KNOWN (0): []
```
Identical to the established baseline.

## 5. Security and approval verification

- No authorization, session, approval, or Cost Guard logic was modified — the fix only changes which
  existing function computes a *display* value.
- `ModelRouter.route()`'s own circuit-breaker and Cost Guard checks are unchanged; calling it an
  additional time from `get_agent_models()` is read-only (no provider is actually invoked — `route()`
  only selects, it never calls `generate()`).
- Re-confirmed (unchanged from V14.12): no secret/internal task data in any public API or telemetry
  payload; task/approval semantics untouched.

## 6. Actual runtime and visual verification

- **Real code execution (TestClient, real route/middleware)**: the divergence scenario, the
  already-correct zero-provider case, and the normal-agreement case were all exercised against the
  actual `dashboard.server` app.
- **Real, separate running process**: a second, isolated instance of `dashboard.server:app` was
  started on `127.0.0.1:8771` (never the owner's port) to confirm `/api/agent/models` is reachable and
  correctly rejects an anonymous request (401) on a genuinely running server, then shut down
  immediately. The owner's own running instance (port 8000, same PID throughout) was never touched.
- **Visual verification**: **not performed.** No pixel-rendered browser check of the Home/Chat/System
  model indicators was done this session — stated honestly rather than claimed.
- Clearly distinguished throughout: unit-level projection tests (pure functions), integration tests
  (TestClient against the real FastAPI app), simulated conditions (mocked circuit-breaker/Cost-Guard
  divergence — a scenario deliberately constructed to prove the fix, not literally observed in
  production), and the one genuine runtime check (the isolated real server process).

## 7. Files changed

- Modified: `dashboard/server.py` (`get_agent_models()` — 3 lines: docstring note, `active_id`
  derivation, `active_provider` value). Staged precisely via `git hash-object`/`git update-index`
  rather than `git add -p`, because this time the owner's 2 pre-existing wording lines
  ("NVIDIA → Groq" docstring/desc text) were immediately adjacent to my own changed lines with no
  unchanged line between them, making clean hunk-level splitting impossible; the staged blob was
  built by applying only my 3 edits on top of `HEAD`'s content, verified via `diff` to contain
  *nothing* else, while the working tree file itself (with both my fix and the owner's wording
  correctly coexisting) was never touched.
- New: `test_v14_13_model_indicator_consistency.py` (7 tests),
  `V14_13_OPERATIONAL_RELIABILITY_REPORT.md`.
- Not touched: `core/model_router.py`, `core/v14/provider_policy.py` (the owner's unrelated Groq/
  NVIDIA work), `core/voice/*` (frozen V9), `core/v14/http_boundary.py`, `dashboard/ask_session.py`,
  `core/task_engine.py`, `core/v14/work_context.py`, Cost Guard, the executor.

## 8. Remaining limitations / blocked items

- The ASK-identity-chip staleness, voice-state drift, and STT-failure-opacity findings are documented
  but intentionally not fixed this phase (see §3b for exact reasoning per item).
- Two voice-architecture findings (the stop/speak race, the duplicate-method dead code) are explicitly
  **blocked on an owner-level decision** to authorize V9 maintenance — not implemented, per this
  phase's own instruction to stop and report rather than modify a frozen contract.
- No visual/pixel verification performed (see §6).
