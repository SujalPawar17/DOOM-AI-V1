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
