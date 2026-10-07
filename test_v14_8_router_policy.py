"""V14.8 — model provider eligibility (HARD $0), router priority NVIDIA -> Groq -> Ollama, dashboard routing panel.
No test here calls a remote provider. Run with .venv/Scripts/python.exe (dashboard imports)."""
import os
import re
import sys
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import dashboard.ask_session as ask_session  # noqa: E402
import dashboard.server as dash  # noqa: E402
from core.cost_guard.guard import CostGuard  # noqa: E402
from core.cost_guard.invoke import authorize_llm_provider  # noqa: E402
from core.cost_guard.types import CostDecisionAction, CostGuardBlockedError, ResourceRequest, ResourceType  # noqa: E402
from core.model_router import ModelRouter  # noqa: E402
from core.v14 import provider_policy as pp  # noqa: E402
from core.v14.provider_policy import Eligibility as E  # noqa: E402
from models.base_provider import ProviderRateLimitError  # noqa: E402

OWNER = "test_owner_v148"
RAW = "v148-raw-session-token-router"
CSRF = "v148-csrf-token-value-router"
DASH_ORIGIN = "http://localhost:8000"
NIM_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
GROQ_MODEL = "openai/gpt-oss-120b"
ATTEST = {"DOOM_ATTEST_NVIDIA_FREE_ACCESS": "1", "DOOM_ATTEST_GROQ_FREE_PLAN": "1"}
CLEAN = {"DOOM_ATTEST_NVIDIA_FREE_ACCESS": "", "DOOM_ATTEST_GROQ_FREE_PLAN": "", "GROQ_BASE_URL": "",
         "NVIDIA_API_KEY": "nvapi-test-not-real", "GROQ_API_KEY": "gsk_test_not_real", "NIM_ENABLED": "true",
         "GROQ_ENABLED": "true", "NVIDIA_NIM_MODEL": NIM_MODEL, "GROQ_MODEL": GROQ_MODEL,
         "NVIDIA_NIM_BASE_URL": "https://integrate.api.nvidia.com/v1"}


def ev(provider, **over):
    base = dict(enabled=True, configured=True, model={"nim": NIM_MODEL, "groq": GROQ_MODEL, "ollama": "llama3"}.get(provider, "m"),
                base_url={"nim": "https://integrate.api.nvidia.com/v1", "groq": "https://api.groq.com/openai/v1",
                          "ollama": "http://localhost:11434"}.get(provider, ""), env=dict(ATTEST))
    base.update(over)
    return pp.evaluate(provider, **base)


