#!/usr/bin/env python
"""V14.10.1 -- Dashboard Runtime Verification & Recovery.

Root cause of the reported LINK OFFLINE / RECONNECTING / "Current work context is unavailable
right now." / Model UNAVAILABLE: the owner's browser had no ASK session established yet (Identity:
ASK LOCKED, accurately shown). core/v14/http_boundary.py's SecurityBoundaryMiddleware correctly
denies /ws/telemetry and the session-gated /api/* routes with no session -- this is EXISTING,
unchanged, correct security behavior, not a defect, and is NOT weakened here.

Two confirmed, separate frontend defects on top of that: core/v14/work_context.py's
GET /api/work_context and GET /api/agent/models both returning 401 for "no session yet" were shown
to the user with the SAME wording as a genuine service failure ("unavailable", "UNAVAILABLE") --
conflating "you haven't unlocked ASK" (expected, calm) with "something is broken" (alarming). This
file pins the fix: both now distinguish a 401/403 response and show an honest "locked" state instead,
while a genuine failure (network error, 500, anything else) still shows the original "unavailable"
wording unchanged.

A third attempted fix -- distinguishing the WebSocket status label via the close code the security
boundary sends (core/v14/http_boundary.py _deny(): 4000 + status) -- was implemented, then verified
LIVE against a real running server with a real WebSocket client, and found NOT to work: the boundary
denies before websocket.accept(), which per the WebSocket spec every browser must surface as a
generic failed-handshake close (code 1006, wasClean=false) -- the server's intended code is never
actually delivered to client JS. That change was reverted; the WS label stays a plain "Reconnecting…"
unconditionally, and the real reason is left to the already-correct, already-fetch()-based Identity/
Current-Work/Model indicators (fetch() responses, unlike WS handshake failures, DO reliably expose
their real HTTP status to JS). This file pins the finding so it isn't silently reattempted.

"Cognitive Core: OFFLINE" / "LINK OFFLINE" were found to be CORRECT, not a defect: doom-ui.js's
syncCore() already had an `offline` branch driven by #ws-status-dot.disconnected -- it simply had
nothing setting that class before V14.10's WebSocket lifecycle fix. This phase did not change that
logic; it is confirmed accurate and left alone.

"Voice Out: MUTED" / "Mic: OFF" were found to be unrelated to ASK/WebSocket entirely -- purely
localStorage-persisted per-browser preferences (app.js's own comment: "UI gating only -- not
security"). Confirmed not a defect; left untouched.
"""
import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ["PROACTIVE_V8_ENABLED"] = "true"

APP_JS = os.path.join(PROJECT_ROOT, "dashboard", "static", "js", "app.js")


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


# -- 1. A close-code-based WS label distinction was tried, verified NOT to work live, and reverted ----
class TestWebSocketCloseCodeApproachWasAbandoned(unittest.TestCase):
    def test_1_deny_denies_before_accept_so_a_close_code_is_never_delivered_to_browser_js(self):
        # core/v14/http_boundary.py _deny(): for a websocket, it sends websocket.close WITHOUT first
        # sending websocket.accept. Per the ASGI spec this makes the server reject the connection at
        # the HTTP-upgrade level (confirmed live: a real websockets-library client saw "HTTP 403", not
        # a completed connection that then closed with a code) -- and per the WebSocket spec, every
        # browser surfaces ANY failed opening handshake as a generic close (code 1006, wasClean=false),
        # never the server's intended code. A frontend relying on event.code here would silently never
        # fire -- confirmed live, not assumed. This durable fact is pinned so the approach (reverted in
        # V14.10.1) is not silently reattempted.
        src = _read(os.path.join(PROJECT_ROOT, "core", "v14", "http_boundary.py"))
        deny_start = src.index("async def _deny(")
        deny_end = src.index("\n\n", deny_start)
        deny_body = src[deny_start:deny_end]
        self.assertIn('"websocket.close"', deny_body)
        self.assertNotIn('"websocket.accept"', deny_body)

    def test_2_ws_onclose_no_longer_relies_on_a_close_event_code(self):
        js = _read(APP_JS)
        # The handler takes no event parameter at all -- it cannot read a close code even in code
        # added later by mistake, since the parameter it would come from doesn't exist in scope.
        self.assertIn("ws.onclose = () => {", js)
        start = js.index("ws.onclose = () => {")
        end = js.index("};", start)
        body = js[start:end]
        self.assertNotIn("event.code ===", body)
        self.assertIn('wsLabel.textContent = "Reconnecting', body)


