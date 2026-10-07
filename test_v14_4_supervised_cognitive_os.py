"""V14.4 supervised Cognitive OS: D2/D3/D4, risk-tier matrix, lifecycle failures, supervision gate."""
import ast
import os
import sys
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from test_v11_8_end_to_end_integration import (  # noqa: E402
    V118TestBase, make_plan, make_step, planning_for, COMPUTER_SESSION, OWNER, SESSION,
)
from test_v12_1_response_intelligence import FakeLocalModel  # noqa: E402
from core.v12.adaptive_learning import AdaptiveLearning, LearningStore  # noqa: E402
from core.v12.cognitive_orchestrator import V12CognitiveOrchestrator  # noqa: E402
from core.v12.doom_os import DoomOS  # noqa: E402
from core.v12.integrations import ConnectorSandbox  # noqa: E402
from core.v13 import cognitive_os_rollout as rollout_mod  # noqa: E402
from core.v13.cognitive_os_rollout import CognitiveOSRollout  # noqa: E402
from core.v14 import supervision, security_audit  # noqa: E402
from orchestration.conversation.respond import use_respond_provider_for_tests, reset_respond_provider_for_tests  # noqa: E402

VERIFIED_SESSION = patch("orchestration.authorization.verified_computer_session_id",
                         side_effect=lambda o, cs: (cs, "OK"))


def click_plan(goal="ag_v144", risk="MEDIUM", name="Save", **kw):
    return make_plan([make_step("s1", "computer", "CLICK", [("name", name)], risk=risk, approval=True, **kw)],
                     goal_id=goal, plan_risk=risk, approval=True, computer_session_id=COMPUTER_SESSION)


class OSBase(V118TestBase):
    def setUp(self):
        super().setUp()
        use_respond_provider_for_tests(FakeLocalModel(["ok."] * 50))
        self.box = ConnectorSandbox(OWNER).__enter__()
        self.os = DoomOS(owner_id=OWNER, session_id=SESSION,
                         orchestrator=V12CognitiveOrchestrator(learning=AdaptiveLearning(store=LearningStore())),
                         registry=self.box.registry)
        self.plan_calls = []

    def tearDown(self):
        self.os.shutdown()
        self.box.__exit__(None, None, None)
        reset_respond_provider_for_tests()
        super().tearDown()

    def request(self, text, plan, **kw):
        """First phase: plan + (maybe) stash. Returns the reply."""
        self.plan_calls.clear()

        def planner(*a, **k):
            self.plan_calls.append(1)
            return planning_for(plan)
        with self.spy.hooks(), patch.object(self.os.orchestrator, "planning_integration", side_effect=planner), \
                VERIFIED_SESSION:
            return self.os.handle_text(text, **kw)

    def approve(self, pending, **kw):
        with self.spy.hooks(), VERIFIED_SESSION:
            return self.os.approve(pending, computer_session_id=COMPUTER_SESSION, **kw)


