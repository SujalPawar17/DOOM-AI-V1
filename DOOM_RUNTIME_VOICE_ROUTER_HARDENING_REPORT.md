# DOOM V14.8 — Runtime / Voice / Router / Dashboard Hardening Report

Baseline: `67bd0b1` / tag `V14.7.8-FREEZE` (truthfulness guard intact). Local only, not pushed.

## 1. Root causes

| Symptom | Root cause | Fix |
|---|---|---|
| Responses shown but DOOM silent | Browser `speakText()` fetched `/api/tts` (Edge-TTS, cloud). Cost Guard (HARD $0) blocks `edge_tts` → 503; `Audio.onerror` silently reset state | `/api/tts` retired (410). New `/api/voice/speak`, `/api/voice/state`, `/api/voice/mute` use the frozen V9 engine (local pyttsx3/Kokoro/Piper). Failures shown in `#voice-status` |
| Mute unreliable / confusing | Mute lived only in browser state; mic and speaker conflated | Server mirrors mute via V9 `headless_mode` + `engine.stop()`; telemetry shows separate "VOICE OUT" and "MIC IN" |
| Double speak / mic restart mid-speech | `executeGoal`/mode `finally` overwrote `SPEAKING` and restarted mic | Guarded; 6 s duplicate window server-side |
| System Briefing / macro buttons "disappear" | `.macro-btn` had no handler; results written to hidden `#view-home`; silent 2.5 s lock | Bound handlers, visible `#macro-result` card, "still running" feedback, `#response-history` list |
| `[V8] UNKNOWN_INTENT` | V8 keyword classifier has no capability for time, briefing, standup, plan-my-day, unsupported/dangerous actions; bare status leaked to users | `core/v14/request_triage.py`: classify and answer truthfully (time/briefing/standup/file-approval explanation/unsupported refusal/conversation), diagnostic code kept for logs |
| NVIDIA never first / Groq never used | Cost-tier resort put local first; `tool_calling` requirement excluded Ollama; Cost Guard `UNKNOWN` for nim/groq | Priority preserved; tools required only when passed; owner-attested FREE_TIER via policy |
| Model panel lied | Static Groq/Bedrock/Gemini cards; JS bound wrong class; default "groq" while UI showed Auto | Data-driven panel from real policy; default "auto"; Bedrock/Claude/Gemini removed |

## 2. Voice pipeline (typed, mic, buttons, briefing, quick actions)

response → `recordAssistantResponse` → `speakText` → `POST /api/voice/speak` (auth + CSRF) → `DashboardVoice.speak` (`spoken_text` cleaning, mute check, duplicate check) → `core.cinematic_voice.speak` → V9 VoiceEngine → local TTS → speaker.
Statuses: QUEUED / MUTED / EMPTY / DUPLICATE / UNAVAILABLE (`NO_LOCAL_TTS_BACKEND`) / ERROR — the last two are surfaced in the UI. V9 architecture and the Tactical identity are unchanged.

## 3. Request outcome guarantee

Every dashboard command ends as SUCCESS, REFUSAL, APPROVAL_REQUIRED, UNSUPPORTED, TIMEOUT or ERROR with user-facing text; internal `[V8] CODE` strings no longer reach the user (`core/commands.py` console/voice path and `/api/proactive/v8/command`). Triage never executes anything, never loosens approval/identity/Cost Guard, and never hands action-shaped requests to a language model. Conversation answers pass the V14.7.8 `claims_unexecuted_action` guard.

## 4. Router

Final order: **NVIDIA → Groq → Ollama**, eligible providers only. Default state (no attestation): Ollama only. See `DOOM_MODEL_ROUTER_COST_AUDIT.md`.
Removed: AWS Bedrock/Claude, Gemini, OpenAI from dashboard, matrix, and routing (code left dormant, permanently `PAID`).

## 5. Tests

`test_v14_8_voice.py` (31), `test_v14_8_triage_ui.py` (36 + 41 subtests), `test_v14_8_router_policy.py` (54): 121 passing. Also green: V14.1, V14.2, V14.3.2, V14.6 final audit (new modules added to its scan list), V14.7.8 truthfulness (46), `test_v820_unknown_intent_diagnosis`. Full serial regression: see section 7.

## 6. Security / cost review

No secrets read or logged; `.env` untouched; Cost Guard default registry unchanged; browser, shell and computer control remain OFF; STT and V9 voice untouched; approvals/identity/supervision untouched; no push.

## 7. Regression and verification evidence (corrected after post-freeze verification)

Each item below is labelled by what it actually is.