class TestEligibilityPolicy(unittest.TestCase):

    def test_E1_hosted_providers_are_not_eligible_without_the_owner_attestation(self):
        for name in ("nim", "groq"):
            eligibility, reasons = ev(name, env={})
            self.assertEqual(eligibility, E.UNKNOWN_COST, name)
            self.assertEqual(reasons, ("OWNER_ATTESTATION_MISSING",))

    def test_E2_attested_configured_official_hosted_providers_are_free_eligible(self):
        for name in ("nim", "groq"):
            self.assertEqual(ev(name), (E.FREE_ELIGIBLE, ()))

    def test_E3_the_attestation_must_be_exactly_1(self):
        for value in ("", "0", "true", "yes", "2", " 1 x"):
            self.assertEqual(ev("nim", env={"DOOM_ATTEST_NVIDIA_FREE_ACCESS": value})[0], E.UNKNOWN_COST, value)
        self.assertEqual(ev("nim", env={"DOOM_ATTEST_NVIDIA_FREE_ACCESS": " 1 "})[0], E.FREE_ELIGIBLE)

    def test_E4_attesting_one_provider_never_attests_the_other(self):
        self.assertEqual(ev("groq", env={"DOOM_ATTEST_NVIDIA_FREE_ACCESS": "1"})[0], E.UNKNOWN_COST)
        self.assertEqual(ev("nim", env={"DOOM_ATTEST_GROQ_FREE_PLAN": "1"})[0], E.UNKNOWN_COST)

    def test_E5_a_missing_key_a_foreign_host_or_a_deprecated_model_blocks_even_when_attested(self):
        self.assertIn("NOT_CONFIGURED", ev("nim", configured=False)[1])
        self.assertIn("ENDPOINT_NOT_OFFICIAL_HOST", ev("nim", base_url="https://proxy.example.com/v1")[1])
        self.assertIn("ENDPOINT_NOT_OFFICIAL_HOST", ev("nim", base_url="https://integrate.api.nvidia.com.evil.example/v1")[1])
        self.assertIn("MODEL_DEPRECATED", ev("groq", model="llama-3.3-70b-versatile")[1])
        self.assertIn("NO_MODEL_CONFIGURED", ev("groq", model="")[1])
        for reasons in (ev("groq", model="llama-3.3-70b-versatile")[0], ev("nim", configured=False)[0]):
            self.assertEqual(reasons, E.UNKNOWN_COST)

    def test_E6_groq_base_url_override_counts(self):
        self.assertIn("ENDPOINT_NOT_OFFICIAL_HOST",
                      ev("groq", env={**ATTEST, "GROQ_BASE_URL": "https://my-proxy.example.com"})[1])

    def test_E7_disabled_providers_stay_disabled(self):
        self.assertEqual(ev("nim", enabled=False), (E.DISABLED, ("DISABLED_BY_OPERATOR",)))

    def test_E8_paid_providers_are_permanently_ineligible_whatever_the_flags_say(self):
        for name in ("openai", "gemini", "bedrock"):
            for env in ({}, ATTEST, {"DOOM_ATTEST_OPENAI": "1", "DOOM_ATTEST_GEMINI_FREE": "1"}):
                eligibility, _ = ev(name, env=env)
                self.assertEqual(eligibility, E.PAID, name)
                self.assertFalse(pp.is_routable(name, None, env))

    def test_E9_ollama_is_local_free_only_on_a_loopback_endpoint(self):
        self.assertEqual(ev("ollama")[0], E.LOCAL_FREE)
        self.assertEqual(ev("ollama", base_url="http://127.0.0.1:11434")[0], E.LOCAL_FREE)
        self.assertEqual(ev("ollama", base_url="http://192.168.1.50:11434")[0], E.UNKNOWN_COST)
        self.assertEqual(ev("ollama", base_url="https://remote.example.com")[0], E.UNKNOWN_COST)

    def test_E10_the_approved_order_is_nvidia_groq_ollama(self):
        self.assertEqual(pp.ROUTING_ORDER, ("nim", "groq", "ollama"))

    def test_E11_unknown_providers_are_never_eligible(self):
        self.assertEqual(ev("mystery-ai")[0], E.UNKNOWN_COST)
        self.assertFalse(pp.is_routable("mystery-ai", None, ATTEST))

    def test_E12_evidence_is_recorded_for_the_remote_providers(self):
        for name in ("nim", "groq"):
            facts = pp.PROVIDER_FACTS[name]
            self.assertTrue(facts["evidence"])
            self.assertTrue(all(src.startswith("https://") for src in facts["sources"]))
        self.assertRegex(pp.PROVIDER_FACTS["nim"]["evidence"], r"prototyping")
        self.assertRegex(pp.PROVIDER_FACTS["groq"]["evidence"], r"Free plan")