# --------------------------------------------------------------------------------------------
# D2: approval executes the approved plan, never a re-plan
# --------------------------------------------------------------------------------------------
class TestD2NoReplanAfterApproval(OSBase):

    def test_D2_1_planner_runs_once_and_the_approved_plan_executes(self):
        reply = self.request("click save", click_plan())
        pending = reply.details["pending_id"]
        self.assertTrue(pending)
        self.assertEqual(self.spy.calls, [])
        self.assertEqual(self.plan_calls, [1])
        self.plan_calls.clear()
        with patch.object(self.os.orchestrator, "planning_integration",
                          side_effect=AssertionError("planner must not run after approval")):
            done = self.approve(pending)
        self.assertTrue(done.details["success"])
        self.assertEqual(self.spy.calls, [("computer", "CLICK")])

    def test_D2_2_a_different_replan_cannot_substitute_the_approved_action(self):
        reply = self.request("click save", click_plan(name="Save"))
        pending = reply.details["pending_id"]
        evil = click_plan(goal="ag_v144_evil", name="Delete everything")
        seen = []
        self.spy.overrides["computer"] = lambda step, plan: (
            seen.append(dict(step.parameters)) or "SUCCESS")
        with patch.object(self.os.orchestrator, "planning_integration", return_value=planning_for(evil)):
            done = self.approve(pending)
        self.assertTrue(done.details["success"])
        self.assertEqual(seen, [{"name": "Save"}], "the approved step ran, not the substituted one")

    def test_D2_3_approved_plan_must_match_hash_owner_and_session(self):
        orch = self.os.orchestrator
        plan = click_plan()
        good = plan.plan_hash
        for label, kwargs in {
            "hash": dict(authorized_plan_hash="0" * 64, approved_plan=plan, owner_id=OWNER, session_id=SESSION),
            "owner": dict(authorized_plan_hash=good, approved_plan=plan, owner_id="someone_else", session_id=SESSION),
            "session": dict(authorized_plan_hash=good, approved_plan=plan, owner_id=OWNER, session_id="other"),
        }.items():
            self.spy.calls.clear()
            with self.subTest(label), self.spy.hooks():
                result = orch.process_cognitive_cycle(user_input="click save", computer_session_id=COMPUTER_SESSION,
                                                      **kwargs)
            self.assertEqual(self.spy.calls, [], f"{label}: nothing executes on a mismatch")
            self.assertNotIn("successfully executed", result["response_text"].lower())

    def test_D2_4_source_has_no_replan_in_approve(self):
        src = (ROOT / "core" / "v12" / "doom_os.py").read_text(encoding="utf-8")
        tree = ast.parse(src)

        def fn(name):
            return ast.get_source_segment(src, next(n for n in ast.walk(tree)
                                                    if isinstance(n, ast.FunctionDef) and n.name == name))
        # V14.7.1: every approval entry funnels into ONE executor of the approved plan.
        runner = fn("_run_approved_plan")
        self.assertIn("approved_plan=claim.plan", runner)
        self.assertIn("authorized_plan_hash=claim.authorized_plan_hash", runner)
        self.assertNotIn("planning_integration", runner)
        self.assertIn("self._run_approved_plan(", fn("approve"))
        self.assertIn("self._run_approved_plan(", fn("approve_for_owner"))


