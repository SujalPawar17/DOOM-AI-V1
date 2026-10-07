"""V14.7.1 — approval-path unification for plans stashed by the supervised Cognitive OS.

The dashboard (authenticated owner session, V14.1 boundary) is the single approving channel. The stashed plan is
executed exactly as stashed (never re-planned) through Cost Guard -> executor claim -> verification -> experience.
Run with .venv/Scripts/python.exe (dashboard imports).
"""
import ast
import getpass
import os
import subprocess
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
import proactive.config  # noqa: E402
from test_v11_8_end_to_end_integration import (  # noqa: E402
    V118TestBase, make_plan, make_step, planning_for, COMPUTER_SESSION, OWNER, SESSION,
)
from test_v12_1_response_intelligence import FakeLocalModel  # noqa: E402
from core.v12.adaptive_learning import AdaptiveLearning, LearningStore  # noqa: E402
from core.v12.cognitive_orchestrator import V12CognitiveOrchestrator  # noqa: E402
from core.v12.doom_os import DoomOS  # noqa: E402
from core.v12.integrations import ConnectorSandbox  # noqa: E402
from core.v13.cognitive_os_rollout import CognitiveOSRollout  # noqa: E402
from core.v14 import local_identity as li  # noqa: E402
from core.v14 import security_audit  # noqa: E402
from orchestration import authorization as auth  # noqa: E402
from orchestration.conversation.respond import use_respond_provider_for_tests, reset_respond_provider_for_tests  # noqa: E402

ENROLLMENT = "a" * 32
RAW = "v1471-raw-session-token"
CSRF = "v1471-csrf-token-value"
DASH_ORIGIN = "http://localhost:8000"
VERIFIED = lambda: patch("orchestration.authorization.verified_computer_session_id",  # noqa: E731
                         side_effect=lambda o, cs: (cs, "OK") if cs == COMPUTER_SESSION else ("", "NO_SESSION"))


class OSBase(V118TestBase):
    def setUp(self):
        super().setUp()
        use_respond_provider_for_tests(FakeLocalModel(["ok."] * 50))
        self.enrollment = {"v": 1, "owner_id": OWNER, "os_user": getpass.getuser(), "enrollment_id": ENROLLMENT}
        self._owner_patch = patch.object(proactive.config, "OWNER_ID", OWNER)
        self._owner_patch.start()
        self.resolver = li.LocalIdentityResolver(enrollment_loader=lambda: dict(self.enrollment))
        li.use_local_identity_resolver_for_tests(self.resolver)
        self.ident, reason = li.identity_for_local_request("voice")
        self.assertIsNotNone(self.ident, reason)
        self.box = ConnectorSandbox(OWNER).__enter__()
        self.os = DoomOS(owner_id=self.ident.owner_id, session_id=self.ident.session_id,
                         orchestrator=V12CognitiveOrchestrator(learning=AdaptiveLearning(store=LearningStore())),
                         registry=self.box.registry, origin_enrollment_loader=lambda: dict(self.enrollment))
        security_audit.clear_for_tests()

    def tearDown(self):
        self.os.shutdown()
        self.box.__exit__(None, None, None)
        li.use_local_identity_resolver_for_tests(None)
        self._owner_patch.stop()
        reset_respond_provider_for_tests()
        super().tearDown()

    def plan(self, n=1, name="Save", **kw):
        kw.setdefault("verification_required", False)
        return make_plan([make_step("s1", "computer", "CLICK", [("name", name)], risk="MEDIUM", approval=True, **kw)],
                         goal_id=f"ag_v1471_{n}", plan_risk="MEDIUM", approval=True,
                         computer_session_id=COMPUTER_SESSION, owner_id=self.ident.owner_id,
                         session_id=self.ident.session_id)

    def request(self, plan=None, text="click save"):
        plan = plan or self.plan()
        with self.spy.hooks(), patch.object(self.os.orchestrator, "planning_integration",
                                            return_value=planning_for(plan)), VERIFIED():
            reply = self.os.handle_text(text, owner_id=self.ident.owner_id, session_id=self.ident.session_id)
        return reply.details["pending_id"]

    def approve(self, pid, owner=None, cs=COMPUTER_SESSION):
        with self.spy.hooks(), VERIFIED():
            return self.os.approve_for_owner(pid, self.ident.owner_id if owner is None else owner, computer_session_id=cs)

    def clicks(self):
        return self.spy.calls.count(("computer", "CLICK"))


