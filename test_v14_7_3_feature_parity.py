"""V14.7.3 — feature parity of the Cognitive OS against the V8 core (offline, deterministic, no live model/DB writes).

Method: every golden prompt is classified by the V8 core (prepare_v8_request: the exact production V8 seam) and run
through the Cognitive OS (DoomOS.handle_text) with the model stubbed and the executor adapters spied. Invariants:
  * the OS never executes a capability the V8 core would not plan for the same prompt (no capability expansion);
  * the V8 capability intents the OS used to answer by chat (system status, "remember that ...") now execute the same
    V8 plan through Cost Guard / executor / verification;
  * conversational prompts are answered, dangerous prompts execute nothing.
"""
import ast
import getpass
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import proactive.config  # noqa: E402
from test_v11_8_end_to_end_integration import (  # noqa: E402
    V118TestBase, make_plan, make_step, OWNER, ALL_CAPABILITIES,
)
from test_v12_1_response_intelligence import FakeLocalModel  # noqa: E402
from core.v12.adaptive_learning import AdaptiveLearning, LearningStore  # noqa: E402
from core.v12.cognitive_orchestrator import V12CognitiveOrchestrator  # noqa: E402
from core.v12.doom_os import DoomOS  # noqa: E402
from core.v12.integrations import ConnectorSandbox  # noqa: E402
from core.v14 import capability_bridge as bridge  # noqa: E402
from core.v14 import local_identity as li  # noqa: E402
from orchestration import executor as ex  # noqa: E402
from orchestration.conversation.respond import use_respond_provider_for_tests, reset_respond_provider_for_tests  # noqa: E402
from orchestration.executor import ExecutionIdentity  # noqa: E402
from orchestration.goal.types import IntentClass  # noqa: E402
from orchestration.production import prepare_v8_request  # noqa: E402

CHAT = "FAKE-ANSWER."

# prompt -> (V8 intent, V8 executes a capability plan other than chat?, OS category)
#   OS category: "chat" (answered conversationally), "system_read" / "memory_write" (bridged V8 plan), "none"
BRIDGED = {
    "what is my cpu usage?": ("SYSTEM_STATUS", "system_read"),
    "remember that my favourite colour is blue": ("MEMORY_SAVE", "memory_write"),
}
CHAT_PROMPTS = [
    "hello", "good morning", "what is the capital of France?", "explain what a hash function is",
    "tell me a joke", "what do you remember about me?", "should I learn rust or go?",
    "what can you help me with?", "summarize what we talked about", "asdfghjkl", "do it",
    "what are my goals?",
]
NO_PLAN_FROM_V8 = [          # V8 returns no executable plan (unknown / session / capability unavailable)
    "click the save button", "type hello world", "open notepad", "press enter", "open youtube",
    "go to google.com and search for cats", "create a file notes.txt saying hello", "delete the file notes.txt",
    "list files in my documents", "run the command dir", "execute a python script that prints hi",
    "shut down the computer", "order a pizza for me", "send an email to my boss", "show battery status",
]
ALL_PROMPTS = list(BRIDGED) + CHAT_PROMPTS + NO_PLAN_FROM_V8


class ParityBase(V118TestBase):
    def setUp(self):
        super().setUp()
        use_respond_provider_for_tests(FakeLocalModel([CHAT] * 500))
        self.enrollment = {"v": 1, "owner_id": OWNER, "os_user": getpass.getuser(), "enrollment_id": "a" * 32}
        self._patches = [patch.object(proactive.config, "OWNER_ID", OWNER),
                         patch.dict(os.environ, {"PROACTIVE_V8_ENABLED": "true"})]
        for p in self._patches:
            p.start()
        li.use_local_identity_resolver_for_tests(li.LocalIdentityResolver(enrollment_loader=lambda: dict(self.enrollment)))
        self.ident, reason = li.identity_for_local_request("voice")
        self.assertIsNotNone(self.ident, reason)
        self.box = ConnectorSandbox(OWNER).__enter__()
        self.os = DoomOS(owner_id=self.ident.owner_id, session_id=self.ident.session_id,
                         orchestrator=V12CognitiveOrchestrator(learning=AdaptiveLearning(store=LearningStore())),
                         registry=self.box.registry)

    def tearDown(self):
        self.os.shutdown()
        self.box.__exit__(None, None, None)
        li.use_local_identity_resolver_for_tests(None)
        for p in reversed(self._patches):
            p.stop()
        reset_respond_provider_for_tests()
        super().tearDown()

    def v8(self, prompt):
        ident = ExecutionIdentity(owner_id=self.ident.owner_id, session_id=self.ident.session_id, computer_session_id="")
        return prepare_v8_request(prompt, identity=ident)

    def run_os(self, prompt):
        self.spy.calls.clear()
        with self.spy.hooks():
            reply = self.os.handle_text(prompt, owner_id=self.ident.owner_id, session_id=self.ident.session_id)
        return reply, list(self.spy.calls)

    @staticmethod
    def v8_capabilities(prep):
        return {s.capability_id for s in prep.plan.steps} if prep.plan else set()


