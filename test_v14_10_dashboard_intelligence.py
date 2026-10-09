#!/usr/bin/env python
"""V14.10 -- Dashboard Intelligence & Experience.

The dashboard has no JS test harness (no package.json/build step, no Node/browser test runner --
verified during the Phase 1 audit): all existing dashboard tests are backend API-level via FastAPI's
TestClient. This file follows the same pattern for the one real backend change
(GET /api/work_context gaining `reliable_project`), and verifies the frontend changes the same way
test_v813_bounded_safe_context.py verifies architectural invariants elsewhere in this repo: by
asserting on the actual served source text, not by rendering it. These are explicitly structural
checks (DOM anchors, idle/error strings, no secret-shaped content, no duplicated truth source) --
not a claim of pixel-rendered visual verification, which this file cannot and does not perform.
"""
import os
import re
import sys
import time
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ["PROACTIVE_V8_ENABLED"] = "true"

from core.v14 import work_context as wc  # noqa: E402

INDEX_HTML = os.path.join(PROJECT_ROOT, "dashboard", "static", "index.html")
APP_JS = os.path.join(PROJECT_ROOT, "dashboard", "static", "js", "app.js")
STYLE_CSS = os.path.join(PROJECT_ROOT, "dashboard", "static", "css", "style.css")


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


# -- 1. Canonical Work Context is rendered correctly (backend: the new reliable_project field) -------
class TestDashboardApiBase(unittest.TestCase):
    OWNER = "test_owner_v1410"
    RAW = "v1410-raw-session-token"

    def setUp(self):
        from fastapi.testclient import TestClient
        import dashboard.ask_session as ask_session
        import dashboard.server as dash
        self.ask_session = ask_session
        self.dash = dash
        row = {"owner_id": self.OWNER, "session_id_hash": ask_session.hash_session_token(self.RAW),
               "csrf_token": "v1410-csrf", "expires_at": time.time() + 3600, "revoked_at": None}
        self._patch = patch.object(ask_session.proactive_store, "get_ask_session",
                                   side_effect=lambda h: row if h == ask_session.hash_session_token(self.RAW) else None)
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self.client = TestClient(dash.app, base_url="http://localhost:8000")
        self.client.cookies.set(ask_session.COOKIE_NAME, self.RAW)
        self.store = wc.WorkContextStore()
        wc.use_work_context_store_for_tests(self.store)
        self.addCleanup(lambda: wc.use_work_context_store_for_tests(None))

    def _get(self):
        with patch("core.v14.work_context.refresh_from_ide"):
            return self.client.get("/api/work_context", headers={"Origin": "http://localhost:8000"})


class TestReliableProjectInDashboardResponse(TestDashboardApiBase):
    def test_1_reliable_ide_sourced_project_is_surfaced(self):
        self.store.update_field("workspace", "DOOM", wc.Evidence.IDE, confidence=0.8)
        self.store.update_field("project", "DOOM", wc.Evidence.IDE, confidence=0.7)
        resp = self._get()
        self.assertEqual(resp.status_code, 200)
        body = resp.json()["work_context"]
        self.assertEqual(body["reliable_project"], "DOOM")
        # The raw, unfiltered field is still present too (existing contract, unchanged).
        self.assertEqual(body["project"]["value"], "DOOM")
        self.assertEqual(body["project"]["source"], "IDE")

    def test_2_unreliable_inference_sourced_project_is_not_surfaced(self):
        self.store.update_field("project", "GuessedProject", wc.Evidence.INFERENCE, confidence=0.3)
        resp = self._get()
        body = resp.json()["work_context"]
        self.assertIsNone(body["reliable_project"])
        # The raw field is untouched (same existing contract) -- only the new key is filtered.
        self.assertEqual(body["project"]["value"], "GuessedProject")

    def test_3_no_project_at_all_is_null_not_fabricated(self):
        resp = self._get()
        body = resp.json()["work_context"]
        self.assertIsNone(body["reliable_project"])
        self.assertIsNone(body["project"]["value"])


