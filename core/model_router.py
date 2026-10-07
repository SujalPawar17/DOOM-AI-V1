from typing import Optional, List, Dict, Any
from models import (
    BaseLLMProvider, LLMResponse, GroqProvider, OpenAIProvider,
    GeminiProvider, OllamaProvider, BedrockProvider, FallbackProvider, NIMProvider,
    ProviderCostTier, ProviderDeploymentMode
)


from enum import Enum


class ModelCapability(str, Enum):
    CODING = "coding"
    REASONING = "reasoning"
    MULTI_STEP = "multi_step"
    VISION = "vision"
    WEB_RESEARCH = "web_research"
    FAST_CONVERSATION = "fast_conversation"
    GENERAL = "general"
    OFFLINE = "offline"


class NoCapableProviderError(Exception):
    """Raised when no provider with required capability is available."""
    def __init__(self, task_type: str, available_providers: List[str]):
        self.task_type = task_type
        self.available_providers = available_providers
        super().__init__(f"No capable provider for '{task_type}'. Available: {available_providers}")


class CapabilityFailoverManager:
    """Helper for capability-preserving provider failover."""
    def __init__(self, router: Optional['ModelRouter'] = None):
        self._router = router

    @property
    def router(self) -> 'ModelRouter':
        return self._router or model_router

    def get_next_provider(self, capability: Any, exclude: Optional[List[str]] = None) -> BaseLLMProvider:
        cap_str = capability.value if hasattr(capability, 'value') else str(capability)
        exclude = exclude or []
        capable = [p for p in self.router._get_capable_providers(cap_str) if p not in exclude]
        if not capable:
            raise NoCapableProviderError(cap_str, [p for p in self.router.providers.keys() if p not in exclude])
        return self.router.providers[capable[0]]