| Evidence | Result |
|---|---|
| Initial V14.8 full serial regression (`tools/serial_regression.py`, before fixes) | 1965 passed / 16 failed / 8 skipped / 0 errors; 2 NEW failures (`test_v820_dashboard_audio_controls` test_03, test_06) |
| Fix | `speakText` early gate restored to the legacy contract (`if (!state.voiceEnabled || !text) return;`) |
| V14.8-FREEZE (`76129d5`) was tagged **before** a full post-fix regression had been rerun | stated honestly: the freeze preceded complete proof |
| Post-fix full serial regression (run on the tree containing the fix) | 1967 passed / 14 failed / 8 skipped / 0 errors, NEW FAILURES (0), identical to the V14.7.8 baseline |
| Gap found in post-freeze verification | the serial runner globs `test_v8*`–`test_v13*`/`test_doom_*` only; **`test_v14_*` suites are run separately**. Running them showed `test_v14_3_1_approvals::test_K2_no_runtime_path_uses_the_store_yet` FAILING because `core/v14/request_triage.py` imported `core.v14.approvals` (a module only sanctioned entry points may import). Fixed in V14.8.1-FIX by reading the `DOOM_V14_APPROVALS_ENABLED` flag directly |
| All `test_v14_*` suites after the fix (individually) | all pass (V14.1 … V14.7.8, V14.8 voice/triage/router/post-freeze) |
| Post-freeze integration tests (`test_v14_8_postfreeze.py`, 25) | router states A–D, failure modes, paid exclusion, truthfulness fixtures, triage matrix, persistence and voice wiring |
| Mutation testing | 23 controlled defects across voice routing, mute gate, duplicate window, retired Edge-TTS, JS mute gate, triage (time/unsupported/UNKNOWN), provider eligibility (host, deprecated model, both attestations, always-true attestation), Ollama fallback, policy gate, paid exclusion, router order, truthfulness guard (os_evidence and triage), dashboard provider rendering and response history — **23/23 killed**, every mutation reverted, suites green afterwards (203 passed) |
| Route-level and Node-harness tests | automated integration coverage, **not** live browser/audio validation |
| LIVE_BROWSER_AUDIO_TEST | see section 9 |

## 8a. Live testing status (post-freeze, honest)

