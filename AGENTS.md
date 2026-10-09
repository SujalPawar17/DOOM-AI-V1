# DOOM � Agent Instructions

> **Start here.** Before any DOOM development work, read `DOOM_MASTER_AUTONOMOUS_DEVELOPMENT_SPEC.md`:
> it is the governing specification (current state, roadmap, security rules, test baseline, Git rules,
> owner-level stop conditions). The V14 roadmap is complete and frozen (final freeze `DOOM-V14-FINAL`);
> sections below that describe V10/V11/V12 as the "current phase" are historical. Do not start new
> phases without an owner-scoped request.

## Current Verified Git/Version State
The official version lineage is:

\\
DOOM-V8
    ?
DOOM-V9
    ?
DOOM-V10
\\

Current frozen/published state:

**DOOM-V8**
- Branch: DOOM-V8
- Remote: origin/DOOM-V8
- Frozen commit: d70e0edc378b4f035ef170d0f5aa53fcd1045194
- V8 is historical and must remain unchanged.

**DOOM-V9**
- Branch: DOOM-V9
- Remote: origin/DOOM-V9
- Frozen/published commit: fb8fac938f0a411801ab2595f32d3169aec09d6b
- Commit message: V9 final voice architecture and acceptance
- V9 is officially FROZEN.

DOOM-V10 � ACTIVE DEVELOPMENT

V10.0:
- Cognitive Core Architecture is complete.
- Architecture/design phase is complete.

- Current phase: V10, V11 and the V12 completion program are FROZEN (see "V11 — FROZEN" and "V12 — COMPLETION PROGRAM (FROZEN)" at the end). Any new work needs an explicitly scoped new version.
- V10.1 Context Fusion.
- V10.1 is complete / accepted.
- V10.1 must be fully implemented and accepted before V10.2.
- The previously attempted V10.1 implementation was rejected and removed.
- Do not assume previous V10.1 code exists.

Approved sequence:
V10.1 ? V10.2 ? V10.3 ? V10.4 ? V10.5 ? V10.6 ? V10.7 ? V10.8 ? V10.9 ? V10.10

Important V10 rules:
- Read AGENTS.md first in every OpenCode session.
- Inspect Git status before changing anything.
- Preserve unrelated dirty working-tree changes.
- No reset.
- No clean.
- No broad revert.
- No force push.
- No history rewrite.
- Do not modify unrelated files.
- Do not commit unless explicitly authorized.
- Do not push unless explicitly authorized.
- HARD $0 recurring-cost requirement.
- STT remains frozen.
- Browser automation remains permanently OFF.
- No secrets in source, reports, or AGENTS.md.
- Reuse existing V8 foundations rather than creating duplicate systems.
- V9 remains frozen unless explicitly authorized maintenance is requested.

V10 architecture pipeline:
1. Input Normalization
2. Context Fusion
3. Goal Understanding
4. Memory + User Model Retrieval
5. Bounded Reasoning
6. Decision
7. Planning when required
8. Authorization / Safety
9. Verification
10. Response Generation
11. V9 Voice / Text Output
12. Outcome / Memory Update

Never assume a later version exists merely because a branch name exists.



## DOOM Project Identity
DOOM is a Personal AI OS / personal AI assistant.

DOOM is NOT intended to be treated as a simple chatbot.

The long-term architecture is intended to behave more like an intelligent personal operating layer with:
- voice interaction
- local speech recognition
- cognitive context
- memory
- user model
- goals
- reasoning
- planning
- verification
- orchestration
- controlled tools/actions
- durable personal context

The system should behave like a human-oriented assistant while maintaining strict architectural safety and cost boundaries.



## V8 Historical Cognitive Foundation
V8 established the foundational cognitive architecture that later versions build upon.

Important V8 capabilities include:
- situational intelligence
- continuous context
- grounded references
- bounded reasoning
- decision engine
- informational next-step planning
- plan refinement and validation
- durable recovery
- adaptive goal continuity
- Durable Active Goal Registry
- User Model / Personal Cognitive Profile
- Durable Goal Experience / Outcome Memory

Important architectural concepts include:
- context
- goals
- durable goal state
- user model
- planning
- bounded reasoning
- verification
- orchestration
- local persistence
- owner-scoped state

Do not casually replace these foundations with a new parallel architecture.

Before modifying an existing subsystem, inspect how it currently works.



## V9 Status � FROZEN
V9 is COMPLETE and FROZEN.

V9 focused on the DOOM voice architecture and conversational voice delivery.

V9 official commit: fb8fac938f0a411801ab2595f32d3169aec09d6b
Commit message: V9 final voice architecture and acceptance

V9 must be treated as a frozen baseline.

Do NOT redesign V9 merely because a future improvement could be imagined.

Future changes should normally belong in V10 or a later version unless explicitly authorized as maintenance.



## V9 Voice Architecture
The V9 voice architecture is:

\\
DOOM Brain
    ?
Voice Personality
    ?
Speech Style / Prosody
    ?
Voice Engine
    ?
TTS Backend
    ?
Optional Tactical DSP
    ?
Audio Output
    ?
Speaker
\\

Important components include:
- core/voice/engine.py
- core/voice/personality.py
- core/voice/prosody.py
- core/voice/delivery.py
- core/voice/dsp.py
- core/voice/backends/
- core/voice/outputs/
- core/cinematic_voice.py

V9 provides:
- VoiceEngine facade
- TTSBackend abstraction
- AudioOutput abstraction
- Voice Personality
- Speech Style
- deterministic ProsodyController
- conversational Delivery classification
- bounded voice queue
- generation-based cancellation
- backend fallback
- audio output validation
- graceful shutdown/restart
- local Cost Guard enforcement



