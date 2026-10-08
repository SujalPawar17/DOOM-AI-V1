#!/usr/bin/env python
"""V14.9.1 — Work Context wired into the reasoning context (Context Fusion caller-context slot +
the RESPOND prompt), without touching V10/V11/V12 internals, Cost Guard, authorization/approval, or
the truthfulness guard.

Covers the 15 required scenarios: no Work Context; Work Context present; "what am I working on";
"recently"; "status of"; explicit task + IDE; conflicting fields; unknown IDE; no project; research
activity; no authorization/execution-permission/approval created; truthfulness guard still
authoritative; unchanged V10/V11/V12 behaviour without Work Context.

Run with the project's default Python; the end-to-end tests additionally need Postgres like
test_v11_8_end_to_end_integration.py / test_v12_1_response_intelligence.py.
"""
import inspect
import os
import sys
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ["PROACTIVE_V8_ENABLED"] = "true"
os.environ["PROACTIVE_V828_GOAL_EXPERIENCE_ENABLED"] = "true"
os.environ["PROACTIVE_V827_USER_MODEL_ENABLED"] = "true"

from core.v14 import work_context as wc  # noqa: E402
from core.v14 import request_triage as rt  # noqa: E402
from core.v12.doom_os import DoomOS  # noqa: E402
from models.base_provider import LLMResponse  # noqa: E402
from models.ollama_provider import OllamaProvider  # noqa: E402
from orchestration.conversation.respond import (  # noqa: E402
    use_respond_provider_for_tests, reset_respond_provider_for_tests,
)
from orchestration.conversation.context import clear_conversation_thread  # noqa: E402
from test_v11_8_end_to_end_integration import V118TestBase, OWNER, SESSION  # noqa: E402
from core.v12.cognitive_orchestrator import V12CognitiveOrchestrator  # noqa: E402
from core.v12.response_intelligence import (  # noqa: E402
    ResponseIntelligence, ResponseIntent, ResponseSource, ComposedResponse,
)


class CaptureModel(OllamaProvider):
    """Real OllamaProvider (localhost) subclass, deterministic generation; captures the exact
    system_prompt the model would see, like test_v12_1_response_intelligence.py's FakeLocalModel."""

    def __init__(self, reply="Paris."):
        super().__init__()
        self.reply = reply
        self.last_system = None
        self.calls = 0

    def _generate(self, prompt, system_prompt="", tools=None, temperature=0.7, **kwargs):
        self.last_system = system_prompt
        self.calls += 1
        return LLMResponse(self.reply, [], "ollama/llama3")


class FusionTestBase(V118TestBase):
    def setUp(self):
        super().setUp()
        self.orchestrator = V12CognitiveOrchestrator()
        self.store = wc.WorkContextStore()
        wc.use_work_context_store_for_tests(self.store)
        clear_conversation_thread(OWNER, SESSION)

    def tearDown(self):
        reset_respond_provider_for_tests()
        wc.use_work_context_store_for_tests(None)
        clear_conversation_thread(OWNER, SESSION)
        super().tearDown()

    def ask(self, text, model: CaptureModel):
        use_respond_provider_for_tests(model)
        ctx = DoomOS._caller_context("text")
        return self.run_cycle(text, context=ctx)


# -- 1. Normal question with no Work Context -------------------------------------------------------
class TestNoWorkContext(FusionTestBase):
    def test_1_no_work_context_block_and_unchanged_caller_context_shape(self):
        model = CaptureModel()
        result = self.ask("What is the capital of France?", model)
        self.assertEqual(result["response_text"], "Paris.")
        self.assertNotIn("<work_context>", model.last_system)
        self.assertEqual(DoomOS._caller_context("text"), {"input_source": "text"})


