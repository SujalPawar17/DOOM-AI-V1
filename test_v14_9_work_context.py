#!/usr/bin/env python
"""V14.9 — Work Context: canonical current-work/recent-activity capability.

Covers the 15 required scenarios: no active project, explicit user task, active VS Code workspace,
workspace change, project change, git branch change, current-file change, current-vs-recent
separation, unknown/unavailable context, conflicting evidence (precedence), no fabricated progress,
persistence/restart behaviour, dashboard API output, security boundaries, cross-process behaviour.

Run with the project's default Python (`python test_v14_9_work_context.py`); the dashboard tests
additionally need FastAPI's TestClient (already a project dependency).
"""
import os
import sys
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.v14 import work_context as wc  # noqa: E402
from core.v14 import work_context_ide as wc_ide  # noqa: E402
from core.v14 import work_context_git as wc_git  # noqa: E402
from core.v14 import request_triage as rt  # noqa: E402


class WCTestBase(unittest.TestCase):
    def setUp(self):
        self.store = wc.WorkContextStore(clock=self._clock)
        self._now = 1_000_000.0
        wc.use_work_context_store_for_tests(self.store)

    def tearDown(self):
        wc.use_work_context_store_for_tests(None)

    def _clock(self) -> float:
        return self._now


# -- 1. No active project ------------------------------------------------------------------------
class TestNoActiveProject(WCTestBase):
    def test_1_empty_store_has_no_context(self):
        snap = self.store.snapshot()
        self.assertFalse(snap.has_any_context())
        for name in wc.WorkContext.FIELDS:
            self.assertIsNone(getattr(snap, name).value)
        self.assertEqual(snap.recent, ())

    def test_1_query_current_says_so_truthfully(self):
        with patch("core.v14.work_context.refresh_from_ide"):
            text = rt._work_query_current_text()
        self.assertIn("don't have any current-work context", text)


# -- 2. Explicit user task -------------------------------------------------------------------------
class TestExplicitUserTask(WCTestBase):
    def test_2_set_user_task_is_recorded_with_user_evidence(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the authentication module")
        snap = self.store.snapshot()
        self.assertEqual(snap.current_task.value, "the authentication module")
        self.assertEqual(snap.current_task.source, wc.Evidence.USER)
        self.assertEqual(snap.activity_type.value, "DEVELOPMENT")
        self.assertEqual(snap.activity_status.value, "ACTIVE")

    def test_2_triage_parses_and_classifies_several_phrasings(self):
        cases = [
            ("I'm working on the DOOM dashboard.", "DEVELOPMENT", "the DOOM dashboard"),
            ("I am researching local AI memory", "RESEARCH", "local AI memory"),
            ("I'm debugging the clap sensor", "DEBUGGING", "the clap sensor"),
            ("I'm documenting the API", "DOCUMENTATION", "the API"),
        ]
        for text, activity, desc in cases:
            self.assertEqual(rt.classify(text), rt.TriageKind.WORK_SET, text)
            triage = rt.triage(text)
            self.assertIn(desc, triage.text, text)
            self.assertEqual(self.store.snapshot().activity_type.value, activity, text)

    def test_2_work_queries_classify_before_the_generic_question_catch_all(self):
        # "what am I working on" etc. start with "what" and must be intercepted BEFORE _QUESTION_START
        # (which would otherwise swallow them as generic CONVERSATION and hand them to the model).
        self.assertEqual(rt.classify("What am I working on?"), rt.TriageKind.WORK_QUERY_CURRENT)
        self.assertEqual(rt.classify("What did I work on recently?"), rt.TriageKind.WORK_QUERY_RECENT)
        self.assertEqual(rt.classify("What's the status of that project?"), rt.TriageKind.WORK_QUERY_STATUS)
        self.assertEqual(rt.classify("What is the capital of France?"), rt.TriageKind.CONVERSATION)


# -- 3/4. Active VS Code workspace + workspace change ----------------------------------------------
class TestActiveVSCodeWorkspace(WCTestBase):
    def test_3_ide_evidence_populates_ide_workspace_and_file(self):
        fake = {"ide": "VS Code", "workspace": "DOOM", "current_file": "app.js"}
        with patch("core.v14.work_context_ide.collect_ide_evidence", return_value=fake):
            wc.refresh_from_ide(self.store)
        snap = self.store.snapshot()
        self.assertEqual(snap.ide.value, "VS Code")
        self.assertEqual(snap.ide.source, wc.Evidence.IDE)
        self.assertEqual(snap.workspace.value, "DOOM")
        self.assertEqual(snap.current_file.value, "app.js")

    def test_4_workspace_change_is_reflected_not_rotated_into_recent(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM", "current_file": "a.py"}):
            wc.refresh_from_ide(self.store)
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "OtherProject", "current_file": "b.py"}):
            wc.refresh_from_ide(self.store)
        snap = self.store.snapshot()
        self.assertEqual(snap.workspace.value, "OtherProject")
        self.assertEqual(snap.current_file.value, "b.py")
        # IDE-sourced workspace/file history is not promoted into "recent" (only explicit USER tasks are)
        self.assertEqual(snap.recent, ())