## V9 Voice Identity
DOOM's voice must remain an ORIGINAL voice identity.

The design may use broad characteristics such as:
- deep male
- powerful
- commanding
- authoritative
- intimidating
- sophisticated
- theatrical
- calm confidence
- deliberate speech
- controlled emotion
- dramatic pauses
- mature
- dark/guttural
- subtle synthetic/metallic qualities
- futuristic/intelligent

DO NOT attempt to clone, impersonate, or reproduce the exact recognizable voice of:
- JARVIS
- Tony Stark's JARVIS
- Robert Downey Jr.
- Ultron
- an actor's specific performance
- Marvel's Doctor Doom
- another identifiable real person's voice

The Tactical profile is an original DOOM voice identity.



## Tactical Voice Profile
The selected V9 production voice profile is:

tactical

Current architecture:
\\
DOOM Brain
? VoiceEngine
? Tactical Personality
? ProsodyController
? Kokoro bm_george
? Tactical DSP
? SoundDeviceOutput
\\

Primary tactical parameters include:
- pitch: approximately -3.0 semitones
- low-mid: +2.2 dB
- compression: 2.5:1 at -20
- saturation: 5%
- HF adjustment: 0
- spectral tilt: -1.0
- ring modulation: 0

Do not change the Tactical identity casually.

Any future voice identity modification requires explicit version scope.



## V9 Delivery System
V9 contains 15 response categories:
- NORMAL
- QUESTION
- CONFIRMATION
- EXPLANATION
- INSTRUCTION
- COMMAND
- WARNING
- ERROR
- SUCCESS
- STATUS
- THINKING
- CRITICAL
- HUMOR
- GREETING
- FAREWELL

Delivery classification is deterministic and local.

Technical content must remain protected from inappropriate conversational transformations.

V9 also contains deterministic prosody modes:
- NORMAL
- ALERT
- URGENT
- CONFIDENT
- HUMOR
- THINKING
- COMMAND
- CRITICAL

Prosody must remain deterministic.

No random emotional behavior should be introduced without explicit authorization.



## V9 TTS Backends
Current architecture includes:
- Kokoro
- Piper
- pyttsx3
- Edge-TTS interface/gating

Important Cost Guard behavior:
- Kokoro: LOCAL_FREE
- Piper: LOCAL_FREE
- pyttsx3: LOCAL_FREE
- Edge-TTS: blocked when Cost Guard classifies it as non-free/unknown
- paid cloud TTS: blocked
- legacy paid/unknown providers must not bypass Cost Guard

The project operates under a HARD  recurring-cost requirement.

Never bypass Cost Guard simply to make a feature work.



## STT � FROZEN
Speech-to-text uses local Whisper/faster-whisper infrastructure.

STT is FROZEN unless explicitly included in a future version scope.

Do NOT redesign, replace, or casually modify the STT pipeline while working on unrelated features.

Current important component:
- core/stt/local_whisper.py



## Browser / Computer Automation
Browser automation is permanently OFF after the V8.11 NO-GO decision.

Do not enable browser automation.

Do not work around the browser-off policy.

Do not silently introduce browser drivers or browser execution paths.

If a future version explicitly revisits this, it must be an explicit architectural decision.



## Cost Requirement
DOOM has a HARD  Cost Guard requirement.

Default principle:
LOCAL + FREE + OFFLINE where possible.

Never introduce:
- paid APIs
- paid cloud inference
- paid TTS
- paid STT
- hidden recurring services

without explicit project authorization and version scope.

Never weaken or bypass Cost Guard.



## Important Entry Points
**Desktop/voice entry point:**
\\
python doom.py
\\

Do NOT use doom.py blindly for automated live testing because it can activate voice/STT behavior and may interact with unrelated runtime dependencies.

**Dashboard:**
\\
python .\run_dashboard.py
\\

**Safe Test Window:**
\\
python tools/doom_safe_test_window.py
\\

The Safe Test Window provides controlled testing through native Windows UI behavior.

Important test identifiers include:
- DOOM_TEST_BUTTON
- DOOM_TEST_INPUT

Typical state transition:
READY ? CLICKED

Do not request, print, expose, or persist:
DOOM_ASK_UNLOCK

Do not expose cookies, CSRF tokens, credentials, or secrets.



## Testing Principles
Every meaningful implementation must include:
1. focused tests
2. regression tests
3. architecture verification
4. security/cost verification where relevant
5. final implementation report

Do not declare a phase complete merely because one focused test passes.

When possible:
- run focused tests first
- then relevant regression suites
- investigate failures
- distinguish new failures from known baseline failures
- do not silently ignore regressions
- document limitations honestly

Do not modify unrelated baseline behavior just to make a new phase appear green.



## Unrelated Local Work
Previous V9 release work intentionally preserved unrelated local modifications, including areas such as:
- .gitignore
- older DOOM release reports
- doom.py command-handling changes
- orchestration/
- proactive/
- various V8 tests
- local scripts
- local test files
- STT models
- voice evaluation output
- generated/local assets

Do not assume these are part of V9.

Before committing anything, inspect Git status and identify exactly what belongs to the requested version/feature.



## AGENTS.md Rules
This AGENTS.md is permanent project guidance.

Keep it focused on stable information.

Do NOT turn AGENTS.md into a chronological transcript of every implementation step.

For detailed historical implementation information, prefer existing reports and documentation such as:
- V9_FINAL_ACCEPTANCE_REPORT.md
- V9_VOICE_HARDENING_REPORT.md
- V9_VOICE_PERSONALITY_IMPLEMENTATION_REPORT.md
- TACTICAL_VOICE_IMPLEMENTATION_REPORT.md

When future versions are completed, update AGENTS.md only with stable architectural facts that future OpenCode sessions need.



