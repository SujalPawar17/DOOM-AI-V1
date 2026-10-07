"""V14.8 provider eligibility policy: which model providers may be used automatically under DOOM's HARD $0 rule.

"The provider offers a free tier" is not "this DOOM path cannot bill the owner". A hosted provider is eligible only when
ALL of these hold (otherwise it is skipped, never silently used):

  * its endpoint host is the provider's official host (no look-alike or proxy endpoints);
  * it is enabled and configured (key present; the key value is never read here beyond presence);
  * its configured model is not on the deprecated list;
  * the OWNER has explicitly attested the account facts DOOM cannot verify from a key:
        NVIDIA: DOOM_ATTEST_NVIDIA_FREE_ACCESS=1  (NVIDIA Developer Program free hosted access, personal prototyping use)
        Groq  : DOOM_ATTEST_GROQ_FREE_PLAN=1      (account is on the Free plan: no payment method, never upgraded)

Local Ollama (loopback endpoint) is LOCAL_FREE. OpenAI, Gemini and Bedrock are PAID and permanently ineligible; they stay
registered only as dormant legacy code and can never be selected, displayed as routable, or reached by automatic routing.

Approved automatic priority (owner decision): NVIDIA -> Groq -> Ollama, among eligible providers only.
Evidence checked 2026-10-07 against the providers' own documentation (summaries below; sources in PROVIDER_FACTS).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Mapping, Optional, Tuple

ROUTING_ORDER: Tuple[str, ...] = ("nim", "groq", "ollama")      # approved automatic priority
PAID_PROVIDERS = frozenset({"openai", "gemini", "bedrock"})      # permanently ineligible (HARD $0)
EVIDENCE_CHECKED_ON = "2026-10-07"

ATTEST_ENV: Dict[str, str] = {"nim": "DOOM_ATTEST_NVIDIA_FREE_ACCESS", "groq": "DOOM_ATTEST_GROQ_FREE_PLAN"}
OFFICIAL_HOSTS: Dict[str, Tuple[str, ...]] = {"nim": ("integrate.api.nvidia.com",), "groq": ("api.groq.com",)}
DEFAULT_HOSTS: Dict[str, str] = {"nim": "integrate.api.nvidia.com", "groq": "api.groq.com"}

# Models the provider has announced as deprecated / retired: never routed even if still configured.
DEPRECATED_MODELS: Dict[str, frozenset] = {
    "groq": frozenset({"llama-3.3-70b-versatile", "llama-3.1-8b-instant", "qwen/qwen3-32b", "llama3-70b-8192",
                       "llama3-8b-8192", "mixtral-8x7b-32768", "gemma2-9b-it", "moonshotai/kimi-k2-instruct"}),
    "nim": frozenset(),
}

PROVIDER_FACTS: Dict[str, Dict[str, Any]] = {
    "nim": {
        "display": "NVIDIA", "role": "Primary reasoning and coding (hosted, free developer access)",
        "kind": "REMOTE",
        "evidence": ("NVIDIA Developer Program members have free access to hosted NIM API endpoints for prototyping, research, "
                     "development and testing only; production use requires an NVIDIA AI Enterprise license; the hosted API "
                     "is rate limited (community-reported baseline about 40 requests per minute) and no metered billing is "
                     "documented. Account membership cannot be verified from a key, so the owner must attest it."),
        "sources": ("https://docs.api.nvidia.com/nim/docs/api-quickstart", "https://docs.api.nvidia.com/nim/docs/product"),
    },
    "groq": {
        "display": "Groq", "role": "Fast fallback (hosted, Free plan only)",
        "kind": "REMOTE",
        "evidence": ("Groq's Free plan does not incur charges and exceeding limits returns HTTP 429; moving to the Developer "
                     "tier requires an explicit upgrade with a payment method (usage billing then applies). Free limits for "
                     "openai/gpt-oss-120b: 30 requests/min, 1K/day, 8K tokens/min, 200K tokens/day. The plan of a given key "
                     "cannot be verified from the key, so the owner must attest the account is on the Free plan."),
        "sources": ("https://console.groq.com/docs/rate-limits", "https://console.groq.com/docs/billing-faqs",
                    "https://console.groq.com/docs/deprecations"),
    },
    "ollama": {
        "display": "Ollama", "role": "Private local model (always $0, never leaves this computer)",
        "kind": "LOCAL",
        "evidence": "Local loopback endpoint; no account, no network, no billing.",
        "sources": (),
    },
}


class Eligibility(str, Enum):
    LOCAL_FREE = "LOCAL_FREE"
    FREE_ELIGIBLE = "FREE_ELIGIBLE"
    UNKNOWN_COST = "UNKNOWN_COST"
    PAID = "PAID"
    DISABLED = "DISABLED"


ROUTABLE = frozenset({Eligibility.LOCAL_FREE, Eligibility.FREE_ELIGIBLE})


@dataclass(frozen=True)
class ProviderState:
    provider: str
    display: str
    model: str
    host: str
    priority: int                    # 1-based position in the approved order (0 = not part of automatic routing)
    kind: str                        # LOCAL | REMOTE
    enabled: bool
    configured: bool
    eligibility: Eligibility
    reasons: Tuple[str, ...]
    role: str
    evidence: str = ""
    sources: Tuple[str, ...] = ()

    @property
    def routable(self) -> bool:
        return self.eligibility in ROUTABLE

    def public(self) -> Dict[str, Any]:
        """Safe, display-level metadata only (no keys, no account data)."""
        return {"id": self.provider, "name": self.display, "model": self.model, "host": self.host,
                "priority": self.priority, "kind": self.kind, "enabled": self.enabled, "configured": self.configured,
                "eligibility": self.eligibility.value, "routable": self.routable, "reasons": list(self.reasons),
                "role": self.role}


def _host_of(url: str) -> str:
    text = str(url or "").strip()
    if "://" in text:
        text = text.split("://", 1)[1]
    return text.split("/", 1)[0].split(":", 1)[0].strip().lower()


def _is_loopback(host: str) -> bool:
    return host in ("localhost", "127.0.0.1", "::1", "[::1]")


def attested(provider: str, env: Optional[Mapping[str, str]] = None) -> bool:
    source = os.environ if env is None else env
    name = ATTEST_ENV.get(provider)
    return bool(name) and str(source.get(name, "")).strip() == "1"


def evaluate(provider: str, *, enabled: bool, configured: bool, model: str, base_url: str,
             env: Optional[Mapping[str, str]] = None) -> Tuple[Eligibility, Tuple[str, ...]]:
    """Pure eligibility decision (fail closed). Returns (eligibility, blocking reasons)."""
    name = (provider or "").strip().lower()
    if name in PAID_PROVIDERS:
        return Eligibility.PAID, ("PAID_PROVIDER_NOT_ELIGIBLE_UNDER_HARD_ZERO_COST",)
    if name == "fallback":
        return Eligibility.LOCAL_FREE, ()
    host = _host_of(base_url) or DEFAULT_HOSTS.get(name, "")
    if name == "groq":
        host = _host_of(_effective_base_url("groq", os.environ if env is None else env))   # SDK honours GROQ_BASE_URL
    if name == "ollama":
        if not enabled:
            return Eligibility.DISABLED, ("DISABLED_BY_OPERATOR",)
        if not _is_loopback(host):
            return Eligibility.UNKNOWN_COST, ("OLLAMA_ENDPOINT_NOT_LOOPBACK",)
        return Eligibility.LOCAL_FREE, ()
    if name not in ATTEST_ENV:
        return Eligibility.UNKNOWN_COST, ("PROVIDER_NOT_RECOGNISED",)
    reasons: List[str] = []
    if not enabled:
        return Eligibility.DISABLED, ("DISABLED_BY_OPERATOR",)
    if not configured:
        reasons.append("NOT_CONFIGURED")
    if host not in OFFICIAL_HOSTS[name]:
        reasons.append("ENDPOINT_NOT_OFFICIAL_HOST")
    clean_model = (model or "").strip()
    if not clean_model:
        reasons.append("NO_MODEL_CONFIGURED")
    elif clean_model.lower() in DEPRECATED_MODELS.get(name, frozenset()):
        reasons.append("MODEL_DEPRECATED")
    if not attested(name, env):
        reasons.append("OWNER_ATTESTATION_MISSING")
    return (Eligibility.FREE_ELIGIBLE, ()) if not reasons else (Eligibility.UNKNOWN_COST, tuple(reasons))


def _read(provider: Any, attr: str, default: Any = "") -> Any:
    try:
        value = getattr(provider, attr, default)
        return value() if callable(value) else value
    except Exception:
        return default


def state_for(name: str, provider: Any = None, env: Optional[Mapping[str, str]] = None) -> ProviderState:
    facts = PROVIDER_FACTS.get(name, {})
    source = os.environ if env is None else env
    enabled = bool(_read(provider, "is_enabled", True)) if provider is not None else True
    configured = bool(_read(provider, "is_configured", name in ("ollama", "fallback"))) if provider is not None else False
    model = str(_read(provider, "model", "") or "")
    base_url = str(_read(provider, "base_url", "") or "")
    if provider is None:
        env_model = {"nim": "NVIDIA_NIM_MODEL", "groq": "GROQ_MODEL", "ollama": "OLLAMA_MODEL"}.get(name, "")
        model = str(source.get(env_model, "")) if env_model else ""
        base_url = str(source.get({"nim": "NVIDIA_NIM_BASE_URL", "ollama": "OLLAMA_URL"}.get(name, ""), ""))
    eligibility, reasons = evaluate(name, enabled=enabled, configured=configured, model=model, base_url=base_url, env=source)
    host = _host_of(base_url) or DEFAULT_HOSTS.get(name, "localhost" if name == "ollama" else "")
    priority = (ROUTING_ORDER.index(name) + 1) if name in ROUTING_ORDER else 0
    return ProviderState(
        provider=name, display=facts.get("display", name), model=model, host=host, priority=priority,
        kind=facts.get("kind", "LOCAL" if name in ("ollama", "fallback") else "REMOTE"), enabled=enabled,
        configured=configured, eligibility=eligibility, reasons=reasons, role=facts.get("role", ""),
        evidence=facts.get("evidence", ""), sources=tuple(facts.get("sources", ())))


def is_routable(name: str, provider: Any = None, env: Optional[Mapping[str, str]] = None) -> bool:
    """True only for providers that may participate in automatic routing right now."""
    if name == "fallback":
        return True
    if name not in ROUTING_ORDER:
        return False
    return state_for(name, provider, env).routable


def owner_free_attestation(provider: str, env: Optional[Mapping[str, str]] = None) -> Optional[Any]:
    """The Cost Guard attestation implied by the owner's explicit attestation, or None (fail closed).

    Only NVIDIA NIM and Groq can ever receive one, only when state_for() says FREE_ELIGIBLE, and it is pinned to the
    exact configured model."""
    name = (provider or "").strip().lower()
    if name not in ATTEST_ENV:
        return None
    try:
        from core.cost_guard.registry import ResourceAttestation
        from core.cost_guard.types import CostClass, ResourceType
        state = _state_from_environment(name, env)
    except Exception:
        return None
    if not state.routable or not state.model:
        return None
    return ResourceAttestation(resource_type=ResourceType.LLM, provider=name, cost_class=CostClass.FREE_TIER,
                               verified_free_tier=True, models_required=True, allowed_models=(state.model,))


def _state_from_environment(name: str, env: Optional[Mapping[str, str]] = None) -> ProviderState:
    """State computed from the environment alone (no provider objects, no network)."""
    source = os.environ if env is None else env
    key_env = {"nim": "NVIDIA_API_KEY", "groq": "GROQ_API_KEY"}[name]
    enabled_env = {"nim": "NIM_ENABLED", "groq": "GROQ_ENABLED"}[name]
    model_env, default_model = {"nim": ("NVIDIA_NIM_MODEL", "nvidia/nemotron-3-ultra-550b-a55b"),
                                "groq": ("GROQ_MODEL", "openai/gpt-oss-20b")}[name]       # defaults mirror the providers
    base = _effective_base_url(name, source)
    enabled = str(source.get(enabled_env, "true")).strip().lower() not in ("0", "false", "no", "off")
    configured = bool(str(source.get(key_env, "")).strip())
    model = str(source.get(model_env, "") or default_model).strip()
    eligibility, reasons = evaluate(name, enabled=enabled, configured=configured, model=model, base_url=base, env=source)
    facts = PROVIDER_FACTS[name]
    return ProviderState(provider=name, display=facts["display"], model=model, host=_host_of(base),
                         priority=ROUTING_ORDER.index(name) + 1, kind="REMOTE", enabled=enabled, configured=configured,
                         eligibility=eligibility, reasons=reasons, role=facts["role"])


def _effective_base_url(name: str, source: Mapping[str, str]) -> str:
    """The endpoint the provider's client will really call. The Groq SDK honours GROQ_BASE_URL, so it counts."""
    if name == "nim":
        return str(source.get("NVIDIA_NIM_BASE_URL", "") or "https://integrate.api.nvidia.com/v1")
    return str(source.get("GROQ_BASE_URL", "") or "https://api.groq.com/openai/v1")