# -- 5. Project/task change rotates the previous task into recent ---------------------------------
class TestProjectChange(WCTestBase):
    def test_5_second_user_task_rotates_the_first_into_recent(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "task A")
        self._now += 60
        self.store.set_user_task(wc.ActivityType.RESEARCH, "task B")
        snap = self.store.snapshot()
        self.assertEqual(snap.current_task.value, "task B")
        self.assertEqual([r.text for r in snap.recent], ["task A"])


# -- 6. Git branch change ---------------------------------------------------------------------------
class TestGitBranchChange(WCTestBase):
    def test_6_branch_change_is_reflected(self):
        with patch("core.v14.work_context_git.collect_git_evidence", return_value={"repository": "DOOM", "branch": "main"}):
            self.store.update_field("repository", "DOOM", wc.Evidence.GIT, confidence=0.9)
            self.store.update_field("branch", "main", wc.Evidence.GIT, confidence=0.9)
        self.assertEqual(self.store.snapshot().branch.value, "main")
        self.store.update_field("branch", "feature/x", wc.Evidence.GIT, confidence=0.9)
        self.assertEqual(self.store.snapshot().branch.value, "feature/x")

    def test_6_real_git_connector_reports_the_actual_current_branch(self):
        # Real (non-mocked) call against THIS repository -- proves the reused LocalGitConnector path
        # actually works end to end, not just against a mock.
        import subprocess
        real_branch = subprocess.run(["git", "-C", PROJECT_ROOT, "rev-parse", "--abbrev-ref", "HEAD"],
                                     capture_output=True, text=True, timeout=5).stdout.strip()
        if not real_branch:
            self.skipTest("git not available in this environment")
        evidence = wc_git.collect_git_evidence(PROJECT_ROOT)
        self.assertEqual(evidence.get("branch"), real_branch)
        self.assertEqual(evidence.get("repository"), os.path.basename(PROJECT_ROOT))


# -- 7. Current file change --------------------------------------------------------------------------
class TestCurrentFileChange(WCTestBase):
    def test_7_file_change_is_reflected(self):
        for fname in ("a.py", "b.py", "c.py"):
            with patch("core.v14.work_context_ide.collect_ide_evidence",
                      return_value={"ide": "VS Code", "workspace": "DOOM", "current_file": fname}):
                wc.refresh_from_ide(self.store)
            self.assertEqual(self.store.snapshot().current_file.value, fname)


# -- 8. Current vs recent separation -----------------------------------------------------------------
class TestCurrentVsRecentSeparation(WCTestBase):
    def test_8_current_and_recent_are_distinct_and_recent_is_bounded(self):
        for i in range(wc.MAX_RECENT + 5):
            self._now += 1
            self.store.set_user_task(wc.ActivityType.OTHER, f"task {i}")
        snap = self.store.snapshot()
        self.assertEqual(snap.current_task.value, f"task {wc.MAX_RECENT + 4}")
        self.assertLessEqual(len(snap.recent), wc.MAX_RECENT)
        self.assertNotIn(snap.current_task.value, [r.text for r in snap.recent])
        # recent is newest-first
        self.assertEqual(snap.recent[0].text, f"task {wc.MAX_RECENT + 3}")

    def test_8_recent_query_never_shows_the_current_task_as_recent(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "only task")
        text = rt._work_query_recent_text()
        self.assertIn("don't have any recent activity", text)