## DOOM-V10 � ACTIVE DEVELOPMENT

- Branch: DOOM-V10
- Current development baseline: V9 frozen architecture plus approved V10 architecture work.
- V10.0 Cognitive Core Architecture is COMPLETE.
- V10.1 Context Fusion is COMPLETE / ACCEPTED
- V10.2 Memory + User Model Integration is COMPLETE / ACCEPTED
- V10.3 Goal Understanding + Continuity is COMPLETE / ACCEPTED
- V10.4 Reasoning + Decision Integration is COMPLETE / ACCEPTED
- V10.5 Planning Integration is COMPLETE / ACCEPTED
- V10.6 Cognitive Orchestrator is COMPLETE / ACCEPTED
- V10.7 Safety / Verification / Cost Hardening is COMPLETE / ACCEPTED
- V10.8 End-to-End Cognitive Integration is COMPLETE / ACCEPTED
- V10.9 Performance / Reliability / Long-Session is COMPLETE / ACCEPTED
- Approved V10 sequence:
  V10.1 Context Fusion
  V10.2 Memory + User Model Integration
  V10.3 Goal Understanding + Continuity
  V10.4 Reasoning + Decision Integration
  V10.5 Planning Integration
  V10.6 Cognitive Orchestrator
  V10.7 Safety / Verification / Cost Hardening
  V10.8 End-to-End Cognitive Integration
  V10.9 Performance / Reliability / Long-Session
  V10.10 Final Acceptance / Freeze

The exact current Git HEAD may be checked from Git and must not be hardcoded as the V10 feature branch's permanent baseline unless verified.

Add/retain this rule:

V10 development is authorized for the approved V10.1 ? V10.10 scope.

Do NOT change V8 or frozen V9 architecture unless a V10 phase explicitly requires a compatibility-preserving integration and the change is within the active phase scope.



## V10 Development Task Rules

When V10 feature development is active, the following rules apply:

1. Read AGENTS.md first.
2. Inspect Git status and current branch.
3. Inspect the actual V10 architecture and current implementation.
4. Preserve unrelated pre-existing working-tree changes.
5. Never reset or clean the repository to make the tree appear clean.
6. Never modify unrelated files merely to satisfy tests.
7. Work only within the current V10 phase.
8. Complete the current phase end-to-end before advancing.
9. Run focused tests.
10. Run relevant regression tests.
11. Distinguish pre-existing failures from regressions introduced by V10.
12. Perform security/privacy/owner-isolation/Cost Guard checks where relevant.
13. Do not proceed to the next V10 phase if the current phase's mandatory acceptance gate fails.
14. Do not claim completion without evidence.
15. Do not commit or push unless explicitly authorized.
16. Do not modify AGENTS.md again unless a future stable architectural fact genuinely needs updating.

IMPORTANT:
The existing repository has a deliberately preserved dirty work tree containing earlier DOOM work and local artifacts. Do not clean, reset, revert, or delete those files.

# The V10.9 implementation was completed and accepted as part of V10.9 Performance / Reliability / Long-Session.
- core/v10/context_fusion.py (V10.1)
- test_v10_1_context_fusion.py (V10.1)
- test_v10_2_memory_user_model_integration.py (V10.2)
- test_v10_3_goal_understanding_continuity.py (V10.3)
- test_v10_4_reasoning_decision_integration.py (V10.4)
- test_v10_5_planning_integration.py (V10.5)
- test_v10_6_cognitive_orchestrator.py (V10.6)
- test_v10_6_planning.py (V10.6)
- test_v10_7_safety_verification_cost_hardening.py (V10.7)
- test_v10_8_end_to_end_integration.py (V10.8)
- test_v10_9_performance_reliability_long_session.py (V10.9)

# The V10.9 Performance / Reliability / Long-Session implementation is complete and accepted.
# Proceed to V10.10 Final Acceptance / Freeze.

## V11 — FROZEN

V11 extends V10 with execution, experience, proactive behaviour, advanced memory,
continuous monitoring, caching, safety hardening, end-to-end integration and reliability.

Lineage on branch DOOM-V10 (local checkpoints; not pushed unless explicitly authorized):
- 1c738a4  V11.8 final acceptance and cognitive integration freeze (V11.1-V11.8)
- 581e845  V11.9 performance, reliability and long-session hardening
- V11.10   final V11 audit / freeze (tag V11-FINAL-FREEZE)

Key components:
- core/v11/cognitive_orchestrator.py  (V11CognitiveOrchestrator, process_v11_cognitive_cycle)
- core/v11/execution_layer.py, experience_integration.py, advanced_memory.py, proactive_behavior.py
- core/v10/context_fusion.py (V10.1 + V11.4 advanced memory + V11.6 cache + V11.8 caller context)

Durable invariants (do not weaken):
- Pipeline order: Cost Guard runs BEFORE the V8 executor; one request per plan step
  capability mapped onto EXISTING attestations; unattested capabilities (browser,
  world_act) are blocked fail-closed. Do not add Cost Guard entries to make tests pass.
- Non-plan / planning-failure / cost-blocked cycles never carry execution IDs,
  never claim execution, never create experience records.
- APPROVAL_REQUIRED stashes via orchestration.authorization (reusing a live pending
  entry for the identical plan+identity); authorized_plan_hash + computer_session_id
  must reach the V8 executor.
- Caller context (e.g. monitoring metadata) is lowest precedence, scalar-only,
  privacy-filtered, bounded, and can never inject identity/auth/approval/cost keys.
- Goal lifecycle is never auto-completed by V11 (V8 lifecycle confirmation owns it).
- V11 derives V9 delivery/prosody metadata with V9 pure functions only; it never
  constructs VoiceEngine or audio outputs.
