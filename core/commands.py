from core.orchestrator import doom_core
from core.cinematic_voice import speak, speak_immediate, voice_effects, stop_speaking, get_current_language
from core.translate import translate
from core.memory import remember, recall
from core.language_manager import get_language_manager


def _cognitive_os_enabled() -> bool:
    import os
    return os.getenv("DOOM_COGNITIVE_OS", "").strip().lower() in ("1", "true", "yes", "on")


def _queue_workspace_request(text: str, source: str, identity):
    """V14.3.3: a workspace file command from a trusted local origin becomes a canonical approval
    request (dashboard approves). None = not a file command / approvals off: normal pipeline."""
    try:
        from core.v14 import approvals
        if not approvals.approvals_enabled():
            return None
    except Exception:
        return None
    try:
        from core.v14.approved_actions import queue_workspace_request
        return queue_workspace_request(text, source, identity)
    except Exception:
        return "[V14.3.3] I couldn't queue that request."


def _v8_process(text: str, lang: str, source: str, identity=None) -> str:
    # V14.8.2: clock / Daily Briefing / Standup have deterministic read-only handlers; no classifier or model is needed.
    try:
        from core.v14.request_triage import deterministic_answer
        det = deterministic_answer(text)
        if det is not None:
            from core.v14 import security_audit
            security_audit.record("REQUEST_TRIAGE", "ALLOW", det.kind.value, code=det.diagnostic, source=source)
            return det.text
    except Exception:
        pass
    response = doom_core.process_request(text, lang, context={"input_source": source}, identity=identity)
    # V14.8: a bare V8 status line ("[V8] UNKNOWN_INTENT", "[V8] SESSION_UNAVAILABLE", ...) is an internal code, not an
    # answer. Supported-but-unclassified requests get a real answer, unsupported ones a truthful refusal; nothing executes.
    try:
        from core.v14.request_triage import resolve_v8_text
        resolved = resolve_v8_text(text, response)
        if resolved is not None:
            from core.v14 import security_audit
            security_audit.record("REQUEST_TRIAGE", "ALLOW", resolved.kind.value, code=resolved.diagnostic, source=source)
            return resolved.text
    except Exception:
        pass
    return response


def submit_user_input(command: str, lang: str = None, *, source: str = "text"):
    """Canonical user-text entry for typed input and voice STT transcripts.

    source is metadata only (e.g. 'text' or 'voice'). This does not execute
    tools, shell, or computer actions. It forwards plain text to
    doom_core.process_request — the existing policy, risk, approval,
    Cost Guard, and routing pipeline.

    V14.2: the identity comes only from the trusted local identity resolver
    (core.v14.local_identity); without a valid local identity the request fails
    closed before reaching any pipeline.
    """
    if not command:
        return None
    text = str(command).strip()
    if not text:
        return None
    stop_speaking()
    if lang is None:
        lm = get_language_manager()
        lang = lm.detect_language_from_text(text)
    try:
        from core.v14.local_identity import identity_for_local_request
        identity, reason = identity_for_local_request(source)
        if identity is None:
            response = f"[V14.2] IDENTITY_REQUIRED: {reason}"
            speak(response, lang=lang)
            return response
        queued = _queue_workspace_request(text, source, identity)
        if queued is not None:
            speak(queued, lang=lang)
            return queued
        if _cognitive_os_enabled():
            # V13.1 controlled rollout of the unified cognitive OS (DOOM_COGNITIVE_OS=1):
            # safe V8 fallback only if it fails to initialize; never re-runs a request.
            from core.v13.cognitive_os_rollout import get_rollout
            response = get_rollout().route(
                text, lang, source, lambda t, l, s: _v8_process(t, l, s, identity), identity=identity).text
        else:
            response = _v8_process(text, lang, source, identity)
        speak(response, lang=lang)
        return response
    except Exception as e:
        print(f"[ERROR]: DOOM Core exception: {e}")
        speak("I encountered an anomaly in the core orchestrator, Sujal.", lang=lang)
        return None


def handle_command(command: str, lang: str = None):
    """DOOM V2 Master Command Dispatcher — routes through DOOM Core Orchestrator"""
    return submit_user_input(command, lang, source="text")


def handle_command_with_language(command: str):
    """Handle command with automatic language detection"""
    lm = get_language_manager()
    lang = lm.detect_language_from_text(command)
    return submit_user_input(command, lang, source="text")