# -- 9. Unknown/unavailable context ------------------------------------------------------------------
class TestUnknownUnavailable(WCTestBase):
    def test_9_ide_adapter_failure_leaves_fields_unknown_not_fabricated(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence", side_effect=RuntimeError("boom")):
            wc.refresh_from_ide(self.store)  # must not raise
        snap = self.store.snapshot()
        self.assertIsNone(snap.ide.value)
        self.assertIsNone(snap.workspace.value)

    def test_9_no_vscode_window_or_ambiguous_windows_returns_nothing(self):
        for titles in ([], ["a - Visual Studio Code", "b - Visual Studio Code"]):
            with patch("core.v14.work_context_ide._run_powershell", return_value="\n".join(titles)):
                self.assertEqual(wc_ide.collect_ide_evidence(), {})

    def test_9_git_adapter_on_a_non_repo_directory_returns_nothing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(wc_git.collect_git_evidence(tmp), {})

    def test_9_git_adapter_on_a_nonexistent_path_returns_nothing(self):
        self.assertEqual(wc_git.collect_git_evidence(os.path.join(PROJECT_ROOT, "no_such_dir_xyz")), {})


# -- 10. Conflicting evidence / precedence -------------------------------------------------------------
class TestConflictingEvidencePrecedence(WCTestBase):
    def test_10_memory_can_never_override_a_live_ide_field(self):
        self.store.update_field("workspace", "DOOM", wc.Evidence.IDE, confidence=0.8)
        changed = self.store.update_field("workspace", "some-remembered-project", wc.Evidence.MEMORY, confidence=0.5)
        self.assertFalse(changed)
        self.assertEqual(self.store.snapshot().workspace.value, "DOOM")

    def test_10_user_statement_overrides_everything(self):
        self.store.update_field("current_task", "inferred guess", wc.Evidence.INFERENCE, confidence=0.3)
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the real task")
        self.assertEqual(self.store.snapshot().current_task.value, "the real task")
        self.assertEqual(self.store.snapshot().current_task.source, wc.Evidence.USER)

    def test_10_same_tier_refresh_is_allowed(self):
        self.store.update_field("branch", "main", wc.Evidence.GIT, confidence=0.9)
        changed = self.store.update_field("branch", "dev", wc.Evidence.GIT, confidence=0.9)
        self.assertTrue(changed)
        self.assertEqual(self.store.snapshot().branch.value, "dev")

    def test_10_inference_is_tracked_as_inference_not_confirmed_fact(self):
        self.store.update_field("project", "guessed-project", wc.Evidence.INFERENCE, confidence=0.4)
        field = self.store.snapshot().project
        self.assertEqual(field.source, wc.Evidence.INFERENCE)
        self.assertLess(field.confidence, 1.0)


# -- 11. No fabricated progress --------------------------------------------------------------------
class TestNoFabricatedProgress(WCTestBase):
    def test_11_status_query_never_invents_a_percentage(self):
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the dashboard")
        with patch("core.v14.work_context.refresh_from_ide"):
            text = rt._work_query_status_text("what's the status of the dashboard")
        self.assertIn("Progress unavailable", text)
        import re
        self.assertNotRegex(text, r"\d{1,3}\s*%", "must never fabricate a completion percentage")

    def test_11_status_query_with_no_context_is_still_truthful(self):
        with patch("core.v14.work_context.refresh_from_ide"):
            text = rt._work_query_status_text("what is the status of that project")
        self.assertIn("Progress unavailable", text)
        self.assertIn("don't have a reliable progress status", text)


# -- 12. Persistence / restart behaviour --------------------------------------------------------------
class TestPersistenceAndRestart(unittest.TestCase):
    def test_12_a_fresh_store_has_no_memory_of_a_previous_one(self):
        """Documented, intentional limitation: WorkContextStore is in-memory/process-local, like
        orchestration.authorization's pending-approval store. No DB-backed persistence exists yet."""
        first = wc.WorkContextStore()
        first.set_user_task(wc.ActivityType.DEVELOPMENT, "before restart")
        second = wc.WorkContextStore()  # simulates a fresh process
        self.assertIsNone(second.snapshot().current_task.value)

    def test_12_the_module_level_singleton_survives_within_one_process(self):
        wc.use_work_context_store_for_tests(None)
        a = wc.get_work_context_store()
        a.set_user_task(wc.ActivityType.DEVELOPMENT, "same process")
        b = wc.get_work_context_store()
        self.assertIs(a, b)
        self.assertEqual(b.snapshot().current_task.value, "same process")
        wc.use_work_context_store_for_tests(None)


# -- 13. Dashboard API output ---------------------------------------------------------------------
class TestDashboardApi(unittest.TestCase):
    OWNER = "test_owner_v149"
    RAW = "v149-raw-session-token"

    def setUp(self):
        import time
        from fastapi.testclient import TestClient
        import dashboard.ask_session as ask_session
        import dashboard.server as dash
        self.ask_session = ask_session
        row = {"owner_id": self.OWNER, "session_id_hash": ask_session.hash_session_token(self.RAW),
               "csrf_token": "v149-csrf", "expires_at": time.time() + 3600, "revoked_at": None}
        self._patch = patch.object(ask_session.proactive_store, "get_ask_session",
                                   side_effect=lambda h: row if h == ask_session.hash_session_token(self.RAW) else None)
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self.client = TestClient(dash.app, base_url="http://localhost:8000")
        self.client.cookies.set(ask_session.COOKIE_NAME, self.RAW)

    def test_13_get_work_context_returns_the_canonical_shape(self):
        store = wc.WorkContextStore()
        store.set_user_task(wc.ActivityType.RESEARCH, "dashboard review")
        with patch("core.v14.work_context.get_work_context_store", return_value=store), \
                patch("core.v14.work_context.refresh_from_ide"):
            resp = self.client.get("/api/work_context", headers={"Origin": "http://localhost:8000"})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["ok"])
        for name in wc.WorkContext.FIELDS:
            self.assertIn(name, body["work_context"])
        self.assertEqual(body["work_context"]["current_task"]["value"], "dashboard review")
        self.assertIn("recent", body["work_context"])
        self.assertIn("last_updated", body["work_context"])

    def test_13_no_hardcoded_example_project_in_the_route(self):
        import inspect
        import dashboard.server as dash
        src = inspect.getsource(dash.get_work_context)
        for banned in ("Dashboard review", "TTS verification", "Voice / Dashboard verification"):
            self.assertNotIn(banned, src)


