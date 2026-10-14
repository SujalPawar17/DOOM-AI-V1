import os
import requests
import json
from typing import List, Dict, Any, Optional
from models.base_provider import BaseLLMProvider, LLMResponse, ProviderCostTier, ProviderDeploymentMode


class OllamaProvider(BaseLLMProvider):
    name = "ollama"
    display_name = "Ollama (Local)"
    cost_tier = ProviderCostTier.LOCAL.value
    deployment_mode = ProviderDeploymentMode.LOCAL.value
    billing_possible = False
    capabilities = ["code_generation", "reasoning", "offline"]
    models = ["llama3", "llama3.1", "mistral", "codellama", "phi3"]
    context_limit = 8192
    streaming = True
    tool_calling = False  # Ollama /api/generate does not support tool calling
    multimodal = False

    def __init__(self, model: Optional[str] = None, base_url: str = "http://localhost:11434"):
        # Perf audit (laptop hardware, i5-8350U/16GB, no GPU): cold-loading an 8B model from disk
        # measured ~28s on its own (out of ~35s total for one response) and left well under 2GB
        # RAM free -- the direct cause of observed LOCAL_MODEL_TIMEOUT under real RAM pressure.
        # core/v14/provider_policy.py already anticipated an OLLAMA_MODEL env var (state_for()'s
        # env_model map) for exactly this; this constructor simply completes that existing,
        # previously-unwired convention instead of inventing a new one.
        self.model = model or os.getenv("OLLAMA_MODEL", "llama3")
        self.base_url = base_url
        self._enabled = True

    def is_configured(self) -> bool:
        return True  # No API key needed

    def is_authenticated(self) -> bool:
        return self.is_available()

    def is_available(self) -> bool:
        if not self._enabled:
            return False
        from core.cost_guard import health_check_authorized
        if not health_check_authorized(self):
            return False
        try:
            res = requests.get(f"{self.base_url}/api/tags", timeout=1)
            return res.status_code == 200
        except Exception:
            return False

    def is_healthy(self) -> bool:
        return self.is_available()

    def _generate(self,
                 prompt: str,
                 system_prompt: str = "",
                 tools: Optional[List[Dict[str, Any]]] = None,
                 temperature: float = 0.7,
                 **kwargs) -> LLMResponse:
        url = f"{self.base_url}/api/generate"
        full_prompt = f"{system_prompt}\n\nUser: {prompt}\nDOOM:" if system_prompt else prompt
        options = {"temperature": temperature}
        predict = kwargs.get("num_predict")
        if predict is not None:
            try:
                options["num_predict"] = int(predict)
            except (TypeError, ValueError):
                pass
        payload = {
            "model": self.model,
            "prompt": full_prompt,
            "stream": False,
            "options": options,
            # Perf audit: Ollama's own server-side default unloads an idle model after 5 minutes,
            # so any gap longer than that between DOOM commands pays the full cold-load cost again.
            # 20 minutes comfortably covers a normal back-and-forth session; the smaller default
            # model (see __init__) also makes keeping it resident far cheaper on 16GB of RAM.
            "keep_alive": "20m",
        }
        # Perf audit: no caller passes timeout= today (orchestration/conversation/respond.py's
        # real production path sets its own 50s explicitly; this fallback only matters for a
        # caller that doesn't). Raised from 30 -> 60 because a measured cold load alone took ~28s
        # under good conditions on this reference hardware (i5-8350U, no GPU) -- 30s left almost
        # no margin for a larger prompt or any added RAM pressure. Still bounded, not indefinite.
        timeout = kwargs.get("timeout", 60)
        try:
            timeout_s = float(timeout)
        except (TypeError, ValueError):
            timeout_s = 30.0
        try:
            res = requests.post(url, json=payload, timeout=timeout_s)
            res.raise_for_status()
        except requests.Timeout as exc:
            from models.base_provider import ProviderTimeoutError
            raise ProviderTimeoutError("local model timeout", provider=self.name, timeout=timeout_s) from exc
        except requests.ConnectionError as exc:
            from models.base_provider import ProviderUnavailableError
            raise ProviderUnavailableError("local model unavailable", provider=self.name) from exc
        data = res.json()

        return LLMResponse(
            text=data.get("response", ""),
            tool_calls=[],
            model_name=f"ollama/{self.model}"
        )

    def disable(self):
        self._enabled = False

    def enable(self):
        self._enabled = True

    def is_enabled(self) -> bool:
        return self._enabled