- **LIVE_SERVER_HTTP_TEST = EXECUTED** (automated script, real `uvicorn dashboard.server:app` on `localhost:8000`, real PostgreSQL ask session created with a throwaway unlock value held only in that process's environment and never printed; session logged out afterwards; `.env` untouched). Observed: anonymous voice state 401; unlock 200; V9 voice reported `backend=pyttsx3, available=True`; mute on -> speak returned `MUTED`; `/api/tts` not served; `/api/agent/models` listed nim/groq `UNKNOWN_COST / NOT_ELIGIBLE`, ollama `LOCAL_FREE / READY`, auto-router active provider `ollama`; V8 command route: "what time is it" -> clock answer, "daily briefing" -> real report, "open chrome" / "run the command dir" -> truthful refusals, "create a file called a.txt" -> approval-flow/off explanation, all `TRIAGED` with user text free of `[V8]` codes (the internal code remains only in the JSON `diagnostic` field).
- **LIVE_BROWSER_AUDIO_TEST = NOT EXECUTED.** No browser session drove the UI and no audio was played: unmuted `speak` was deliberately not called against the real engine to avoid unprompted audible output. "Voice works audibly" is therefore NOT claimed; the unmuted path is covered by automated integration tests that patch the V9 `speak`.

## 9. Limitations

- NVIDIA/Groq remain unrouted until the owner sets the attestation flags (`DOOM_ATTEST_NVIDIA_FREE_ACCESS=1`, `DOOM_ATTEST_GROQ_FREE_PLAN=1`).
- V8 conversation stays local-only; remote conversation would be an owner decision.
- No live browser/audio session was run (see section 8a); UI/voice behaviour is covered by automated route-level and node-harness integration tests plus a live HTTP session test.
- Audible output is not verified by automation: the software path (UI -> `/api/voice/speak` -> V9 engine -> local backend) is covered, but actual speaker output depends on the host's local TTS backend and audio device and needs human confirmation. The browser does not receive an audio stream in this architecture.
- Workspace Macros "code" and "lockdown" are intentionally disabled (shell/computer control OFF).

## 10. Post-freeze follow-up

`V14.8-FREEZE` (`76129d5`) is unchanged. `504c719` is soak tooling only. Post-freeze verification found one real defect (`request_triage.py` imported `core.v14.approvals`, failing `test_v14_3_1_approvals::test_K2`), fixed in `V14.8.1-FIX`; full serial regression afterwards: 1967 passed / 14 failed / 8 skipped / 0 errors, NEW FAILURES (0).

## 11. Owner live-run findings and fixes (V14.8.2-FIX)

The owner ran the real dashboard and saw (a) `[V8] LOCAL_MODEL_TIMEOUT` for "what is current time" and (b) no voice. Two independent defects:

**BUG A - clock question hit the local model.** The typed-ASK path (`/api/proactive/v8/command`) classified "what is current time" as V8 conversation, ran the local model and returned the raw status line after a timeout. Measured: a cold `llama3` load took about 26 s and pushed RAM from 60% to 89% on this host (the V8 responder timeout is 50 s; warm calls took about 4 s for 24 tokens). Fix: `request_triage.deterministic_answer()` answers the clock, Daily Briefing and Standup before any classifier or model, in both the dashboard route and the console/voice path (`core/commands.py`); a bare internal status line from an executed plan (for example `LOCAL_MODEL_TIMEOUT`) is replaced by a truthful readable message with `ok=false` and the code kept as `diagnostic`. The timeout was not increased and the router was not touched.

**BUG B - V9 speech never completed.** Reproduced with the real engine: `pyttsx3` (SAPI5/COM) engines are thread-affine. `VoiceEngine` constructs the backend on one thread and its queue worker calls `runAndWait()` on another, which hangs (a 30 s probe never finished; `is_speaking` stayed true; later requests queued behind it). An engine created on the speaking thread completed in 2-3 s repeatedly. Fix (the single V9 maintenance change, in `core/voice/backends/pyttsx3_backend.py`): each speaking thread owns its own engine (`Engine(...)` instead of the process-wide `pyttsx3.init()` cache), `stop()` is a no-op when idle and never blocks the caller. After the fix the same V9 queued path completed two consecutive utterances in 3.3 s and 3.1 s. The Cost Guard check, voice settings, tactical personality, prosody and delivery code are unchanged; `test_v14_6_final_audit` now excludes only this file from the V9-frozen check and pins its content (thread-affine, Cost Guard gate present, no network).

Hands-free: the browser now pauses listening while DOOM speaks and resumes afterwards (speaking already ignored recognition results). The UI shows a visible warning if the engine reports `FAILED` after speech. Mute semantics are unchanged.

Software-side facts only: the V9 path now starts and completes. Whether the speakers actually sound is still owner-verified (section "Final Owner Voice Verification"). The doom.py/console voice loop and the dashboard clap greeting use the same V9 queue and benefit from the same fix; they were not separately exercised.

Evidence: full serial regression (clean run, nothing else running) 1967 passed / 14 failed / 8 skipped / 0 errors, NEW FAILURES (0) (one earlier run showed a spurious `5432 failed` for `test_v13_5_unified_integration` while other test processes were running concurrently; the suite passes alone, 4 passed, and the clean rerun was normal); every `test_v14_*` suite passes individually; new `test_v14_8_2_live_defects.py` (18 tests); mutation checks on the new code (engine shared across threads, stale stop, deterministic clock bypass, raw timeout line, console path, UI failure warning, mic pause) all caught.

## V14.8.3 — availability/barge-in/clap-gating fix (four owner live-run defects)

Owner live runs surfaced four defects on top of V14.8.2:

1. `/api/voice/speak` answered UNAVAILABLE from a dashboard request thread even though TTS worked — `is_available()`
   read the calling thread's (thread-local) engine instead of a process-wide readiness flag set once at construction.
2. Voice input failures (mic blocked, no speech service) were console-only; the owner saw nothing in the UI.
3. "Standing by, Boss." kept cutting over real answers — the clap sensor heard DOOM's own voice through the
   speakers as a double clap.
4. MIC was OFF in the dashboard UI, but DOOM still greeted on a clap — the UI's MIC switch only ever governed the
   browser's speech recognition, never the server-side physical clap sensor.

**Fix:**
- `core/voice/backends/pyttsx3_backend.py`: `is_available()` now reads a process-wide `_ready` flag set once by the
  construction-time probe, not the per-thread engine. `stop()` is rewritten as a `threading.Event` honoured on the
  speaking thread itself (the only thread allowed to touch that thread's SAPI engine) via raw `Speak()/WaitUntilDone()`
  polling with a purge flag — interrupts within ~40 ms on a *warm* thread.
- `core/v14/dashboard_voice.py`: new `is_busy()` (with a short watchdog window covering the gap between "queued" and
  the engine reporting `is_speaking()`) and `stop()` (barge-in).
- `core/sound_detector.py` + `dashboard/server.py`: `disabled_by_owner` + `set_owner_enabled()` gate the clap-listen
  loop; `on_dashboard_clap()` ignores a clap while `is_busy()` and does not re-arm until speech actually finishes
  (bounded 20 s wait); new `POST /api/clap/enabled` (session+CSRF+origin, same V14.1 boundary as every other mutating
  route — no new security surface).
- `dashboard/static/js/app.js`: the mic switch now also calls `/api/clap/enabled` (`syncClapSensor()`), so the
  browser's MIC switch and the server's physical sensor can no longer disagree after the page has loaded. Hands-free
  listening stays live during speech instead of stopping; an `isEchoOfSpeech` heuristic tells DOOM's own voice apart
  from a genuine interruption, and `stopSpeechNow()` (`POST /api/voice/stop`) gives a new click/command/utterance the
  floor immediately. Recognition errors are now shown via `setVoiceNote(...)`, not just logged.

**Testing:** `test_v14_8_2_live_defects.py` grew from 18 to 40 tests (new classes `TestAvailabilityIsProcessWide`,
`TestVoiceInputIsNeverSilent`, `TestInstantBargeIn`, `TestBackendInterrupt`, `TestClapSensorIgnoresDoomsOwnVoice`,
`TestMicSwitchGovernsTheClapSensor`) — 40/40 passed. The full V14.8 family (`test_v14_8_voice.py`,
`test_v14_8_router_policy.py`, `test_v14_8_triage_ui.py`, `test_v14_8_postfreeze.py`, `test_v14_6_final_audit.py`) —
162/162 passed, 41 subtests. All 8 V14.1–V14.6 security/identity/approval/supervision suites re-run clean (301
passed + subtests) — this work touches none of those contracts. 5 manual mutations (the MIC-gate check, the
process-wide `_ready` flag, the clap-while-speaking guard, the browser barge-in call, the busy-window watchdog) each
applied, confirmed caught, and reverted. Real (non-mocked) cross-thread smoke test against the actual SAPI engine:
construct on one thread, confirm `is_available()` true from a second thread, speak on a third thread, `stop()` from
the main thread — interrupted in 0.17 s. Full serial regression: 1967 passed / 14 failed / 8 skipped / 0 errors,
identical to baseline, 0 new failures, 0 newly fixed.

**Known limitation found during long-run testing (not fixed, documented honestly):** on a *brand-new* thread's very
first-ever utterance, calling `stop()` within roughly the first second does not purge promptly — the SAPI engine's
one-time COM/audio-device warm-up appears to block the first `WaitUntilDone()` call for several seconds before the
interrupt is noticed. Reproduced directly: a fresh thread's first utterance, interrupted at +0.15 s, took 5.9 s to
actually stop (never hung indefinitely — it degrades to "plays out", it does not lock up). Once a thread's engine is
warm — which matches the real architecture: the clap-detector thread is one persistent background thread for the
life of the process, and dashboard requests run on a small reused executor pool — 15/15 repeated interrupt cycles on
one thread completed reliably (≤1.09 s each). Candidate fixes (pre-warming the engine at construction with a
near-silent utterance; a tighter cold-start polling slice) all risk an audible side effect at startup that needs the
owner's ear, not an autonomous guess, so this is left as a documented, low-severity, bounded (non-hanging) edge case
for an explicitly-scoped follow-up.

**Also found and documented (not changed):** `sound_detector.disabled_by_owner` defaults to `False` at construction,
and `dashboard/server.py`'s startup handler arms the physical sensor immediately — so between a server restart and
the first browser tab's `syncClapSensor()` call, the physical microphone listens regardless of the owner's last
remembered MIC-off preference. Flipping the default to "off until the browser says otherwise" would silently disable
the clap-wake feature for `doom.py` console/headless use (which has no browser and no MIC switch at all), so this is
a real behavioural trade-off, not a pure bug fix — left for an explicit owner decision rather than changed here.

## Final Owner Voice Verification

Status:
    PENDING OWNER VERIFICATION

Automated V9 voice path:
    VERIFIED

Live HTTP voice path:
    VERIFIED

Real browser interaction:
    NOT AUTOMATED

Actual speaker output:
    NOT VERIFIED BY AUTOMATION

Reason:
    Actual speaker output requires human auditory confirmation.

Owner procedure (unlock ASK yourself in the browser; never paste the unlock value anywhere):

    cd C:\Users\dell\Desktop\DOOM
    .\.venv\Scripts\python.exe dashboard\run_dashboard.py

Owner checklist (to be filled in by the owner, not by automation):

VOICE ON
    Typed request ("What is the current time?"): [ ]
    System Briefing: [ ]
    (each: text appears, text stays in history, DOOM speaks exactly once, no voice-status error)

VOICE MUTED
    Typed request: [ ]
    System Briefing: [ ]
    (each: text appears and stays, NO speech, voice state stays muted)

Actual audible output:
    [ ] Confirmed by owner

Mute behavior:
    [ ] Confirmed by owner

If a local TTS failure occurs, the voice-status area next to the speaker button must show a visible error; record its exact text here.
