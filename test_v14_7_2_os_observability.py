"""V14.7.2 — Cognitive OS observability: rollout latency/issue metrics, status + events routes, dashboard panel.
Run with .venv/Scripts/python.exe (dashboard imports)."""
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
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import dashboard.ask_session as ask_session  # noqa: E402
import dashboard.server as dash  # noqa: E402
from core.v13.cognitive_os_rollout import (  # noqa: E402
    CognitiveOSRollout, LATENCY_WINDOW, _summarize,
)
from collections import deque  # noqa: E402
from core.v14 import security_audit  # noqa: E402

OWNER = "test_owner_v1472"
RAW = "v1472-raw-session-token"
CSRF = "v1472-csrf-token-value"
DASH_ORIGIN = "http://localhost:8000"
IDENT = types.SimpleNamespace(owner_id=OWNER, session_id="s" * 64)


def make_rollout(handle=None, factory_error=None):
    fake = MagicMock()
    fake.handle_text.side_effect = handle or (lambda *a, **k: types.SimpleNamespace(text="ok"))
    fake.pending_plans.return_value = [{"pending_id": "p1", "display": {"action": "CLICK", "name": "Save",
                                                                        "control_type": "button", "text": "", "risk": "MEDIUM"}}]

    def factory():
        if factory_error:
            raise factory_error
        return fake
    return CognitiveOSRollout(factory=factory), fake