class TestCostGuardIntegration(unittest.TestCase):

    def setUp(self):
        self.env = patch.dict(os.environ, CLEAN)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.router = ModelRouter()

    def decision(self, name, model=None, host=None):
        p = self.router.providers[name]
        req = ResourceRequest(resource_type=ResourceType.LLM, provider=name, capability="general",
                              model=model if model is not None else getattr(p, "model", ""),
                              endpoint=getattr(p, "base_url", ""), host=host if host is not None else "")
        from core.cost_guard.guard import cost_guard
        return cost_guard.decision(req)

    def test_G1_default_configuration_blocks_nvidia_and_groq(self):
        for name in ("nim", "groq"):
            d = authorize_llm_provider(self.router.providers[name], capability="general")
            self.assertEqual(d.action, CostDecisionAction.BLOCK, name)

    def test_G2_owner_attestation_allows_exactly_the_configured_model(self):
        with patch.dict(os.environ, ATTEST):
            self.assertEqual(self.decision("nim").action, CostDecisionAction.ALLOW)
            self.assertEqual(self.decision("groq").action, CostDecisionAction.ALLOW)
            self.assertEqual(self.decision("nim", model="nvidia/some-other-model").action, CostDecisionAction.BLOCK)
            self.assertEqual(self.decision("groq", model="openai/gpt-oss-20b").action, CostDecisionAction.BLOCK)

    def test_G3_a_foreign_host_is_blocked_even_when_attested(self):
        with patch.dict(os.environ, ATTEST):
            self.assertEqual(self.decision("nim", host="evil.example.com").action, CostDecisionAction.BLOCK)
            self.assertEqual(self.decision("groq", host="evil.example.com").action, CostDecisionAction.BLOCK)
            self.assertEqual(self.decision("nim", host="integrate.api.nvidia.com").action, CostDecisionAction.ALLOW)

    def test_G4_a_hijacked_base_url_revokes_the_attestation(self):
        with patch.dict(os.environ, {**ATTEST, "NVIDIA_NIM_BASE_URL": "https://evil.example.com/v1"}):
            self.assertEqual(self.decision("nim").action, CostDecisionAction.BLOCK)
        with patch.dict(os.environ, {**ATTEST, "GROQ_BASE_URL": "https://evil.example.com"}):
            self.assertEqual(self.decision("groq").action, CostDecisionAction.BLOCK)

    def test_G5_deprecated_or_missing_models_and_keys_revoke_the_attestation(self):
        with patch.dict(os.environ, {**ATTEST, "GROQ_MODEL": "llama-3.3-70b-versatile"}):
            self.assertEqual(self.decision("groq", model="llama-3.3-70b-versatile").action, CostDecisionAction.BLOCK)
        with patch.dict(os.environ, {**ATTEST, "NVIDIA_API_KEY": ""}):
            self.assertEqual(self.decision("nim").action, CostDecisionAction.BLOCK)

    def test_G6_paid_providers_are_blocked_whatever_is_in_the_environment(self):
        flags = {**ATTEST, "DOOM_ATTEST_OPENAI_FREE": "1", "OPENAI_API_KEY": "sk-x", "GOOGLE_API_KEY": "x",
                 "GEMINI_API_KEY": "x", "BEDROCK_ENABLED": "true"}
        with patch.dict(os.environ, flags):
            for name in ("openai", "gemini", "bedrock"):
                self.assertEqual(authorize_llm_provider(self.router.providers[name], capability="general").action,
                                 CostDecisionAction.BLOCK, name)

    def test_G7_local_ollama_stays_allowed(self):
        self.assertEqual(authorize_llm_provider(self.router.providers["ollama"], capability="general").action,
                         CostDecisionAction.ALLOW)

    def test_G8_the_default_registry_itself_is_unchanged(self):
        from core.cost_guard.registry import DEFAULT_REGISTRY, build_default_registry
        from core.cost_guard.types import CostClass
        for name in ("nim", "groq"):
            self.assertEqual(DEFAULT_REGISTRY[("LLM".lower(), name)].cost_class if ("LLM".lower(), name) in DEFAULT_REGISTRY
                             else CostClass.UNKNOWN, CostClass.UNKNOWN)
        for key, att in build_default_registry().items():
            if key[1] in ("nim", "groq", "openai", "gemini", "bedrock"):
                self.assertNotEqual(att.cost_class, CostClass.FREE_TIER)
                self.assertFalse(att.verified_free_tier)