class TestApprovalUnification(OSBase):

    def test_A1_approval_executes_the_stashed_plan_exactly_once(self):
        pid = self.request()
        self.assertTrue(pid)
        self.assertEqual(self.clicks(), 0, "nothing runs before approval")
        done = self.approve(pid)
        self.assertEqual((done.route, done.details["success"]), ("approval", True))
        self.assertEqual(self.clicks(), 1)

    def test_A2_listing_is_display_safe_and_owner_scoped(self):
        pid = self.request()
        views = self.os.pending_plans(self.ident.owner_id)
        self.assertEqual([v["pending_id"] for v in views], [pid])
        self.assertEqual(set(views[0]["display"]), {"action", "control_type", "name", "text", "risk"})
        self.assertNotIn("plan_hash", str(views))
        self.assertEqual(self.os.pending_plans("someone_else"), [])

    def test_A3_other_owner_cannot_approve_and_the_request_stays_usable(self):
        pid = self.request()
        for who in ("intruder", ""):
            denied = self.approve(pid, owner=who)
            self.assertEqual((denied.route, denied.details["code"]), ("rejected", "NOT_OWNER"))
        self.assertEqual(self.clicks(), 0)
        self.assertEqual(self.approve(pid).route, "approval")
        self.assertEqual(self.clicks(), 1)

    def test_A4_replay_never_executes_twice(self):
        pid = self.request()
        self.approve(pid)
        again = self.approve(pid)
        self.assertEqual((again.route, again.details["code"]), ("rejected", "PENDING_NOT_FOUND"))
        self.assertEqual(self.clicks(), 1)

    def test_A5_unknown_and_empty_references_are_rejected(self):
        self.request()
        for ref in ("", "nope", "0" * 36):
            self.assertEqual(self.approve(ref).route, "rejected")
        self.assertEqual(self.clicks(), 0)

    def test_A6_expired_authorization_does_not_execute(self):
        pid = self.request()
        with patch.object(auth.time, "time", return_value=time.time() + auth.AUTHORIZATION_TTL_SECONDS + 5):
            done = self.approve(pid)
        self.assertEqual(done.route, "rejected")
        self.assertEqual(self.clicks(), 0)
        self.assertEqual(self.os.pending_plans(self.ident.owner_id), [])

    def test_A7_revoked_origin_session_blocks_and_revokes_the_pending_plan(self):
        pid = self.request()
        self.resolver.revoke_all()
        done = self.approve(pid)
        self.assertEqual(done.route, "rejected")
        self.assertIn(done.details["code"], ("SESSION_REVOKED", "SESSION_UNKNOWN", "ORIGIN_SESSION_UNKNOWN"))
        self.assertEqual(self.clicks(), 0)
        self.assertEqual(self.os.pending_plans(self.ident.owner_id), [])

    def test_A8_changed_enrollment_blocks_approval(self):
        pid = self.request()
        self.enrollment["enrollment_id"] = "b" * 32
        done = self.approve(pid)
        self.assertEqual((done.route, done.details["code"]), ("rejected", "ENROLLMENT_CHANGED"))
        self.assertEqual(self.clicks(), 0)

    def test_A9_a_mismatching_computer_session_is_rejected_without_burning_the_request(self):
        pid = self.request()
        self.assertEqual(self.approve(pid, cs="cs_forged").route, "rejected")
        self.assertEqual(self.clicks(), 0)
        self.assertEqual([v["pending_id"] for v in self.os.pending_plans(self.ident.owner_id)], [pid])
        self.assertEqual(self.approve(pid).route, "approval")
        self.assertEqual(self.clicks(), 1)

    def test_A9b_an_omitted_computer_session_uses_the_session_bound_at_stash_time(self):
        pid = self.request()
        done = self.approve(pid, cs="")
        self.assertEqual((done.route, done.details["success"]), ("approval", True))
        self.assertEqual(self.clicks(), 1)

    def test_A9c_a_dead_bound_computer_session_blocks_execution(self):
        pid = self.request()
        with self.spy.hooks(), patch("orchestration.authorization.verified_computer_session_id",
                                     side_effect=lambda o, cs: ("", "NO_SESSION")):
            done = self.os.approve_for_owner(pid, self.ident.owner_id, computer_session_id=COMPUTER_SESSION)
        self.assertEqual(done.route, "rejected")
        self.assertEqual(self.clicks(), 0)

    def test_A10_a_mutated_stashed_plan_never_executes(self):
        pid = self.request(self.plan(name="Save"))
        auth.replace_pending_plan_for_tests(pid, self.plan(name="Delete everything"))
        ran = []
        self.spy.overrides["computer"] = lambda step, plan: ran.append(dict(step.parameters)) or "SUCCESS"
        self.approve(pid)
        self.assertNotIn({"name": "Delete everything"}, ran)

    def test_A11_execution_failure_is_reported_never_retried(self):
        pid = self.request()
        self.spy.overrides["computer"] = "STEP_FAILED"
        done = self.approve(pid)
        self.assertEqual((done.route, done.details["success"]), ("approval", False))
        self.assertEqual(self.approve(pid).route, "rejected")
        self.assertEqual(self.clicks(), 1)

    def test_A12_verification_failure_fails_closed(self):
        plan = self.plan(2, verification_required=True, verification_type="TARGET_EXISTS")
        pid = self.request(plan)
        self.spy.overrides["verification"] = "VERIFICATION_FAILED"
        done = self.approve(pid)
        self.assertFalse(done.details["success"])
        self.assertNotIn("successfully", done.text.lower())

    def test_A13_cost_guard_still_runs_before_execution(self):
        pid = self.request()
        deny = types.SimpleNamespace(decision=lambda req: types.SimpleNamespace(
            is_allow=False, reason=types.SimpleNamespace(value="TEST_BLOCK")))
        with patch.object(self.os.orchestrator, "cost_guard", deny):
            done = self.approve(pid)
        self.assertFalse(done.details["success"])
        self.assertEqual(self.clicks(), 0)

    def test_A14_reject_cancels_and_blocks_a_later_approval(self):
        pid = self.request()
        out = self.os.reject_for_owner(pid, self.ident.owner_id)
        self.assertTrue(out.details.get("cancelled"))
        self.assertEqual(self.approve(pid).route, "rejected")
        self.assertEqual(self.clicks(), 0)
        with VERIFIED():
            claim, code = auth.claim_authorization(pid, __import__("orchestration.executor", fromlist=["x"]).ExecutionIdentity(
                owner_id=self.ident.owner_id, session_id=self.ident.session_id, computer_session_id=COMPUTER_SESSION))
        self.assertIsNone(claim)

    def test_A15_reject_by_another_owner_is_denied(self):
        pid = self.request()
        self.assertEqual(self.os.reject_for_owner(pid, "intruder").details["code"], "NOT_OWNER")
        self.assertEqual(self.approve(pid).route, "approval")

    def test_A16_the_v8_authorization_identity_cannot_claim_an_os_plan(self):
        """Single path: an ASK-session identity (different session id) cannot claim an OS-stashed plan."""
        from orchestration.executor import ExecutionIdentity
        pid = self.request()
        with VERIFIED():
            claim, code = auth.claim_authorization(pid, ExecutionIdentity(
                owner_id=self.ident.owner_id, session_id="ask_session_hash", computer_session_id=COMPUTER_SESSION))
        self.assertIsNone(claim)
        self.assertEqual(code, "AUTHORIZATION_INVALID")
        self.assertEqual(self.clicks(), 0)

    def test_A17_connector_routes_are_not_approvable_through_the_plan_channel(self):
        with self.os._lock:
            self.os._pending["conn1"] = {"kind": "connector", "request": types.SimpleNamespace(owner_id=OWNER, session_id="s")}
        self.assertEqual(self.approve("conn1").details["code"], "PENDING_NOT_FOUND")

    def test_A18_decisions_are_audited_with_fixed_codes_only(self):
        pid = self.request()
        self.approve(pid, owner="intruder")
        self.approve(pid)
        events = [e for e in security_audit.recent() if e["event"] == "OS_APPROVAL"]
        self.assertEqual([(e["decision"], e["reason"]) for e in events], [("DENY", "NOT_OWNER"), ("ALLOW", "EXECUTED")])
        self.assertNotIn(pid, str(events))


