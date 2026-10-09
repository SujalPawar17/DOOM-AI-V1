#!/usr/bin/env python
"""V14.13 -- Operational Reliability: dashboard model-indicator consistency.

Audit found: GET /api/agent/models (drives the Home telemetry "MODEL" chip and Chat's "Routed Model"
sidebar -- app.js's own comment confirms both read this single endpoint, no second fetch) derived its
"active" provider from core/model_router.py's get_intelligence_matrix()'s STATIC is_enabled_for_routing
flag (a health-check-based eligibility snapshot) -- while GET /api/system/intelligence (drives the
System tab) derived its active_model from model_router.route("general") -- the REAL selection logic,
which additionally consults the provider circuit breaker and a live Cost Guard runtime authorization
that the static matrix never checks. These two computations can genuinely disagree (e.g. a provider's
circuit breaker is open, or Cost Guard currently blocks it at request time, while the health-check-
based matrix still reports it "routable") -- in that case Home/Chat and System would show the owner
DIFFERENT answers to "what model is actually active right now," a truthful-state-reporting defect.

Fix: GET /api/agent/models now also calls model_router.route("general") -- the SAME real selection
call /api/system/intelligence already makes -- instead of re-deriving "active" from the matrix alone.
No change to ModelRouter, the circuit breaker, Cost Guard, or the owner's pending Groq/NVIDIA
provider-priority work (core/model_router.py and core/v14/provider_policy.py are not touched at all).
"""
import os
import sys
import time
import types
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ["PROACTIVE_V8_ENABLED"] = "true"

from fastapi.testclient import TestClient  # noqa: E402
import dashboard.ask_session as ask_session  # noqa: E402
import dashboard.server as dash  # noqa: E402

OWNER = "v1413_test_owner"
RAW = "v1413-router-consistency-session"
ORIGIN = {"Origin": "http://localhost:8000"}


def _matrix_entry(key, routable=True, available=True):
    return {
        "key": key, "name": key.upper(), "model": f"{key}/some-model", "role": "test role",
        "priority": 1, "kind": "REMOTE", "eligibility": "FREE_ELIGIBLE", "reasons": (),
        "cost_tier": "FREE", "status": "READY" if available else "UNAVAILABLE",
        "is_enabled": True, "is_available": available, "is_enabled_for_routing": routable,
    }


class ModelIndicatorConsistencyBase(unittest.TestCase):
    def setUp(self):
        row = {"owner_id": OWNER, "session_id_hash": ask_session.hash_session_token(RAW),
               "csrf_token": "v1413-csrf", "expires_at": time.time() + 3600, "revoked_at": None}
        self._patch = patch.object(ask_session.proactive_store, "get_ask_session",
                                   side_effect=lambda h: row if h == ask_session.hash_session_token(RAW) else None)
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self.client = TestClient(dash.app, base_url="http://localhost:8000")
        self.client.cookies.set(ask_session.COOKIE_NAME, RAW)


class TestDivergenceScenarioReproduced(ModelIndicatorConsistencyBase):
    """The real-world scenario the audit found reachable: the static matrix still reports "groq" as
    routable (health check passing), but the real route() selection picked "nim" instead (e.g. groq's
    circuit breaker is open, or Cost Guard currently blocks it at request time -- neither of which the
    static matrix consults)."""

    def test_1_system_intelligence_reflects_the_real_route_selection(self):
        matrix = [_matrix_entry("groq", routable=True), _matrix_entry("nim", routable=True)]
        with patch.object(dash.model_router, "get_intelligence_matrix", return_value=matrix), \
                patch.object(dash.model_router, "route", return_value=types.SimpleNamespace(name="nim")):
            resp = self.client.get("/api/system/intelligence", headers=ORIGIN)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["active_model"], "nim")

    def test_2_agent_models_agrees_with_system_intelligence_on_the_same_underlying_state(self):
        matrix = [_matrix_entry("groq", routable=True), _matrix_entry("nim", routable=True)]
        with patch.object(dash.model_router, "get_intelligence_matrix", return_value=matrix), \
                patch.object(dash.model_router, "route", return_value=types.SimpleNamespace(name="nim")):
            system_resp = self.client.get("/api/system/intelligence", headers=ORIGIN).json()
            agent_resp = self.client.get("/api/agent/models", headers=ORIGIN).json()
        auto_entry = next(m for m in agent_resp["models"] if m["id"] == "auto")
        self.assertEqual(
            auto_entry["active_provider"], system_resp["active_model"],
            "Home/Chat's active-model indicator must agree with System's -- they must derive from "
            "the same real selection logic (model_router.route()), not two independently computed answers.",
        )
        self.assertEqual(auto_entry["active_provider"], "nim")

    def test_3_the_models_fetch_calls_route_general_not_just_the_matrix(self):
        # Pins the mechanism, not just the outcome -- route() must actually be called by this route.
        matrix = [_matrix_entry("groq", routable=True)]
        with patch.object(dash.model_router, "get_intelligence_matrix", return_value=matrix), \
                patch.object(dash.model_router, "route",
                            return_value=types.SimpleNamespace(name="groq")) as mock_route:
            self.client.get("/api/agent/models", headers=ORIGIN)
        mock_route.assert_called_once()


