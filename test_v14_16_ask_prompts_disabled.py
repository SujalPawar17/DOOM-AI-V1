"""V14.16 -- Temporarily turn off ASK unlock prompts for ordinary conversation.

Owner requirement: ordinary text/voice conversation must not be interrupted by ASK unlock
popups/banners, but privileged execution (tools, filesystem, computer control) must stay fully
gated, and nothing may be achieved by merely hiding a blocked response -- it must actually work.

Design (see proactive/config.py:ask_unlock_prompts_disabled, dashboard/server.py:/api/converse):
  - A new, reversible flag DOOM_ASK_UNLOCK_PROMPTS_DISABLED (default off -- original behaviour
    unchanged until the owner sets it).
  - A new POST /api/converse route, public in the V14.1 security boundary (Origin is still
    checked; there's simply no ASK session to require). It can NEVER execute a tool: it only
    calls core.v14.request_triage.deterministic_answer()/triage(), which never import the
    executor and never build an ExecutionIdentity. An action-shaped request ("open", "delete",
    "screenshot", ...) comes back as a truthful, nothing-was-run refusal, not a model
    hallucination and not a 401.
  - When the flag is off, /api/converse re-requires the exact same ASK session as
    /api/proactive/v8/command -- a pure additive route, zero behaviour change by default.
  - Frontend (app.js/doom-ui.js): ordinary chat routes to /api/converse instead of being blocked
    with IDENTITY_REQUIRED when the flag is on, and the ASK status row / unlock overlay are
    hidden from the normal interface.

Run with .venv/Scripts/python.exe (dashboard imports).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import dashboard.ask_session as ask_session  # noqa: E402
import dashboard.server as dash  # noqa: E402

OWNER = "test_owner_v1416"
RAW = "v1416-raw-session-token"
CSRF = "v1416-csrf-token-value"
DASH_ORIGIN = "http://localhost:8000"
APP_JS = ROOT / "dashboard" / "static" / "js" / "app.js"


class RouteBase(unittest.TestCase):
    def setUp(self):
        self.row = {"owner_id": OWNER, "session_id_hash": ask_session.hash_session_token(RAW), "csrf_token": CSRF,
                    "expires_at": time.time() + 3600, "revoked_at": None}
        self.patches = [
            patch.object(ask_session.proactive_store, "get_ask_session",
                         side_effect=lambda h: self.row if h == ask_session.hash_session_token(RAW) else None),
            patch("proactive.config.is_v8_enabled", return_value=True),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(self.patches)])
        self.anon = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.authed = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.authed.cookies.set(ask_session.COOKIE_NAME, RAW)
        self.h = {"Origin": DASH_ORIGIN, "X-DOOM-CSRF": CSRF}


class Test1_FlagDefaultOff(RouteBase):
    """Pure-additive guarantee: with the flag unset, nothing changes."""

    def test_1a_status_reports_the_flag_off_by_default(self):
        with patch("proactive.config.ask_unlock_prompts_disabled", return_value=False):
            body = self.anon.get("/api/status", headers={"Origin": DASH_ORIGIN}).json()
        self.assertIs(body["ask_prompts_disabled"], False)

    def test_1b_converse_still_requires_ask_when_the_flag_is_off(self):
        with patch("proactive.config.ask_unlock_prompts_disabled", return_value=False):
            r = self.anon.post("/api/converse", headers={"Origin": DASH_ORIGIN}, json={"goal": "hello"})
        self.assertEqual(r.status_code, 401)

    def test_1c_an_authenticated_caller_can_still_use_converse_when_off(self):
        with patch("proactive.config.ask_unlock_prompts_disabled", return_value=False):
            r = self.authed.post("/api/converse", headers=self.h, json={"goal": "what is the current time"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])


class Test2_FlagOnOrdinaryConversationWorks(RouteBase):
    """Requirement 5: ordinary conversation must ACTUALLY work without ASK, not just avoid a popup."""

    def test_2a_status_reports_the_flag_on(self):
        with patch("proactive.config.ask_unlock_prompts_disabled", return_value=True):
            body = self.anon.get("/api/status", headers={"Origin": DASH_ORIGIN}).json()
        self.assertIs(body["ask_prompts_disabled"], True)

    def test_2b_a_completely_anonymous_caller_gets_a_deterministic_answer(self):
        with patch("proactive.config.ask_unlock_prompts_disabled", return_value=True):
            r = self.anon.post("/api/converse", headers={"Origin": DASH_ORIGIN}, json={"goal": "what is the current time"})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["kind"], "TIME")
        self.assertRegex(body["response"], r"\d{1,2}:\d{2}")

    def test_2c_a_completely_anonymous_caller_gets_a_real_model_response(self):
        with patch("proactive.config.ask_unlock_prompts_disabled", return_value=True), \
                patch("core.v14.request_triage._default_converse", return_value="A helpful answer."):
            r = self.anon.post("/api/converse", headers={"Origin": DASH_ORIGIN}, json={"goal": "what is DOOM?"})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["kind"], "CONVERSATION")
        self.assertEqual(body["response"], "A helpful answer.")

    def test_2d_empty_goal_is_rejected_cleanly(self):
        with patch("proactive.config.ask_unlock_prompts_disabled", return_value=True):
            r = self.anon.post("/api/converse", headers={"Origin": DASH_ORIGIN}, json={"goal": "   "})
        self.assertEqual(r.status_code, 400)

    def test_2e_origin_is_still_enforced(self):
        """Requirement 9: do not alter origin validation -- public only skips session/CSRF."""
        with patch("proactive.config.ask_unlock_prompts_disabled", return_value=True):
            r = self.anon.post("/api/converse", headers={"Origin": "http://evil.example"}, json={"goal": "hi"})
        self.assertEqual(r.status_code, 403)


class Test3_PrivilegedActionsNeverExecute(RouteBase):
    """Requirement 6/7: a strictly conversation-only path -- action-shaped requests are truthfully
    refused, never executed, and never reach the planner/executor at all."""

    def test_3a_an_action_shaped_request_is_truthfully_refused_not_executed(self):
        with patch("proactive.config.ask_unlock_prompts_disabled", return_value=True), \
                patch("orchestration.executor.execute_plan") as exec_mock:
            r = self.anon.post("/api/converse", headers={"Origin": DASH_ORIGIN}, json={"goal": "open notepad"})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["kind"], "UNSUPPORTED")
        self.assertIn("nothing was run", body["response"].lower())
        exec_mock.assert_not_called()

    def test_3b_a_file_operation_request_explains_the_approval_flow_without_doing_it(self):
        with patch("proactive.config.ask_unlock_prompts_disabled", return_value=True), \
                patch("orchestration.executor.execute_plan") as exec_mock:
            r = self.anon.post("/api/converse", headers={"Origin": DASH_ORIGIN}, json={"goal": "create a file notes.txt"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["kind"], "FILE_OPERATION")
        exec_mock.assert_not_called()

    def test_3c_the_route_never_imports_the_executor_or_an_execution_identity(self):
        """Architectural guarantee, not just a mocked-away behaviour: read the route's own CODE
        (skipping its docstring, which discusses these names in prose)."""
        src = Path(dash.__file__).read_text(encoding="utf-8")
        start = src.index('async def converse_without_ask(request: Request):')
        docstring_end = src.index('"""', src.index('"""', start) + 3) + 3
        end = src.index('\n\n\n', start)
        body = src[docstring_end:end]
        self.assertNotIn("execute_plan", body)
        self.assertNotIn("ExecutionIdentity", body)
        self.assertNotIn("prepare_v8_request", body)

    def test_3d_privileged_routes_remain_ask_gated_regardless_of_the_flag(self):
        with patch("proactive.config.ask_unlock_prompts_disabled", return_value=True):
            r1 = self.anon.post("/api/proactive/v8/command", headers={"Origin": DASH_ORIGIN}, json={"goal": "open notepad"})
            r2 = self.anon.post("/api/command", headers={"Origin": DASH_ORIGIN}, json={"goal": "open notepad"})
            r3 = self.anon.post("/api/proactive/computer/sessions", headers={"Origin": DASH_ORIGIN}, json={})
        self.assertEqual(r1.status_code, 401)
        self.assertEqual(r2.status_code, 401)
        self.assertEqual(r3.status_code, 401)

    def test_3e_authenticated_privileged_route_is_unaffected_by_the_flag(self):
        """The flag only widens the unauthenticated case; the authenticated path, including real
        tool execution for an approvable plan, is untouched."""
        with patch("proactive.config.ask_unlock_prompts_disabled", return_value=True), \
                patch("orchestration.production.prepare_v8_request",
                      return_value=types.SimpleNamespace(status="BLOCKED", intent="UNKNOWN", plan=None, reason="x")):
            r = self.authed.post("/api/proactive/v8/command", headers=self.h, json={"goal": "what is the time"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["kind"], "TIME")


class NodeHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = shutil.which("node")
        if not cls.node:
            raise unittest.SkipTest("node not available")

    def run_node(self, script):
        tmp = tempfile.mkdtemp(prefix="doom_v1416_ux_")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "harness.js")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(script)
        out = subprocess.run([self.node, path], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout.strip().splitlines()[-1])


class Test4_FrontendRoutesAroundAsk(NodeHarness):
    """Extracts the REAL, shipped postTrustedV8Command/refreshAskStatus source (not a
    reimplementation) and runs it in Node against a mocked DOM/fetch."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with open(APP_JS, encoding="utf-8") as f:
            src = f.read()
        start = src.index('const v8AskPanel = document.getElementById("v8-ask-approval");')
        # The handler accepts a non-invasive ``clearInput`` option so voice
        # transcripts never overwrite a manual draft.  Keep this source slice
        # anchored immediately before the same execution function.
        end = src.index('\n    async function executeGoal(goalText, options = {}) {', start)
        cls.block = src[start:end]

    def _harness(self, *, authed, ask_prompts_disabled, converse_response=None):
        return r"""
'use strict';
const askPromptsDisabled = """ + json.dumps(ask_prompts_disabled) + r""";
const authed = """ + json.dumps(authed) + r""";
const converseResponse = """ + json.dumps(converse_response or {"ok": True, "response": "Hello from converse."}) + r""";
const calls = [];

class FakeEl {
    constructor() { this._text = ""; this.hidden = false; this.dataset = {}; }
    get textContent() { return this._text; }
    set textContent(v) { this._text = String(v); }
    addEventListener() {}
}
const elements = {};
function el(id) {
    if (!elements[id]) elements[id] = new FakeEl();
    return elements[id];
}
const bodyDataset = {};
const document = {
    getElementById: (id) => el(id),
    body: { dataset: bodyDataset },
    addEventListener: () => {},
    dispatchEvent: () => {},
};
// The current real source includes dashboard-only polling while the private
// library is visible.  This Node unit harness validates ASK routing only, so
// provide the browser timer surface without starting a timer.
const window = { setInterval: () => 0, prompt: () => "", confirm: () => false };
class CustomEvent { constructor(type) { this.type = type; } }

async function fetch(url, opts) {
    calls.push({ url: url, method: (opts && opts.method) || "GET" });
    if (url === "/api/proactive/session") {
        return { ok: authed, status: authed ? 200 : 401,
                 json: async () => (authed ? { ok: true, csrf: "real-csrf", v8_enabled: true } : { ok: false }) };
    }
    if (url === "/api/status") {
        return { ok: true, status: 200, json: async () => ({ v8_enabled: true, ask_prompts_disabled: askPromptsDisabled }) };
    }
    if (url === "/api/converse") {
        return { ok: true, status: 200, json: async () => converseResponse };
    }
    if (url === "/api/proactive/v8/command") {
        return { ok: true, status: 200, json: async () => ({ ok: true, response: "Full V8 answer." }) };
    }
    return { ok: false, status: 404, json: async () => ({}) };
}
const realConsole = globalThis.console;
const console = { log: () => {}, error: () => {} };

""" + self.block + r"""
(async () => {
    const promptsDisabled = await getAskPromptsDisabled();
    const meta = await refreshAskStatus();
    const sessionRowHidden = el("v8-ask-session").hidden;
    const out = await postTrustedV8Command("hello there");
    realConsole.log(JSON.stringify({
        promptsDisabled: promptsDisabled,
        sessionRowHidden: sessionRowHidden,
        datasetFlag: bodyDataset.askPromptsDisabled,
        blocked: out.blocked,
        response: (out.data || {}).response,
        status: (out.data || {}).status,
        converseWasCalled: calls.some((c) => c.url === "/api/converse"),
        v8CommandWasCalled: calls.some((c) => c.url === "/api/proactive/v8/command"),
    }));
})().catch((e) => { realConsole.error(e); process.exit(1); });
"""

    def test_4a_unauthenticated_with_flag_off_is_still_blocked_unchanged(self):
        result = self.run_node(self._harness(authed=False, ask_prompts_disabled=False))
        self.assertEqual(result["blocked"], True)
        self.assertEqual(result["status"], "IDENTITY_REQUIRED")
        self.assertFalse(result["converseWasCalled"])
        self.assertFalse(result["sessionRowHidden"])

    def test_4b_unauthenticated_with_flag_on_routes_to_converse_and_is_not_blocked(self):
        result = self.run_node(self._harness(authed=False, ask_prompts_disabled=True))
        self.assertEqual(result["blocked"], False)
        self.assertEqual(result["response"], "Hello from converse.")
        self.assertTrue(result["converseWasCalled"])
        self.assertFalse(result["v8CommandWasCalled"])

    def test_4c_the_ask_session_row_is_hidden_from_the_normal_interface_when_the_flag_is_on(self):
        result = self.run_node(self._harness(authed=False, ask_prompts_disabled=True))
        self.assertTrue(result["sessionRowHidden"])
        self.assertEqual(result["datasetFlag"], "1")

    def test_4d_an_authenticated_caller_still_uses_the_full_v8_path_even_with_the_flag_on(self):
        """The flag only changes the unauthenticated case; a real unlock still gets full behaviour."""
        result = self.run_node(self._harness(authed=True, ask_prompts_disabled=True))
        self.assertTrue(result["v8CommandWasCalled"])
        self.assertFalse(result["converseWasCalled"])


class Test5_AskPanelNeverOpensWhenDisabled(unittest.TestCase):
    """doom-ui.js: literal-source guarantee that the unlock overlay checks the flag before it can
    ever be shown (defense in depth alongside app.js already hiding #v8-ask-session)."""

    def setUp(self):
        self.src = (ROOT / "dashboard" / "static" / "js" / "doom-ui.js").read_text(encoding="utf-8")

    def test_5a_sync_ask_panel_checks_the_flag_first(self):
        body = self.src[self.src.index("function syncAskPanel(key) {"):self.src.index("function openAskPanel()")]
        self.assertIn("askPromptsDisabled()", body)
        self.assertIn("openBtn.hidden = true", body)

    def test_5b_open_ask_panel_refuses_to_open_when_disabled(self):
        body = self.src[self.src.index("function openAskPanel() {"):self.src.index("function syncAskTrigger()")]
        self.assertIn("if (askPromptsDisabled()) return;", body)

    def test_5c_the_flag_reader_uses_the_dataset_app_js_sets(self):
        self.assertIn('document.body.dataset.askPromptsDisabled === "1"', self.src)


if __name__ == "__main__":
    unittest.main()