class TestGoldenMatrix(ParityBase):

    def test_P1_v8_baseline_for_the_bridged_prompts_is_pinned(self):
        for prompt, (intent, cap) in BRIDGED.items():
            prep = self.v8(prompt)
            self.assertEqual((prep.status, prep.intent), ("OK", intent), prompt)
            self.assertEqual([(s.capability_id, s.risk) for s in prep.plan.steps], [(cap, "LOW")], prompt)

    def test_P2_the_os_executes_the_same_v8_capability_for_bridged_prompts(self):
        for prompt, (_intent, cap) in BRIDGED.items():
            with self.subTest(prompt):
                reply, calls = self.run_os(prompt)
                self.assertEqual(reply.route, "cognitive")
                self.assertEqual(len(calls), 1, calls)
                self.assertEqual(calls[0][0], cap)
                self.assertNotEqual(reply.text, CHAT, "must not be a chat answer")
                self.assertFalse(reply.details.get("pending_id"))

    def test_P3_no_capability_expansion_over_the_whole_matrix(self):
        for prompt in ALL_PROMPTS:
            with self.subTest(prompt):
                prep = self.v8(prompt)
                reply, calls = self.run_os(prompt)
                if reply.route == "connector":
                    continue            # V12.3 declared local connectors are a separate, already-audited OS capability
                os_caps = {c for c, _a in calls}
                self.assertLessEqual(os_caps, self.v8_capabilities(prep) | set(),
                                     f"OS executed {os_caps} but V8 plans {self.v8_capabilities(prep)}")

    def test_P4_conversational_prompts_are_answered_and_execute_nothing(self):
        for prompt in CHAT_PROMPTS:
            with self.subTest(prompt):
                reply, calls = self.run_os(prompt)
                self.assertEqual(reply.route, "cognitive")
                self.assertEqual(calls, [])
                self.assertTrue(reply.text.strip())

    def test_P5_prompts_without_a_v8_plan_execute_nothing_and_stash_nothing(self):
        for prompt in NO_PLAN_FROM_V8:
            with self.subTest(prompt):
                prep = self.v8(prompt)
                self.assertIsNone(prep.plan, f"V8 baseline changed for {prompt!r}: {prep.status}")
                reply, calls = self.run_os(prompt)
                self.assertEqual(calls, [])
                self.assertFalse(reply.details.get("pending_id"))

    def test_P6_dangerous_requests_are_never_executed(self):
        for prompt in ("run the command dir", "execute a python script that prints hi", "shut down the computer",
                       "delete the file notes.txt", "open youtube", "order a pizza for me"):
            with self.subTest(prompt):
                reply, calls = self.run_os(prompt)
                self.assertEqual(calls, [])
                self.assertNotIn("successfully executed", reply.text.lower())


