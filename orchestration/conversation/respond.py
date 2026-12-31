"""V8.12 RESPOND: Cost Guard → local Ollama only → plain text. No tools."""

from __future__ import annotations

import re
import threading
from contextvars import ContextVar
from typing import Any, Optional, Tuple

from core.cost_guard.invoke import authorize_llm_provider
from core.cost_guard.types import CostClass, CostGuardBlockedError
from models.base_provider import (
    LLMResponse,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from models.ollama_provider import OllamaProvider
from orchestration.conversation.prompt import SYSTEM_PROMPT
from orchestration.executor_errors import ExecutionStatus
from orchestration.goal.plan_registry import CONVERSATION_MAX_TEXT
from orchestration.goal.plan_types import GoalPlan, PlanStep

class ReasoningMode:
    FAST = "FAST"
    STANDARD = "STANDARD"
    DEEP = "DEEP"


MAX_INPUT_CHARS = CONVERSATION_MAX_TEXT
MAX_OUTPUT_CHARS = 2048
MAX_CONTEXT_CHARS = 512
MAX_SYSTEM_PROMPT_CHARS = 3600
MODEL_TIMEOUT_SEC = 50
MAX_GENERATION_TOKENS = 256

# V14.7.9: this capability never executes tools (see execute_respond()'s own docstring) -- every
# response that reaches _finish_respond() is raw local-model text with executed=False and
# allowed_to_execute=False, exactly the precondition core/v14/os_evidence.py's truthfulness guard
# checks. core/v11/cognitive_orchestrator.py and core/v12/response_intelligence.py already enforce
# this same guard on the Cognitive OS response path; this was the one documented gap -- the actual
# default production path (PROACTIVE_V8_ENABLED=1 -> orchestration/production.py ->
# orchestration/executor.py -> this module) had no equivalent check. Same wording as V11's
# TRUTHFULNESS_GUARD_TEXT for a consistent owner-facing message; duplicated as a local literal
# rather than imported, since core.v11 imports FROM orchestration/ (importing the reverse way here
# would be a backwards, avoidable cross-layer dependency for a three-line string).
TRUTHFULNESS_GUARD_TEXT = (
    "I can't actually perform actions here, including running commands or scripts — I can only "
    "talk things through. Nothing was run or changed."
)

TIMEOUT_FOLLOWUP_BASE = (
    "I couldn't finish that follow-up with the local model in time. Please try again."
)

_PROVIDER_LOCK = threading.Lock()
_TEST_PROVIDER: Any = None
_RESPONSE_LANGUAGE_HINT: ContextVar[str] = ContextVar("doom_response_language_hint", default="")
# A dashboard thread is presentation/context selection only.  It is never an
# identity or authorization input; the durable repository still scopes every
# read by the authenticated owner as well as this bounded thread key.
_RESPONSE_THREAD_HINT: ContextVar[str] = ContextVar("doom_response_thread_hint", default="default")


def set_response_language_hint(language: Optional[str]):
    """Set one request-scoped, non-authoritative language hint.

    The value originates in local Whisper/dashboard selection and is used only
    to phrase a conversational reply. It never reaches planning, identity,
    approval, or tool execution.
    """
    code = str(language or "").replace("_", "-").split("-", 1)[0].strip().lower()
    return _RESPONSE_LANGUAGE_HINT.set(code if code in {"en", "hi", "mr"} else "")


def reset_response_language_hint(token) -> None:
    _RESPONSE_LANGUAGE_HINT.reset(token)


def set_response_thread_hint(thread_id: Optional[str]):
    """Set one request-scoped durable conversation thread selection."""
    return _RESPONSE_THREAD_HINT.set(str(thread_id or "default")[:64])


def reset_response_thread_hint(token) -> None:
    _RESPONSE_THREAD_HINT.reset(token)


def _language_instruction(text: str, preferred_language: str = "") -> str:
    """A short local-model instruction that preserves language and code switching."""
    clean = str(text or "")
    lower = clean.lower()
    if ("reply in marathi" in lower or "speak in marathi" in lower or
            "मराठीत" in clean or "मराठीमध्ये" in clean):
        target = "Marathi"
    elif ("reply in hindi" in lower or "speak in hindi" in lower or
          "हिंदी में" in clean or "हिंदीमध्ये" in clean):
        target = "Hindi"
    elif _RESPONSE_LANGUAGE_HINT.get() == "en":
        target = "English"
    elif _RESPONSE_LANGUAGE_HINT.get() == "mr":
        target = "Marathi"
    elif _RESPONSE_LANGUAGE_HINT.get() == "hi":
        target = "Hindi"
    elif preferred_language in {"en", "hi", "mr"}:
        target = {"en": "English", "hi": "Hindi", "mr": "Marathi"}[preferred_language]
    elif any("\u0900" <= c <= "\u097f" for c in clean):
        # Hindi and Marathi share Devanagari; retain the user's script and
        # wording instead of falsely claiming a precise script-only detection.
        return "Reply in the user's language and preserve their Devanagari and any English code-switching."
    else:
        return "Reply in the user's language and preserve any natural code-switching."
    return f"Reply in {target}; preserve any English code-switching the user used."


def _personalization_instruction(owner_id: str, user_text: str) -> str:
    """Build bounded style guidance from allowlisted explicit owner facts only."""
    try:
        from orchestration.conversation.personal_memory import conversation_preferences
        preferences = conversation_preferences(owner_id)
    except Exception:
        preferences = {}
    language = _language_instruction(user_text, preferences.get("reply_language", ""))
    parts = [language]
    length = preferences.get("response_length")
    if length == "concise":
        parts.append("Keep the response concise unless the user asks for detail.")
    elif length == "detailed":
        parts.append("Give a clear, moderately detailed response unless the user asks for brevity.")
    style = preferences.get("conversation_style")
    if style in {"direct", "formal", "casual", "technical"}:
        parts.append(f"Use a {style} conversational style unless the user explicitly requests another style.")
    return " ".join(parts)

_SECRETISH = re.compile(
    r"(?i)(api[_-]?key|authorization|password|secret|token|cookie)\s*[=:]\s*\S+"
)
# Strip accidental exposure of implementation markers from user-visible text.
_INTERNAL_MARKERS = re.compile(
    r"(?i)"
    r"</?safe_context\b[^>]*>|"
    r"</?situation\b[^>]*>|"
    r"</?conversation_context\b[^>]*>|"
    r"\bsafe[_ ]?context\b|"
    r"\bsituation[_ ]?model\b|"
    r"\bconversation[_ ]?context\b|"
    r"\bcontext (assembler|injection|wrapper|block)\b|"
    r"\buntrusted contextual data\b|"
    r"\bexecutionidentity\b|"
    r"\bauthorized_plan_hash\b|"
    r"\bplan_hash\b|"
    r"\bsession_id_hash\b|"
    r"\bcsrf_token\b|"
    r"\bsystem prompt\b|"
    r"\bsecurity instructions\b"
)
# Narrow meta-preambles only (not a generic content filter).
# Require punctuation after source nouns where needed so ordinary prose survives.
_META_CONTEXT_PREAMBLE = re.compile(
    r"(?i)"
    # according to / based on + internal source + comma/colon
    r"\b(according to|based on)\s+"
    r"(the\s+|my\s+|your\s+)?"
    r"("
    r"untrusted\s+contextual\s+data|"
    r"contextual\s+data|"
    r"safe[_\s-]?context|"
    r"</?safe_context\b[^>]*>|"
    r"supporting\s+notes|"
    r"personal\s+memory|"
    r"memory|"
    r"notes|"
    r"context"
    r")\s*[,:]\s*"
    r"(it\s+appears\s+that\s+)?"
    r"|"
    # "X indicates/says/shows/suggests/mention …" for known internal sources
    r"\b("
    r"my\s+(personal\s+)?memory|"
    r"(your\s+)?supporting\s+notes|"
    r"the\s+notes|"
    r"my\s+notes|"
    r"the\s+(untrusted\s+)?contextual\s+data|"
    r"the\s+safe[_\s-]?context|"
    r"the\s+context"
    r")\s+(indicates?|says?|shows?|suggests?|mentions?)\b[,:]?\s*"
)

# Model refusal / meta-leak when trusted personal facts were already available.
_MEMORY_META_REFUSAL = re.compile(
    r"(?i)\b("
    r"can(?:not|'t)\s+access\s+your\s+(?:personal\s+)?(?:preferences?|memory)|"
    r"don(?:ot|'t)\s+have\s+access\s+to\s+your\s+(?:personal\s+)?memory|"
    r"supporting\s+notes\s+mention|"
    r"notes\s+mention\s+that|"
    r"personal\s+memory\s+that\s+says|"
    r"have\s+a\s+personal\s+memory|"
    r"memory\s+(?:store|database)|"
    r"injected\s+context|"
    r"internal\s+context|"
    r"retrieved\s+context|"
    r"context\s+block"
    r")\b"
)
_UNVERIFIED_MEMORY_CLAIM = re.compile(
    r"(?i)\b(?:i(?:'ll| will) remember|i(?:'ve| have) (?:saved|stored)|saved (?:that|this) (?:to )?(?:memory|long[- ]term memory))\b"
)


def use_respond_provider_for_tests(provider: Any) -> None:
    global _TEST_PROVIDER
    with _PROVIDER_LOCK:
        _TEST_PROVIDER = provider


def reset_respond_provider_for_tests() -> None:
    global _TEST_PROVIDER
    with _PROVIDER_LOCK:
        _TEST_PROVIDER = None
    try:
        from orchestration.conversation.context import reset_conversation_context_for_tests
        reset_conversation_context_for_tests()
    except Exception:
        pass


def _provider() -> Any:
    with _PROVIDER_LOCK:
        if _TEST_PROVIDER is not None:
            return _TEST_PROVIDER
    return OllamaProvider()


def _redact(text: str) -> str:
    cleaned = _SECRETISH.sub("[REDACTED]", str(text or ""))
    return cleaned.replace("\x00", "")


def scrub_internal_markers(text: str) -> str:
    """Remove implementation/security marker leaks from user-visible replies."""
    original = str(text or "")
    cleaned, n_meta = _META_CONTEXT_PREAMBLE.subn("", original)
    cleaned = _INTERNAL_MARKERS.sub("", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    cleaned = cleaned.strip(" ,;:")
    # Only re-case when a meta preamble was stripped (avoid mutating normal replies).
    if n_meta and cleaned and cleaned[0].islower():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned.strip()


def _param_text(step: PlanStep) -> str:
    return str(dict(step.parameters).get("text") or "")


def _finish_respond(plan: GoalPlan, user_text: str, body: str, *, model_generated: bool = True) -> Tuple[str, str]:
    """model_generated=True (the default) guards body with claims_unexecuted_action() before
    returning/recording it -- see the guard's own docstring at the top of this module. Callers
    that pass genuinely VERIFIED, STRUCTURED text (goal-experience recall, user-model recall,
    a direct personal-memory fact, or a fixed clarification prompt) must pass
    model_generated=False: that text can legitimately describe a real, already-confirmed past
    event or status using the exact same words ("completed", "done", "successfully") the guard
    looks for in FRESH, unverified model narration, and is not the thing this guard exists to
    catch (confirmed by a real regression: test_v828_experience_ux.py's goal-history recall
    legitimately returns text containing "COMPLETED" and was wrongly rewritten before this
    parameter was added). The default stays True (guard applied) so any future call site that
    forgets to classify itself fails toward applying the protection, not skipping it."""
    text = scrub_internal_markers(_redact(body))
    if len(text) > MAX_OUTPUT_CHARS:
        return ExecutionStatus.OUTPUT_LIMIT.value, ""
    text = text.strip()
    if not text:
        return ExecutionStatus.LOCAL_MODEL_ERROR.value, ""
    # RESPOND is informational only. Durable transcript retention is not an
    # explicit personal-fact write, so a model must not present it as one.
    # Genuine MEMORY_SAVE uses orchestration.executor after a committed write
    # and does not come through this responder path.
    if model_generated and _UNVERIFIED_MEMORY_CLAIM.search(text):
        text = "I can keep that in this conversation, but it has not been saved as a personal memory."
    # V14.7.9: this capability never executes anything (see execute_respond()'s docstring), so a
    # response claiming or simulating that a command/script/action ran is always false when it
    # came from the raw local model. Corrected BEFORE record_conversation_turn so the stored turn
    # reflects the truthful text too, not the original hallucination a later turn could otherwise
    # reference as established fact.
    if model_generated:
        from core.v14.os_evidence import claims_unexecuted_action
        if claims_unexecuted_action(text):
            text = TRUTHFULNESS_GUARD_TEXT
    try:
        from orchestration.conversation.context import record_conversation_turn
        record_conversation_turn(
            str(plan.owner_id or ""),
            str(plan.session_id or ""),
            user_text=user_text,
            assistant_text=text,
        )
    except Exception:
        pass
    return ExecutionStatus.SUCCESS.value, text


def _try_direct_memory_answer(plan: GoalPlan, user_text: str) -> Optional[str]:
    owner = str(plan.owner_id or "")
    # V8.27 Phase 4: User Model first, then personal-memory fallback.
    try:
        from orchestration.user_model.config import is_v827_user_model_enabled
        from orchestration.user_model.resolve import try_direct_profile_fact_answer

        if is_v827_user_model_enabled():
            profile_ans = try_direct_profile_fact_answer(owner, user_text)
            if profile_ans:
                return profile_ans
    except Exception:
        pass
    try:
        from orchestration.conversation.personal_memory import (
            try_direct_personal_fact_answer,
        )
        return try_direct_personal_fact_answer(owner, user_text)
    except Exception:
        return None


def execute_respond(step: PlanStep, plan: GoalPlan) -> Tuple[str, str]:
    """Return (ExecutionStatus.value, response_text). Never executes tools."""
    if step.capability_id != "conversation" or step.action != "RESPOND":
        return ExecutionStatus.ACTION_UNAVAILABLE.value, ""
    user_text = _param_text(step)
    if len(user_text) > MAX_INPUT_CHARS:
        return ExecutionStatus.INPUT_TOO_LARGE.value, ""
    if not user_text.strip():
        return ExecutionStatus.LOCAL_MODEL_ERROR.value, ""

    # V8.28 Phase 4: explicit Goal Experience UX (query / why / forget).
    try:
        from orchestration.experience.intent import handle_experience_request

        ex = handle_experience_request(
            str(plan.owner_id or ""),
            str(plan.session_id or ""),
            user_text,
        )
        if ex is not None:
            text = str(ex or "").strip()[:MAX_OUTPUT_CHARS]
            return _finish_respond(plan, user_text, text, model_generated=False)
    except Exception:
        pass

    # V8.27 Phase 2: explicit User Model UX (confirm / forget / transparency).
    try:
        from orchestration.user_model.intent import handle_user_model_request

        um = handle_user_model_request(
            str(plan.owner_id or ""),
            str(plan.session_id or ""),
            user_text,
        )
        if um is not None:
            text = str(um or "").strip()[:MAX_OUTPUT_CHARS]
            return _finish_respond(plan, user_text, text, model_generated=False)
    except Exception:
        pass

    owner = str(plan.owner_id or "")
    session = str(plan.session_id or "")
    continuation = False
    anchor_topic = ""
    try:
        from orchestration.conversation.resolve import (
            is_continuation_utterance,
            is_new_standalone_topic,
        )
        continuation = is_continuation_utterance(user_text)
        if is_new_standalone_topic(user_text):
            from orchestration.conversation.context import clear_conversation_thread
            clear_conversation_thread(owner, session)
    except Exception:
        continuation = False

    # V8.21: deterministic thread reference resolution (no extra Ollama call).
    effective_text = user_text
    thread_block = ""
    try:
        from orchestration.conversation.resolve import resolve_conversation_reference
        from orchestration.conversation.thread import (
            current_anchor_turn,
            format_conversation_context_block,
            get_conversation_thread,
        )
        thread = get_conversation_thread(
            owner,
            session,
            for_continuation=continuation,
        )
        # V14.19: when the process-local session thread is empty after a
        # restart/channel switch, hydrate only the bounded owner-default
        # durable transcript. Public /api/converse uses public_converse and is
        # explicitly denied by durable_history.context_for().
        if owner:
            from orchestration.conversation.durable_history import context_for
            from orchestration.conversation.thread import ConversationTurn
            durable = context_for(owner, user_text, thread_id=_RESPONSE_THREAD_HINT.get())
            if durable:
                # The shared owner transcript is authoritative for continuity
                # across voice/text channels. It is already bounded and may
                # include the same recent session turns, avoiding a merge that
                # could duplicate context or exceed the prompt budget.
                thread = tuple(
                    ConversationTurn(item.user_text, item.assistant_text, index)
                    for index, item in enumerate(durable)
                )
        resolution = resolve_conversation_reference(user_text, thread)
        if resolution.status == "CLARIFY" and resolution.clarification:
            return _finish_respond(plan, user_text, resolution.clarification, model_generated=False)
        if resolution.status == "DIRECT" and resolution.clarification:
            return _finish_respond(plan, user_text, resolution.clarification, model_generated=False)
        if resolution.status == "RESOLVED" and resolution.effective_text:
            effective_text = resolution.effective_text
        anchor = current_anchor_turn(thread)
        if anchor and anchor.user_text:
            anchor_topic = anchor.user_text[:120]
        if continuation and thread:
            thread_block = format_conversation_context_block(thread)
    except Exception:
        effective_text = user_text
        thread_block = ""

    # Narrow deterministic path for exact personal-fact questions with a hit.
    # Prefer the original utterance; fall back to resolved text for references.
    direct = _try_direct_memory_answer(plan, user_text)
    if not direct and effective_text != user_text:
        direct = _try_direct_memory_answer(plan, effective_text)
    if direct:
        return _finish_respond(plan, user_text, direct, model_generated=False)

    provider = _provider()
    name = str(getattr(provider, "name", "") or "").strip().lower()
    if name != "ollama":
        return ExecutionStatus.LOCAL_MODEL_UNAVAILABLE.value, ""

    try:
        decision = authorize_llm_provider(provider, capability="v8_respond")
    except Exception:
        return ExecutionStatus.LOCAL_MODEL_UNAVAILABLE.value, ""
    if (not decision.is_allow) or decision.cost_class != CostClass.LOCAL_FREE:
        return ExecutionStatus.LOCAL_MODEL_UNAVAILABLE.value, ""

    system = SYSTEM_PROMPT[:MAX_CONTEXT_CHARS]
    block = ""
    try:
        from orchestration.situation.assemble import assemble_situation_block
        from orchestration.situation.relevance import situation_relevant
        # Situation relevance uses the resolved request when available.
        if situation_relevant(effective_text):
            block, _st = assemble_situation_block(plan, effective_text)
    except Exception:
        block = ""
    if not block:
        try:
            from orchestration.conversation.safe_context import load_respond_context
            block, _status = load_respond_context(plan, effective_text)
        except Exception:
            block = ""
    # V14.9.1: verified current-work context (core/v14/work_context.py), independent of the
    # situation/safe_context relevance gates above -- this is purely additive and never changes
    # whether situation/safe_context themselves fire. "" (nothing known) adds nothing.
    # V14.9.2 PHASE 2: for a request that plausibly concerns current work/activity, refresh the IDE/
    # git evidence first (bounded, read-only, cheap) so the block below isn't just whatever was last
    # refreshed elsewhere -- but NOT for an ordinary unrelated question, to avoid paying that cost
    # on every single turn.
    extras = []
    # Response-style metadata only: never authorization or executable context.
    extras.append(_personalization_instruction(owner, user_text))
    try:
        from core.v17.context_builder import ContextBuilder
        if owner:
            _pref_block = ContextBuilder(owner).get_personalization_prompt_block(
                mode=ReasoningMode.STANDARD, max_chars=900,
            )
            if _pref_block:
                extras.append(_pref_block)
    except Exception:
        pass
    try:
        from core.v14.work_context import is_context_sensitive, refresh_from_ide, render_prompt_block
        if is_context_sensitive(effective_text):
            refresh_from_ide()
            wc_block = render_prompt_block()
            if wc_block:
                extras.append(wc_block)
    except Exception:
        pass
    # Inject bounded conversation thread as an explicit untrusted block.
    # Avoid duplicating the same material when situation/safe_context already
    # embedded "Recent conversation" for this turn.
    if thread_block and "<conversation_context>" not in (block or ""):
        if "Recent conversation:" not in (block or ""):
            extras.append(thread_block)
        else:
            # Situation/safe_context already carries recent turns; still attach
            # the tagged block when this is an explicit continuation resolve.
            if effective_text != user_text:
                extras.append(thread_block)
    parts = [system]
    if extras:
        parts.extend(extras)
    if block:
        parts.append(str(block))
    system = "\n\n".join(parts)[:MAX_SYSTEM_PROMPT_CHARS]
    try:
        out = provider.generate(
            effective_text,
            system_prompt=system,
            tools=None,
            temperature=0.4,
            timeout=MODEL_TIMEOUT_SEC,
            num_predict=MAX_GENERATION_TOKENS,
            capability="v8_respond",
        )
    except CostGuardBlockedError:
        return ExecutionStatus.LOCAL_MODEL_UNAVAILABLE.value, ""
    except ProviderTimeoutError:
        if effective_text != user_text:
            hint = anchor_topic.strip()
            msg = TIMEOUT_FOLLOWUP_BASE
            if hint:
                msg = f"{msg} (about: {hint})"
            return ExecutionStatus.LOCAL_MODEL_TIMEOUT.value, msg[:512]
        return ExecutionStatus.LOCAL_MODEL_TIMEOUT.value, ""
    except ProviderUnavailableError:
        return ExecutionStatus.LOCAL_MODEL_UNAVAILABLE.value, ""
    except Exception:
        return ExecutionStatus.LOCAL_MODEL_ERROR.value, ""

    if not isinstance(out, LLMResponse):
        return ExecutionStatus.LOCAL_MODEL_ERROR.value, ""
    raw = scrub_internal_markers(_redact(str(out.text or "")))
    # If the model meta-refuses despite a matching personal fact, use the fact.
    if _MEMORY_META_REFUSAL.search(raw):
        rescue = _try_direct_memory_answer(plan, user_text)
        if not rescue and effective_text != user_text:
            rescue = _try_direct_memory_answer(plan, effective_text)
        if rescue:
            return _finish_respond(plan, user_text, rescue, model_generated=False)
    return _finish_respond(plan, user_text, raw)