- Context Fusion diagnostics are opt-in (DOOM_CONTEXT_FUSION_DEBUG) and print no values.

Known facts for future sessions:
- Production entry points (doom.py, dashboard) still route through
  core.commands.submit_user_input (V8 pipeline); the V10/V11 orchestrator is not yet
  wired into them.
- orchestration.audit.try_record_event was referenced by the V8 executor since V8.27
  but only committed in the V11.8 freeze; clean checkouts of DOOM-V8/V9 lack it.
- Feature flags live in the local .env (never commit it). Tests that exercise flag-gated
  features must set the flag themselves (e.g. PROACTIVE_V827_USER_MODEL_ENABLED).
- Several V8 tests fail on the current tree for pre-existing reasons (frozen-V8 drift
  and uncommitted proactive/computer/browser changes importing a missing factory module);
  see V11.10_FINAL_ACCEPTANCE_REPORT.md. Do not "fix" V8 to hide them.

Regression commands (V11):
  python test_v11_10_final_audit.py
  python test_v11_9_reliability_long_session.py
  python test_v11_8_end_to_end_integration.py
  python test_v11_7_safety.py
  python -m unittest test_v11_6_cache_verification -v
  python test_v11_5_continuous_monitoring.py
  python -m pytest core/v11/test_v11_1_execution_layer.py core/v11/test_v11_2_experience_integration.py core/v11/test_v11_cognitive_orchestrator.py

## V12 — COMPLETION PROGRAM (FROZEN)

Built on frozen V8/V9/V10/V11 (branch DOOM-V10, local tags V12.1-FREEZE … V12.7-FREEZE,
DOOM-UNIFIED-OS, DOOM-SECURITY-AUDIT, DOOM-PERFORMANCE-AUDIT, DOOM-FINAL). Architecture map:
DOOM_ARCHITECTURE.md. Final status: DOOM_FINAL_ACCEPTANCE_REPORT.md.

Layers (core/v12/): response_intelligence (12.1), adaptive_learning (12.2), integrations/
(12.3 gateway + connectors + sandbox), multimodal (12.4), computer_interaction (12.5),
runtime (12.6), proactive_assistant (12.7), cognitive_orchestrator (V12 orchestrator),
doom_os (DoomOS facade).

Durable rules:
- V12 extends V11 only through V11CognitiveOrchestrator._compose_response and
  process_cognitive_cycle overrides; V10/V11 never import V12 (tested).
- Every action runs through Cost Guard -> claimed single-use approval (MEDIUM+ / mutating)
  -> bounded execution -> verification -> experience. Knowing an approval hash is never
  authorization in V12. Only the V12.3 gateway calls connectors; only the V12.5 controller
  drives a UI backend; only core.v11.execution_layer calls the V8 executor.
- Proactive behaviour only suggests; LOW_RISK may auto-run only when the owner opts in;
  HIGH/IRREVERSIBLE always need explicit authorization (+confirmation +verification).
- Connectors are registered only for explicitly configured local paths
  (DOOM_WORKSPACE_ROOT, DOOM_GIT_REPO, DOOM_SQLITE_DB). Cloud connectors stay disabled and
  are Cost-Guard-blocked. Browser automation stays OFF.
- Production entry (core.commands.submit_user_input) defaults to the V8 core; the unified
  V12 OS is opt-in via DOOM_COGNITIVE_OS=1 pending an owner decision after a supervised trial.
- Local model answers come from the existing V8 responder (Ollama llama3 @ localhost).

Regression commands (V12, in addition to V11 above):
  python test_doom_security_audit.py
  python test_doom_unified_os.py
  python test_v12_7_proactive_assistant.py
  python test_v12_6_realtime_runtime.py
  python test_v12_5_computer_interaction.py
  python test_v12_4_multimodal_context.py
  python test_v12_3_integration_framework.py
  python test_v12_2_adaptive_learning.py
  python test_v12_1_response_intelligence.py
  python test_v12_1_live_local_model.py   (skips without local Ollama)
  python doom_performance_audit.py --cycles 1000


## Autonomous Development Source of Truth

Before any DOOM development work, read DOOM_MASTER_AUTONOMOUS_DEVELOPMENT_SPEC.md. The repository and this specification are the source of truth for autonomous DOOM development. Determine the current phase from the repository and continue the approved roadmap without requiring phase-by-phase user instructions.


## V14 — PRODUCTION SECURITY PROGRAM (FROZEN)

Built on frozen V8–V13 (branch DOOM-V14-2). Phases and freezes: V14.1 production security hardening,
UI visual identity, V14.2 trusted local identity, V14.3.2 canonical approval, V14.3.3 approval execution
and voice integration, V14.4 supervised Cognitive OS, V14.5 state and lifecycle cleanup, V14.6 final
production freeze (local tags V14.4-FREEZE, V14.5-FREEZE, DOOM-V14-FINAL; post-freeze fix V14.4.1-FIX). Canonical documents: `DOOM_V14_ACCEPTANCE_REPORT.md` (per-phase evidence) and
`DOOM_MASTER_AUTONOMOUS_DEVELOPMENT_SPEC.md` (governing specification and roadmap).

Durable rules (do not weaken):
- Identity comes only from the trusted local identity (`core/v14/local_identity.py`); never from a request.
- One canonical approval system (`core/v14/approvals.py`, PostgreSQL, single-use, TTL-bound, flag
  `DOOM_V14_APPROVALS_ENABLED=1`, default off). Approve -> redeem -> execute the STORED subject
  (`core/v14/approved_actions.py`) -> verify independently. Never re-plan after approval; never execute
  because a plan hash matches (executor claim registry, `orchestration/executor.py`).
- Voice-approvable scope: workspace file operations only (create directory, write file, copy). Browser,
  computer CLICK/TYPE, shell, network and system actions are never voice-approvable.