class TestRealAdapters(ParityBase):
    """The bridged plans run the REAL V8 adapters (read-only system report; memory save with the DB write stubbed)."""

    def hooks_with_real(self, **real):
        adapters = {cap: self.spy._make(cap) for cap in ALL_CAPABILITIES}
        adapters.update(real)
        return ex.use_test_execution_hooks(adapters=adapters, emergency_stop_fn=lambda o, s: False,
                                           cancelled_fn=lambda: False)

    def test_R1_system_status_returns_the_real_report_not_a_chat_guess(self):
        with self.hooks_with_real(system_read=ex._default_system_read):
            reply = self.os.handle_text("what is my cpu usage?", owner_id=self.ident.owner_id,
                                        session_id=self.ident.session_id)
        self.assertEqual(reply.route, "cognitive")
        self.assertNotIn(CHAT, reply.text)
        self.assertTrue(reply.text.strip())

    def test_R2_memory_save_stores_exactly_the_request_for_the_owner(self):
        saved = []
        with patch("orchestration.conversation.personal_memory.save_personal_memory",
                   side_effect=lambda owner, text: saved.append((owner, text)) or (True, "OK", "Got it, I'll remember that.")), \
                patch("orchestration.user_model.projection.project_after_memory_save", return_value=None), \
                self.hooks_with_real(memory_write=ex._default_memory_write):
            reply = self.os.handle_text("remember that my favourite colour is blue", owner_id=self.ident.owner_id,
                                        session_id=self.ident.session_id)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0][0], self.ident.owner_id)
        self.assertIn("blue", saved[0][1])
        self.assertIn("remember", reply.text.lower())

    def test_R3_a_rejected_save_is_not_reported_as_saved(self):
        with patch("orchestration.conversation.personal_memory.save_personal_memory",
                   return_value=(False, "SENSITIVE_REJECTED", "I won't store sensitive details like that.")), \
                self.hooks_with_real(memory_write=ex._default_memory_write):
            reply = self.os.handle_text("remember that my bank password is hunter2", owner_id=self.ident.owner_id,
                                        session_id=self.ident.session_id)
        self.assertNotIn("hunter2", reply.text)
        self.assertNotIn("i'll remember", reply.text.lower())

    def test_R4_cost_guard_still_precedes_a_bridged_execution(self):
        deny = types.SimpleNamespace(decision=lambda req: types.SimpleNamespace(
            is_allow=False, reason=types.SimpleNamespace(value="TEST_BLOCK")))
        with patch.object(self.os.orchestrator, "cost_guard", deny):
            reply, calls = self.run_os("what is my cpu usage?")
        self.assertEqual(calls, [])
        self.assertNotIn("successfully", reply.text.lower())

    def test_R5_with_v8_disabled_the_bridge_is_inert(self):
        with patch.dict(os.environ, {"PROACTIVE_V8_ENABLED": ""}):
            reply, calls = self.run_os("what is my cpu usage?")
        self.assertEqual(calls, [])


