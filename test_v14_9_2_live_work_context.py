#!/usr/bin/env python
"""V14.9.2 — Live Work Context: bounded refresh for context-sensitive requests, verified project
resolution, and the Cursor-adapter investigation.

Covers the 20 required scenarios. Run with the project's default Python; the end-to-end tests
additionally need Postgres like the V14.9/V14.9.1 suites.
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
from core.v14 import work_context_ide as wc_ide  # noqa: E402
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


class CaptureModel(OllamaProvider):
    def __init__(self, reply="Paris."):
        super().__init__()
        self.reply = reply
        self.last_system = None
        self.calls = 0

    def _generate(self, prompt, system_prompt="", tools=None, temperature=0.7, **kwargs):
        self.last_system = system_prompt
        self.calls += 1
        return LLMResponse(self.reply, [], "ollama/llama3")


class LiveTestBase(V118TestBase):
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
        ctx = DoomOS._caller_context("text", text)
        return self.run_cycle(text, context=ctx)


# -- 1/2/3. Fresh VS Code workspace/file + git branch detection -------------------------------------
class TestFreshIdeAndGitDetection(LiveTestBase):
    def test_1_fresh_workspace_is_picked_up(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM", "current_file": "a.py"}):
            wc.refresh_from_ide(self.store)
        self.assertEqual(self.store.snapshot().workspace.value, "DOOM")

    def test_2_fresh_active_file_is_picked_up(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM", "current_file": "server.py"}):
            wc.refresh_from_ide(self.store)
        self.assertEqual(self.store.snapshot().current_file.value, "server.py")

    def test_3_git_branch_refresh(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM", "resolved_workspace_root": PROJECT_ROOT}), \
                patch("core.v14.work_context_git.collect_git_evidence",
                      return_value={"repository": "DOOM", "branch": "feature/x"}):
            wc.refresh_from_ide(self.store)
        self.assertEqual(self.store.snapshot().branch.value, "feature/x")


# -- 4/5. Context-sensitive vs ordinary requests ------------------------------------------------------
class TestContextSensitiveGating(LiveTestBase):
    def test_4_context_sensitive_request_triggers_refresh(self):
        with patch("core.v14.work_context.refresh_from_ide") as refresh:
            model = CaptureModel()
            self.ask("What's my current task?", model)
        refresh.assert_called()

    def test_5_ordinary_request_does_not_refresh(self):
        with patch("core.v14.work_context.refresh_from_ide") as refresh:
            model = CaptureModel()
            self.ask("What is the capital of France?", model)
        refresh.assert_not_called()

    def test_4_5_broader_phrasings_are_recognized(self):
        sensitive = ("What's my current task?", "What project am I working on?", "What's the status?",
                    "What was I doing?", "Continue what I was working on.", "What about that project?",
                    "Where are we with this?")
        for text in sensitive:
            self.assertTrue(wc.is_context_sensitive(text), text)
        self.assertFalse(wc.is_context_sensitive("What is the capital of France?"))
        self.assertFalse(wc.is_context_sensitive("Tell me a joke."))

    def test_4_caller_context_gate_specifically(self):
        # Isolates DoomOS._caller_context's own gate (independent of the RESPOND-path gate below).
        with patch("core.v14.work_context.refresh_from_ide") as refresh:
            DoomOS._caller_context("text", "What's my current task?")
        refresh.assert_called_once()
        with patch("core.v14.work_context.refresh_from_ide") as refresh:
            DoomOS._caller_context("text", "What is the capital of France?")
        refresh.assert_not_called()

    def test_4_respond_path_gate_specifically(self):
        # Isolates execute_respond's own gate by calling it directly (bypasses _caller_context
        # entirely, so only the RESPOND-path gate in orchestration/conversation/respond.py can fire).
        from orchestration.conversation.respond import execute_respond
        from orchestration.goal.plan_types import GoalPlan, PlanStep
        from orchestration.goal.plan_validator import hash_goal_plan
        from dataclasses import replace as dc_replace
        model = CaptureModel()
        use_respond_provider_for_tests(model)

        def make_plan(text):
            step = PlanStep(step_id="s1", capability_id="conversation", action="RESPOND",
                            parameters=(("text", text),), dependencies=(), verification_required=False,
                            verification_type="", risk="LOW", approval_required=False, retry_count=0,
                            timeout_ms=60000)
            unsigned = GoalPlan(plan_id="p1", goal_id="g1", schema_version="v82.1", owner_id=OWNER,
                               session_id=SESSION, computer_session_id="", steps=(step,),
                               plan_risk="LOW", approval_required=False, provenance="test", plan_hash="")
            return step, dc_replace(unsigned, plan_hash=hash_goal_plan(unsigned))

        with patch("core.v14.work_context.refresh_from_ide") as refresh:
            step, plan = make_plan("What's my current task?")
            execute_respond(step, plan)
        refresh.assert_called_once()
        with patch("core.v14.work_context.refresh_from_ide") as refresh:
            step, plan = make_plan("What is the capital of France?")
            execute_respond(step, plan)
        refresh.assert_not_called()


# -- 6. Stale in-memory context is corrected -----------------------------------------------------------
class TestStaleContextCorrected(LiveTestBase):
    def test_6_a_changed_workspace_is_reflected_not_the_stale_one(self):
        self.store.update_field("workspace", "OldProject", wc.Evidence.IDE, confidence=0.8)
        real_refresh = wc.refresh_from_ide
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "NewProject", "current_file": "x.py"}):
            with patch("core.v14.work_context.refresh_from_ide", side_effect=lambda: real_refresh(self.store)):
                model = CaptureModel()
                self.ask("What am I working on now?", model)
        self.assertEqual(self.store.snapshot().workspace.value, "NewProject")


# -- 7. Explicit user project statement wins over IDE/Git ---------------------------------------------
class TestUserProjectWinsOverIdeGit(LiveTestBase):
    def test_7_user_statement_overrides_ide_project(self):
        self.store.update_field("workspace", "SomeIdeProject", wc.Evidence.IDE, confidence=0.8)
        self.store.update_field("project", "SomeIdeProject", wc.Evidence.IDE, confidence=0.7)
        self.store.set_user_project("MyRealProject")
        snap = self.store.snapshot()
        self.assertEqual(snap.project.value, "MyRealProject")
        self.assertEqual(snap.project.source, wc.Evidence.USER)


# -- 8. IDE/Git evidence beats lower-priority inference -------------------------------------------------
class TestIdeGitBeatsInference(LiveTestBase):
    def test_8_inference_cannot_override_ide_project(self):
        self.store.update_field("project", "DOOM", wc.Evidence.IDE, confidence=0.7)
        changed = self.store.update_field("project", "GuessedProject", wc.Evidence.INFERENCE, confidence=0.3)
        self.assertFalse(changed)
        self.assertEqual(self.store.snapshot().project.value, "DOOM")


# -- 9. Unknown project remains unknown -----------------------------------------------------------------
class TestUnknownProjectStaysUnknown(LiveTestBase):
    def test_9_no_project_source_means_unknown_everywhere(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "some unrelated task")
        self.assertIsNone(self.store.snapshot().project.value)
        self.assertNotIn("project=", wc.compact_line())
        self.assertNotIn("Project:", wc.render_prompt_block())

    def test_9_status_query_never_invents_a_project_name(self):
        with patch("core.v14.work_context.refresh_from_ide"):
            text = rt.triage("what is the status of my project").text
        self.assertIn("Progress unavailable", text)
        self.assertNotIn("DOOM", text)  # nothing names a project here; must not guess one

    def test_9_resolved_project_is_surfaced_in_both_deterministic_query_answers(self):
        # A real gap found during Phase 8 live acceptance: the triage query TEXT answers (not just
        # the model-facing render_prompt_block) must also show a reliably-resolved project.
        self.store.update_field("workspace", "DOOM", wc.Evidence.IDE, confidence=0.8)
        self.store.update_field("project", "DOOM", wc.Evidence.IDE, confidence=0.7)
        with patch("core.v14.work_context.refresh_from_ide"):
            current_text = rt.triage("What am I working on?").text
            status_text = rt.triage("what is the status of my project").text
        self.assertIn("Project: DOOM", current_text)
        self.assertIn("project: DOOM", status_text)

    def test_9_an_unreliable_project_source_is_never_surfaced_in_query_answers(self):
        self.store.update_field("project", "GuessedProject", wc.Evidence.INFERENCE, confidence=0.3)
        with patch("core.v14.work_context.refresh_from_ide"):
            current_text = rt.triage("What am I working on?").text
        self.assertNotIn("GuessedProject", current_text)


# -- 10. Current Work vs Recent Activity remain separate ------------------------------------------------
class TestCurrentVsRecentStillSeparate(LiveTestBase):
    def test_10_project_resolution_does_not_leak_into_recent(self):
        self.store.update_field("workspace", "DOOM", wc.Evidence.IDE, confidence=0.8)
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "DOOM")  # corroborates -> sets project too
        self.store.set_user_task(wc.ActivityType.RESEARCH, "something else")
        snap = self.store.snapshot()
        self.assertEqual(snap.current_task.value, "something else")
        self.assertEqual([r.text for r in snap.recent], ["DOOM"])
        self.assertEqual(snap.project.value, "DOOM")  # project, once corroborated, is not rotated out


# -- 11. Conflicting project evidence resolves by precedence --------------------------------------------
class TestConflictingProjectEvidence(LiveTestBase):
    def test_11_git_cannot_override_ide_at_the_same_tier_once_set_by_refresh_order(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM", "resolved_workspace_root": PROJECT_ROOT}), \
                patch("core.v14.work_context_git.collect_git_evidence",
                      return_value={"repository": "DOOM", "branch": "main"}):
            wc.refresh_from_ide(self.store)
        self.assertEqual(self.store.snapshot().project.value, "DOOM")
        self.assertEqual(self.store.snapshot().project.source, wc.Evidence.IDE)


# -- 12. Restart does not fabricate context --------------------------------------------------------------
class TestRestartNeverFabricates(unittest.TestCase):
    def test_12_a_fresh_store_has_no_project(self):
        fresh = wc.WorkContextStore()
        self.assertIsNone(fresh.snapshot().project.value)
        self.assertEqual(wc.compact_line(fresh.snapshot()), "")


# -- 13. Multiple/ambiguous IDE windows fail safely --------------------------------------------------------
class TestAmbiguousIdeWindows(LiveTestBase):
    def test_13_two_vscode_windows_yields_no_project_guess(self):
        with patch("core.v14.work_context_ide._run_powershell",
                  return_value="a - Visual Studio Code\nb - Visual Studio Code"):
            self.assertEqual(wc_ide.collect_ide_evidence(), {})
            wc.refresh_from_ide(self.store)
        self.assertIsNone(self.store.snapshot().project.value)


# -- 14/15. No authorization/approval coupling ------------------------------------------------------------
class TestNoAuthorizationOrApprovalCoupling(LiveTestBase):
    def test_14_setting_a_project_calls_no_authorization_or_executor_code(self):
        import orchestration.authorization as auth_mod
        import orchestration.executor as exec_mod
        with patch.object(auth_mod, "stash_pending_plan", side_effect=AssertionError("must not be called")), \
                patch.object(exec_mod, "execute_plan", side_effect=AssertionError("must not be called")):
            self.store.set_user_project("DOOM")
            wc.refresh_from_ide(self.store)
            wc.render_prompt_block()
            wc.compact_line()

    def test_15_a_real_approval_required_plan_is_unaffected(self):
        from orchestration.goal.plan_types import GoalPlan, PlanStep
        from orchestration.goal.plan_validator import hash_goal_plan
        from dataclasses import replace as dc_replace
        self.store.set_user_project("DOOM")
        step = PlanStep(step_id="s1", capability_id="computer", action="CLICK", parameters=(),
                        dependencies=(), verification_required=False, verification_type="",
                        risk="MEDIUM", approval_required=True, retry_count=0, timeout_ms=5000)
        unsigned = GoalPlan(plan_id="p1", goal_id="g1", schema_version="v82.1", owner_id=OWNER,
                           session_id=SESSION, computer_session_id="cs1", steps=(step,),
                           plan_risk="MEDIUM", approval_required=True, provenance="test", plan_hash="")
        plan = dc_replace(unsigned, plan_hash=hash_goal_plan(unsigned))
        ctx = DoomOS._caller_context("text", "click the save button")
        result = self.run_cycle("click the save button", plan=plan, context=ctx)
        self.assertEqual(result["stages"]["execution"]["execution_result"].status.value, "APPROVAL_REQUIRED")
        self.assertEqual(self.spy.calls, [])


# -- 16/17. No file mutation, no shell/terminal execution ---------------------------------------------------
class TestNoMutationNoShellExecution(unittest.TestCase):
    def test_16_no_file_write_calls_anywhere_in_the_module(self):
        import core.v14.work_context as wc_mod
        src = inspect.getsource(wc_mod)
        for banned in ("open(", "os.remove", "os.rename", "shutil.", "write_text", "os.makedirs"):
            self.assertNotIn(banned, src, banned)

    def test_17_the_only_subprocess_call_is_the_fixed_ide_probe_script(self):
        src_ide = inspect.getsource(wc_ide)
        self.assertEqual(src_ide.count("subprocess.run("), 1)
        sig = inspect.signature(wc_ide.VSCodeProcessAdapter.collect)
        self.assertEqual(list(sig.parameters), ["self"])
        # refresh_from_ide() (what actually runs the subprocess probe, via collect_ide_evidence)
        # takes no text/query parameter at all -- the caller's words can never reach it.
        refresh_sig = inspect.signature(wc.refresh_from_ide)
        self.assertEqual(list(refresh_sig.parameters), ["store"])
        collect_sig = inspect.signature(wc_ide.collect_ide_evidence)
        self.assertEqual(list(collect_sig.parameters), [])

    def test_17_git_connector_actions_stay_read_only(self):
        from core.v12.integrations.connectors import LocalGitConnector
        for action in LocalGitConnector.spec.actions:
            self.assertEqual(action.risk, "LOW")
            self.assertFalse(action.mutates)


# -- 18. Truthfulness guard still rejects fabricated progress/completion ------------------------------------
class TestTruthfulnessStillAuthoritative(LiveTestBase):
    def test_18_fabricated_project_completion_is_still_caught(self):
        self.store.set_user_project("DOOM")
        model = CaptureModel("Your DOOM project is 90% complete and I've finished the Work Context module.")
        result = self.ask("What's the status of my project?", model)
        from core.v12.response_intelligence import _NO_ACTION_TAKEN
        self.assertEqual(result["response_text"], _NO_ACTION_TAKEN)

    def test_18_progress_claim_pattern_directly(self):
        from core.v14 import os_evidence as ev
        for text in ("Your project is 90% complete.", "It's 80% done.", "I've finished the module.",
                    "The project is now complete.", "The feature is fully finished."):
            self.assertTrue(ev.claims_unexecuted_action(text), text)
        for text in ("You can mark it as finished once you're done.",
                    "The project has a 90% test coverage target."):
            self.assertFalse(ev._PROGRESS_CLAIM.search(text), text)
        # Known, accepted precision limitation (same class as the pre-existing "done[,.!]" trade-off
        # in _CLAIM): a future-conditional "I'll let you know when it's complete" also matches,
        # since "it's complete" appears as a substring regardless of the surrounding frame. Regex
        # cannot reliably distinguish this from a declarative false claim; documented, not silently
        # hidden, and the asymmetry (over-flagging a legitimate future statement) is the safe
        # direction for a truthfulness guard.
        self.assertTrue(ev._PROGRESS_CLAIM.search("I'll let you know when it's complete."))


# -- 19. Cursor adapter behaves safely (investigated; NOT implemented this release) --------------------------
class TestCursorInvestigation(unittest.TestCase):
    """Cursor is installed on this machine (verified: product.json exists with nameLong="Cursor")
    but was not running during this investigation, so its LIVE window-title template could not be
    empirically observed the way VS Code's was (see V14_9_WORK_CONTEXT_REPORT.md). Per the explicit
    instruction not to assume window titles/processes/APIs, no CursorProcessAdapter is registered.
    The architecture is ready: a future adapter only needs to implement IDEAdapter.collect()."""

    def test_19_no_cursor_adapter_is_registered(self):
        names = [a.name for a in wc_ide._ADAPTERS]
        self.assertNotIn("Cursor", names)
        self.assertEqual(names, ["VS Code"])

    def test_19_the_adapter_contract_is_generic_and_ready_for_a_future_adapter(self):
        self.assertTrue(issubclass(wc_ide.VSCodeProcessAdapter, wc_ide.IDEAdapter))
        # collect() is the only method a new adapter must implement.
        abstract = {m for m in wc_ide.IDEAdapter.__abstractmethods__}
        self.assertEqual(abstract, {"collect"})

    def test_19_cursor_installation_was_checked_not_assumed(self):
        # Documents exactly what WAS verified (static product.json read) vs NOT (live window title).
        product_json = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "cursor",
                                    "resources", "app", "product.json")
        if not os.path.isfile(product_json):
            self.skipTest("Cursor is not installed on this machine")
        import json
        with open(product_json, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data.get("nameLong"), "Cursor")


# -- 20. Dashboard endpoint reflects the canonical context (including the new project field) -----------------
class TestDashboardReflectsProject(unittest.TestCase):
    OWNER_T = "test_owner_v1492"
    RAW = "v1492-raw-session-token"

    def setUp(self):
        import time
        from fastapi.testclient import TestClient
        import dashboard.ask_session as ask_session
        import dashboard.server as dash
        row = {"owner_id": self.OWNER_T, "session_id_hash": ask_session.hash_session_token(self.RAW),
               "csrf_token": "v1492-csrf", "expires_at": time.time() + 3600, "revoked_at": None}
        self._patch = patch.object(ask_session.proactive_store, "get_ask_session",
                                   side_effect=lambda h: row if h == ask_session.hash_session_token(self.RAW) else None)
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self.client = TestClient(dash.app, base_url="http://localhost:8000")
        self.client.cookies.set(ask_session.COOKIE_NAME, self.RAW)

    def test_20_project_field_present_and_populated(self):
        store = wc.WorkContextStore()
        store.set_user_project("DOOM")
        with patch("core.v14.work_context.get_work_context_store", return_value=store), \
                patch("core.v14.work_context.refresh_from_ide"):
            resp = self.client.get("/api/work_context", headers={"Origin": "http://localhost:8000"})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()["work_context"]
        self.assertIn("project", body)
        self.assertEqual(body["project"]["value"], "DOOM")
        self.assertEqual(body["project"]["source"], "USER")


if __name__ == "__main__":
    unittest.main(verbosity=2)