# -- 2. Question using current Work Context ----------------------------------------------------------
class TestWorkContextPresent(FusionTestBase):
    def test_2_work_context_reaches_the_actual_model_prompt(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "Voice/dashboard verification")
        self.store.update_field("branch", "DOOM-V14-2", wc.Evidence.GIT, confidence=0.9)
        model = CaptureModel("I can see you're working on that.")
        self.ask("Can you summarize what's going on?", model)
        self.assertIn("<work_context>", model.last_system)
        self.assertIn("Current task: Voice/dashboard verification", model.last_system)
        self.assertIn("Branch: DOOM-V14-2", model.last_system)
        self.assertIn(wc.WORK_CONTEXT_TRUTHFULNESS_NOTICE, model.last_system)

    def test_2_work_context_also_reaches_v10_context_fusion(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the dashboard")
        ctx = DoomOS._caller_context("voice")
        model = CaptureModel()
        result = self.ask("What is the capital of France?", model)
        fused = result["stages"]["context_fusion"]["fused_context"]
        self.assertIn("current task=the dashboard", fused.context.get("work_context", ""))
        self.assertEqual(fused.provenance["work_context"].source, "caller_context")


# -- 3/4/5. Deterministic current/recent/status queries are unaffected by the new integration --------
class TestDeterministicQueriesUnaffected(FusionTestBase):
    def test_3_what_am_i_working_on(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the dashboard")
        self.assertEqual(rt.classify("What am I working on?"), rt.TriageKind.WORK_QUERY_CURRENT)
        with patch("core.v14.work_context.refresh_from_ide"):
            text = rt.triage("What am I working on?").text
        self.assertIn("the dashboard", text)

    def test_4_what_did_i_work_on_recently(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "task A")
        self.store.set_user_task(wc.ActivityType.RESEARCH, "task B")
        self.assertEqual(rt.classify("What did I work on recently?"), rt.TriageKind.WORK_QUERY_RECENT)
        text = rt.triage("What did I work on recently?").text
        self.assertIn("task A", text)
        self.assertNotIn("task B", text)  # current, not recent

    def test_5_whats_the_status_of_my_current_work(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the dashboard")
        self.assertEqual(rt.classify("What's the status of my current work?"), rt.TriageKind.WORK_QUERY_STATUS)
        with patch("core.v14.work_context.refresh_from_ide"):
            text = rt.triage("What's the status of my current work?").text
        self.assertIn("Progress unavailable", text)

    def test_3_4_5_never_reach_the_model(self):
        model = CaptureModel()
        use_respond_provider_for_tests(model)
        for q in ("What am I working on?", "What did I work on recently?", "What's the status of X?"):
            with patch("core.v14.work_context.refresh_from_ide"):
                rt.triage(q)
        self.assertEqual(model.calls, 0, "deterministic work queries must never invoke the local model")


# -- 6. Explicit user task + IDE context coexist -----------------------------------------------------
class TestExplicitTaskPlusIde(FusionTestBase):
    def test_6_user_task_and_ide_fields_both_appear(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the authentication module")
        self.store.update_field("ide", "VS Code", wc.Evidence.IDE, confidence=0.8)
        self.store.update_field("workspace", "DOOM", wc.Evidence.IDE, confidence=0.8)
        self.store.update_field("current_file", "auth.py", wc.Evidence.IDE, confidence=0.8)
        block = wc.render_prompt_block()
        self.assertIn("Current task: the authentication module", block)
        self.assertIn("IDE: VS Code", block)
        self.assertIn("Current file: auth.py", block)
        self.assertIn("Evidence: USER, IDE", block)


# -- 7. Conflicting user task and IDE context ----------------------------------------------------------
class TestConflictingEvidence(FusionTestBase):
    def test_7_different_fields_both_shown_truthfully_not_merged_or_hidden(self):
        # The user's stated task and the IDE's workspace can legitimately name different things
        # (e.g. researching one topic while a different project happens to be open). Work Context
        # does not try to reconcile them into one "truth" -- it reports both, each under its own
        # evidence label, and leaves reconciliation to the reader.
        self.store.set_user_task(wc.ActivityType.RESEARCH, "local AI memory architectures")
        self.store.update_field("workspace", "SomeOtherProject", wc.Evidence.IDE, confidence=0.8)
        block = wc.render_prompt_block()
        self.assertIn("Current task: local AI memory architectures", block)
        self.assertIn("Workspace: SomeOtherProject", block)
        self.assertIn("USER", block)
        self.assertIn("IDE", block)

    def test_7_same_field_conflict_resolves_by_precedence_and_only_the_winner_is_rendered(self):
        self.store.update_field("workspace", "DOOM", wc.Evidence.IDE, confidence=0.8)
        changed = self.store.update_field("workspace", "RememberedProject", wc.Evidence.MEMORY, confidence=0.5)
        self.assertFalse(changed)
        line = wc.compact_line()
        self.assertIn("workspace=DOOM", line)
        self.assertNotIn("RememberedProject", line)
        self.assertIn("evidence=IDE", line)
        self.assertNotIn("MEMORY", line)


# -- 8. Unknown IDE context -----------------------------------------------------------------------------
class TestUnknownIdeContext(FusionTestBase):
    def test_8_missing_ide_fields_are_simply_absent_never_a_placeholder(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the dashboard")
        block = wc.render_prompt_block()
        for banned in ("IDE: unknown", "IDE: None", "Workspace: unknown", "IDE:\n"):
            self.assertNotIn(banned, block)
        self.assertNotIn("IDE:", block)  # IDE was never set at all


# -- 9. No current project -------------------------------------------------------------------------------
class TestNoCurrentProject(FusionTestBase):
    def test_9_project_is_never_fabricated_or_rendered(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the dashboard")
        self.store.update_field("workspace", "DOOM", wc.Evidence.IDE, confidence=0.8)
        block = wc.render_prompt_block()
        self.assertNotIn("Project:", block)
        # even if something does set it explicitly, "project" is intentionally not in the rendered
        # label set yet (see V14_9_WORK_CONTEXT_REPORT.md limitations) -- document, don't hide.
        self.store.update_field("project", "Guessed Project", wc.Evidence.INFERENCE, confidence=0.3)
        block2 = wc.render_prompt_block()
        self.assertNotIn("Guessed Project", block2)


# -- 10. Research activity rather than development -------------------------------------------------------
class TestResearchActivity(FusionTestBase):
    def test_10_research_activity_is_labeled_correctly_not_defaulted_to_development(self):
        self.store.set_user_task(wc.ActivityType.RESEARCH, "local AI memory")
        line = wc.compact_line()
        self.assertIn("activity=RESEARCH", line)
        self.assertNotIn("DEVELOPMENT", line)


# -- 11/12/13. No authorization / execution permission / approval bypass ------------------------------
class TestNoAuthorizationOrExecutionCoupling(FusionTestBase):
    def test_11_12_setting_and_rendering_work_context_calls_no_authorization_or_executor_code(self):
        import orchestration.authorization as auth_mod
        import orchestration.executor as exec_mod
        with patch.object(auth_mod, "stash_pending_plan", side_effect=AssertionError("must not be called")), \
                patch.object(exec_mod, "execute_plan", side_effect=AssertionError("must not be called")):
            self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the dashboard")
            self.store.update_field("branch", "main", wc.Evidence.GIT, confidence=0.9)
            wc.render_prompt_block()
            wc.compact_line()

    def test_11_source_grep_work_context_not_referenced_by_cost_guard_or_authorization(self):
        import core.cost_guard.guard as guard_mod
        import orchestration.authorization as auth_mod
        import orchestration.executor as exec_mod
        for mod in (guard_mod, auth_mod, exec_mod):
            self.assertNotIn("work_context", inspect.getsource(mod))

    def test_12_a_conversational_turn_with_work_context_executes_nothing(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the dashboard")
        model = CaptureModel()
        result = self.ask("What is the capital of France?", model)
        self.assertEqual(self.spy.calls, [], "no V8 adapter may run for a conversational turn")
        self.assertFalse(result["stages"]["execution"]["executed"])

    def test_13_work_context_present_does_not_grant_or_skip_approval_for_a_real_plan(self):
        from orchestration.goal.plan_types import GoalPlan, PlanStep
        from orchestration.goal.plan_validator import hash_goal_plan
        from dataclasses import replace as dc_replace
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the dashboard")
        step = PlanStep(step_id="s1", capability_id="computer", action="CLICK", parameters=(),
                        dependencies=(), verification_required=False, verification_type="",
                        risk="MEDIUM", approval_required=True, retry_count=0, timeout_ms=5000)
        unsigned = GoalPlan(plan_id="p1", goal_id="g1", schema_version="v82.1", owner_id=OWNER,
                           session_id=SESSION, computer_session_id="cs1", steps=(step,),
                           plan_risk="MEDIUM", approval_required=True, provenance="test", plan_hash="")
        plan = dc_replace(unsigned, plan_hash=hash_goal_plan(unsigned))
        from test_v11_8_end_to_end_integration import planning_for
        ctx = DoomOS._caller_context("text")
        result = self.run_cycle("click the save button", plan=plan, context=ctx)
        self.assertEqual(result["stages"]["execution"]["execution_result"].status.value, "APPROVAL_REQUIRED")
        self.assertEqual(self.spy.calls, [])


# -- 14. Work Context must not bypass truthfulness -----------------------------------------------------
class TestTruthfulnessGuardStillAuthoritative(FusionTestBase):
    def test_14_a_model_that_ignores_the_notice_is_still_caught(self):
        # Simulates a model that disregards WORK_CONTEXT_TRUTHFULNESS_NOTICE and claims completed
        # work anyway -- the POST-HOC guard (core/v12/response_intelligence.py, unmodified) must
        # still replace it, proving the prompt-level notice is reinforcement, not a dependency.
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the authentication module")
        model = CaptureModel("Based on your git changes, I've completed the authentication module "
                             "and it's 80% done.")
        result = self.ask("How's my work going?", model)
        self.assertNotIn("80%", result["response_text"])
        self.assertNotIn("completed", result["response_text"].lower())
        from core.v12.response_intelligence import _NO_ACTION_TAKEN
        self.assertEqual(result["response_text"], _NO_ACTION_TAKEN)

    def test_14_direct_validate_call_with_work_context_style_claim(self):
        ri = ResponseIntelligence()
        draft = ComposedResponse("The directory listing is as follows:\n\nFile: auth.py",
                                 ResponseIntent.ANSWER, ResponseSource.LOCAL_RESPONDER)
        out = ri.validate(draft, {"executed": False, "execution_result": None, "reasoning_result": None})
        from core.v12.response_intelligence import _NO_ACTION_TAKEN
        self.assertEqual(out.text, _NO_ACTION_TAKEN)


# -- 15. Existing V10/V11/V12 behaviour without Work Context remains unchanged --------------------------
class TestUnchangedBaselineBehaviour(FusionTestBase):
    def test_15_identical_caller_context_shape_when_nothing_is_known(self):
        self.assertEqual(DoomOS._caller_context("text"), {"input_source": "text"})
        self.assertEqual(DoomOS._caller_context("voice"), {"input_source": "voice"})

    def test_15_identical_system_prompt_when_nothing_is_known(self):
        model_a = CaptureModel()
        self.ask("What is the capital of France?", model_a)
        wc.use_work_context_store_for_tests(wc.WorkContextStore())  # a second, still-empty store
        clear_conversation_thread(OWNER, SESSION)
        model_b = CaptureModel()
        self.ask("What is the capital of France?", model_b)
        self.assertEqual(model_a.last_system, model_b.last_system)

    def test_15_conversational_scenario_a_is_unchanged(self):
        # The exact assertions from test_v11_8_end_to_end_integration.py's
        # TestScenarioAConversational, re-run through the V12 orchestrator this file uses.
        result = self.run_cycle("What is the capital of France?")
        self.assertFalse(result["stages"]["planning"]["planning_required"])
        self.assertFalse(result["stages"]["execution"]["executed"])
        self.assertEqual(self.spy.calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
