# DOOM V14.10 — Dashboard Intelligence & Experience: Implementation Report

**Date:** 2026-10-09 · **Branch:** DOOM-V14-2 · **Base:** `b85bc04` (`V14.9.3-FREEZE`)

## 1. Scope

Audit-first, as instructed. The dashboard already went through a V14.1 "UI visual identity" pass —
the screenshot in the repo (`dashboard/screenshot_20260825_215531.png`) is from an older "DOOM V2.0"
cyberpunk-synthwave build; the current, live `index.html` is "DOOM V3," already dark-charcoal/emerald,
already free of the neon rings/music-player/fake-provider-card clutter that screenshot shows. The real
gaps were narrower than the product-direction brief implied, and the implementation reflects that.

## 2. Audit findings (Phase 1)

Full architecture map (frontend framework, routes, design tokens, model/provider source of truth,
Work Context schema, population sources, loading/error states, existing tests, navigation, voice UI)
was produced by a dedicated read-only audit pass before any code was written. Key findings:

- **Frontend**: vanilla JS/HTML/CSS, no framework, no build step, no bundler. `index.html` wires
  `csrf_fetch.js` → `app.js` → `doom-ui.js` → `doom-approvals.js` → `doom-os-panel.js` via plain
  `<script>` tags. Nav: exactly 7 items already wired to real views (Home/Chat/Tasks/Memory/
  Workspace/Activity/System) — no dead links, no "Projects"/"Agents"/"Tools"/"Settings" top-level
  routes exist or are referenced anywhere.
- **Design system**: mature, consistent, not ad hoc — `--doom-*` tokens in `style.css` already give a
  dark charcoal/gunmetal scale (`#030706`…`#111A16`) and an emerald/green accent ramp
  (`#00A86B`…`#00FF88`), AA-contrast text tiers, a real spacing/radius scale, and an established
  card vocabulary (`.active-task-card`, `.sidebar-card`, `.intelligence-card`, skeleton/empty-state
  classes). The requested visual direction is **already the existing token system** — nothing new
  needed inventing.
- **Model/provider truth**: genuinely real, not hardcoded. `GET /api/system/intelligence` and
  `GET /api/agent/models` both derive from `core/v14/provider_policy.py`/`core/model_router.py`
  (traced to `ModelRouter.route()`/`get_intelligence_matrix()`); the Chat view's "Routed Model"
  sidebar and the System view's "Intelligence Providers Matrix" both already consume these real APIs.
  **The Home view displayed none of this.**
- **Work Context**: `GET /api/work_context` (`core/v14/work_context.py`, V14.9–V14.9.3, fully tested)
  was confirmed, again, to have **zero frontend consumers** — a real, demonstrated gap, not a
  hypothetical one.
- **Real defects found, not hypothesized**:
  1. `#ws-status-dot`/`#ws-status-label` are hardcoded `"Online"` in the HTML and **never updated**
     on WebSocket disconnect/reconnect (`ws.onopen`/`ws.onclose` only ever touched an in-memory
     boolean, never the DOM) — a connection indicator that always claims the system is online
     regardless of truth. The supporting CSS (`.status-dot.disconnected`) already existed, unused.
  2. "Recent Activity" is command-log-only (never reflects tasks/approvals/proactive events) **and**
     carried a permanent hardcoded seed row — `"System initialized and connected" / "Just now"` —
     that never goes away if the user hasn't typed a command, i.e. fabricated-looking activity.
- **Tests**: no frontend/JS test harness exists anywhere in the repo (no Node, no package.json); all
  dashboard testing is backend API-level via FastAPI's `TestClient`. This set the testing strategy
  for this phase (see §6).

## 3. Design decision (Phase 2)

Validated the proposed information hierarchy against what's real, then implemented only the
confirmed gaps:

- **Navigation left unchanged.** Renaming Home/Chat/Tasks/Memory/Workspace/Activity/System to
  Home/Projects/Tasks/Agents/Memory/Tools/Settings would mean inventing "Projects"/"Agents"/
  "Settings" views with no real distinct data behind them — exactly the "nonfunctional routes to
  fill the navigation" the task says not to create. Workspace (full embedded IDE) and System
  (Tools/hardware/intelligence/sensors/database sub-tabs) already cover that ground under different,
  already-wired names.
