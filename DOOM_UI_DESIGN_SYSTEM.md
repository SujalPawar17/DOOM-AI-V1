# DOOM — UI Design System (Visual Identity / Dashboard Redesign)

**Scope:** presentation only (dashboard/static). There are no backend, security, identity, authorization, Cost Guard, STT or V9 voice changes. V14.3 is not started.
**Status:** implemented on branch `DOOM-V14-2` in the working tree. Not committed, staged, tagged or pushed.
**Evidence:** `DOOM_UI_SCREENSHOTS/` (before / after / compare / states).

| File | Change |
|---|---|
| `dashboard/static/css/style.css` | `:root` token layer rewritten to the DOOM palette. Legacy token names (`--cyan`, `--purple`, …) kept and remapped, so every existing rule still works. 39 hardcoded colour literals remapped to the palette. |
| `dashboard/static/css/doom-theme.css` (new) | Component layer: header, nav, telemetry, sentinel, DOOM Core, command console, ASK panels, metal surfaces, responsive, reduced motion. |
| `dashboard/static/css/doom-ide-theme.css` (new) | Workspace IDE skin, linked into the same-origin `/ide` iframe. `server.py` is not modified. |
| `dashboard/static/js/doom-ui.js` (new) | Presentation mirror only (MutationObservers). It has no fetch, no WebSocket, no storage, and never reads input values. |
| `dashboard/static/js/app.js` | Only the core canvas renderer (§4) and 8 colour literals changed. No fetch, session, CSRF, WebSocket, speech or approval line changed. |
| `dashboard/static/index.html` | Markup added: telemetry bar, DOOM Core SVG layers, greeting eyebrow, sentinel severity label, voice waveform, prompt glyph. **All 57 existing IDs and the script order (`csrf_fetch.js` → `app.js` → `doom-ui.js`) are preserved.** |

---

## 1. Visual identity
DOOM is a commanding, armoured, technological sovereign intelligence. It is not a chatbot and not a neon cyberpunk toy.
- **Language:** machined gunmetal plates, near-black depth, and a single controlled energy colour (emerald).
- **Restraint:** energy (green) appears where something is live, selected, or actionable. Most surfaces stay metal.
- **Inspiration, not reproduction:** dark armour and green arcane energy are broad genre cues. There are no logos, artwork, character likeness, mask imagery or copied UI.

## 2. Color system (tokens in `style.css :root`)
| Role | Token | Value |
|---|---|---|
| Background 0 / 1 / 2 | `--doom-bg-0/1/2` | `#030706` `#050A08` `#070D0A` |
| Surface 1 / 2 / 3 | `--doom-surface-1/2/3` | `#0A110E` `#0D1512` `#111A16` |
| Metal 1 / 2 / 3 | `--doom-metal-1/2/3` | `#1A211E` `#242B27` `#303833` |
| Deep emerald | `--doom-emerald-d1/d2/d3` | `#063B27` `#075B3A` `#087A4B` |
| Emerald | `--doom-emerald` / `-hi` | `#00A86B` / `#00C878` |
| Electric | `--doom-electric` / `-hi` | `#00FF88` / `#39FF9A` |
| Text 1 / 2 / 3 | `--doom-text-1/2/3` | `#E8F2EC` `#C5D3CA` `#8B9A91` |
| Muted text | `--doom-muted`, `--text-muted` | `#7F8E86` (see note) |
| Warning | `--doom-amber` | `#E3A33B` |
| Critical | `--doom-red` / `--doom-red-deep` | `#E5484D` / `#7A1418` |

**Legacy mapping:**
- `--cyan` → emerald-hi
- `--purple` → steel `#9FB4A8` (a neutral secondary; no purple remains)
- `--green` → electric-hi
- `--amber` / `--red` → controlled amber / red

**Note:** the brief's `#53615A` muted value measured **3.1:1** on the background, which fails WCAG AA for small labels. Muted text was raised to `#7F8E86` (≥ 4.78:1 on every surface).

