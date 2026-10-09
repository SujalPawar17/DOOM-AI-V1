# DOOM V14.10.1 — Dashboard Runtime Verification & Recovery: Implementation Report

**Date:** 2026-10-09 · **Branch:** DOOM-V14-2 · **Base:** `071989c` (`V14.10-FREEZE`)

## 1. Scope

Diagnose a live dashboard screenshot showing RECONNECTING / LINK OFFLINE / "Current work context is
unavailable right now." / Model UNAVAILABLE / Cognitive Core OFFLINE / Voice Out MUTED / Mic OFF /
Identity ASK LOCKED, verify each against its real source of truth, and fix only confirmed defects.

## 2. Root cause, per status

| Status | Root cause | Verdict |
|---|---|---|
| Identity: ASK LOCKED | No ASK session established in this browser | **Accurate.** The literal root cause driving most of the rest. |
| Header: RECONNECTING / Status strip: LINK OFFLINE | `core/v14/http_boundary.py`'s `SecurityBoundaryMiddleware` denies `/ws/telemetry` with no session (pre-existing, unchanged, by design); the client correctly retries every 3s | **Accurate, and newly correct.** Before V14.10's WebSocket lifecycle fix this would have *lied* and shown "Online" even while genuinely disconnected. |
| Cognitive Core: OFFLINE | `doom-ui.js`'s `syncCore()` already had an `offline` branch keyed on `#ws-status-dot.disconnected` — it just had nothing driving that class before V14.10 | **Accurate, pre-existing logic, now finally fed a real signal.** Not a defect. |
| Current Work: "unavailable right now" | `GET /api/work_context` → 401 (no session); `loadWorkContext()`'s catch-all showed the same wording for "no session" as for a genuine failure | **Confirmed frontend defect — fixed.** |
| Model: UNAVAILABLE | `GET /api/agent/models` → 401 (no session); `loadRoutedModels()`'s catch-all did the same | **Confirmed frontend defect — fixed.** |
| Voice Out: MUTED / Mic: OFF | Pure `localStorage`-persisted per-browser preference (app.js's own comment: "UI gating only — not security"), entirely unrelated to ASK/WebSocket | **Accurate, unrelated, not a defect.** Left untouched. |

## 3. Fix implemented

`loadWorkContext()` and `loadRoutedModels()` (`dashboard/static/js/app.js`) now check `res.status`
for `401`/`403` **before** the generic `!res.ok` failure path, and show a calm, accurate "locked"
state (`"Unlock ASK to see your current work context."` / `"Unlock ASK to see routed models."` and an
`"ASK LOCKED"` model chip) instead of alarming "unavailable"/"UNAVAILABLE" wording. A genuine failure
(network error, 500, anything else) still falls through to the original, unchanged "unavailable"
wording — the distinction the task required, not a removal of the failure state. No endpoint,
authentication, or precedence logic was touched; the fix is purely about which of two *already*
accurate HTTP outcomes gets which words.

A third fix was attempted and reverted — see §4.

## 4. An attempted fix that was verified NOT to work, and why

Initially attempted the same locked/error distinction for the WebSocket status label, keyed on the
close code `core/v14/http_boundary.py`'s `_deny()` sends for a denied socket (`4000 + status` = 4401
for UNAUTHENTICATED). **Live verification disproved this before it was committed**: a real
`websockets`-library client connecting to a real, separately-running instance of this exact server
saw the denial as an **HTTP 403 handshake rejection**, not a completed connection that then closed
with code 4401 — because `_deny()` sends `websocket.close` without first sending `websocket.accept`,
which per the ASGI spec makes the server reject the connection at the HTTP-upgrade level. Per the
WebSocket spec, every real browser is required to surface *any* failed opening handshake as a generic
close (`code 1006`, `wasClean: false`) — the server's intended code is never delivered to page JS at
all. A frontend check for `event.code === 4401` would therefore silently never fire. This was reverted
back to a plain, unconditional `"Reconnecting…"` label; the real reason is already communicated
accurately by the Identity chip, the Current Work card, and the Model chip, all three of which read
real HTTP response status codes — which, unlike a WS handshake, **are** reliably exposed to page JS.
Pinned by `test_v14_10_1_dashboard_runtime_diagnosis.py::TestWebSocketCloseCodeApproachWasAbandoned`
so this approach is not silently reattempted.