- **Current Work**: new, compact card on Home, sourced from the existing `GET /api/work_context` —
  no new store, no new evidence model.
- **Active model**: new "MODEL" chip in the existing telemetry bar (reusing its existing generic
  `.tm-chip`/`data-tone` CSS, zero new styles needed), populated from the **same already-fetched**
  `/api/agent/models` payload the Chat sidebar already uses — zero new network calls.
- **Recent Activity**: kept separate from Current Work (different DOM, different code path — pinned
  by a test, see §6); its permanent fake seed row replaced with a genuine empty state.
- **Connection indicator**: wired to the real WebSocket lifecycle it was always meant to reflect.

## 4. Implementation (Phase 3)

- **`dashboard/server.py`** (`GET /api/work_context`, the only backend change): adds
  `reliable_project` to the response body, computed via the existing, already-tested
  `reliable_project()` (USER/IDE/GIT/DOOM_TASK only — never MEMORY/INFERENCE). This closes the exact
  asymmetry the V14.9.3 report flagged and deliberately left unfixed at the time ("no live UI
  consumes it yet") — now that a consumer exists, the fix is live. The raw, unfiltered `project`
  field is untouched for any existing consumer of the full shape.
- **`dashboard/static/index.html`**: new `.current-work-card` (loading/idle/active/error states via
  `data-state`) placed right after the greeting, before the orb — the first substantive thing a user
  sees; new `#tm-model` chip in the telemetry bar; `#home-recent-activity`'s hardcoded seed item
  replaced with a genuine `#home-activity-empty` placeholder.
- **`dashboard/static/js/app.js`**:
  - New `loadWorkContext()`: fetches `/api/work_context` once on page load and again whenever the
    user switches back to Home (the same per-view-switch-loader pattern already used for
    Tasks/System/Memory/Activity — no polling, no new timer). Shows `Project: X` when
    `reliable_project` is set, falls back to `Task: X` when only a task is known, folds in
    activity/IDE/branch/file as secondary detail, and shows an explicit, honest idle message
    ("No active project or task detected right now.") when nothing is known. Never reads chat/
    conversation history — only the Work Context API, so a recent conversation can never be
    mistaken for an active project.
  - `renderRoutedModels()` (already existed, unchanged otherwise) now also writes the real
    `active_provider`/`model` from the same payload into the new MODEL chip; `loadRoutedModels()`'s
    existing catch path sets an explicit "UNAVAILABLE" state on fetch failure.
  - `ws.onopen`/`ws.onclose` now actually toggle `#ws-status-dot`'s `.disconnected` class and
    `#ws-status-label`'s text — the dead affordance now does what its CSS was always built for.
  - `addHomeActivity()` now removes the empty-state placeholder on the first real item.
- **`dashboard/static/css/style.css`**: `.current-work-card`/`.cw-*` and `.home-activity-empty` rules
  added, built entirely from existing `--doom-*`/semantic tokens (`--bg-card`, `--border-mid`,
  `--text-secondary`, `--text-muted`, `--green`, `--red`, `--font-mono`, the existing spacing/radius
  scale) — no new colors, no new design-system entries.

**Cursor**: not touched. The audit found no dashboard-relevant integration surface to reuse or
expand; V14.9.3's conclusion (installed, branding verified, window-title template unverifiable
without launching it) stands unchanged.

## 5. Preserving unrelated work

`dashboard/server.py`, `dashboard/static/js/app.js`, `core/model_router.py` and
`core/v14/provider_policy.py` all had **pre-existing, uncommitted, unrelated** changes before this
phase started: the owner's same-day reorder of the automatic provider priority from NVIDIA→Groq to
Groq→NVIDIA ("speed first," `provider_policy.py:27` comment, dated 2026-10-09). This phase never
touched `core/model_router.py` or `core/v14/provider_policy.py` at all, and for the two files it did
touch, `git add -p` was used to stage **only** this phase's own hunks — the owner's Groq/NVIDIA
wording hunks in `dashboard/server.py` (`/api/agent/models` docstring/desc) and `app.js` (one
comment) remain exactly as uncommitted and untouched as they were before, verified by diffing what
stayed unstaged after selection.

## 6. Testing (Phase 5)