**Usage rules:**
- Emerald marks interactive or active states: active nav bar, focus, primary button, live LEDs.
- Electric is reserved for "live energy": the core while processing, recording, the progress fill, and the active nav underline.
- Amber means attention or approval. Red means critical or error only.

## 3. Typography (local system faces only; offline, $0, no web fonts)
- **Display** (`--font-display`): Bahnschrift → Segoe UI Variable Display. Used for headings, nav, buttons and the greeting. Uppercase with 0.06–0.32em tracking for labels.
- **UI** (`--font-ui`): Segoe UI Variable Text. Used for body text, chat and responses.
- **Mono** (`--font-mono`): Cascadia Mono → Consolas. Used for telemetry, status words, clock, metadata and code. This is the restrained technical voice.
- **Hierarchy:** the greeting is 2.3rem/600. View titles are 0.95rem with 0.22em tracking. Labels are 0.62–0.7rem mono.

## 4. DOOM Core
Replaces the cyan/purple particle orb. Structure, from outside in:
1. Metal bezel (static SVG).
2. Tick ring with major notches.
3. Mechanical segment ring (6 segments plus lit edges, drawn on the canvas).
4. Arcane geometry (circle plus two interlocked triangles with nodes).
5. Inner dashed ring.
6. Emerald core with a cached glow sprite and 18 bounded particles.

The labels `#core-state-text` / `#core-sub-text` sit beneath the core.

**State model:** `#orb-stage[data-core]` is derived by `doom-ui.js` from the status text `app.js` already writes, so there is one source of truth:

| data-core | Source states | Visual |
|---|---|---|
| IDLE | ONLINE / IDLE | emerald, slow segment rotation only |
| THINKING | THINKING, PLANNING, VERIFYING, LISTENING | arcane and inner layers turn |
| PROCESSING | EXECUTING, SPEAKING, MODE: | electric; faster segments and ticks; stronger pulse while speaking |
| SUCCESS | COMPLETED | electric-hi, calm |
| WARNING | WAITING_FOR_APPROVAL | amber, slowed |
| CRITICAL | ERROR | red, geometry frozen |
| OFFLINE | `#ws-status-dot.disconnected` | gunmetal, dimmed, frozen |

**Motion budget:**
- At idle, the SVG is fully static; only the canvas moves, at about 30 fps.
- THINKING and PROCESSING use about 60 fps, plus up to three CSS rotations.
- Rendering pauses when Home is not visible (IntersectionObserver) or the tab is hidden.
- `prefers-reduced-motion` renders a single still frame per state change.

See `DOOM_UI_SCREENSHOTS/states/core_states_sheet.png`.

## 5. Navigation
An armour control panel: one recessed metal plate with machined separators.
- **Active button:** raised metal plus an electric underline bar with chamfered ends. Shape and position carry the state, not colour alone.
- **Accessibility:** `doom-ui.js` mirrors `.active` to `aria-current="page"`.
- **Small screens:** at ≤1024px the nav is icon-only. At ≤768px it scrolls horizontally if needed and the duplicated ONLINE pill hides (the telemetry LINK chip carries it).

## 6. Alerts (Sentinel)
`#sentinel-banner[data-severity]` is set from the `[LEVEL]` that `app.js` already writes:

| Severity | Triggering levels | Colour treatment |
|---|---|---|
| `info` | anything else | emerald |
| `warning` | WARN, MEDIUM, CAUTION | amber |
| `critical` | CRIT, HIGH, ERROR, SEVERE, EMERGENCY | deep red |

Every alert carries **three cues**: a text badge (`INFO` / `WARNING` / `CRITICAL`), a coloured left rail, and an icon. It is `role="alert"`. Dismiss behaviour is unchanged.

## 7. Buttons
- **Primary** (`.cmd-execute-btn`, `.v8-ask-approve`, IDE Run): a deep-emerald gradient (`#087A4B`→`#075B3A`) with near-white text (5.2–7.9:1) and an emerald border. Hover brightens and adds a soft glow.
- **Secondary** (`.v8-cs-*`, quick chips, header icons, Cancel): a gunmetal gradient with a hairline steel border. Hover shows an emerald border.
- **Destructive:** red text and border only (e.g. IDE Clear, Chat Clear).
- **Corners:** radius 2–4px (moderately sharp).