class FakeProvider:
    """A provider double with the interface ModelRouter uses (no network)."""

    def __init__(self, name, model, tier, available=True, fail=None, base_url=""):
        self.name, self._model, self.cost_tier = name, model, tier
        self.available, self.fail = available, fail
        self.base_url = base_url
        self.calls = 0
        self.capabilities = []
        self.deployment_mode = "LOCAL" if tier == "LOCAL" else "HOSTED_CLOUD"
        self.billing_possible = False

    @property
    def model(self):
        return self._model

    def is_enabled(self):
        return True

    def is_configured(self):
        return True

    def is_available(self):
        return self.available

    def is_healthy(self):
        return self.available

    def _generate(self, prompt, system_prompt="", tools=None, temperature=0.7, **kw):
        self.calls += 1
        if self.fail:
            raise self.fail
        from models.base_provider import LLMResponse
        return LLMResponse(f"answer from {self.name}", [], f"{self.name}/{self._model}")

    def generate(self, prompt, system_prompt="", tools=None, temperature=0.7, **kw):
        return self._generate(prompt, system_prompt, tools, temperature, **kw)

    def get_metadata(self):
        return {}


class RouterBase(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {**CLEAN, **ATTEST})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.router = ModelRouter()
        self.nim = FakeProvider("nim", NIM_MODEL, "FREE_TIER", base_url="https://integrate.api.nvidia.com/v1")
        self.groq = FakeProvider("groq", GROQ_MODEL, "FREE_TIER")
        self.ollama = FakeProvider("ollama", "llama3", "LOCAL", base_url="http://localhost:11434")
        self.router.providers.update({"nim": self.nim, "groq": self.groq, "ollama": self.ollama})

    def served(self, **kw):
        return self.router.generate("hello", **kw).text


