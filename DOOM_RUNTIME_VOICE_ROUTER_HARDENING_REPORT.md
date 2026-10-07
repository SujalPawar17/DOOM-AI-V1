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

## 7. Regression

Full serial regression (`tools/serial_regression.py`): 1965 passed / 16 failed / 8 skipped / 0 errors on the first run; 2 NEW failures
(`test_v820_dashboard_audio_controls` test_03/test_06) were caused by my rewrite of `speakText` breaking the existing early-gate contract
(`if (!state.voiceEnabled || !text) return;`). Fixed in `app.js` (muted = bare return, text only, no network call); my own voice test updated
to match. After the fix those suites pass (132 passed across the audio-controls and V14.8 suites); the 14 known historical failures
(`tools/known_failures.json`) are unchanged. Files referencing `app.js` were re-run together: the only failures are the known
`test_v821 test_14` and a combined-run pollution case (`test_v14_3_2` D14) that passes in isolation, as documented before.
Not re-run end to end after the one-line `app.js` fix: the full serial runner (affected suites re-run individually).

## 8. Limitations

- NVIDIA/Groq remain unrouted until the owner sets the attestation flags (`DOOM_ATTEST_NVIDIA_FREE_ACCESS=1`, `DOOM_ATTEST_GROQ_FREE_PLAN=1`).
- V8 conversation stays local-only; remote conversation would be an owner decision.
- No live browser/audio session was run (needs the real ask-session DB, an unlock secret and port 8000); the UI/voice paths are verified through route-level tests and a node harness executing the real `speakText`/`setSpeakerEnabled`.
- Browser-level audio playback was verified through the server/engine path; audible output depends on the host's local TTS backend.
- Workspace Macros "code" and "lockdown" are intentionally disabled (shell/computer control OFF).