## 8. Inputs
- **Command console:** a gunmetal panel with emerald corner brackets, a `>` prompt glyph, and an electric caret. Focus brightens the brackets and adds an emerald border and glow; the wrapper shows focus for the input.
- **ASK unlock input:** a recessed near-black well with an emerald focus border. It remains `type=password` and its value is never mirrored, read, or displayed anywhere.

## 9. Cards / panels
- **Metal recipe:** a vertical gradient from surface-3 to surface-1, a `rgba(197,211,202,.09)` edge, a top inner highlight, and a deep drop shadow.
- **No glassmorphism:** `backdrop-filter` is removed from the header and cards.
- **View headers:** a steel hairline with a 48px emerald accent segment.
- **ASK and computer-session panels:** lock and monitor glyphs, plus status pills. The ASK pill states are `required` (amber), `active` (electric), and `failed` (red).
- **Approval panel:** an amber left rail.

## 10. Voice visualization
- **Command console:** a 5-bar emerald waveform appears inside the console while `#btn-mic.recording` or `.command-input-wrap.listening` is set (a visual mirror only).
- **DOOM Core:** a stronger pulse while `state.coreState === "SPEAKING"`.
- **Header toggles:** listening is shown in electric. The telemetry chips VOICE (ON/MUTED) and LISTEN (ON/OFF) use a hollow LED when off.
- No audio, STT or V9 code is touched.

## 11. Telemetry
`#doom-telemetry` is a sticky bar under the header. Its chips are LINK, COGNITIVE CORE, VOICE, LISTEN, IDENTITY and SYS (CPU/RAM). It mirrors existing DOM state only.

**LED shape plus value text, never colour alone:**

| State | LED |
|---|---|
| ok | diamond |
| warn | triangle |
| crit | square |
| off | hollow circle |

**IDENTITY shows fixed words only:** ASK LOCKED / VERIFYING / ASK ACTIVE / UNLOCK FAILED. It never shows secrets, tokens, session identifiers or cookies (verified by test).

## 12. Animation rules
- Rotation is transform-only. Every running CSS animation costs a style pass per frame (measured), so idle runs **zero** core CSS animations.
- The canvas uses no `shadowBlur`. The glow is a pre-rendered sprite cached per state colour. All particles are filled in a single path.
- Use `requestAnimationFrame` only for the core. It is throttled (30/60 fps) and polls at 4 Hz while paused.
- The decorative brand pulse is now static. Remaining pulses: the connection dot, the active-task dot, and the response indicator.
- `prefers-reduced-motion: reduce` stops all decorative motion.

## 13. Responsive behavior
| Width | Changes |
|---|---|
| ≤1024px | Icon nav; chat sidebar hidden (existing behaviour) |
| ≤768px | Core 210px; brand subtitle and ONLINE pill hidden; telemetry scrolls horizontally |
| ≤480px | Core 180px; brand text hidden; compact header buttons; SYS chip hidden |

Verified at 1440×900, 768×1024 and 390×844, with no horizontal page overflow.

## 14. Accessibility
- **Contrast (WCAG):**
  - text-1 is 14.3–17.7:1; text-2 is 10.6–13.1:1; text-3 is 5.6–6.9:1; muted is 4.78–5.9:1.
  - Emerald-hi is 7.5–9.2:1; amber is 7.5–9.2:1.
  - Red is 4.2–5.2:1. Red text appears on near-black or deep-red fills and is always paired with a text label.
- **Focus:** a global `:focus-visible` double ring (background gap plus emerald). Nav buttons are reachable by keyboard and respond to Enter (tested).
- **ARIA:**
  - `aria-current` on nav; `role="status"` on telemetry; `role="alert"` on sentinel.
  - Decorative SVG and canvas are `aria-hidden`. Existing labels (`aria-label`, `aria-pressed`) are untouched.
- **Not colour-only:** sentinel badges, LED shapes, nav underline shape, and status words.
- **System preferences:** `forced-colors` and `prefers-reduced-motion` are supported.