# -- 2. Backend contract: both endpoints genuinely require a session (unchanged, re-verified) --------
class TestBackendSessionGatingUnchanged(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        import dashboard.server as dash
        self.client = TestClient(dash.app, base_url="http://localhost:8000")

    def test_3_work_context_rejects_anonymous_request(self):
        resp = self.client.get("/api/work_context", headers={"Origin": "http://localhost:8000"})
        self.assertIn(resp.status_code, (401, 403))

    def test_4_agent_models_rejects_anonymous_request(self):
        resp = self.client.get("/api/agent/models", headers={"Origin": "http://localhost:8000"})
        self.assertIn(resp.status_code, (401, 403))


# -- 3. Frontend: a locked session is distinguished from a genuine failure ----------------------------
class TestCurrentWorkLockedVsError(unittest.TestCase):
    def setUp(self):
        self.src = _read(APP_JS)
        start = self.src.index("async function loadWorkContext")
        end = self.src.index("\n    }", self.src.index("catch (e) {", start))
        self.body = self.src[start:end]

    def test_5_401_and_403_are_both_treated_as_locked_not_error(self):
        self.assertIn("res.status === 401 || res.status === 403", self.body)
        locked_start = self.body.index("res.status === 401")
        locked_branch = self.body[locked_start:self.body.index("return;", locked_start) + 10]
        self.assertIn('"locked"', locked_branch)
        self.assertIn("Unlock ASK", locked_branch)

    def test_6_locked_branch_returns_before_reaching_the_generic_error_path(self):
        locked_idx = self.body.index("res.status === 401")
        return_idx = self.body.index("return;", locked_idx)
        error_idx = self.body.index('"error"')
        self.assertLess(return_idx, error_idx, "the locked branch must exit before the generic catch's error wording")

    def test_7_genuine_failure_wording_is_unchanged(self):
        self.assertIn('"Current work context is unavailable right now."', self.body)

    def test_8_locked_state_is_reached_only_via_the_fetch_status_not_the_catch_block(self):
        # The locked branch must be inside the try (reads res.status directly), not inside catch(e) --
        # a locked session is a normal HTTP response, not a thrown exception.
        try_idx = self.body.index("try {")
        catch_idx = self.body.index("catch (e) {")
        locked_idx = self.body.index("res.status === 401")
        self.assertTrue(try_idx < locked_idx < catch_idx)


class TestModelChipLockedVsError(unittest.TestCase):
    def setUp(self):
        self.src = _read(APP_JS)
        start = self.src.index("async function loadRoutedModels")
        end = self.src.index('document.addEventListener("click", ev => {', start)
        self.body = self.src[start:end]

    def test_9_401_and_403_show_ask_locked_not_unavailable(self):
        self.assertIn("res.status === 401 || res.status === 403", self.body)
        locked_start = self.body.index("res.status === 401")
        locked_branch = self.body[locked_start:self.body.index("return;", locked_start) + 10]
        self.assertIn("ASK LOCKED", locked_branch)
        self.assertNotIn('tmModelVal.textContent = "UNAVAILABLE"', locked_branch)

    def test_10_genuine_failure_still_shows_unavailable(self):
        self.assertIn('tmModelVal.textContent = "UNAVAILABLE"', self.body)

    def test_11_locked_branch_precedes_the_ok_check_and_returns(self):
        locked_idx = self.body.index("res.status === 401")
        ok_check_idx = self.body.index("if (!res.ok)")
        self.assertLess(locked_idx, ok_check_idx)


# -- 4. Regression guard: V14.10's own changes (connection indicator, MODEL chip reuse, activity
#       empty state) remain intact and untouched by this patch --------------------------------------
class TestV1410BehaviorStillIntact(unittest.TestCase):
    def test_12_connection_indicator_still_toggles_the_disconnected_class(self):
        src = _read(APP_JS)
        onopen_start = src.index("ws.onopen = () => {")
        onopen_end = src.index("};", onopen_start)
        self.assertIn('wsDot.classList.remove("disconnected")', src[onopen_start:onopen_end])

    def test_13_model_chip_still_reuses_the_existing_agent_models_payload_only(self):
        src = _read(APP_JS)
        fn_start = src.index("function renderRoutedModels(data)")
        fn_end = src.index("\n    async function loadRoutedModels", fn_start)
        body = src[fn_start:fn_end]
        self.assertIn('order.find(m => m.id === "auto")', body)
        self.assertNotIn("fetch(", body)


# -- 5. "Cognitive Core: OFFLINE" is correct, not fabricated -- confirmed via doom-ui.js's own
#       pre-existing (untouched) logic, not re-derived here -------------------------------------------
class TestCognitiveCoreOfflineIsAccurateNotFabricated(unittest.TestCase):
    def test_14_sync_core_already_derives_offline_from_the_disconnected_class(self):
        path = os.path.join(PROJECT_ROOT, "dashboard", "static", "js", "doom-ui.js")
        src = _read(path)
        self.assertIn('dot && dot.classList.contains("disconnected")', src)
        self.assertIn('offline ? "OFFLINE"', src)


# -- 6. Voice/Mic state is confirmed unrelated to ASK/WebSocket, untouched by this patch ---------------
class TestVoiceMicStateIsLocalPreferenceNotServerState(unittest.TestCase):
    def test_15_voice_and_mic_toggles_are_localstorage_only(self):
        src = _read(APP_JS)
        self.assertIn("doom_dashboard_speaker_enabled", src)
        self.assertIn("doom_dashboard_mic_enabled", src)
        self.assertIn("UI gating only", src)


if __name__ == "__main__":
    unittest.main()