class ModelRouter:
    """
    Intelligent Capability-Based Model Router for DOOM.
    Matches task requirements to model capabilities with automatic capability-preserving failover.
    Routing decision order:
    1. Task/capability requirements
    2. Provider enabled state
    3. Provider configuration/authentication
    4. Provider/model availability
    5. Provider health/circuit state
    6. Context-window compatibility
    7. Multimodal/tool-calling/streaming requirements
    8. Task suitability
    9. Cost tier (tiebreaker)
    10. Latency/reliability
    11. Configured preference
    """

    def __init__(self):
        # Initialize all providers (registered but may be disabled)
        self.providers: Dict[str, BaseLLMProvider] = {
            "ollama": OllamaProvider(),      # LOCAL - runs locally
            "nim": NIMProvider(),            # FREE_TIER - NVIDIA hosted free endpoint
            "groq": GroqProvider(),          # FREE_TIER - Groq cloud free tier
            "openai": OpenAIProvider(),      # PAID - OpenAI
            "gemini": GeminiProvider(),      # PAID - Google
            "bedrock": BedrockProvider(),    # PAID - AWS Bedrock (DISABLED BY DEFAULT)
            "fallback": FallbackProvider(),  # LOCAL - zero-config rule engine
        }

        # Capability requirements per task type. V14.8: "tool_calling" is no longer assumed for every task (local Ollama has
        # none, which silently excluded it from general / coding routing and left only the rule-engine fallback); generate()
        # adds it when the caller really passes tools.
        self.capability_requirements = {
            "coding": ["code_generation"],
            "reasoning": ["reasoning"],
            "multi_step": ["reasoning", "code_generation"],
            "vision": ["vision", "tool_calling"],
            "web_research": ["web_search", "tool_calling"],
            "fast_conversation": [],
            "general": ["reasoning"],
            "offline": ["offline"],
            "bounded_draft": ["reasoning"],
        }

        # Provider capabilities (from provider metadata)
        self.provider_capabilities = {
            "ollama": ["code_generation", "reasoning", "offline"],
            "nim": ["tool_calling", "code_generation", "reasoning", "coding"],
            "groq": ["tool_calling", "code_generation", "reasoning", "fast_inference", "coding"],
            "bedrock": ["tool_calling", "code_generation", "reasoning", "vision", "coding"],
            "openai": ["tool_calling", "code_generation", "reasoning", "vision", "web_search", "coding"],
            "gemini": ["code_generation", "reasoning", "vision", "web_search", "coding"],
            "fallback": ["deterministic_dispatch"],  # No actual LLM capabilities
        }

        # Cost tier ordering (lower = preferred) - used as tiebreaker
        self.cost_tier_order = {
            "LOCAL": 0,
            "FREE_TIER": 1,
            "LOW_COST": 2,
            "PAID": 3,
            "DISABLED": 99,
        }

        # Task-aware capability priorities. V14.8 owner policy: NVIDIA -> Groq -> Ollama, among providers that are ELIGIBLE under
        # HARD $0 (see core.v14.provider_policy). Paid providers (OpenAI, Gemini, Bedrock) are never in an automatic list.
        # Private, context-heavy work stays local (offline / bounded_draft). Tasks that need a capability no eligible
        # provider has (vision, web research) fail closed instead of reaching a paid provider.
        self.capability_priorities = {
            "coding": ["nim", "groq", "ollama"],
            "reasoning": ["nim", "groq", "ollama"],
            "multi_step": ["nim", "groq", "ollama"],
            "vision": [],
            "web_research": [],
            "fast_conversation": ["nim", "groq", "ollama"],
            "general": ["nim", "groq", "ollama"],
            "offline": ["ollama"],
            "bounded_draft": ["ollama"],
        }

        # Initialize provider capabilities from metadata
        for name, p in self.providers.items():
            caps = getattr(p, 'capabilities', self.provider_capabilities.get(name, []))
            setattr(p, "capabilities", caps)

    def _get_provider_cost_tier(self, name: str) -> int:
        """Get cost tier order for a provider (lower = more preferred)."""
        provider = self.providers.get(name)
        if provider:
            cost_tier = getattr(provider, 'cost_tier', 'PAID')
            return self.cost_tier_order.get(cost_tier, 99)
        return 99

    def _has_capability(self, provider_name: str, required_capabilities: List[str]) -> bool:
        """Check if a provider has all required capabilities."""
        provider_caps = self.provider_capabilities.get(provider_name, [])
        return all(cap in provider_caps for cap in required_capabilities)

    def _get_capable_providers(self, task_type: str) -> List[str]:
        """Get list of enabled, available providers that have the required capability."""
        key = (task_type or "general").lower()
        required_caps = self.capability_requirements.get(key, ["reasoning"])
        priorities = self.capability_priorities.get(key, self.capability_priorities["general"])

        capable = []
        for name in priorities:
            p = self.providers.get(name)
            if not p:
                continue
            # Check enabled state first
            if not p.is_enabled():
                continue
            # V14.8: HARD $0 eligibility (owner attestation, official host, model not deprecated); paid = never
            if not self._policy_allows(name, p):
                continue
            # Check availability (configured + authenticated + healthy)
            if not p.is_available():
                continue
            # Check capability
            if not self._has_capability(name, required_caps):
                continue
            capable.append(name)
        return capable

    def _sort_by_cost_tier(self, providers: List[str]) -> List[str]:
        """Sort providers by cost tier (lower cost first) as tiebreaker."""
        return sorted(providers, key=lambda name: self._get_provider_cost_tier(name))

    def _policy_allows(self, name: str, provider: BaseLLMProvider) -> bool:
        from core.v14 import provider_policy
        try:
            return provider_policy.is_routable(name, provider)
        except Exception:
            return False          # fail closed

    def _get_routable_providers(self, task_type: str) -> List[str]:
        """Routable providers for a task type, in the approved priority order (NVIDIA -> Groq -> Ollama).

        V14.8: the cost tier no longer re-sorts the list (it used to push local Ollama ahead of the owner's priority);
        eligibility is enforced by _policy_allows and Cost Guard instead."""
        capable = self._get_capable_providers(task_type)
        key = (task_type or "general").lower()
        priorities = self.capability_priorities.get(key, self.capability_priorities["general"])
        return [name for name in priorities if name in capable]

    def _cost_allows(self, provider: BaseLLMProvider, capability: str = "") -> bool:
        from core.cost_guard.invoke import authorize_llm_provider
        decision = authorize_llm_provider(provider, capability=capability)
        return bool(decision.allows_invoke)

    def route(self, task_type: str = "general") -> BaseLLMProvider:
        """Finds the optimal online provider based on task capabilities and Cost Guard."""
        from core.reliability.circuit_breaker import provider_circuit_breaker
        key = (task_type or "general").lower()
        routable = self._get_routable_providers(key)
        for name in routable:
            p = self.providers.get(name)
            if not p or not p.is_available() or not provider_circuit_breaker.can_attempt(name):
                continue
            if not self._cost_allows(p, capability=key):
                continue
            return p
        # Open-circuit locals must not promote a PAID/UNKNOWN provider.
        for name in routable:
            p = self.providers.get(name)
            if not p or not p.is_available():
                continue
            if not self._cost_allows(p, capability=key):
                continue
            return p
        return self.providers["fallback"]

    def select_provider(self, prompt: str) -> BaseLLMProvider:
        """Select best provider based on prompt analysis (for IDE compatibility)."""
        # Simple heuristic: coding-related prompts -> coding providers
        prompt_lower = prompt.lower()
        if any(kw in prompt_lower for kw in ["code", "python", "function", "class", "debug", "script", "api"]):
            return self.route("coding")
        elif any(kw in prompt_lower for kw in ["reason", "analyze", "think", "logic", "solve"]):
            return self.route("reasoning")
        elif any(kw in prompt_lower for kw in ["image", "vision", "visual", "screenshot", "photo"]):
            return self.route("vision")
        elif any(kw in prompt_lower for kw in ["search", "web", "news", "weather", "stock"]):
            return self.route("web_research")
        else:
            return self.route("general")

    def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        task_type: str = "general",
        provider_override: Optional[str] = None,
        allowed_providers: Optional[List[str]] = None,
    ) -> LLMResponse:
        """
        Executes generation with capability-preserving failover and circuit breaker protection.
        If the primary routed provider throws an exception, tries the next CAPABLE provider.
        Raises NoCapableProviderError if no capable provider is available.
        """
        from core.reliability.circuit_breaker import provider_circuit_breaker
        from core.reliability.correlation import get_current_correlation
        from observability.telemetry import emit
        from observability.schemas import classify_error
        import time as _time

        key = (task_type or "general").lower()
        required_caps = list(self.capability_requirements.get(key, ["reasoning"]))
        if tools:
            required_caps.append("tool_calling")          # only providers that can call tools may receive tools

        if (provider_override and provider_override in self.providers and self._policy_allows(provider_override, self.providers[provider_override])
                and self.providers[provider_override].is_available()):
            cascade = [provider_override] + [p for p in self._get_routable_providers(key) if p != provider_override]
        else:
            cascade = self._get_routable_providers(key)

        # Filter cascade to only capable providers
        capable_cascade = [name for name in cascade if self._has_capability(name, required_caps)]
        if allowed_providers is not None:
            allow = set(allowed_providers)
            capable_cascade = [name for name in capable_cascade if name in allow]

        hop = 0
        last_error_type = None
        for name in capable_cascade:
            p = self.providers.get(name)
            if not p or not p.is_available():
                continue
            from core.cost_guard.invoke import authorize_llm_provider
            from core.cost_guard.types import CostGuardBlockedError
            cost_decision = authorize_llm_provider(p, capability=key)
            if not cost_decision.allows_invoke:
                emit(
                    "fallback.circuit_skipped",
                    "retry",
                    status="skipped",
                    component="model_router",
                    operation="cost_guard",
                    attributes={
                        "provider": name,
                        "circuit_skipped": False,
                        "capability": key,
                        "cost_reason": cost_decision.reason.value,
                        "cost_decision": cost_decision.action.value,
                    },
                )
                continue
            if not provider_circuit_breaker.can_attempt(name):
                emit(
                    "fallback.circuit_skipped",
                    "retry",
                    status="skipped",
                    component="model_router",
                    operation="generate",
                    attributes={"provider": name, "circuit_skipped": True, "capability": key},
                )
                continue
            hop += 1
            corr = get_current_correlation().new_provider_call(name)
            t0 = _time.perf_counter()
            cost = getattr(p, "cost_tier", "")
            model = getattr(p, "model", getattr(p, "name", name))
            if callable(model):
                try:
                    model = p.model
                except Exception:
                    model = name
            try:
                response = p.generate(prompt=prompt, system_prompt=system_prompt, tools=tools)
                lat = (_time.perf_counter() - t0) * 1000.0
                if response and (response.text or response.tool_calls):
                    provider_circuit_breaker.record_success(name)
                    emit(
                        "provider.generate.completed",
                        "provider",
                        status="ok" if hop == 1 else "fallback",
                        latency_ms=lat,
                        component="model_router",
                        operation="generate",
                        attributes={
                            "provider": name,
                            "model": str(model)[:80],
                            "cost_tier": str(cost),
                            "capability": key,
                            "attempt": hop,
                            "fallback": hop > 1,
                            "final_provider": name,
                        },
                    )
                    if hop > 1:
                        emit(
                            "fallback.completed",
                            "retry",
                            status="ok",
                            latency_ms=lat,
                            component="model_router",
                            operation="fallback",
                            attributes={"final_provider": name, "attempt_number": hop, "failed_provider": ""},
                        )
                    return response
                emit(
                    "provider.generate.empty",
                    "provider",
                    status="fallback",
                    latency_ms=lat,
                    component="model_router",
                    operation="generate",
                    attributes={"provider": name, "attempt": hop, "capability": key, "cost_tier": str(cost)},
                )
                emit(
                    "fallback.started",
                    "retry",
                    status="fallback",
                    component="model_router",
                    operation="empty_response",
                    attributes={"failed_provider": name, "attempt_number": hop, "reason": "empty_response"},
                )
            except Exception as e:
                from core.cost_guard.types import CostGuardBlockedError
                if isinstance(e, CostGuardBlockedError):
                    continue
                provider_circuit_breaker.record_failure(name)
                lat = (_time.perf_counter() - t0) * 1000.0
                last_error_type = classify_error(e)
                emit(
                    "provider.generate.failed",
                    "provider",
                    status="timeout" if last_error_type == "TIMEOUT" else "error",
                    latency_ms=lat,
                    component="model_router",
                    operation="generate",
                    error_type=last_error_type,
                    retryable=True,
                    attributes={"provider": name, "attempt": hop, "capability": key, "cost_tier": str(cost)},
                )
                emit(
                    "fallback.started",
                    "retry",
                    status="fallback",
                    component="model_router",
                    operation="failover",
                    attributes={"failed_provider": name, "attempt_number": hop, "reason": last_error_type},
                )
                continue

        # LOCAL_FREE deterministic degrade — never a paid hop.
        if allowed_providers is None or "fallback" in set(allowed_providers):
            fb = self.providers.get("fallback")
            if fb and fb.is_available() and self._cost_allows(fb, capability=key):
                try:
                    response = fb.generate(prompt=prompt, system_prompt=system_prompt, tools=tools)
                    if response and (response.text or response.tool_calls):
                        emit(
                            "provider.generate.completed",
                            "provider",
                            status="fallback",
                            component="model_router",
                            operation="generate",
                            attributes={
                                "provider": "fallback",
                                "model": "fallback/rule_engine",
                                "cost_tier": "LOCAL",
                                "capability": key,
                                "attempt": hop + 1,
                                "fallback": True,
                                "final_provider": "fallback",
                            },
                        )
                        emit(
                            "fallback.completed",
                            "retry",
                            status="ok",
                            component="model_router",
                            operation="fallback",
                            attributes={"final_provider": "fallback", "attempt_number": hop + 1, "failed_provider": ""},
                        )
                        return response
                except Exception:
                    pass

        available_providers = [
            name for name in self.capability_priorities.get(key, [])
            if self.providers.get(name)
            and self.providers[name].is_available()
            and self._cost_allows(self.providers[name], capability=key)
        ]
        if available_providers:
            raise NoCapableProviderError(task_type, available_providers)

        raise NoCapableProviderError(task_type, [])

    def get_provider_status(self) -> Dict[str, bool]:
        return {name: p.is_available() for name, p in self.providers.items()}

    def get_provider_metadata(self) -> Dict[str, Dict[str, Any]]:
        """Get rich metadata for all registered providers."""
        metadata = {}
        for name, p in self.providers.items():
            metadata[name] = p.get_metadata()
        return metadata

    def get_intelligence_matrix(self) -> List[Dict[str, Any]]:
        """Routing view for the dashboard: ONLY the approved providers, in priority order, with their real eligibility,
        model and availability (no decorative or stale provider cards)."""
        from core.v14 import provider_policy
        matrix = []
        for entry in provider_policy.describe_routing(self):
            matrix.append({
                "key": entry["id"], "name": entry["name"], "model": entry["model"], "role": entry["role"],
                "tier": entry["priority"], "cost_tier": entry["eligibility"],
                "eligibility": entry["eligibility"], "status": entry["status"], "reasons": entry["reasons"],
                "kind": entry["kind"], "host": entry["host"], "priority": entry["priority"],
                "is_available": entry["available"], "is_enabled": entry["enabled"],
                "is_enabled_for_routing": entry["routable"] and entry["available"],
            })
        return matrix

    def get_bedrock_status(self) -> Dict[str, Any]:
        bedrock = self.providers.get("bedrock")
        if bedrock and hasattr(bedrock, "get_status"):
            return bedrock.get_status()
        return {}


model_router = ModelRouter()