# -- 2/3. Stale IDE/Git evidence clears; USER-sourced context survives (already covered by
#         test_v14_9_3 -- this re-verifies specifically THROUGH the dashboard route, since that's the
#         new consumer this phase adds). ------------------------------------------------------------
class TestDashboardReflectsStalenessAndPrecedence(TestDashboardApiBase):
    def test_4_dashboard_reflects_ide_closing(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM", "current_file": "a.py"}):
            wc.refresh_from_ide(self.store)
        self.assertEqual(self._get().json()["work_context"]["reliable_project"], "DOOM")
        with patch("core.v14.work_context_ide.collect_ide_evidence", return_value={}):
            resp = self.client.get("/api/work_context", headers={"Origin": "http://localhost:8000"})
        self.assertIsNone(resp.json()["work_context"]["reliable_project"])
        self.assertIsNone(resp.json()["work_context"]["workspace"]["value"])

    def test_5_dashboard_reflects_user_project_surviving_ide_loss(self):
        self.store.set_user_project("Alpha Initiative")
        with patch("core.v14.work_context_ide.collect_ide_evidence", return_value={}):
            resp = self.client.get("/api/work_context", headers={"Origin": "http://localhost:8000"})
        body = resp.json()["work_context"]
        self.assertEqual(body["reliable_project"], "Alpha Initiative")
        self.assertEqual(body["project"]["source"], "USER")


# -- 4/5. Recent Activity is never Current Work; unknown state never fabricates ----------------------
class TestCurrentWorkNeverConflatesWithRecentOrChat(unittest.TestCase):
    def test_6_home_recent_activity_is_populated_from_executed_commands_only_not_work_context(self):
        js = _read(APP_JS)
        # addHomeActivity is only ever called from the command-execution patch path, never from
        # loadWorkContext -- Current Work and Recent Activity stay two independent code paths.
        load_wc_start = js.index("async function loadWorkContext")
        load_wc_end = js.index("\n    }", load_wc_start)
        load_wc_body = js[load_wc_start:load_wc_end]
        self.assertNotIn("addHomeActivity", load_wc_body)
        self.assertNotIn("home-recent-activity", load_wc_body)

    def test_7_recent_activity_no_longer_has_a_permanent_fake_seed_row(self):
        html = _read(INDEX_HTML)
        self.assertNotIn("System initialized and connected", html)
        self.assertIn("home-activity-empty", html)

    def test_8_idle_state_text_never_claims_a_project(self):
        html = _read(INDEX_HTML)
        # The static idle copy must not itself name a project/task -- only JS-populated text may.
        idx = html.index('id="home-current-work"')
        snippet = html[idx:idx + 600]
        self.assertIn("Checking", snippet)
        self.assertNotIn("DOOM", snippet.split("Checking")[0])


# -- 6. Active model matches the actual, existing source of truth (no second truth store) ------------
class TestActiveModelReusesExistingSourceOfTruth(unittest.TestCase):
    def test_9_model_chip_is_populated_inside_the_existing_render_routed_models_function(self):
        js = _read(APP_JS)
        fn_start = js.index("function renderRoutedModels(data)")
        fn_end = js.index("\n    async function loadRoutedModels", fn_start)
        body = js[fn_start:fn_end]
        self.assertIn('document.getElementById("tm-model-val")', body)
        # Reuses the SAME already-computed `order`/"auto" entry -- no second fetch, no new endpoint.
        self.assertIn('order.find(m => m.id === "auto")', body)
        self.assertNotIn("fetch(", body)

    def test_10_no_new_model_endpoint_or_hardcoded_model_name_was_introduced(self):
        js = _read(APP_JS)
        # Only the two pre-existing endpoints this project already uses for model truth.
        self.assertNotIn('fetch("/api/model', js.replace('fetch("/api/models"', ""))
        for fake in ("llama3-hardcoded", "gpt-4", "claude-3"):
            self.assertNotIn(fake, js)


# -- 7. Loading and error states behave correctly (structural: the states exist and are distinct) ----
class TestLoadingAndErrorStatesExist(unittest.TestCase):
    def test_11_current_work_card_has_loading_idle_active_and_error_states(self):
        js = _read(APP_JS)
        fn_start = js.index("async function loadWorkContext")
        fn_end = js.index("\n    }", js.index("catch (e) {", fn_start))
        body = js[fn_start:fn_end]
        self.assertIn('"active"', body)
        self.assertIn('"idle"', body)
        self.assertIn('"error"', body)
        html = _read(INDEX_HTML)
        self.assertIn('data-state="loading"', html)

    def test_12_model_chip_has_an_explicit_unavailable_state_on_fetch_failure(self):
        js = _read(APP_JS)
        catch_start = js.index("async function loadRoutedModels")
        catch_end = js.index("\n    }", js.index("catch (e) {", catch_start))
        body = js[catch_start:catch_end]
        self.assertIn("UNAVAILABLE", body)

    def test_13_connection_indicator_is_no_longer_a_hardcoded_always_online_dead_affordance(self):
        js = _read(APP_JS)
        onopen_start = js.index("ws.onopen = () => {")
        onopen_end = js.index("};", onopen_start)
        onclose_start = js.index("ws.onclose = () => {")
        onclose_end = js.index("};", onclose_start)
        self.assertIn("ws-status-dot", js[onopen_start:onopen_end])
        self.assertIn("ws-status-dot", js[onclose_start:onclose_end])
        self.assertIn("disconnected", js[onclose_start:onclose_end])


# -- 8. Voice controls continue to work (regression guard: the diff must not remove these anchors) ---
class TestVoiceControlsUntouched(unittest.TestCase):
    def test_14_voice_and_mic_dom_anchors_still_present(self):
        html = _read(INDEX_HTML)
        for anchor in ("btn-mic-toggle", "btn-voice-toggle", 'id="btn-mic"',
                      'id="tm-voice-val"', 'id="tm-listen-val"'):
            self.assertIn(anchor, html)

    def test_15_voice_js_wiring_still_present(self):
        js = _read(APP_JS)
        for anchor in ('getElementById("btn-mic")', 'getElementById("btn-mic-toggle")',
                      'getElementById("btn-voice-toggle")'):
            self.assertIn(anchor, js)


# -- 9. No secret or authorization information is exposed ---------------------------------------------
class TestNoSecretExposure(TestDashboardApiBase):
    def test_16_work_context_response_carries_no_secret_shaped_keys(self):
        self.store.set_user_project("DOOM")
        resp = self._get()
        raw = resp.text.lower()
        for forbidden in ("csrf", "session_id_hash", "password", "secret", "token", "authorization"):
            self.assertNotIn(forbidden, raw)

    def test_17_new_frontend_code_contains_no_hardcoded_secret_or_token_strings(self):
        js = _read(APP_JS)
        wc_start = js.index("async function loadWorkContext")
        wc_end = js.index("\n    }", js.index("catch (e) {", wc_start))
        snippet = js[wc_start:wc_end]
        for forbidden in ("csrf", "password", "secret", "Authorization", "Bearer "):
            self.assertNotIn(forbidden, snippet)


# -- 10. Existing API contracts remain compatible ------------------------------------------------------
class TestExistingContractsUnchanged(TestDashboardApiBase):
    def test_18_all_original_work_context_fields_still_present(self):
        resp = self._get()
        body = resp.json()["work_context"]
        for name in wc.WorkContext.FIELDS:
            self.assertIn(name, body)
        self.assertIn("recent", body)
        self.assertIn("last_updated", body)
        self.assertTrue(body["ok"] if "ok" in body else True)  # ok lives one level up; shape unchanged

    def test_19_response_envelope_shape_is_unchanged(self):
        resp = self._get()
        data = resp.json()
        self.assertIn("ok", data)
        self.assertIn("work_context", data)
        self.assertEqual(set(data.keys()), {"ok", "work_context"})

    def test_20_anonymous_request_still_rejected(self):
        from fastapi.testclient import TestClient
        anon = TestClient(self.dash.app, base_url="http://localhost:8000")
        resp = anon.get("/api/work_context", headers={"Origin": "http://localhost:8000"})
        self.assertNotEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()