New file: **`test_v14_10_dashboard_intelligence.py`, 20 tests.** Given the confirmed absence of any
frontend/JS test harness in this repo, the strategy mirrors the project's own established pattern for
testing frontend code (`test_v813_bounded_safe_context.py`'s literal-source architectural scans):
real `TestClient`-level tests for the one actual backend change (`reliable_project`), and
structural/source-content assertions for the frontend changes (DOM anchors present, idle/error state
strings exist, voice/mic IDs preserved, no secret-shaped strings, no duplicated model-truth source).
This is explicitly **not** a claim of pixel-rendered visual testing — see §7 for what real visual
verification was and wasn't performed.

Covers all 10 required checks: canonical Work Context rendered correctly (1-3); stale IDE/Git
evidence disappearing from Current Work, reflected through the dashboard route specifically (4);
USER-sourced context surviving the same event (5); Recent Activity structurally independent of
Current Work, hardcoded seed removed (6-8); active model reusing the existing `/api/agent/models`
payload with no second fetch or hardcoded name (9-10); loading/idle/active/error states all present
and distinct, including the model chip's unavailable state and the now-functional connection
indicator (11-13); voice/mic DOM anchors and JS wiring unchanged (14-15); no secret/session/CSRF/
auth-shaped content in the new response or new frontend code (16-17); full backward compatibility of
the `/api/work_context` response shape plus the anonymous-rejection contract (18-20).

**Mutation test**: reverted `reliable_project(ctx)` to the naive `ctx.project.value` (i.e. the exact
pre-existing bug, unfiltered) — caught immediately by
`test_2_unreliable_inference_sourced_project_is_not_surfaced`. Reverted and re-verified byte-identical
(`diff` against the pre-mutation backup) and green (20/20).

**Named V14 suites** (`.venv/Scripts/python.exe`, individually): `test_v14_1_security.py` (44+47
subtests), `test_v14_2_identity.py` (38+10), `test_v14_3_1_approvals.py` (43+59),
`test_v14_3_2_dashboard_approval.py` (39+24), `test_v14_3_3_approval_execution.py` (55+38),
`test_v14_4_supervised_cognitive_os.py` (49+9), `test_v14_6_final_audit.py` (16),
`test_v14_7_2_os_observability.py` (21), `test_v14_8_triage_ui.py` (36+41),
`test_v14_8_voice.py` (31), `test_v820_dashboard_audio_controls.py` (11) — all green, 0 failures.

**One pre-existing, unrelated failure set found and investigated, not hidden**:
`test_dashboard_canonical_router.py` has 3 failures (`test_03`, `test_07`, `test_09` — all about
`provider_override` not reaching `model_router.generate` for named/disabled providers via
`/api/agent/chat`). Confirmed by direct inspection that this phase's diff touches neither
`/api/agent/chat` nor `provider_override` nor `model_router.py`/`provider_policy.py` at all — these
are pre-existing failures (part of the registered baseline), not a regression introduced here.

**Full regression** (`tools/serial_regression.py`, one fresh subprocess per suite):
```
TOTALS: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0} across 98 suites
(baseline: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0, 'suites': 98})
NEW FAILURES (0): []
FIXED KNOWN (0): []
```
Identical to baseline — confirms the `test_dashboard_canonical_router.py` failures are already
counted in the registered 14, not new.

## 7. Visual verification (Phase 4) — what was and wasn't done, honestly

The owner already had `python dashboard\run_dashboard.py` running (PID 24184, started 2026-10-09
00:54, bound to port 8000) when this phase started. Two choices were available: restart it to pick up
the backend route change, or verify independently. **Restarting it was not done** — it could
interrupt an active session (voice, in-memory Work Context state, pending approvals), and that choice
belongs to the owner, not to an unattended verification step. Instead, a **second, independent
instance of the real `dashboard.server:app`** was started on `127.0.0.1:8771` (not the owner's port,
no browser auto-opened, no `browser` module imported) purely for this phase's own verification, then
shut down immediately after, confirmed not to have touched port 8000 (`Get-NetTCPConnection` before
and after shows PID 24184 on :8000 unaffected throughout).

Against that real, separate, running server process (not `TestClient`, an actual live HTTP round
trip):
- Anonymous `GET /api/work_context` → **403** (security boundary active on a fresh process).
- `GET /`, `/js/app.js`, `/css/style.css` all serve the new markup/JS/CSS from disk, live (confirmed
  present: `.current-work-card`, `#tm-model`, `loadWorkContext`, the `.disconnected` wiring, the new
  CSS rules; confirmed absent: the old hardcoded "System initialized and connected" seed row).
- No `csrf_token`/`session_id_hash`/`DOOM_ASK_UNLOCK` literal anywhere in the served HTML.

**What this does not include**: a pixel-rendered screenshot or browser-based visual check. No
screenshot/browser-automation tool is available to this agent, and launching one (even a single,
non-interactive "open this URL" action) was judged out of scope for an unattended verification step —
the project's own policy treats DOOM's *own* browser automation as permanently off, and launching a
browser on the owner's desktop to look at a page is the same category of action even when the agent
doing it is me rather than DOOM's runtime. Hierarchy, spacing, contrast and responsive behavior were
instead verified the way this phase's own test suite verifies the frontend: by reading the actual
served HTML/CSS/JS, not by rendering it. The `--doom-*` tokens used (`--bg-card`, `--border-mid`,
`--text-secondary` at `#C5D3CA` on a `#0A110E`-family background) are the same ones every other
existing card on this page already uses, so the new card inherits whatever contrast/spacing
properties those already have — **a genuine owner-side look at the running page is recommended**
before considering this phase's visual claims fully closed.

## 8. Security verification

- `reliable_project()` reuses the exact same filter already security-reviewed in V14.9.2/V14.9.3; no
  new authorization/executor code path. `"work_context"` still appears in none of
  `core/cost_guard/guard.py`, `orchestration/authorization.py`, `orchestration/executor.py`.
- New frontend code (`loadWorkContext`, the MODEL chip, the connection-indicator wiring) introduces
  no new fetch target beyond `/api/work_context` and the already-used `/api/agent/models` — no new
  endpoint, no new secret surface.
- Verified (test + live): no `csrf`, `session_id_hash`, `password`, `secret`, `token`, or
  `authorization`-shaped content appears in the `/api/work_context` response body or in the new
  frontend source.
- Session/CSRF/Origin boundary (`SecurityBoundaryMiddleware`) unchanged, re-verified live (403 on an
  anonymous request against the real, separate server process).
- No shell execution, no file mutation, no IDE control, no new background polling, no paid service or
  cloud dependency introduced anywhere in this diff.

## 9. Remaining limitations

- No pixel-rendered visual check was performed (see §7) — recommend the owner open the already-
  running dashboard (or restart it to see the new `reliable_project` field live) and glance at the
  Home view once.
- "Recent Activity" still only logs typed commands (unchanged scope this phase) — it no longer lies
  with a permanent fake seed row, but it still doesn't yet pull from `/api/logs`/`/api/tasks`/
  `/api/v14/os/events` for a fuller picture. Documented as a real, larger follow-up, not done here
  under "smallest meaningful improvement."
- The two redundant CPU/RAM health-text update handlers noted during the audit (`app.js:1240` and
  the patched handler near the end of the file) were left as-is — a minor pre-existing redundancy,
  out of this phase's scope.
- The backend route change (`reliable_project`) requires a server restart to take effect on the
  owner's already-running instance; it will not appear in their live session until they restart it.

## 10. Files changed

- Modified: `dashboard/server.py` (one route, `reliable_project` added — staged hunk only, via
  `git add -p`), `dashboard/static/js/app.js` (Current Work loader, MODEL chip, connection-indicator
  wiring, activity empty-state fix — staged hunks only), `dashboard/static/index.html` (Current Work
  card, MODEL chip, activity empty-state markup), `dashboard/static/css/style.css` (new card/empty-
  state rules, all existing tokens).
- New: `test_v14_10_dashboard_intelligence.py` (20 tests), `V14_10_DASHBOARD_INTELLIGENCE_REPORT.md`.
- Not touched: `core/model_router.py`, `core/v14/provider_policy.py` (owner's own in-progress,
  unrelated work — left entirely alone), Cost Guard, authorization, the executor, V9 voice, STT,
  `core/v14/work_context.py` and its adapters, the IDE iframe, Cursor integration.