## 5. Verification against each of the owner's explicit checks

**(1) Full regression vs. baseline.** `tools/serial_regression.py`:
```
TOTALS: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0} across 98 suites
(baseline: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0, 'suites': 98})
NEW FAILURES (0): []
FIXED KNOWN (0): []
```
Identical to the established baseline. Named V14 security/identity/approval/voice/dashboard suites
(`.venv/Scripts/python.exe`, individually) all green; `test_dashboard_canonical_router.py`'s
pre-existing 3 failures (unrelated `provider_override` routing, untouched by any diff in this or the
previous phase) remain exactly as they were.

**(2) Unauthenticated dashboard shows calm unlock guidance.** Verified by *actually executing* the
real, shipped `loadWorkContext()`/`loadRoutedModels()` function bodies (extracted verbatim from
`app.js`, not reimplemented) in a Node `vm` sandbox with a mocked DOM/`fetch` returning a 401 — the
genuine runtime output:
```json
{"state": "locked", "badge": "ASK locked", "body": "Unlock ASK to see your current work context."}
{"modelChipText": "ASK LOCKED", "modelChipTone": "warn", "sidebarText": "Unlock ASK to see routed models."}
```
A simulated genuine network failure (fetch throws `ECONNREFUSED`) on the same real code correctly
still produces the original `"Unavailable"` / `"UNAVAILABLE"` wording — proving the distinction is
real, not just present in both branches by coincidence.

**(3) Unlock ASK → verify recovery.** With a real, valid session (via `TestClient`, exercising the
actual route/middleware code in-process): `GET /api/work_context` → `200` with the real
`reliable_project: "DOOM"` and real workspace/branch fields; `GET /api/agent/models` → `200` with a
real `auto` entry (`active_provider: "ollama"`, `model: "llama3"` — the genuine local fallback in this
test environment, not fabricated). **The WebSocket itself was verified live, authenticated, in-process**
(`TestClient.websocket_connect`, lifespan-managed): a valid session lets `/ws/telemetry` accept the
connection and deliver a real `telemetry_update` message containing genuine `doom_state` and
`active_task` keys — confirming the Cognitive Core/Link indicators would correctly flip back to their
real online state the moment ASK is unlocked, with no code change needed for that recovery path (it
already worked; it was only ever the *pre-auth* messaging that was wrong).

**(4) Invalid/expired/revoked sessions still fail securely.** `core/v14/ask_session.py`'s
`load_session_from_raw()` (pre-existing, untouched) was re-verified, live, for all three cases: an
unrecognized/garbage session token → `401`; a session with `expires_at` in the past → `401`; a
session with `revoked_at` set → `401`. No security logic was touched by this phase; this confirms it
still behaves correctly.