# -- 14. Security boundaries ------------------------------------------------------------------------
class TestSecurityBoundaries(unittest.TestCase):
    def test_14_anonymous_request_is_rejected(self):
        from fastapi.testclient import TestClient
        import dashboard.server as dash
        from test_v14_8_voice import DASH_ORIGIN
        anonymous = TestClient(dash.app, base_url=DASH_ORIGIN)
        resp = anonymous.get("/api/work_context", headers={"Origin": DASH_ORIGIN})
        self.assertIn(resp.status_code, (401, 403))

    def test_14_ide_adapter_takes_no_external_input_and_runs_a_fixed_script(self):
        import inspect
        sig = inspect.signature(wc_ide.VSCodeProcessAdapter.collect)
        self.assertEqual(list(sig.parameters), ["self"], "collect() must take no caller-supplied input")
        self.assertIsInstance(wc_ide._TITLED_WINDOWS_SCRIPT, str)
        sig2 = inspect.signature(wc_ide._run_powershell)
        self.assertEqual(list(sig2.parameters), ["script", "timeout"])
        # the ONE call site passes the fixed module-level constant, never a built/formatted string
        src = inspect.getsource(wc_ide.VSCodeProcessAdapter.collect)
        self.assertIn("_run_powershell(_TITLED_WINDOWS_SCRIPT)", src)

    def test_14_git_adapter_never_mutates(self):
        from core.v12.integrations.connectors import LocalGitConnector
        for action in LocalGitConnector.spec.actions:
            self.assertEqual(action.risk, "LOW")
            self.assertFalse(action.mutates)

    def test_14_work_context_values_are_never_consulted_by_cost_guard_or_authorization(self):
        import inspect
        import core.cost_guard.guard as guard_mod
        import orchestration.authorization as auth_mod
        for mod in (guard_mod, auth_mod):
            src = inspect.getsource(mod)
            self.assertNotIn("work_context", src)

    def test_14_terminal_execution_stays_disabled_by_default(self):
        # Work Context must never gain or imply an execution path; the pre-existing IDE terminal
        # (a DIFFERENT, unrelated feature -- ide/server.py) must still default OFF.
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DOOM_IDE_TERMINAL_ENABLED", None)
            import importlib
            import ide.server as ide_srv
            importlib.reload(ide_srv)
            self.assertFalse(ide_srv._terminal_enabled())


# -- 15. Cross-process behaviour ----------------------------------------------------------------------
class TestCrossProcessBehaviour(unittest.TestCase):
    def test_15_store_is_documented_as_process_local_not_shared(self):
        """No IPC/shared-memory/DB backing exists for the store today (see test_12): two processes
        (e.g. the dashboard server and a console doom.py run) each get an independent snapshot. This
        test documents that boundary with a real subprocess rather than asserting it only in prose."""
        import subprocess
        code = (
            "import sys; sys.path.insert(0, r'%s'); "
            "from core.v14 import work_context as wc; "
            "print(wc.get_work_context_store().snapshot().current_task.value)"
        ) % PROJECT_ROOT
        wc.get_work_context_store().set_user_task(wc.ActivityType.DEVELOPMENT, "parent process task")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.stdout.strip(), "None", "a fresh process must not see the parent's in-memory state")
        wc.use_work_context_store_for_tests(None)

    def test_15_git_evidence_is_consistent_when_queried_from_a_fresh_process(self):
        import subprocess
        code = (
            "import sys; sys.path.insert(0, r'%s'); "
            "from core.v14.work_context_git import collect_git_evidence; "
            "print(collect_git_evidence(r'%s').get('repository'))"
        ) % (PROJECT_ROOT, PROJECT_ROOT)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.stdout.strip().splitlines()[-1], "DOOM")


if __name__ == "__main__":
    unittest.main(verbosity=2)