# --------------------------------------------------------------------------------------------
# D3: V10 never approves its own plan
# --------------------------------------------------------------------------------------------
class TestD3V10NoSelfApproval(unittest.TestCase):

    def test_D3_1_v10_never_calls_claim_authorization(self):
        src = (ROOT / "core" / "v10" / "cognitive_orchestrator.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        names |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        self.assertNotIn("claim_authorization", names)
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
        self.assertNotIn("claim_authorization", imported)

    def test_D3_2_no_other_cognitive_orchestrator_self_claims(self):
        for rel in ("core/v11/cognitive_orchestrator.py", "core/v12/cognitive_orchestrator.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("claim_authorization(", src, rel)

    def test_D3_3_only_the_approval_channel_claims(self):
        """claim_authorization is called only by the explicit approve paths."""
        callers = []
        for path in (ROOT / "core").rglob("*.py"):
            if "claim_authorization(" in path.read_text(encoding="utf-8", errors="ignore"):
                callers.append(path.relative_to(ROOT).as_posix())
        self.assertEqual(sorted(callers), ["core/v12/doom_os.py"], callers)


# --------------------------------------------------------------------------------------------
# D4: legacy resume re-approval is tokenized and requester-bound
# --------------------------------------------------------------------------------------------
class TestD4LegacyResume(unittest.TestCase):

    def setUp(self):
        from core import task_engine as te
        self.te = te
        self.engine = te.TaskEngine.__new__(te.TaskEngine)
        self.engine._active_task = types.SimpleNamespace(task_id="task_x")

    def test_D4_1_pending_has_token_and_requester_binding(self):
        token = self.te._LEGACY_REQUESTER.set({"owner_id": "o1", "session_id": "s1"})
        try:
            pending, op = self.engine._new_pending_approval("terminal_execute", {"command": "dir"})
        finally:
            self.te._LEGACY_REQUESTER.reset(token)
        self.assertEqual(pending["operation_token"], op)
        self.assertEqual(len(op), 32)
        self.assertEqual((pending["requester_owner"], pending["requester_session"]), ("o1", "s1"))
        self.assertTrue(pending["timestamp"])

    def test_D4_2_tokens_are_unguessable_and_unique(self):
        tokens = {self.engine._new_pending_approval("t", {"a": 1})[1] for _ in range(50)}
        self.assertEqual(len(tokens), 50)

    def test_D4_3_resume_uses_the_single_constructor(self):
        src = (ROOT / "core" / "task_engine.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        for fn in ("require_user_approval", "resume_task"):
            node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == fn)
            self.assertIn("_new_pending_approval", ast.get_source_segment(src, node), fn)
            seg = ast.get_source_segment(src, node)
            self.assertNotIn('"operation_token"', seg, f"{fn} must not hand-build a pending call")

    def test_D4_4_resume_route_runs_under_request_identity(self):
        src = (ROOT / "dashboard" / "server.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "resume_task")
        seg = ast.get_source_segment(src, node)
        self.assertIn("legacy_request_identity", seg)
        self.assertIn("task_engine.resume_task", seg)


# --------------------------------------------------------------------------------------------
# Risk-tier matrix
# --------------------------------------------------------------------------------------------
class TestRiskTiers(OSBase):

    def test_T1_read_only_conversation_runs_without_approval(self):
        with self.spy.hooks():
            reply = self.os.handle_text("What is the capital of France?")
        self.assertEqual(reply.route, "cognitive")
        self.assertFalse(reply.details.get("pending_id"))
        self.assertEqual(self.spy.calls, [])

    def test_T2_low_risk_plan_runs_directly(self):
        plan = make_plan([make_step("s1", "conversation", "RESPOND", [("text", "x")])], goal_id="ag_v144_low")
        reply = self.request("say x", plan)
        self.assertFalse(reply.details.get("pending_id"))
        self.assertEqual(self.spy.calls.count(("conversation", "RESPOND")), 1)

    def test_T3_medium_plan_waits_for_approval_and_does_nothing(self):
        reply = self.request("click save", click_plan())
        self.assertTrue(reply.details["pending_id"])
        self.assertIn("needs your approval", reply.text)
        self.assertEqual(self.spy.calls, [])

    def test_T4_high_and_critical_computer_plans_are_not_auto_approvable(self):
        for risk in ("HIGH", "CRITICAL"):
            with self.subTest(risk):
                self.spy.calls.clear()
                reply = self.request("click save", click_plan(goal=f"ag_v144_{risk}", risk=risk))
                self.assertEqual(self.spy.calls, [], "nothing runs without an explicit approval")
                pending = reply.details.get("pending_id")
                if pending:
                    # even if stashed, approval from another session cannot run it
                    self.assertEqual(self.approve(pending, session_id="intruder").route, "rejected")
                    self.assertEqual(self.spy.calls, [])

    def test_T5_cost_guard_denies_unattested_capability(self):
        plan = make_plan([make_step("s1", "world_act", "RUN", [("title", "x")], risk="HIGH")],
                         goal_id="ag_v144_cost", plan_risk="HIGH")
        reply = self.request("run job", plan)
        self.assertIn("zero-cost policy", reply.text)
        self.assertEqual(self.spy.calls, [])
        self.assertFalse(reply.details.get("pending_id"))

    def test_T6_browser_plan_is_blocked(self):
        plan = make_plan([make_step("s1", "browser", "NAVIGATE", [("url", "https://example.com")], risk="MEDIUM")],
                         goal_id="ag_v144_browser", plan_risk="MEDIUM")
        reply = self.request("open example", plan)
        self.assertEqual(self.spy.calls, [])
        self.assertFalse(reply.details.get("pending_id"))


# --------------------------------------------------------------------------------------------
# Approval lifecycle failures
# --------------------------------------------------------------------------------------------
class TestApprovalLifecycle(OSBase):

    def _pending(self):
        return self.request("click save", click_plan()).details["pending_id"]

    def test_L1_approved_executes_exactly_once(self):
        pending = self._pending()
        done = self.approve(pending)
        self.assertEqual((done.route, done.details["success"]), ("approval", True))
        self.assertEqual(self.spy.calls, [("computer", "CLICK")])

    def test_L2_replay_of_a_used_approval_is_rejected(self):
        pending = self._pending()
        self.approve(pending)
        again = self.approve(pending)
        self.assertEqual(again.route, "rejected")
        self.assertEqual(self.spy.calls, [("computer", "CLICK")], "replay never executes twice")

    def test_L3_rejected_or_unknown_reference_never_executes(self):
        self._pending()
        for ref in ("", "nope", "pend_" + "0" * 24):
            self.assertEqual(self.approve(ref).route, "rejected")
        self.assertEqual(self.spy.calls, [])

    def test_L4_expired_approval_does_not_execute(self):
        pending = self._pending()
        from orchestration import authorization as auth
        future = time.time() + auth.AUTHORIZATION_TTL_SECONDS + 5
        with patch.object(auth.time, "time", return_value=future):
            done = self.approve(pending)
        self.assertEqual(done.route, "rejected")
        self.assertEqual(self.spy.calls, [])

    def test_L5_wrong_owner_or_session_cannot_approve(self):
        pending = self._pending()
        self.assertEqual(self.approve(pending, owner_id="intruder").route, "rejected")
        self.assertEqual(self.approve(pending, session_id="other").route, "rejected")
        self.assertEqual(self.spy.calls, [])

    def test_L6_session_loss_computer_session_not_verified(self):
        pending = self._pending()
        with self.spy.hooks(), patch("orchestration.authorization.verified_computer_session_id",
                                     side_effect=lambda o, cs: ("", "NO_SESSION")):
            done = self.os.approve(pending, computer_session_id=COMPUTER_SESSION)
        self.assertEqual(done.route, "rejected")
        self.assertEqual(self.spy.calls, [])

    def test_L7_wrong_computer_session_is_rejected(self):
        pending = self._pending()
        with self.spy.hooks(), VERIFIED_SESSION:
            done = self.os.approve(pending, computer_session_id="cs_forged")
        self.assertEqual(done.route, "rejected")
        self.assertEqual(self.spy.calls, [])

    def test_L8_execution_failure_is_reported_and_not_retried(self):
        pending = self._pending()
        self.spy.overrides["computer"] = "STEP_FAILED"
        done = self.approve(pending)
        self.assertFalse(done.details["success"])
        self.assertEqual(self.spy.calls.count(("computer", "CLICK")), 1, "no silent retry")
        self.assertEqual(self.approve(pending).route, "rejected")
        self.assertEqual(self.spy.calls.count(("computer", "CLICK")), 1)

    def test_L9_verification_failure_fails_closed(self):
        plan = make_plan([make_step("s1", "computer", "CLICK", [("name", "Save")], risk="MEDIUM", approval=True,
                                    verification_required=True, verification_type="TARGET_EXISTS")],
                         goal_id="ag_v144_verify", plan_risk="MEDIUM", approval=True,
                         computer_session_id=COMPUTER_SESSION)
        pending = self.request("click save", plan).details["pending_id"]
        self.spy.overrides["verification"] = "VERIFICATION_FAILED"
        done = self.approve(pending)
        self.assertFalse(done.details["success"])
        self.assertNotIn("successfully", done.text.lower())

    def test_L10_plan_mutation_after_stash_is_not_executed(self):
        """The stashed plan is server-side; a different plan under the same pending id cannot run."""
        pending = self._pending()
        other = click_plan(goal="ag_v144_other", name="Other")
        with self.spy.hooks(), VERIFIED_SESSION:
            result = self.os.orchestrator.process_cognitive_cycle(
                user_input="click save", owner_id=OWNER, session_id=SESSION,
                authorized_plan_hash=click_plan().plan_hash, approved_plan=other,
                computer_session_id=COMPUTER_SESSION)
        self.assertEqual(self.spy.calls, [])
        self.assertNotIn("successfully executed", result["response_text"].lower())
        self.assertTrue(pending)

    def test_L11_identity_revocation_blocks_stale_pending_approval(self):
        pending = self._pending()
        from orchestration import authorization as auth
        with patch.object(auth, "claim_authorization", return_value=(None, "IDENTITY_REVOKED")):
            done = self.approve(pending)
        self.assertEqual(done.route, "rejected")
        self.assertEqual(self.spy.calls, [])


# --------------------------------------------------------------------------------------------
# Supervision gate
# --------------------------------------------------------------------------------------------
class TestSupervisionGate(unittest.TestCase):

    def ident(self, owner=OWNER, session=SESSION):
        return types.SimpleNamespace(owner_id=owner, session_id=session)

    def test_G1_healthy_process_passes(self):
        report = supervision.check_supervision(self.ident())
        self.assertTrue(report.ok, report.violations)

    def test_G2_incomplete_identity_is_a_violation(self):
        for ident in (None, self.ident(owner=""), self.ident(session="")):
            self.assertEqual(supervision.check_supervision(ident).violations, ("IDENTITY_REQUIRED",))

    def test_G3_browser_enabled_is_a_violation(self):
        with patch("proactive.computer.policy.browser_allowed", return_value=True):
            self.assertIn("BROWSER_ENABLED", supervision.check_supervision(self.ident()).violations)

    def test_G4_unquarantined_shell_is_a_violation(self):
        from core.v14 import tool_quarantine
        for tool in supervision._SHELL_PROBES:
            trimmed = {k: v for k, v in tool_quarantine.QUARANTINED_TOOLS.items() if k != tool}
            with self.subTest(tool), patch.object(tool_quarantine, "QUARANTINED_TOOLS", trimmed):
                self.assertIn("SHELL_NOT_QUARANTINED", supervision.check_supervision(self.ident()).violations)

    def test_G13_probes_write_no_audit_events(self):
        """V14.4.1: the gate is read-only; a healthy check records nothing (esp. no LEGACY_TOOL denials)."""
        security_audit.clear_for_tests()
        for _ in range(25):
            self.assertTrue(supervision.check_supervision(self.ident()).ok)
        self.assertEqual(security_audit.recent(), [])

    def test_G14_gate_result_is_independent_of_an_authorized_tool_scope(self):
        from core.v14 import tool_quarantine
        security_audit.clear_for_tests()
        with tool_quarantine.authorized_tool_scope("owner workstation request"):
            self.assertTrue(supervision.check_supervision(self.ident()).ok)
        self.assertEqual(security_audit.recent(), [], "no ALLOW/DENY record from a probe")

    def test_G15_quarantine_itself_is_unchanged_and_still_audits_real_use(self):
        from core.v14 import tool_quarantine
        security_audit.clear_for_tests()
        for tool, capability in (("terminal_execute", "shell"), ("coding_run_python", "python_exec"),
                                 ("computer_open_app", "app_launch_shell"), ("system_lock_pc", "subprocess")):
            self.assertEqual(tool_quarantine.check(tool), capability)
        self.assertIsNone(tool_quarantine.check("a_read_only_tool"))
        denies = [e for e in security_audit.recent() if e["event"] == "LEGACY_TOOL" and e["decision"] == "DENY"]
        self.assertEqual(len(denies), 4, "real quarantine decisions are still recorded")
        with tool_quarantine.authorized_tool_scope("owner request"):
            self.assertIsNone(tool_quarantine.check("terminal_execute"))
        self.assertEqual(security_audit.recent()[-1]["decision"], "ALLOW")

    def test_G5_open_cost_guard_is_a_violation(self):
        from core.cost_guard import cost_guard
        allow = types.SimpleNamespace(is_allow=True)
        with patch.object(cost_guard, "decision", return_value=allow):
            self.assertIn("COST_GUARD_OPEN", supervision.check_supervision(self.ident()).violations)

    def test_G6_missing_claim_gate_is_a_violation(self):
        from orchestration import executor
        with patch.object(executor, "_consume_execution_claim", None):
            self.assertIn("EXECUTOR_CLAIM_GATE_MISSING", supervision.check_supervision(self.ident()).violations)

    def test_G7_strict_mode_detects_test_hooks(self):
        from orchestration import executor
        with patch.object(executor, "_test_hooks_engaged", return_value=True):
            self.assertIn("EXECUTOR_TEST_HOOKS_ACTIVE",
                          supervision.check_supervision(self.ident(), strict_hooks=True).violations)
            self.assertTrue(supervision.check_supervision(self.ident()).ok)

    def test_G8_probe_exceptions_fail_closed(self):
        with patch("proactive.computer.policy.browser_allowed", side_effect=RuntimeError("x")):
            self.assertIn("BROWSER_ENABLED", supervision.check_supervision(self.ident()).violations)

    def test_G9_gate_does_not_change_state(self):
        from orchestration import executor
        before = (len(executor._CLAIMS), os.environ.get("PROACTIVE_COMPUTER_ENABLED"),
                  os.environ.get("DOOM_COGNITIVE_OS"))
        for _ in range(20):
            supervision.check_supervision(self.ident())
        self.assertEqual(before, (len(executor._CLAIMS), os.environ.get("PROACTIVE_COMPUTER_ENABLED"),
                                  os.environ.get("DOOM_COGNITIVE_OS")))

    def test_G10_gate_is_cheap(self):
        supervision.check_supervision(self.ident())
        t = time.perf_counter()
        for _ in range(50):
            supervision.check_supervision(self.ident())
        self.assertLess((time.perf_counter() - t) / 50 * 1000, 25.0, "ms per request")

    def test_G11_violation_is_audited_with_a_fixed_code_only(self):
        security_audit.clear_for_tests()
        with patch("proactive.computer.policy.browser_allowed", return_value=True):
            supervision.enforce(self.ident())
        events = [e for e in security_audit.recent() if e["event"] == "SUPERVISION"]
        self.assertEqual((events[-1]["decision"], events[-1]["reason"]), ("DENY", "BROWSER_ENABLED"))
        self.assertNotIn(OWNER, str(events))

    def test_G12_module_is_inert_no_shell_network_or_exec(self):
        src = (ROOT / "core" / "v14" / "supervision.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | \
                {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        for banned in ("eval", "exec", "subprocess", "system", "Popen", "socket", "urlopen", "requests", "environ"):
            self.assertNotIn(banned, names)


class TestRolloutSupervision(unittest.TestCase):

    def setUp(self):
        self.created = []
        self.fake = MagicMock()
        self.fake.handle_text.return_value = types.SimpleNamespace(text="cognitive reply")
        self.rollout = CognitiveOSRollout(factory=lambda: (self.created.append(1), self.fake)[1])
        self.v8 = MagicMock(return_value="v8 reply")
        self.env = patch.dict(os.environ, {"DOOM_COGNITIVE_OS": "1"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def ident(self):
        return types.SimpleNamespace(owner_id=OWNER, session_id=SESSION)

    def test_R1_healthy_routes_to_the_cognitive_os(self):
        r = self.rollout.route("hi", "en", "text", self.v8, identity=self.ident())
        self.assertEqual((r.route, r.text), ("cognitive", "cognitive reply"))
        self.v8.assert_not_called()

    def test_R2_violation_falls_back_to_v8_without_touching_the_os(self):
        with patch("proactive.computer.policy.browser_allowed", return_value=True):
            r = self.rollout.route("hi", "en", "text", self.v8, identity=self.ident())
        self.assertEqual((r.route, r.text), ("v8_fallback", "v8 reply"))
        self.assertEqual(r.detail, "SUPERVISION:BROWSER_ENABLED")
        self.assertEqual(self.created, [], "the OS was never built or run")
        self.fake.handle_text.assert_not_called()

    def test_R3_off_mode_never_consults_the_gate(self):
        with patch.dict(os.environ, {"DOOM_COGNITIVE_OS": ""}), \
                patch.object(supervision, "enforce", side_effect=AssertionError("gate in off mode")):
            r = self.rollout.route("hi", "en", "text", self.v8, identity=self.ident())
        self.assertEqual(r.route, "v8")

    def test_R4_incomplete_identity_falls_back(self):
        bad = types.SimpleNamespace(owner_id="", session_id=SESSION)
        r = self.rollout.route("hi", "en", "text", self.v8, identity=bad)
        self.assertEqual((r.route, r.detail), ("v8_fallback", "SUPERVISION:IDENTITY_REQUIRED"))

    def test_R6_repeated_cognitive_requests_do_not_flood_the_audit_buffer(self):
        """V14.4.1 regression: 4 quarantine-denied events per request used to evict real audit history."""
        security_audit.clear_for_tests()
        marker = security_audit.record("SENTINEL", "ALLOW", "KEEP_ME")
        for i in range(security_audit.MAX_EVENTS // 2):
            r = self.rollout.route(f"hi {i}", "en", "text", self.v8, identity=self.ident())
            self.assertEqual(r.route, "cognitive")
        events = security_audit.recent()
        self.assertEqual([e for e in events if e["event"] == "LEGACY_TOOL"], [])
        self.assertEqual(len(events), 1, "healthy requests add no audit events at all")
        self.assertEqual(events[0]["reason"], marker["reason"], "earlier history is not evicted")

    def test_R5_a_fallback_runs_exactly_one_pipeline(self):
        with patch("proactive.computer.policy.browser_allowed", return_value=True):
            self.rollout.route("hi", "en", "text", self.v8, identity=self.ident())
        self.assertEqual(self.v8.call_count, 1)
        self.fake.handle_text.assert_not_called()


if __name__ == "__main__":
    unittest.main()