- Browser automation, unrestricted computer control and unrestricted shell stay OFF. HARD $0 cost.
  STT and the V9 voice architecture are frozen (tested unchanged since the V9 freeze commit).
- The unified Cognitive OS (`DOOM_COGNITIVE_OS=1`, opt-in) runs only through the supervision gate
  (`core/v14/supervision.py`); a violated invariant routes the request to the V8 core.
- Every in-memory authorization store is bounded and expiring; canonical-store maintenance is throttled and
  uses only the stores' retention contract. No destructive DB cleanup without owner authorization.
- Truthfulness guard (V14.7.8): the Cognitive OS response path never lets a response claim or simulate a
  command/script/computer action it did not execute. Detector: `core/v14/os_evidence.py:claims_unexecuted_action`
  (plain claim verbs + fabricated-transcript/narration patterns, grounded in real local-model responses — see
  `V14_7_8_TRUTHFULNESS_HARDENING_REPORT.md`). Enforced at the actual production choke point,
  `core/v12/response_intelligence.py ResponseIntelligence.validate()` (gated on the execution layer's
  `executed`/`verified_action` facts, never on text alone — a genuinely executed result is never rewritten),
  and defensively in `core/v11/cognitive_orchestrator.py V11CognitiveOrchestrator._compose_response()` for
  the V11-only caller (`core/v11/proactive_behavior.py`). The V8 default path has no equivalent guard yet
  (separately documented, not fixed).

Regression: `python tools/serial_regression.py <out.json>` (baseline 1967 passed / 14 failed / 8 skipped /
0 errors; the 14 are explained in `tools/known_failures.json`, and the runner reports any NEW FAILURES), plus the V14 suites run with
`.venv/Scripts/python.exe`: `test_v14_1_security.py`, `test_v14_2_identity.py`, `test_v14_3_1_approvals.py`,
`test_v14_3_2_dashboard_approval.py`, `test_v14_3_3_approval_execution.py`,
`test_v14_4_supervised_cognitive_os.py`, `test_v14_5_lifecycle.py`, `test_v14_6_final_audit.py`, and the V14.7 suites
`test_v14_7_1_os_approval_unification.py` ... `test_v14_7_6_triage.py`, `test_v14_7_8_truthfulness_hardening.py`,
`test_v14_9_work_context.py`, `test_v14_9_1_work_context_fusion.py`, `test_v14_9_2_live_work_context.py`,
`test_v14_9_3_unified_work_intelligence.py`, `test_v14_10_dashboard_intelligence.py`,
`test_v14_10_1_dashboard_runtime_diagnosis.py`, `test_v14_11_recent_activity.py`,
`test_v14_12_task_safe_projection.py`, `test_v14_13_model_indicator_consistency.py`.