class TestDashboardRoutes(OSBase):

    def setUp(self):
        super().setUp()
        self.row = {"owner_id": OWNER, "session_id_hash": ask_session.hash_session_token(RAW), "csrf_token": CSRF,
                    "expires_at": time.time() + 3600, "revoked_at": None}
        self.rollout = CognitiveOSRollout(factory=lambda: self.os)
        self.rollout._ensure_os()
        self._patches = [
            patch.object(ask_session.proactive_store, "get_ask_session",
                         side_effect=lambda h: self.row if h == ask_session.hash_session_token(RAW) else None),
            patch("core.v13.cognitive_os_rollout.get_rollout", return_value=self.rollout),
            patch.dict(os.environ, {"DOOM_COGNITIVE_OS": "1"}),
        ]
        for p in self._patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(self._patches)])
        self.client = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.client.cookies.set(ask_session.COOKIE_NAME, RAW)

    @staticmethod
    def headers(origin=DASH_ORIGIN, csrf=True):
        h = {"Origin": origin}
        if csrf:
            h["X-DOOM-CSRF"] = CSRF
        return h

    def post(self, pid, action="approve", body=None, **kw):
        with self.spy.hooks(), VERIFIED():
            return self.client.post(f"/api/v14/os/approvals/{pid}/{action}", headers=self.headers(**kw),
                                    json=body if body is not None else {"computer_session_id": COMPUTER_SESSION})

    def test_R1_list_requires_a_session_and_shows_display_only(self):
        pid = self.request()
        anonymous = TestClient(dash.app, base_url=DASH_ORIGIN).get("/api/v14/os/approvals", headers={"Origin": DASH_ORIGIN})
        self.assertEqual(anonymous.status_code, 401)
        r = self.client.get("/api/v14/os/approvals", headers={"Origin": DASH_ORIGIN})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["enabled"])
        self.assertEqual([a["pending_id"] for a in body["approvals"]], [pid])
        self.assertNotIn("plan_hash", r.text)

    def test_R2_approve_executes_exactly_once(self):
        pid = self.request()
        r = self.post(pid)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["status"], r.json()["executed"]), ("EXECUTED", True))
        self.assertEqual(self.clicks(), 1)
        again = self.post(pid)
        self.assertEqual(again.status_code, 404)
        self.assertEqual(self.clicks(), 1)

    def test_R3_boundary_applies_csrf_and_origin(self):
        pid = self.request()
        self.assertEqual(self.post(pid, csrf=False).status_code, 403)
        self.assertEqual(self.post(pid, origin="http://evil.example").status_code, 403)
        self.assertEqual(self.clicks(), 0)
        self.assertEqual(self.post(pid).status_code, 200)

    def test_R4_the_approving_owner_comes_only_from_the_session(self):
        pid = self.request()
        r = self.post(pid, body={"owner_id": self.ident.owner_id, "approver": self.ident.owner_id,
                                 "computer_session_id": COMPUTER_SESSION})
        self.assertEqual(r.status_code, 200)
        pid2 = self.request(self.plan(2))
        self.row["owner_id"] = "intruder"
        denied = self.post(pid2, body={"owner_id": self.ident.owner_id, "computer_session_id": COMPUTER_SESSION})
        self.assertEqual((denied.status_code, denied.json()["code"]), (403, "NOT_OWNER"))
        self.assertEqual(self.clicks(), 1)

    def test_R5_reject_route(self):
        pid = self.request()
        r = self.post(pid, action="reject", body={})
        self.assertEqual((r.status_code, r.json()["status"]), (200, "REJECTED"))
        self.assertEqual(self.post(pid).status_code, 404)
        self.assertEqual(self.clicks(), 0)

    def test_R6_disabled_or_not_ready_os_fails_closed(self):
        pid = self.request()
        with patch.dict(os.environ, {"DOOM_COGNITIVE_OS": ""}):
            off = self.post(pid)
        self.assertEqual((off.status_code, off.json()["error"]), (409, "COGNITIVE_OS_DISABLED"))
        self.rollout.shutdown()
        cold = self.post(pid)
        self.assertEqual((cold.status_code, cold.json()["error"]), (409, "COGNITIVE_OS_NOT_READY"))
        self.assertEqual(self.clicks(), 0)

    def test_R7_the_route_never_constructs_the_os(self):
        built = []
        self.rollout.shutdown()
        cold = CognitiveOSRollout(factory=lambda: built.append(1) or self.os)
        with patch("core.v13.cognitive_os_rollout.get_rollout", return_value=cold):
            r = self.client.get("/api/v14/os/approvals", headers={"Origin": DASH_ORIGIN})
            self.client.post("/api/v14/os/approvals/x/approve", headers=self.headers(), json={})
        self.assertEqual(built, [])
        self.assertEqual(r.json()["reason"], "COGNITIVE_OS_NOT_READY")

    def test_R8_wrong_computer_session_in_the_body_is_refused(self):
        pid = self.request()
        r = self.post(pid, body={"computer_session_id": "cs_forged"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.clicks(), 0)
        self.assertEqual(self.post(pid).status_code, 200)

    def test_R9_the_v8_authorize_route_cannot_approve_an_os_plan(self):
        pid = self.request()
        self.row["owner_id"] = OWNER
        with self.spy.hooks(), VERIFIED():
            r = self.client.post("/api/proactive/v8/authorize", headers=self.headers(),
                                 json={"plan_id": pid, "decision": "approve", "computer_session_id": COMPUTER_SESSION})
        self.assertNotEqual(r.json().get("status"), "SUCCESS")
        self.assertEqual(self.clicks(), 0)


class TestCrossProcessAndStatic(OSBase):

    def test_X1_another_process_cannot_approve_this_process_pending_plan(self):
        pid = self.request()
        code = ("import sys; sys.path.insert(0, %r)\n"
                "from core.v12.doom_os import DoomOS\n"
                "from unittest.mock import MagicMock\n"
                "d = DoomOS(owner_id=%r, session_id='s', orchestrator=MagicMock(), registry=MagicMock())\n"
                "r = d.approve_for_owner(%r, %r)\n"
                "print('RESULT', r.route, r.details.get('code'))\n") % (str(ROOT), OWNER, pid, self.ident.owner_id)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT),
                             env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=120)
        self.assertIn("RESULT rejected PENDING_NOT_FOUND", out.stdout, out.stderr[-300:])
        self.assertEqual(self.clicks(), 0)
        self.assertEqual(self.approve(pid).route, "approval")
        self.assertEqual(self.clicks(), 1)

    def test_S1_only_the_dashboard_calls_the_owner_approval_api(self):
        callers = set()
        for sub in ("core", "dashboard", "orchestration", "proactive", "tools"):
            for path in (ROOT / sub).rglob("*.py"):
                text = path.read_text(encoding="utf-8", errors="ignore")
                if "approve_for_owner(" in text or "reject_for_owner(" in text:
                    callers.add(path.relative_to(ROOT).as_posix())
        callers.discard("core/v12/doom_os.py")
        self.assertEqual(callers, {"dashboard/server.py"})

    def test_S2_the_plan_executor_is_a_single_function_called_by_both_approval_entries(self):
        src = (ROOT / "core" / "v12" / "doom_os.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "_run_approved_plan"]
        self.assertEqual(len(calls), 2)
        claims = src.count("claim_authorization(")
        self.assertEqual(claims, 1, "exactly one claim site in DoomOS")

    def test_S3_routes_take_the_owner_only_from_the_session(self):
        src = (ROOT / "dashboard" / "server.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "_v147_os_decide")
        seg = ast.get_source_segment(src, fn)
        self.assertIn("_v143_owner(request)", seg)
        self.assertNotIn('body.get("owner', seg)
        self.assertNotIn("session_id", seg.replace("_session", ""))


if __name__ == "__main__":
    unittest.main()