class TestRouterPriority(RouterBase):

    def test_P1_all_eligible_and_healthy_nvidia_serves_first(self):
        self.assertEqual(self.router._get_routable_providers("general"), ["nim", "groq", "ollama"])
        self.assertEqual(self.served(), "answer from nim")
        self.assertEqual((self.nim.calls, self.groq.calls, self.ollama.calls), (1, 0, 0))

    def test_P2_nvidia_unavailable_falls_to_groq(self):
        self.nim.available = False
        self.assertEqual(self.served(), "answer from groq")

    def test_P3_nvidia_failing_at_call_time_falls_to_groq(self):
        self.nim.fail = RuntimeError("503")
        self.assertEqual(self.served(), "answer from groq")
        self.assertEqual(self.nim.calls, 1)

    def test_P4_groq_rate_limited_falls_to_ollama(self):
        self.nim.available = False
        self.groq.fail = ProviderRateLimitError("429")
        self.assertEqual(self.served(), "answer from ollama")

    def test_P5_all_remote_providers_down_uses_ollama(self):
        self.nim.available = self.groq.available = False
        self.assertEqual(self.served(), "answer from ollama")

    def test_P6_without_the_owner_attestation_only_ollama_is_used(self):
        with patch.dict(os.environ, {"DOOM_ATTEST_NVIDIA_FREE_ACCESS": "", "DOOM_ATTEST_GROQ_FREE_PLAN": ""}):
            self.assertEqual(self.router._get_routable_providers("general"), ["ollama"])
            self.assertEqual(self.served(), "answer from ollama")
        self.assertEqual((self.nim.calls, self.groq.calls), (0, 0), "an unattested remote provider is never even called")

    def test_P7_only_groq_attested_gives_groq_then_ollama(self):
        with patch.dict(os.environ, {"DOOM_ATTEST_NVIDIA_FREE_ACCESS": ""}):
            self.assertEqual(self.router._get_routable_providers("general"), ["groq", "ollama"])

    def test_P8_a_deprecated_groq_model_is_skipped(self):
        self.groq._model = "llama-3.3-70b-versatile"
        with patch.dict(os.environ, {"GROQ_MODEL": "llama-3.3-70b-versatile"}):
            self.assertNotIn("groq", self.router._get_routable_providers("general"))

    def test_P9_paid_and_unknown_providers_can_never_be_selected(self):
        paid = {n: FakeProvider(n, "m", "PAID") for n in ("openai", "gemini", "bedrock")}
        self.router.providers.update(paid)
        self.nim.available = self.groq.available = self.ollama.available = False
        for task in ("general", "coding", "reasoning", "multi_step", "fast_conversation", "vision", "web_research"):
            self.assertFalse(set(self.router._get_routable_providers(task)) & set(paid), task)
        out = self.router.generate("hello")
        self.assertNotIn("answer from", out.text)
        self.assertTrue(all(p.calls == 0 for p in paid.values()))

    def test_P10_a_paid_provider_override_is_ignored(self):
        paid = FakeProvider("gemini", "m", "PAID")
        self.router.providers["gemini"] = paid
        self.assertEqual(self.served(provider_override="gemini"), "answer from nim")
        self.assertEqual(paid.calls, 0)

    def test_P11_tasks_needing_capabilities_no_eligible_provider_has_fail_closed(self):
        for task in ("vision", "web_research"):
            self.assertEqual(self.router._get_routable_providers(task), [])
            self.assertEqual(self.router.route(task).name, "fallback")

    def test_P12_private_work_stays_local(self):
        for task in ("offline", "bounded_draft"):
            self.assertEqual(self.router._get_routable_providers(task), ["ollama"])

    def test_P13_tools_are_only_sent_to_providers_that_can_call_tools(self):
        out = self.router.generate("hello", tools=[{"type": "function"}])
        self.assertEqual(out.text, "answer from nim")
        self.nim.available = self.groq.available = False
        out = self.router.generate("hello", tools=[{"type": "function"}])          # ollama cannot call tools
        self.assertNotIn("answer from", out.text)
        self.assertEqual(self.ollama.calls, 0)

    def test_P14_every_task_priority_list_contains_only_approved_providers(self):
        approved = set(pp.ROUTING_ORDER)
        for task, order in self.router.capability_priorities.items():
            self.assertTrue(set(order) <= approved, (task, order))
        for task in ("general", "coding", "reasoning", "multi_step", "fast_conversation"):
            self.assertEqual(self.router.capability_priorities[task], ["nim", "groq", "ollama"])

    def test_P15_cost_tier_no_longer_reorders_the_owner_priority(self):
        # LOCAL (tier 0) used to sort ahead of FREE_TIER (tier 1), putting Ollama first despite the owner's priority.
        self.assertEqual(self.router._get_routable_providers("coding")[0], "nim")

    def test_P16_ollama_can_serve_general_chat_without_tool_calling(self):
        self.nim.available = self.groq.available = False
        self.assertEqual(self.router.route("general").name, "ollama")


class TestRealRouterDefaults(unittest.TestCase):
    """The real provider objects with the default environment: nothing remote is eligible, Ollama serves."""

    def setUp(self):
        self.env = patch.dict(os.environ, CLEAN)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.router = ModelRouter()

    def test_R1_by_default_remote_providers_are_not_routable(self):
        self.assertEqual(self.router._get_routable_providers("general"), ["ollama"] if self.router.providers["ollama"].is_available() else [])

    def test_R2_the_matrix_lists_only_the_approved_providers_in_order(self):
        rows = self.router.get_intelligence_matrix()
        self.assertEqual([r["key"] for r in rows], ["nim", "groq", "ollama"])
        self.assertEqual([r["priority"] for r in rows], [1, 2, 3])
        blob = str(rows).lower()
        for banned in ("bedrock", "claude", "gemini", "gpt-4o", "aws", "llama 3.3"):
            self.assertNotIn(banned, blob, banned)
        self.assertNotIn("openai'", blob.replace("openai/gpt-oss", ""))

    def test_R3_the_matrix_shows_why_a_remote_provider_is_not_eligible(self):
        rows = {r["key"]: r for r in self.router.get_intelligence_matrix()}
        self.assertEqual(rows["nim"]["eligibility"], "UNKNOWN_COST")
        self.assertIn("OWNER_ATTESTATION_MISSING", rows["nim"]["reasons"])
        self.assertEqual(rows["nim"]["status"], "NOT_ELIGIBLE")
        self.assertEqual(rows["ollama"]["eligibility"], "LOCAL_FREE")

    def test_R4_the_matrix_carries_the_real_configured_models_not_labels(self):
        rows = {r["key"]: r for r in self.router.get_intelligence_matrix()}
        self.assertEqual(rows["nim"]["model"], NIM_MODEL)
        self.assertEqual(rows["groq"]["model"], GROQ_MODEL)

    def test_R5_no_secret_appears_in_any_routing_metadata(self):
        blob = str(self.router.get_intelligence_matrix()) + str(pp.describe_routing(self.router))
        for secret in ("nvapi-test-not-real", "gsk_test_not_real"):
            self.assertNotIn(secret, blob)