**(5) The reverted WebSocket change left no stray code or tests.** `git diff` grepped for `4401`/
`askLocked` across the whole working tree: the only hit is inside this phase's own explanatory
comment (documenting *why* the approach doesn't work), not any functional code. `ws.onclose` is back
to its exact V14.10 signature (`() => {}`, no `event` parameter) with unconditional `"Reconnecting…"`
wording. The test suite's `TestWebSocketCloseCodeApproachWasAbandoned` class tests the *correct,
reverted* state, not the abandoned one.

**(6) The owner's four unrelated Groq/NVIDIA files preserved, not staged.** `core/model_router.py`
and `core/v14/provider_policy.py` were not touched by this phase at all (confirmed: they do not
appear in this phase's diff). `dashboard/server.py` was not touched this phase either (no commit
needed for it this round). For `dashboard/static/js/app.js`, which this phase *did* touch, `git add -p`
staged only this phase's own 3 hunks (the onclose revert, the two locked-branch additions); the
owner's pre-existing, still-uncommitted "Groq → NVIDIA" wording-comment hunk was left exactly as
unstaged and untouched as it already was, verified via `git diff` after staging.

## 6. Tests

New file: **`test_v14_10_1_dashboard_runtime_diagnosis.py`, 15 tests** — covers: the abandoned
close-code approach is fully reverted with no stray reliance (2); both session-gated endpoints
genuinely still require a session, unchanged (2); the Current Work card's locked/error distinction,
ordering, and exclusivity (4); the Model chip's equivalent (3); V14.10's connection-indicator and
MODEL-chip-reuse behavior still intact (2); Cognitive Core's OFFLINE state is accurate, not
fabricated, sourced from pre-existing `doom-ui.js` logic (1); Voice/Mic state confirmed as local-only,
unrelated (1).

One mutation (removing the Current Work locked branch entirely, reproducing the original bug) caught
immediately by 3 of these tests; reverted and re-verified. Three test-construction bugs were found and
fixed while writing this suite (boundary-slicing picking up an earlier `return;`/wrong function-end
anchor; two instances of a test's own explanatory comment text tripping its own over-broad substring
assertion) — none were source defects.

Full suite re-run on the final state: `test_v14_10_1_dashboard_runtime_diagnosis.py` +
`test_v14_10_dashboard_intelligence.py` + the four V14.9.x Work Context suites +
`test_v813_bounded_safe_context.py` — **169 passed, 0 failed.**

## 7. Security verification

- No authentication, origin, CSRF, or session logic was modified anywhere in this phase —
  `core/v14/http_boundary.py` and `dashboard/ask_session.py` are untouched.
- Re-verified live (not assumed): garbage/unknown, expired, and revoked sessions are all still
  correctly rejected with 401.
- The reverted WS-label approach never reached a committed state in a way that could have been
  mistaken for a security check — it was a presentation-only label, decided before accept, and never
  influenced whether a connection was allowed.
- No secrets, cookies, tokens, or `DOOM_ASK_UNLOCK` were printed, requested, or persisted during this
  diagnosis — all session rows used for verification were synthetic, in-memory test fixtures.

## 8. Is a restart required?

No. This phase changed only `dashboard/static/js/app.js` and `dashboard/static/css/style.css` —
static assets the dashboard already serves fresh from disk on every request (confirmed in V14.10's own
verification). The owner's already-running `dashboard\run_dashboard.py` instance (unchanged PID across
this phase) will serve the corrected wording on the **next browser page reload**, with no server
restart needed. (V14.10's own `reliable_project` backend change still needs a restart to take effect,
as already documented in that phase's report — unchanged by this one.)

## 9. Remaining blockers / limitations

- None identified. The WS "Reconnecting…" label will keep showing generically (not "ASK locked")
  while unauthenticated — this is accepted as correct per §4's finding, not a remaining gap, since the
  real reason is already shown accurately elsewhere on the same telemetry strip.
- The owner still needs to actually unlock ASK in their browser to see the recovered state; this
  phase verified that recovery works correctly in principle (via `TestClient`), not that the owner has
  done so.

## 10. Files changed

- Modified: `dashboard/static/js/app.js` (locked/error distinction in `loadWorkContext()` and
  `loadRoutedModels()`; WS close-code approach attempted then reverted — staged via `git add -p`,
  owner's unrelated Groq/NVIDIA wording hunk left untouched), `dashboard/static/css/style.css` (one
  new `data-state="locked"` rule, reusing the existing `--amber` token).
- New: `test_v14_10_1_dashboard_runtime_diagnosis.py` (15 tests),
  `V14_10_1_DASHBOARD_RUNTIME_DIAGNOSIS_REPORT.md`.
- Not touched: `dashboard/server.py`, `core/v14/http_boundary.py`, `dashboard/ask_session.py`,
  `core/model_router.py`, `core/v14/provider_policy.py`, `core/v14/work_context.py`, Cost Guard,
  authorization, the executor, V9 voice, STT.