def official_host_ok(provider: str, host: str, env: Optional[Mapping[str, str]] = None) -> bool:
    """For Cost Guard: a hosted-provider request must target the provider's official host. An empty host is resolved
    from the configuration the client really uses (never assumed official)."""
    name = (provider or "").strip().lower()
    allowed = OFFICIAL_HOSTS.get(name)
    if allowed is None:
        return True
    effective = (host or "").strip().lower() or _host_of(_effective_base_url(name, os.environ if env is None else env))
    return effective in allowed


def describe_routing(router: Any = None, env: Optional[Mapping[str, str]] = None) -> List[Dict[str, Any]]:
    """Dashboard view: exactly the approved providers, in approved order, with their real state."""
    providers = getattr(router, "providers", {}) if router is not None else {}
    out: List[Dict[str, Any]] = []
    for name in ROUTING_ORDER:
        state = state_for(name, providers.get(name), env)
        entry = state.public()
        available = False
        if state.routable and providers.get(name) is not None:
            try:
                available = bool(providers[name].is_available())
            except Exception:
                available = False
        entry["available"] = available
        entry["status"] = ("READY" if available else ("UNAVAILABLE" if state.routable else
                           ("DISABLED" if state.eligibility is Eligibility.DISABLED else "NOT_ELIGIBLE")))
        out.append(entry)
    return out