class TestRolloutMetrics(unittest.TestCase):

    def setUp(self):
        self.env = patch.dict(os.environ, {"DOOM_COGNITIVE_OS": "1"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.v8 = MagicMock(return_value="v8")

    def test_M1_summary_uses_nearest_rank_percentiles(self):
        s = _summarize(deque(float(x) for x in range(10, 101, 10)))
        self.assertEqual((s["n"], s["p50"], s["p95"], s["max"]), (10, 50.0, 100.0, 100.0))
        self.assertEqual(_summarize(deque()), {"n": 0, "p50": None, "p95": None, "max": None})
        one = _summarize(deque([7.0]))
        self.assertEqual((one["p50"], one["p95"], one["max"]), (7.0, 7.0, 7.0))

    def test_M2_latency_is_recorded_per_route(self):
        rollout, _ = make_rollout()
        for _ in range(5):
            rollout.route("hi", "en", "text", self.v8, identity=IDENT)
        status = rollout.status()
        self.assertEqual(status["latency_ms"]["cognitive"]["n"], 5)
        self.assertEqual(status["latency_ms"]["v8_fallback"]["n"], 0)
        self.assertEqual(status["routes"]["cognitive"], 5)

    def test_M3_the_window_is_bounded(self):
        rollout, _ = make_rollout()
        for _ in range(LATENCY_WINDOW + 40):
            rollout.route("hi", "en", "text", self.v8, identity=IDENT)
        self.assertEqual(rollout.status()["latency_ms"]["cognitive"]["n"], LATENCY_WINDOW)
        self.assertEqual(rollout.status()["routes"]["cognitive"], LATENCY_WINDOW + 40, "counters keep counting")

    def test_M4_a_gate_fallback_records_the_fixed_code(self):
        rollout, fake = make_rollout()
        with patch("proactive.computer.policy.browser_allowed", return_value=True):
            rollout.route("hi", "en", "text", self.v8, identity=IDENT)
        st = rollout.status()
        self.assertEqual(st["last_issue"], "SUPERVISION:BROWSER_ENABLED")
        self.assertEqual((st["routes"]["v8_fallback"], st["latency_ms"]["v8_fallback"]["n"]), (1, 1))
        fake.handle_text.assert_not_called()

    def test_M5_an_error_inside_the_os_records_only_the_exception_class(self):
        rollout, _ = make_rollout(handle=lambda *a, **k: (_ for _ in ()).throw(ValueError("secret detail")))
        out = rollout.route("hi", "en", "text", self.v8, identity=IDENT)
        self.assertEqual(out.route, "cognitive_error")
        st = rollout.status()
        self.assertEqual(st["last_issue"], "ValueError")
        self.assertNotIn("secret detail", json.dumps(st))

    def test_M6_init_failure_is_visible_and_still_falls_back(self):
        rollout, _ = make_rollout(factory_error=RuntimeError("init failed"))
        out = rollout.route("hi", "en", "text", self.v8, identity=IDENT)
        self.assertEqual((out.route, out.text), ("v8_fallback", "v8"))
        st = rollout.status()
        self.assertEqual((st["state"], st["last_issue"]), ("DEGRADED", "RuntimeError"))

    def test_M7_status_keeps_the_v13_keys(self):
        rollout, _ = make_rollout()
        for key in ("mode", "state", "last_error", "init_ms", "init_count", "routes"):
            self.assertIn(key, rollout.status())
        self.assertEqual(set(rollout.status()["routes"]),
                         {"cognitive", "v8", "v8_fallback", "cognitive_error"})

    def test_M9_status_reports_the_percentiles_of_the_recorded_window(self):
        rollout, _ = make_rollout()
        rollout._latency["cognitive"].extend(float(x) for x in range(10, 101, 10))
        lat = rollout.status()["latency_ms"]["cognitive"]
        self.assertEqual((lat["n"], lat["p50"], lat["p95"], lat["max"]), (10, 50.0, 100.0, 100.0))

    def test_M8_off_mode_counts_v8_and_never_touches_the_os(self):
        rollout, fake = make_rollout()
        with patch.dict(os.environ, {"DOOM_COGNITIVE_OS": ""}):
            rollout.route("hi", "en", "text", self.v8, identity=IDENT)
        self.assertEqual(rollout.status()["routes"]["v8"], 1)
        fake.handle_text.assert_not_called()


class RouteBase(unittest.TestCase):

    def setUp(self):
        self.row = {"owner_id": OWNER, "session_id_hash": ask_session.hash_session_token(RAW), "csrf_token": CSRF,
                    "expires_at": time.time() + 3600, "revoked_at": None}
        self.rollout, self.fake = make_rollout()
        self.patches = [
            patch.object(ask_session.proactive_store, "get_ask_session",
                         side_effect=lambda h: self.row if h == ask_session.hash_session_token(RAW) else None),
            patch("core.v13.cognitive_os_rollout.get_rollout", return_value=self.rollout),
            patch.dict(os.environ, {"DOOM_COGNITIVE_OS": "1"}),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(self.patches)])
        self.client = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.client.cookies.set(ask_session.COOKIE_NAME, RAW)
        self.h = {"Origin": DASH_ORIGIN}


class TestStatusRoutes(RouteBase):

    def test_S1_requires_an_owner_session(self):
        anonymous = TestClient(dash.app, base_url=DASH_ORIGIN)
        for path in ("/api/v14/os/status", "/api/v14/os/events"):
            self.assertEqual(anonymous.get(path, headers=self.h).status_code, 401, path)

    def test_S2_off_mode_reports_disabled_without_touching_the_os(self):
        with patch.dict(os.environ, {"DOOM_COGNITIVE_OS": ""}):
            body = self.client.get("/api/v14/os/status", headers=self.h).json()
        self.assertEqual((body["ok"], body["enabled"], body["mode"]), (True, False, "off"))
        self.assertNotIn("rollout", body)
        self.assertTrue(body["supervision"]["ok"])

    def test_S3_enabled_shows_state_counts_latency_and_the_gate(self):
        self.rollout._ensure_os()
        self.rollout.route("hi", "en", "text", MagicMock(), identity=IDENT)
        body = self.client.get("/api/v14/os/status", headers=self.h).json()
        self.assertEqual((body["enabled"], body["mode"]), (True, "on"))
        self.assertEqual(body["rollout"]["state"], "READY")
        self.assertEqual(body["rollout"]["routes"]["cognitive"], 1)
        self.assertEqual(body["rollout"]["latency_ms"]["cognitive"]["n"], 1)
        self.assertEqual(body["pending_approvals"], 1)
        self.assertEqual(body["supervision"], {"ok": True, "violations": []})

    def test_S4_a_supervision_violation_is_visible(self):
        with patch("proactive.computer.policy.browser_allowed", return_value=True):
            body = self.client.get("/api/v14/os/status", headers=self.h).json()
        self.assertEqual(body["supervision"], {"ok": False, "violations": ["BROWSER_ENABLED"]})

    def test_S5_status_never_constructs_the_os(self):
        built = []
        cold = CognitiveOSRollout(factory=lambda: built.append(1))
        with patch("core.v13.cognitive_os_rollout.get_rollout", return_value=cold):
            body = self.client.get("/api/v14/os/status", headers=self.h).json()
        self.assertEqual(built, [])
        self.assertEqual((body["rollout"]["state"], body["pending_approvals"]), ("NOT_INITIALIZED", 0))

    def test_S6_status_carries_no_identifiers_or_secrets(self):
        self.rollout._ensure_os()
        raw = self.client.get("/api/v14/os/status", headers=self.h).text
        for needle in (OWNER, RAW, CSRF, "p1", "session"):
            self.assertNotIn(needle, raw)

    def test_E1_events_are_filtered_and_stripped_to_four_fields(self):
        security_audit.clear_for_tests()
        security_audit.record("SUPERVISION", "DENY", "BROWSER_ENABLED", count=1)
        security_audit.record("OS_APPROVAL", "ALLOW", "EXECUTED", approval="aid-should-not-leak")
        security_audit.record("SOMETHING_ELSE", "ALLOW", "x")
        body = self.client.get("/api/v14/os/events", headers=self.h).json()
        self.assertEqual([e["event"] for e in body["events"]], ["SUPERVISION", "OS_APPROVAL"])
        for e in body["events"]:
            self.assertEqual(set(e), {"ts", "event", "decision", "reason"})
        self.assertNotIn("aid-should-not-leak", json.dumps(body))

    def test_E2_limit_is_clamped(self):
        security_audit.clear_for_tests()
        for i in range(30):
            security_audit.record("SUPERVISION", "DENY", f"R{i}")
        self.assertEqual(len(self.client.get("/api/v14/os/events?limit=5", headers=self.h).json()["events"]), 5)
        self.assertEqual(len(self.client.get("/api/v14/os/events?limit=0", headers=self.h).json()["events"]), 30)
        self.assertEqual(len(self.client.get("/api/v14/os/events?limit=100000", headers=self.h).json()["events"]), 30)

    def test_E3_status_routes_are_read_only(self):
        for path in ("/api/v14/os/status", "/api/v14/os/events"):
            r = self.client.post(path, headers={**self.h, "X-DOOM-CSRF": CSRF})
            self.assertEqual(r.status_code, 405, path)


PANEL_HARNESS = r"""
const P = require(process.argv[2]);
class El { constructor(t){ this.tagName=t; this.children=[]; this.attrs={}; this.listeners={}; this.hidden=false;
  this.disabled=false; this._text=""; this.className=""; }
  get firstChild(){ return this.children[0]||null; } removeChild(c){ this.children=this.children.filter(x=>x!==c); }
  appendChild(c){ this.children.push(c); return c; } set textContent(v){ this._text=String(v); this.children=[]; }
  get textContent(){ return this._text+this.children.map(c=>c.textContent).join(""); }
  setAttribute(k,v){ this.attrs[k]=String(v); } getAttribute(k){ return this.attrs[k]; }
  addEventListener(t,f){ this.listeners[t]=f; } click(){ return this.listeners.click&&this.listeners.click(); }
  querySelectorAll(tag){ const o=[]; const w=e=>e.children.forEach(c=>{ if(c.tagName===tag) o.push(c); w(c); }); w(this); return o; } }
const doc = { createElement: t => new El(t) };
const panel = new El("section"), list = new El("ul"), status = new El("div"), summary = new El("div"), count = new El("span");
panel.hidden = true;
const item = { pending_id: "p1", display: { action: "CLICK", name: "<img src=x onerror=alert(1)>", control_type: "button", text: "", risk: "MEDIUM" } };
const resp = (s, b) => Promise.resolve({ status: s, ok: s < 300, json: () => Promise.resolve(b) });
let statusReply, approvalsReply, postReply; const calls = [];
const fetchFn = (u, o) => { calls.push([o.method, u, o.body || null]);
  if (u === "/api/v14/os/status") return statusReply(); if (o.method === "GET") return approvalsReply(); return postReply(); };
const ON = { ok: true, enabled: true, mode: "on", supervision: { ok: true, violations: [] },
  rollout: { state: "READY", routes: { cognitive: 7, v8_fallback: 1, cognitive_error: 0 }, latency_ms: { cognitive: { p50: 1234.4 } }, last_issue: "SUPERVISION:BROWSER_ENABLED" } };
(async () => {
  const out = {};
  const p = P.createOsPanel({ doc, panel, list, status, summary, count, fetchFn });
  statusReply = () => resp(200, { ok: true, enabled: false, mode: "off" }); approvalsReply = () => resp(200, { ok: true, approvals: [] });
  await p.refresh(); out.hiddenWhenOff = panel.hidden;
  statusReply = () => resp(401, { ok: false, error: "IDENTITY_REQUIRED" }); await p.refresh(); out.hiddenWhenLocked = panel.hidden;
  statusReply = () => resp(200, ON); approvalsReply = () => resp(200, { ok: true, approvals: [item] });
  await p.refresh(); out.shown = !panel.hidden; out.summary = summary.textContent; out.count = count.textContent;
  out.rows = list.children.length; out.rowText = list.children[0].textContent; out.noMarkupParsed = list.children[0].children.every(c => c.tagName !== "img");
  const run = async (r) => { postReply = r; await p.decide("p1", "approve", list.children[0]); return status.textContent; };
  out.ok = await run(() => resp(200, { ok: true, status: "EXECUTED", executed: true }));
  out.failed = await run(() => resp(200, { ok: false, status: "FAILED", executed: false }));
  out.gone = await run(() => resp(404, { ok: false, error: "APPROVAL_NOT_USABLE", code: "PENDING_NOT_FOUND" }));
  out.notowner = await run(() => resp(403, { ok: false, error: "APPROVAL_NOT_USABLE", code: "NOT_OWNER" }));
  out.network = await run(() => Promise.reject(new Error("x")));
  await p.decide("p1", "reject", list.children[0]);
  out.post = calls.filter(c => c[0] === "POST").map(c => c[1] + " " + c[2]);
  out.refetched = calls.length > 12;
  statusReply = () => resp(200, Object.assign({}, ON, { supervision: { ok: false, violations: ["BROWSER_ENABLED"] } }));
  await p.refresh(); out.gateText = summary.textContent;
  console.log(JSON.stringify(out));
})().catch(e => console.log(JSON.stringify({ crashed: String(e) })));
"""


class TestPanelUI(unittest.TestCase):
    JS = ROOT / "dashboard" / "static" / "js" / "doom-os-panel.js"

    def test_U1_panel_behaviour(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        tmp = tempfile.mkdtemp(prefix="doom_v1472_ui_")
        self.addCleanup(shutil.rmtree, tmp, True)
        harness = os.path.join(tmp, "h.js")
        Path(harness).write_text(PANEL_HARNESS, encoding="utf-8")
        out = subprocess.run([node, harness, str(self.JS)], capture_output=True, text=True, timeout=60)
        res = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertNotIn("crashed", res, res)
        self.assertTrue(res["hiddenWhenOff"] and res["hiddenWhenLocked"])
        self.assertTrue(res["shown"])
        self.assertIn("handled 7", res["summary"])
        self.assertIn("fallbacks 1", res["summary"])
        self.assertIn("median 1234 ms", res["summary"])
        self.assertIn("last issue SUPERVISION:BROWSER_ENABLED", res["summary"])
        self.assertEqual((res["rows"], res["count"]), (1, "1"))
        self.assertIn("<img", res["rowText"], "untrusted text is shown as text, never parsed")
        self.assertTrue(res["noMarkupParsed"])
        self.assertEqual(res["ok"], "Approved and completed.")
        self.assertIn("did not complete", res["failed"])
        self.assertNotIn("completed", res["failed"])
        self.assertIn("no longer exists", res["gone"])
        self.assertIn("belongs to someone else", res["notowner"])
        self.assertIn("Network error", res["network"])
        self.assertTrue(all(p.startswith("/api/v14/os/approvals/p1/") for p in res["post"]), res["post"])
        self.assertTrue(res["refetched"])
        self.assertIn("SUPERVISION: BROWSER_ENABLED", res["gateText"])

    def test_U2_source_never_parses_html_or_stores_state(self):
        src = self.JS.read_text(encoding="utf-8")
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                       "localStorage", "sessionStorage", "indexedDB", "document.cookie"):
            self.assertNotIn(banned, src, banned)

    def test_U3_markup_and_script_are_wired_once(self):
        html = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertEqual(html.count('id="v147-os"'), 1)
        self.assertEqual(html.count("/js/doom-os-panel.js"), 1)
        self.assertLess(html.index("/js/csrf_fetch.js") if "/js/csrf_fetch.js" in html else 0,
                        html.index("/js/doom-os-panel.js"))
        self.assertIn('id="v147-os" hidden', html, "hidden until the server says the OS is enabled")


if __name__ == "__main__":
    unittest.main()