class TestNoRoutableProviderStillReportsLocalFallbackHonestly(ModelIndicatorConsistencyBase):
    def test_4_zero_routable_providers_still_shows_local_fallback_not_a_fabricated_active_model(self):
        matrix = [_matrix_entry("groq", routable=False, available=False),
                 _matrix_entry("nim", routable=False, available=False)]
        with patch.object(dash.model_router, "get_intelligence_matrix", return_value=matrix), \
                patch.object(dash.model_router, "route", return_value=types.SimpleNamespace(name="fallback")):
            agent_resp = self.client.get("/api/agent/models", headers=ORIGIN).json()
            system_resp = self.client.get("/api/system/intelligence", headers=ORIGIN).json()
        auto_entry = next(m for m in agent_resp["models"] if m["id"] == "auto")
        self.assertEqual(auto_entry["status"], "LOCAL_FALLBACK")
        self.assertEqual(auto_entry["active_provider"], "fallback")
        self.assertEqual(system_resp["active_model"], "fallback")
        # Still never fabricates a real model name when nothing is actually routable.
        self.assertEqual(auto_entry["model"], "")


class TestAgreementWhenBothPathsConcur(ModelIndicatorConsistencyBase):
    def test_5_normal_case_both_endpoints_already_agree(self):
        # The common case (no circuit breaker open, no runtime Cost Guard block): both computations
        # should already agree, and must continue to after the fix.
        matrix = [_matrix_entry("groq", routable=True), _matrix_entry("nim", routable=True)]
        with patch.object(dash.model_router, "get_intelligence_matrix", return_value=matrix), \
                patch.object(dash.model_router, "route", return_value=types.SimpleNamespace(name="groq")):
            agent_resp = self.client.get("/api/agent/models", headers=ORIGIN).json()
            system_resp = self.client.get("/api/system/intelligence", headers=ORIGIN).json()
        auto_entry = next(m for m in agent_resp["models"] if m["id"] == "auto")
        self.assertEqual(auto_entry["active_provider"], system_resp["active_model"])
        self.assertEqual(auto_entry["model"], "groq/some-model")


class TestAuthAndNoSideEffects(ModelIndicatorConsistencyBase):
    def test_6_anonymous_request_still_rejected(self):
        anon = TestClient(dash.app, base_url="http://localhost:8000")
        resp = anon.get("/api/agent/models", headers=ORIGIN)
        self.assertNotEqual(resp.status_code, 200)

    def test_7_no_generation_execution_or_approval_side_effects(self):
        import orchestration.authorization as auth_mod
        import orchestration.executor as exec_mod
        matrix = [_matrix_entry("groq", routable=True)]
        with patch.object(dash.model_router, "get_intelligence_matrix", return_value=matrix), \
                patch.object(dash.model_router, "route", return_value=types.SimpleNamespace(name="groq")), \
                patch.object(dash.model_router, "generate", side_effect=AssertionError("must not generate")), \
                patch.object(auth_mod, "stash_pending_plan", side_effect=AssertionError("must not be called")), \
                patch.object(exec_mod, "execute_plan", side_effect=AssertionError("must not be called")):
            resp = self.client.get("/api/agent/models", headers=ORIGIN)
        self.assertEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()