class RouteBase(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, CLEAN)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.row = {"owner_id": OWNER, "session_id_hash": ask_session.hash_session_token(RAW), "csrf_token": CSRF,
                    "expires_at": time.time() + 3600, "revoked_at": None}
        self.p = patch.object(ask_session.proactive_store, "get_ask_session",
                              side_effect=lambda h: self.row if h == ask_session.hash_session_token(RAW) else None)
        self.p.start()
        self.addCleanup(self.p.stop)
        self.client = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.client.cookies.set(ask_session.COOKIE_NAME, RAW)


class TestDashboardPanel(RouteBase):

    def test_D1_models_endpoint_lists_only_approved_providers_plus_auto(self):
        body = self.client.get("/api/agent/models", headers={"Origin": DASH_ORIGIN}).json()
        ids = [m["id"] for m in body["models"]]
        self.assertEqual(ids, ["nim", "groq", "ollama", "auto"])
        self.assertEqual(body["policy"]["order"], ["nim", "groq", "ollama"])
        self.assertEqual(sorted(body["policy"]["paid_providers_excluded"]), ["bedrock", "gemini", "openai"])
        raw = str(body).lower()
        for banned in ("bedrock_claude", "claude", "amazon", "aws bedrock"):
            self.assertNotIn(banned, raw, banned)
        self.assertEqual({m["id"] for m in body["models"]} & {"openai", "gemini", "bedrock"}, set())

    def test_D2_the_panel_reports_real_state_not_decoration(self):
        models = {m["id"]: m for m in self.client.get("/api/agent/models", headers={"Origin": DASH_ORIGIN}).json()["models"]}
        self.assertFalse(models["nim"]["routable"])
        self.assertIn("OWNER_ATTESTATION_MISSING", models["nim"]["reasons"])
        self.assertEqual(models["nim"]["model"], NIM_MODEL)
        self.assertEqual(models["ollama"]["eligibility"], "LOCAL_FREE")
        self.assertEqual(models["auto"]["active_provider"], "ollama" if models["ollama"]["routable"] else "fallback")

    def test_D3_attestation_makes_the_providers_routable_in_the_panel(self):
        with patch.dict(os.environ, ATTEST), patch("core.model_router.model_router.providers",
                                                    {**dash.model_router.providers, "nim": FakeProvider(
                                                        "nim", NIM_MODEL, "FREE_TIER", base_url="https://integrate.api.nvidia.com/v1"),
                                                     "groq": FakeProvider("groq", GROQ_MODEL, "FREE_TIER")}):
            models = {m["id"]: m for m in self.client.get("/api/agent/models", headers={"Origin": DASH_ORIGIN}).json()["models"]}
        self.assertTrue(models["nim"]["routable"])
        self.assertEqual(models["auto"]["active_provider"], "nim")

    def test_D4_system_intelligence_endpoint_agrees(self):
        body = self.client.get("/api/system/intelligence", headers={"Origin": DASH_ORIGIN}).json()
        self.assertEqual([p["key"] for p in body["providers"]], ["nim", "groq", "ollama"])

    def test_D5_selecting_a_paid_provider_in_chat_falls_back_to_the_policy_router(self):
        called = {}
        def fake_generate(**kw):
            called.update(kw)
            return types.SimpleNamespace(text="ok", model="ollama/llama3")
        with patch.object(dash.model_router, "generate", side_effect=fake_generate):
            r = self.client.post("/api/agent/chat", headers={"Origin": DASH_ORIGIN, "X-DOOM-CSRF": CSRF},
                                 json={"prompt": "hi", "model": "bedrock_claude", "mode": "pair_programmer"})
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(called.get("provider_override"))
        self.assertEqual(r.json()["served_by"], "ollama/llama3")

    def test_D6_selecting_an_approved_provider_is_passed_through(self):
        called = {}
        with patch.object(dash.model_router, "generate",
                          side_effect=lambda **kw: called.update(kw) or types.SimpleNamespace(text="ok", model="groq/x")):
            self.client.post("/api/agent/chat", headers={"Origin": DASH_ORIGIN, "X-DOOM-CSRF": CSRF},
                             json={"prompt": "hi", "model": "groq", "mode": "pair_programmer"})
        self.assertEqual(called["provider_override"], "groq")

    def test_D7_the_html_and_js_contain_no_paid_provider_cards(self):
        html = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "dashboard" / "static" / "js" / "app.js").read_text(encoding="utf-8")
        for blob in (html, js):
            for banned in ("bedrock_claude", "Claude Sonnet", "AWS Bedrock", "Gemini 2.0", "data-model=\"gemini\"",
                           "data-model=\"groq\"", "LLaMA 3.3", "bedrock_nova"):
                self.assertNotIn(banned, blob, banned)

    def test_D8_the_default_selected_model_is_auto_and_the_panel_is_data_driven(self):
        js = (ROOT / "dashboard" / "static" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn('let activeAgentModel    = "auto";', js)
        self.assertNotIn('let activeAgentModel    = "groq";', js)
        self.assertIn("/api/agent/models", js)
        self.assertNotIn(".agent-model-option", js)
        self.assertIn("is-ineligible", js)

    def test_D9_metadata_never_contains_keys_or_accounts(self):
        raw = self.client.get("/api/agent/models", headers={"Origin": DASH_ORIGIN}).text
        for needle in ("nvapi-test-not-real", "gsk_test_not_real", "Bearer", "api_key"):
            self.assertNotIn(needle, raw)

    def test_D10_the_ide_models_endpoint_uses_the_same_policy(self):
        src = (ROOT / "ide" / "server.py").read_text(encoding="utf-8")
        self.assertIn("get_intelligence_matrix()", src)


class TestRoutingStaticGuards(unittest.TestCase):

    def test_S1_no_automatic_routing_list_names_a_paid_provider(self):
        src = (ROOT / "core" / "model_router.py").read_text(encoding="utf-8")
        block = src[src.index("self.capability_priorities = {"):src.index("# Initialize provider capabilities")]
        for banned in ("openai", "gemini", "bedrock"):
            self.assertNotIn(banned, block)

    def test_S2_the_v8_responder_stays_local_only(self):
        src = (ROOT / "orchestration" / "conversation" / "respond.py").read_text(encoding="utf-8")
        self.assertIn('if name != "ollama":', src)
        self.assertIn("CostClass.LOCAL_FREE", src)

    def test_S3_the_policy_module_is_inert(self):
        src = (ROOT / "core" / "v14" / "provider_policy.py").read_text(encoding="utf-8")
        code = re.sub(r'""".*?"""', "", src, flags=re.S)
        for banned in ("import requests", "urllib", "socket", "subprocess", "eval(", "exec(", "open("):
            self.assertNotIn(banned, code, banned)
        for bad in re.findall(r'(?:gsk_|nvapi-|sk-)[A-Za-z0-9]{8,}', src):
            self.fail(bad)


if __name__ == "__main__":
    unittest.main()