- Runtime/voice/router hardening (V14.8): dashboard speech goes through the local V9 engine (`core/v14/dashboard_voice.py`, `/api/voice/*`; Edge-TTS `/api/tts` is retired); bare `[V8] UNKNOWN_INTENT`-style text is replaced by `core/v14/request_triage.py` (never executes, never loosens approval); automatic model routing is `Groq -> NVIDIA -> Ollama` only among providers eligible under HARD $0 (`core/v14/provider_policy.py`; NVIDIA/Groq need the owner's `DOOM_ATTEST_NVIDIA_FREE_ACCESS=1` / `DOOM_ATTEST_GROQ_FREE_PLAN=1`, default fail-closed = Ollama only; OpenAI/Gemini/Bedrock permanently ineligible). See `DOOM_MODEL_ROUTER_COST_AUDIT.md` and `DOOM_RUNTIME_VOICE_ROUTER_HARDENING_REPORT.md`.
- V14.8.2: clock / Daily Briefing / Standup are answered deterministically before any classifier or model (`request_triage.deterministic_answer`). The only post-freeze V9 maintenance change is the thread-affine pyttsx3 engine in `core/voice/backends/pyttsx3_backend.py` (SAPI engines hang when used from a thread other than their creator); `test_v14_6_final_audit` pins it as the sole exclusion from the V9-frozen check.
- V14.8.3: pyttsx3 `is_available()` is process-wide (a `_ready` flag set once at construction), not per-thread; `stop()` interrupts via a `threading.Event` honoured on the speaking thread itself. The clap sensor (`core/sound_detector.py`) gates on `disabled_by_owner` (owner MIC switch, `POST /api/clap/enabled`) and ignores/does-not-re-arm while `DashboardVoice.is_busy()` (own-voice/echo protection). The browser (`app.js`) keeps hands-free listening live during speech with an echo heuristic plus real barge-in (`POST /api/voice/stop`), and surfaces mic errors instead of only logging them. See `DOOM_RUNTIME_VOICE_ROUTER_HARDENING_REPORT.md` for the two documented, left-open edge cases (cold-thread interrupt latency; clap-sensor default state at server boot before the first browser sync).
- V14.9 Work Context (`core/v14/work_context.py` + `work_context_ide.py` + `work_context_git.py`): a canonical, evidence-sourced current-work/recent-activity snapshot (`Evidence` precedence `USER > {IDE,GIT} > DOOM_TASK > {MEMORY,SYSTEM} > INFERENCE`; a lower-precedence source can never overwrite a held higher one). Unset fields stay `None`; nothing is fabricated (no invented project/task/file/branch/progress-percentage). Sources today: explicit owner statements ("I'm working on X") and queries ("what am I working on" / "what did I work on recently" / "what's the status of X") via new `core/v14/request_triage.py` TriageKinds (deterministic, pre-model, like TIME/BRIEFING); a read-only VS Code adapter (window-title inspection only, no IDE control, verified empirically — Cursor/Antigravity NOT implemented, unverified); read-only git branch/status via the existing `LocalGitConnector` (LOW risk, non-mutating, no approval needed). `GET /api/work_context` (session-gated, same V14.1 boundary). Contextual awareness only — never consulted by Cost Guard, authorization, approval or the executor. In-memory/process-local (no restart persistence) remains a documented limitation. See `V14_9_WORK_CONTEXT_REPORT.md`.
- V14.9.1 Work Context -> reasoning context: `core/v14/work_context.py` gained `compact_line()` (one scalar string) and `render_prompt_block()` (labeled, evidence-tagged, truthfulness-noticed block), sharing one renderer so both integration points stay in sync. Two separate, additive hookups were needed because DOOM has two separate context mechanisms: `core/v12/doom_os.py:DoomOS._caller_context()` adds `work_context` to the existing `context={"input_source": ...}` dict (flows through V10 Context Fusion's existing, unmodified "caller context: lowest precedence, scalar-only, protected-key-filtered, bounded" handling — feeds Goal Understanding/Reasoning/Decision/Planning); `orchestration/conversation/respond.py:execute_respond()` appends the block to its existing `extras` list (the actual prompt text the local model reads for conversational answers — V12's `ResponseIntelligence._informational()` path does not consume `FusedContext` at all, a traced, documented architectural fact, not a bug). The existing truthfulness guard (V14.7.8, unmodified) remains the authoritative backstop regardless of prompt content — verified directly against a model that ignores the new notice. No new refresh was added to the hot conversational path (renders whatever's already in the store). See `V14_9_1_WORK_CONTEXT_FUSION_REPORT.md`.
- V14.9.2 Live Work Context: `core/v14/work_context.py:is_context_sensitive()` (a deliberately broad heuristic, distinct from the precise `WORK_QUERY_*` triage classifiers) gates `refresh_from_ide()` at both V14.9.1 integration points (`DoomOS._caller_context`, `execute_respond`) so a context-sensitive but non-exact-phrasing request (e.g. "What's my current task?") gets a fresh snapshot, while an ordinary question never pays that cost. `project` is now resolved: from IDE/GIT evidence directly (the workspace name IS the project for a single-workspace IDE), from an unambiguous explicit statement (`_PROJECT_SET`: "my project is X" / "I'm working on the X project" -> `set_user_project()`, USER evidence, no corroboration needed), or from an ambiguous "I'm working on X" cross-validated against an *already independently verified* workspace/repository (`set_user_task`'s corroboration rule) -- never from the statement alone. Rendered only from a reliable source (`reliable_project()`: USER/IDE/GIT/DOOM_TASK, never MEMORY/INFERENCE), in both the model-facing block and the deterministic query text (a real gap the Phase 8 live acceptance run found and fixed). Cursor was investigated (installed, branding verified via `product.json`) but **not implemented** -- its live window-title template could not be verified without launching it, which this phase treats as being as unsafe as assuming it. Also extended the existing V14.7.8 truthfulness guard (`core/v14/os_evidence.py`) with `_PROGRESS_CLAIM` (percentage-completion / "I've finished" / "is now complete") -- a real, previously-uncaught gap that Work Context specifically raises the risk of (the model now has a real task/project name to fabricate a false completion status about). See `V14_9_2_LIVE_WORK_CONTEXT_REPORT.md`.
- V14.9.3 Unified Current Work & Activity Intelligence: an audit-first phase (no release would have been made if nothing concrete had been found). Real gap found: `core/v14/work_context.py:refresh_from_ide()` applied new IDE/GIT evidence when the adapter found something, but did nothing when it didn't -- a closed or ambiguous IDE (`VSCodeProcessAdapter.collect()` returns `{}` for both), or a workspace switch to an unconfigured root, left the previous `ide`/`workspace`/`current_file`/`project`/`repository`/`branch` in the store forever, presented as still-live "Current Work." Fixed by treating "no evidence this cycle" and "the workspace changed to something unresolvable" as fresh IDE/GIT-tier evidence in their own right, applied via the pre-existing (previously uncalled) `clear_field()` -- same precedence rule as every other update, so a USER-sourced fact is never touched, and a transient git-probe failure on an *unchanged* workspace deliberately does not clear anything (no flicker on one bad probe). The USER>IDE>GIT precedence itself was re-verified correct in both directions and left unchanged -- this is a staleness fix, not a precedence change. Also audited and left as a documented (non-urgent) judgment call: the dashboard's `/api/work_context` returns the raw, unfiltered `project` (including an unreliable source label) while the model prompt/deterministic text filter it through `reliable_project()` -- no live UI consumes the route today, so there is no actual inconsistency to resolve yet. Cursor re-investigated, still not implemented (same verified reason as V14.9.2). See `V14_9_3_UNIFIED_WORK_INTELLIGENCE_REPORT.md`.
- V14.10 Dashboard Intelligence & Experience: the dashboard already has a mature, restrained dark-charcoal/emerald design system (`--doom-*` tokens, `style.css`) from an earlier V14.1 UI pass -- the repo's `dashboard/screenshot_20260825_215531.png` is a stale "V2.0" cyberpunk-era screenshot, not the current "V3" `index.html`. Real, audited gaps: the Home view never consumed `GET /api/work_context` (closed) or the already-real `/api/agent/models`/`/api/system/intelligence` providers (closed, no second fetch -- the new Home "MODEL" telemetry chip is populated from the same payload the Chat sidebar already fetches); `#ws-status-dot`/`#ws-status-label` were hardcoded `"Online"` and never updated on WebSocket disconnect (wired to the real `ws.onopen`/`ws.onclose` lifecycle); "Recent Activity" carried a permanent hardcoded seed row (replaced with a genuine empty state) and remains command-log-only (a documented, not-yet-done follow-up). `dashboard/server.py GET /api/work_context` now also returns `reliable_project` (reusing the existing, unmodified `reliable_project()`) -- the exact asymmetry V14.9.3 flagged and deliberately left unfixed ("no UI consumes it yet") is now closed because a consumer exists. Navigation (Home/Chat/Tasks/Memory/Workspace/Activity/System) was deliberately left unchanged -- the proposed Projects/Agents/Tools/Settings relabeling had no real distinct views behind it. No frontend/JS test harness exists in this repo (no build step, no Node); frontend changes are tested the same way `test_v813_bounded_safe_context.py` tests architecture elsewhere -- literal source-content assertions, not rendered-pixel checks. See `V14_10_DASHBOARD_INTELLIGENCE_REPORT.md`.
- V14.10.1 Dashboard Runtime Verification & Recovery: diagnosed a live screenshot showing RECONNECTING/LINK OFFLINE/Current-Work-unavailable/Model-UNAVAILABLE/Cognitive-Core-OFFLINE/Voice-MUTED/Mic-OFF/ASK-LOCKED. Root cause for most of it was one accurate, shared, pre-existing fact: no ASK session was unlocked in that browser -- `core/v14/http_boundary.py`'s SecurityBoundaryMiddleware correctly denies `/ws/telemetry` and session-gated `/api/*` routes with no session (unchanged, not weakened). "Cognitive Core: OFFLINE" was confirmed CORRECT, not a defect -- `doom-ui.js`'s pre-existing `syncCore()` offline branch, only now fed a real signal by V14.10's WS lifecycle fix. "Voice Out: MUTED"/"Mic: OFF" confirmed unrelated -- pure per-browser `localStorage` preference, not server state. Two real, separate frontend defects fixed: `loadWorkContext()`/`loadRoutedModels()` (`dashboard/static/js/app.js`) now distinguish a 401/403 ("ASK locked", calm) from a genuine failure ("unavailable", unchanged) by checking `res.status` before the generic catch -- previously both showed alarming "unavailable" wording for a plain missing-session case. A third attempted fix -- distinguishing the WebSocket status label via the close code `_deny()` sends (4000+status) -- was implemented then verified LIVE (a real `websockets`-client against a real running instance) to be impossible: `_deny()` closes before `websocket.accept()`, which the WebSocket spec requires every browser to surface as a generic code-1006 failed-handshake close, never the server's intended code. Reverted; pinned by a test so it is not silently reattempted. Real, executable verification (not just source assertions) was used for the frontend claims: the actual shipped `loadWorkContext`/`loadRoutedModels` function bodies were extracted and run in a Node `vm` sandbox with a mocked DOM/fetch to observe genuine output for locked/active/error/idle cases (Node itself is present on this machine and usable this way, though there is still no installed JS test framework or build step). See `V14_10_1_DASHBOARD_RUNTIME_DIAGNOSIS_REPORT.md`.
- V14.11 Real Activity Intelligence: `dashboard/recent_activity.py` (new) is a read-only, deduplicated projection over three existing canonical records -- task history (`core.task_engine`), episodic memory (`episodic_memory` table), and proactive approvals (`world_approval_requests`, via a new additive `ProactiveStore.list_recent_approvals_for_activity()` that does not touch the existing `list_hud_approvals()`) -- surfaced at `GET /api/activity/recent`, gated by the same `SecurityBoundaryMiddleware` as every other dashboard route. Real bug found and fixed in the projection logic (not in `core/task_engine.py` itself, which is untouched): `TaskEngine.create_task()` inserts a task into `_task_history` immediately on creation and mutates the SAME object in place as it runs, so `get_history_dicts()` also contains the currently-active task -- the projection filters to terminal statuses only (COMPLETED/FAILED/CANCELLED/PARTIAL_SUCCESS/RECOVERY_REQUIRED), which is load-bearing, not cosmetic, or the Active Task card would be duplicated with a possibly-stale status. `Task.created_at`/`updated_at` are `"%H:%M:%S"`-only strings with no date component and cannot be used as timestamps -- `start_time` (a real epoch float) is used instead. Cross-source duplicate handling: a task and an episode sharing the same normalized goal text within a 10s window are treated as the same real action (task entry kept, episode dropped) -- deliberately conservative, documented, tested in both directions. Known, documented, pre-existing (not introduced here) issue found during the audit: `core/task_engine.py`'s raw `Task.to_dict()`/`asdict()` already leaks `pending_tool_call` (an approval `operation_token` + raw tool args) to the browser via the existing `/api/tasks`/`/api/tasks/{id}` routes -- out of this phase's scope to fix, flagged for a future justified phase. Proactive Approvals only contributes when the owner sets `PROACTIVE_ASK_ENABLED=1` (default off); reported honestly as `"disabled"`, never fabricated as empty-but-healthy. `orchestration/task/*`/`orchestration/audit/*` (a separate, architecturally cleaner but entirely inert-by-default task/audit system, three feature flags all default off, not wired to the dashboard) and conversation history (no persistence, no existing read API) and command logs (unredacted raw text, no owner column, hardcoded `"status":"SUCCESS"`) were all investigated and deliberately excluded -- documented why, not silently built upon. See `V14_11_REAL_ACTIVITY_INTELLIGENCE_REPORT.md`.
- V14.12 Task API Safe Projection & Approval Secret Isolation: closed the `pending_tool_call`/`operation_token` exposure V14.11 flagged and deferred. Audit found FOUR exposure paths, not the two originally suspected: `GET /api/tasks`, `GET /api/tasks/{task_id}`, `GET /api/tasks/resumable`, and the `/ws/telemetry` broadcast (every 1.5s to every connected session -- the most severe, since a paused approval's token would be retransmitted repeatedly for as long as it stayed pending). `core/task_engine.py` gained `task_dict_to_public_dict()`/`task_step_to_public_dict()` -- an explicit ALLOWLIST (`PUBLIC_TASK_FIELDS`/`PUBLIC_TASK_STEP_FIELDS`), never a blocklist, so a field added to `Task`/`TaskStep` later is excluded by default rather than leaked by default. `Task.to_dict()`/`asdict()` and `TaskEngine`'s existing `get_active_task_dict()`/`get_history_dicts()`/`get_resumable_tasks()`/`get_task_by_id()` are UNCHANGED -- only the four dashboard-facing call sites in `dashboard/server.py` now pass their output through the projection; `approve_task_action()`, token generation/verification, and owner/session binding are untouched and re-verified intact. Severity was stated precisely, not exaggerated: `approve_task_action()` already independently binds the approver to the task's own `requester_owner`/`requester_session`, so this was a defense-in-depth gap (real if DOOM ever supports multiple owners or a session is read by something other than its legitimate owner), not an active cross-privilege exploit today. Verified live: the real, unmodified `/ws/telemetry` route coroutine was invoked directly against a worst-case task (pending approval + `plan` + `checkpoint` + a step with raw `tool_args`/`tool_output`/`artifacts`) and the actual transmitted payload confirmed to contain none of it; the real, unmodified `loadTasksView()` frontend code was executed (Node `vm`) against the new response shape and renders correctly. See `V14_12_TASK_SAFE_PROJECTION_REPORT.md`.
- V14.13 Operational Reliability & End-to-End Acceptance: audited Identity/ASK, Model routing, Voice, Tasks/Approvals (re-verified, unchanged), Work Context/dashboard (re-verified, unchanged), and failure recovery end-to-end. One confirmed, fixed defect: `dashboard/server.py GET /api/agent/models` (drives Home's MODEL chip + Chat's Routed Model sidebar) derived "active provider" from `model_router.get_intelligence_matrix()`'s static, health-check-based `is_enabled_for_routing` flag, while `GET /api/system/intelligence` (System tab) used the real `model_router.route("general")` selection -- which additionally consults the provider circuit breaker and a live Cost Guard runtime authorization the static matrix never checks. The two could genuinely disagree about what's active right now (circuit breaker open, or a runtime Cost Guard block, while the health check still passed) -- Home/Chat and System could show different answers. Fixed by making `get_agent_models()` also call `model_router.route("general")` -- the exact same real call System already used -- instead of re-deriving it from the matrix alone; `ModelRouter`/circuit breaker/Cost Guard themselves untouched. Several other real-but-low-severity or frozen-contract-blocked findings were investigated and explicitly documented, not fixed: ASK identity-chip staleness after passive session expiry (self-corrects on the next real command, no unauthorized-action risk); mic/voice-out state has no backend-to-frontend reconciliation (by the code's own comment, "UI gating only -- not security"); clap-pipeline STT failures are indistinguishable from "no speech heard" to the owner (fails safely, just opaque); a narrow stop/speak generation-token race and a duplicated `speak_with_delivery` method in `core/voice/engine.py` (both inside the **frozen V9 voice architecture** -- explicitly not touched, blocked on an owner-level decision to authorize V9 maintenance, per this phase's own instruction to stop and report rather than modify a frozen contract); "the zero-eligible-provider fallback is a deterministic rule-engine, not Ollama" was re-verified as already honestly surfaced by the dashboard today, not a defect. See `V14_13_OPERATIONAL_RELIABILITY_REPORT.md`.
- V14.14 Dashboard Log Safety & Truthfulness Fix: closed the unredacted-free-text and fabricated-status gap V14.11 documented and deferred. `GET /api/logs` (`dashboard/server.py`) and `dashboard/recent_activity.py`'s task/episode `title` fields now pass free text through a new local `_redact_if_sensitive()` wrapper around the existing, already-used `orchestration/conversation/context.py:exclude_sensitive_text()` keyword/pattern gate (not `sanitize_context_text()`, which also truncates -- that would have changed existing untruncated `/api/logs` output beyond the approved "redact only" scope). Documented limitation, verified by test, not hidden: this is a keyword/pattern-PROXIMITY filter (`api_key=`, `password=`, `bearer`, `cookie`, `csrf_token`, etc.), not a secret-VALUE-shape detector -- a bare high-entropy string with no adjacent keyword still passes through unredacted. Dedup correctness preserved in `recent_activity.py`: `_normalize_goal()` is still computed from the original, pre-redaction goal, never the `"[REDACTED]"` placeholder, so two distinct sensitive goals cannot collide as duplicates. The hardcoded `"status": "SUCCESS"` in `/api/logs` is removed -- the `command_logs` table has no outcome column at all (confirmed via `database/postgres_db.py log_command()`), so it was never real data; `status` is now `None`, and `dashboard/static/js/app.js`'s `refreshAuditLogs()` renders a genuine third state -- neutral "Unknown" (no CSS class, default muted styling) -- for a missing status, never defaulting it to success-green or error-red; any genuinely recorded status still renders exactly as before, now also HTML-escaped. `test_v14_14_dashboard_log_safety.py` (21 tests) covers both routes' redaction, the dedup-correctness guarantee, anonymous rejection, no new secret-bearing fields, and a real Node execution of the actual shipped frontend derivation logic (verbatim-extracted, not reimplemented). Mutation-verified: reverting to the pre-fix field mapping in all three files produces 7 failures + 18 errors; the fix restores byte-identical and green. Full regression: 1967/14/8/0 across 98 suites, identical to baseline, 0 new failures. See `V14_14_DASHBOARD_LOG_SAFETY_REPORT.md`.