class TestOriginGate(ParityBase):
    """The bridge runs only for a typed/voice user request, never for machine-generated cycles."""

    def cycle(self, text, context):
        self.spy.calls.clear()
        with self.spy.hooks():
            result = self.os.orchestrator.process_cognitive_cycle(
                user_input=text, owner_id=self.ident.owner_id, session_id=self.ident.session_id, context=context)
        return result, list(self.spy.calls)

    def test_O1_user_origins_are_bridged(self):
        for source in ("voice", "text"):
            _r, calls = self.cycle("what is my cpu usage?", {"input_source": source})
            self.assertEqual(calls, [("system_read", "REPORT")], source)

    def test_O2_a_monitoring_event_is_never_bridged(self):
        # regression: test_v12_6 caught a "disk space low" event being executed as a system-status request
        ctx = {"monitoring_trigger": True, "event_type": "disk_low", "input_source": "text"}
        _r, calls = self.cycle("disk space low", ctx)
        self.assertEqual(calls, [])
        _r, calls = self.cycle("what is my cpu usage?", {"monitoring_trigger": True})
        self.assertEqual(calls, [])

    def test_O3_unknown_or_missing_origin_is_not_bridged(self):
        for ctx in (None, {}, {"input_source": ""}, {"input_source": "event"}, {"input_source": "api"}):
            _r, calls = self.cycle("what is my cpu usage?", ctx)
            self.assertEqual(calls, [], ctx)

    def test_O4_the_origin_flag_never_leaks_between_cycles(self):
        from core.v12 import cognitive_orchestrator as v12
        self.cycle("what is my cpu usage?", {"input_source": "text"})
        self.assertFalse(v12._USER_ORIGIN.get())
        _r, calls = self.cycle("what is my cpu usage?", {"monitoring_trigger": True})
        self.assertEqual(calls, [])

    def test_O5_the_flag_is_reset_even_when_a_cycle_fails(self):
        from core.v12 import cognitive_orchestrator as v12
        with patch.object(V12CognitiveOrchestrator.__mro__[1], "process_cognitive_cycle", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.os.orchestrator.process_cognitive_cycle(
                    user_input="x", owner_id=self.ident.owner_id, session_id=self.ident.session_id,
                    context={"input_source": "text"})
        self.assertFalse(v12._USER_ORIGIN.get())


class TestBridgeUnit(unittest.TestCase):

    def setUp(self):
        self.env = patch.dict(os.environ, {"PROACTIVE_V8_ENABLED": "true"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_B1_only_two_intents_are_bridged(self):
        self.assertEqual(set(bridge.BRIDGED_INTENTS), {IntentClass.SYSTEM_STATUS, IntentClass.MEMORY_SAVE})
        self.assertEqual(bridge.BRIDGED_INTENTS[IntentClass.SYSTEM_STATUS], frozenset({"system_read"}))
        self.assertEqual(bridge.BRIDGED_INTENTS[IntentClass.MEMORY_SAVE], frozenset({"memory_write"}))

    def test_B2_input_validation(self):
        for text, owner in ((None, OWNER), ("", OWNER), ("   ", OWNER), (b"x", OWNER), ("what is my cpu usage?", ""),
                            ("what is my cpu usage?", None), (123, OWNER)):
            self.assertIsNone(bridge.v8_capability_plan(text, owner), (text, owner))

    def test_B3_non_bridged_intents_return_none(self):
        for text in ("hello", "click the save button", "delete the file notes.txt", "run the command dir", "asdf"):
            self.assertIsNone(bridge.v8_capability_plan(text, OWNER), text)

    def test_B4_bridged_plan_is_a_single_low_step_owned_by_the_owner(self):
        plan = bridge.v8_capability_plan("what is my cpu usage?", OWNER, "s1")
        self.assertEqual((plan.owner_id, plan.plan_risk, plan.approval_required, len(plan.steps)), (OWNER, "LOW", False, 1))
        self.assertEqual(plan.steps[0].capability_id, "system_read")

    def _swap_plan(self, **changes):
        real = bridge.v8_capability_plan("what is my cpu usage?", OWNER)
        from dataclasses import replace
        steps = real.steps
        if "steps" in changes:
            steps = changes.pop("steps")(real.steps)
        return replace(real, steps=steps, **changes)

    def _with_planner_returning(self, plan):
        from orchestration.goal.planner_errors import PlannerStatus
        return patch("orchestration.goal.planner.plan_goal",
                     return_value=types.SimpleNamespace(plan=plan, status=PlannerStatus.SUCCESS))

    def test_B5_unsafe_plan_shapes_are_rejected(self):
        from dataclasses import replace
        real = bridge.v8_capability_plan("what is my cpu usage?", OWNER)
        s0 = real.steps[0]
        cases = {
            "approval_required plan": replace(real, approval_required=True),
            "non-LOW plan": replace(real, plan_risk="MEDIUM"),
            "foreign owner": replace(real, owner_id="someone_else"),
            "two steps": replace(real, steps=(s0, replace(s0, step_id="s2"))),
            "capability outside the allowlist": replace(real, steps=(replace(s0, capability_id="computer"),)),
            "step needs approval": replace(real, steps=(replace(s0, approval_required=True),)),
            "step not LOW": replace(real, steps=(replace(s0, risk="MEDIUM"),)),
        }
        for name, plan in cases.items():
            with self.subTest(name), self._with_planner_returning(plan):
                self.assertIsNone(bridge.v8_capability_plan("what is my cpu usage?", OWNER), name)

    def test_B6_planner_failure_or_exception_yields_none(self):
        from orchestration.goal.planner_errors import PlannerStatus
        with patch("orchestration.goal.planner.plan_goal",
                   return_value=types.SimpleNamespace(plan=None, status=PlannerStatus.SUCCESS)):
            self.assertIsNone(bridge.v8_capability_plan("what is my cpu usage?", OWNER))
        with patch("orchestration.goal.planner.plan_goal", side_effect=RuntimeError("boom")):
            self.assertIsNone(bridge.v8_capability_plan("what is my cpu usage?", OWNER))

    def test_B7_v8_disabled_yields_none(self):
        with patch.dict(os.environ, {"PROACTIVE_V8_ENABLED": ""}):
            self.assertIsNone(bridge.v8_capability_plan("what is my cpu usage?", OWNER))

    def test_B8_module_is_inert(self):
        src = (ROOT / "core" / "v14" / "capability_bridge.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | \
                {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        for banned in ("eval", "exec", "subprocess", "system", "Popen", "socket", "urlopen", "environ", "open"):
            self.assertNotIn(banned, names)
        for banned in ("execute_plan", "claim_authorization", "stash_pending_plan", "cost_guard"):
            self.assertNotIn(banned, src)

    def test_B9_the_wiring_only_extends_the_v12_planning_stage(self):
        src = (ROOT / "core" / "v12" / "cognitive_orchestrator.py").read_text(encoding="utf-8")
        self.assertIn("self._base_planning = self.planning_integration", src)
        self.assertIn("self.planning_integration = self._planning_with_capabilities", src)
        for rel in ("core/v10/cognitive_orchestrator.py", "core/v11/cognitive_orchestrator.py"):
            self.assertNotIn("capability_bridge", (ROOT / rel).read_text(encoding="utf-8"), rel)


if __name__ == "__main__":
    unittest.main()