## 15. Performance
**Method:** headless Edge via CDP, 1440×900, 6 s sampling windows. Original and redesigned files were served the same way and measured in repeated runs under equivalent conditions. Run-to-run variation is significant, so results are given as ranges, not single figures.

**Home — idle**

| Metric | Before | After |
|---|---|---|
| Core script (ms/s) | 13.7–19.1 | **9.8–13.7** |
| Style recalc + layout (ms/s) | 17.7–29.5 | **9.4–12.3** |
| Glow-blurred particles (`shadowBlur` draws per frame) | 42 | **0** (glow is a cached sprite) |

**Off Home** (another view shown): before 14–23 ms/s, because the old core kept animating at full rate. After, about **0.2 ms/s**: the core **pauses when Home is not visible**, and also while the browser tab is hidden.

**Busy states:** while THINKING or PROCESSING is actively running, the core costs about **26 ms/s** of script and about **29 ms/s** of style/layout. This comes from 60 fps rendering plus up to three CSS rotations.
- This busy-state animation is **transient**. It occurs only while a task is actively running.
- The idle dashboard does not maintain it continuously: no backend producer holds these states, and the core returns to the idle budget above when the task ends.

**Not attributable to the UI:** about 250 ms/s of other main-thread script appears identically before and after (in existing app.js subsystems). It is outside this scope and listed under the separate observations below.

## 16. DO NOT rules
- Do not reintroduce cyan, purple or neon gradients, or glassmorphism / `backdrop-filter` on panels.
- Do not use green everywhere. Emerald and electric are for energy, selection and action only.
- Do not add WebGL/3D, large libraries, web fonts or any network dependency (local $0 policy).
- Do not add `shadowBlur`, unbounded particles, or idle CSS animations to the core.
- Do not convey state by colour alone.
- Do not display, mirror, log or store the ASK secret, tokens, cookies, CSRF values, session or enrollment identifiers. Telemetry shows status **words** only.
- Do not move or rename existing element IDs, and do not change the order of `csrf_fetch.js` → `app.js`.
- Do not edit `dashboard/server.py` or other backend or security files to achieve a visual effect.
- Do not use Marvel logos, artwork or character likeness, and do not clone any product UI.

---

## Separate observations (documented, NOT changed — outside visual scope)
1. **Workspace IDE output uses `innerHTML` with backend text** (`dashboard/server.py`, the `/ide` page script: `data.response` and `e.message` are inserted unescaped). This is a potential HTML-injection sink. It is not touched, because it is security/backend code under the V14.1 freeze. Recommended for a future security-scoped version.
2. **Mic button while hands-free listening is already running:** `app.js` calls `SpeechRecognition.start()` again, which throws `InvalidStateError: recognition has already started`. This is a pre-existing logic path that was not modified.
3. **About 250 ms/s of background main-thread script** comes from existing `app.js` subsystems, and is identical before and after.
4. **`[hidden]` was overridden by CSS:** `.v8-cs-bind { display:flex }` defeated the `hidden` attribute that `app.js` toggles, so the window picker was always visible. `doom-theme.css` now honours `[hidden]`; this is presentation only, and the JS logic is unchanged.

## Verification summary
- **Interaction test:** 38/38 (headless Edge against the live dashboard). It covers:
  - asset load order and all 57 IDs; ASK input type
  - 7 nav clicks, `aria-current`, keyboard Enter, focus ring
  - 7 core states plus OFFLINE; pause and resume
  - sentinel info, warning, critical and dismiss
  - voice and listen toggles; waveform; mic path
  - empty ASK submit (no request); send with ASK locked → session check, refusal message, no POST (V14.1 boundary intact)
  - telemetry free of secrets; IDE skin; reduced motion; no uncaught exceptions
- **Security suites:** `test_v14_1_security.py` 44/44 and `test_v14_2_identity.py` 38/38.
- **File integrity:** all 23 pre-existing and 5 V14.2 modified files are byte-identical to the pre-UI snapshot. `dashboard/server.py` and `csrf_fetch.js` are identical to V14.1 freeze `7d15931`.
