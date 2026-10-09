#!/usr/bin/env python
"""V14.9.3 -- Unified Current Work & Activity Intelligence.

Audit of V14.9.2 found one real, demonstrable gap: refresh_from_ide() never cleared a PREVIOUSLY
resolved IDE/GIT-sourced field when the IDE closed, became ambiguous, or moved to a different,
unconfigured workspace -- so a closed IDE (or a stale repository/branch left over from an earlier
workspace) was presented as if it were still live, current activity. This file pins the fix in
core/v14/work_context.py:refresh_from_ide() and the precedence/consistency guarantees around it.
"""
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
from test_v14_9_2_live_work_context import LiveTestBase  # noqa: E402


# -- 1. A closed/ambiguous IDE clears previously-resolved IDE-sourced fields ------------------------
class TestClosedIdeClearsStaleFields(LiveTestBase):
    def test_1_ide_closed_clears_previously_resolved_fields(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM", "current_file": "a.py"}):
            wc.refresh_from_ide(self.store)
        snap = self.store.snapshot()
        self.assertEqual(snap.workspace.value, "DOOM")
        self.assertEqual(snap.project.value, "DOOM")
        with patch("core.v14.work_context_ide.collect_ide_evidence", return_value={}):
            wc.refresh_from_ide(self.store)
        snap = self.store.snapshot()
        self.assertIsNone(snap.ide.value)
        self.assertIsNone(snap.workspace.value)
        self.assertIsNone(snap.current_file.value)
        self.assertIsNone(snap.project.value)

    def test_2_ambiguous_windows_also_clears_previously_resolved_fields(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM", "current_file": "a.py"}):
            wc.refresh_from_ide(self.store)
        self.assertEqual(self.store.snapshot().workspace.value, "DOOM")
        with patch("core.v14.work_context_ide._run_powershell",
                  return_value="a - Visual Studio Code\nb - Visual Studio Code"):
            self.assertEqual(wc_ide.collect_ide_evidence(), {})
            wc.refresh_from_ide(self.store)
        snap = self.store.snapshot()
        self.assertIsNone(snap.workspace.value)
        self.assertIsNone(snap.ide.value)

    def test_3_closed_ide_also_clears_stale_repository_and_branch(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM",
                               "resolved_workspace_root": PROJECT_ROOT}), \
                patch("core.v14.work_context_git.collect_git_evidence",
                      return_value={"repository": "DOOM", "branch": "main"}):
            wc.refresh_from_ide(self.store)
        self.assertEqual(self.store.snapshot().branch.value, "main")
        with patch("core.v14.work_context_ide.collect_ide_evidence", return_value={}):
            wc.refresh_from_ide(self.store)
        snap = self.store.snapshot()
        self.assertIsNone(snap.repository.value)
        self.assertIsNone(snap.branch.value)


# -- 2. A workspace switch to an unconfigured root retires the OLD repository/branch ----------------
class TestWorkspaceSwitchRetiresOldGitEvidence(LiveTestBase):
    def test_4_switching_to_an_unconfigured_workspace_clears_old_repository_and_branch(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM",
                               "resolved_workspace_root": PROJECT_ROOT}), \
                patch("core.v14.work_context_git.collect_git_evidence",
                      return_value={"repository": "DOOM", "branch": "main"}):
            wc.refresh_from_ide(self.store)
        self.assertEqual(self.store.snapshot().repository.value, "DOOM")
        # The IDE now reports a DIFFERENT workspace with no configured root to resolve git from --
        # the old "DOOM"/"main" belong to the PREVIOUS workspace and must not linger as if current.
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "SomeOtherRepo", "current_file": "x.py"}):
            wc.refresh_from_ide(self.store)
        snap = self.store.snapshot()
        self.assertEqual(snap.workspace.value, "SomeOtherRepo")
        self.assertIsNone(snap.repository.value)
        self.assertIsNone(snap.branch.value)


# -- 3. A transient git probe failure on an UNCHANGED workspace must not flicker to unknown ----------
class TestTransientGitFailureDoesNotFlicker(LiveTestBase):
    def test_5_same_workspace_git_timeout_preserves_the_last_good_branch(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM",
                               "resolved_workspace_root": PROJECT_ROOT}), \
                patch("core.v14.work_context_git.collect_git_evidence",
                      return_value={"repository": "DOOM", "branch": "main"}):
            wc.refresh_from_ide(self.store)
        self.assertEqual(self.store.snapshot().branch.value, "main")
        # Same workspace reported again, but this cycle's git probe comes back empty (a transient
        # failure, not evidence the repo changed) -- the last good branch must survive.
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM",
                               "resolved_workspace_root": PROJECT_ROOT}), \
                patch("core.v14.work_context_git.collect_git_evidence", return_value={}):
            wc.refresh_from_ide(self.store)
        self.assertEqual(self.store.snapshot().branch.value, "main")


# -- 4. USER-sourced facts are never cleared by a closed/changed IDE (precedence protection) ---------
class TestUserFactsSurviveIdeLoss(LiveTestBase):
    def test_6_user_project_and_task_survive_ide_closing(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM", "current_file": "a.py"}):
            wc.refresh_from_ide(self.store)
        self.store.set_user_project("Alpha Initiative")
        self.store.set_user_task(wc.ActivityType.DEVELOPMENT, "the login flow")
        with patch("core.v14.work_context_ide.collect_ide_evidence", return_value={}):
            wc.refresh_from_ide(self.store)
        snap = self.store.snapshot()
        self.assertEqual(snap.project.value, "Alpha Initiative")
        self.assertEqual(snap.project.source, wc.Evidence.USER)
        self.assertEqual(snap.current_task.value, "the login flow")
        # but the IDE-only fields (never USER-sourced) are correctly cleared
        self.assertIsNone(snap.workspace.value)
        self.assertIsNone(snap.current_file.value)

    def test_7_ide_sourced_project_is_cleared_but_a_corroborated_user_project_is_not(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM", "current_file": "a.py"}):
            wc.refresh_from_ide(self.store)
        self.assertEqual(self.store.snapshot().project.source, wc.Evidence.IDE)
        with patch("core.v14.work_context_ide.collect_ide_evidence", return_value={}):
            wc.refresh_from_ide(self.store)
        self.assertIsNone(self.store.snapshot().project.value)


# -- 5. Dashboard and reasoning consume the same corrected, canonical store --------------------------
class TestDashboardAndReasoningStayConsistent(LiveTestBase):
    def test_8_dashboard_reflects_the_same_stale_clear_as_the_reasoning_path(self):
        with patch("core.v14.work_context_ide.collect_ide_evidence",
                  return_value={"ide": "VS Code", "workspace": "DOOM", "current_file": "a.py"}):
            wc.refresh_from_ide(self.store)
        self.assertIn("workspace=DOOM", wc.compact_line())
        with patch("core.v14.work_context_ide.collect_ide_evidence", return_value={}):
            wc.refresh_from_ide(self.store)
        # Reasoning-facing renderers show nothing now (no stale "workspace=DOOM").
        self.assertEqual(wc.compact_line(), "")
        self.assertEqual(wc.render_prompt_block(), "")
        # The dashboard API, reading the SAME store via the SAME refresh function, agrees.
        import time
        from fastapi.testclient import TestClient
        import dashboard.ask_session as ask_session
        import dashboard.server as dash
        owner, raw = "test_owner_v1493", "v1493-raw-session-token"
        row = {"owner_id": owner, "session_id_hash": ask_session.hash_session_token(raw),
               "csrf_token": "v1493-csrf", "expires_at": time.time() + 3600, "revoked_at": None}
        with patch.object(ask_session.proactive_store, "get_ask_session",
                          side_effect=lambda h: row if h == ask_session.hash_session_token(raw) else None), \
                patch("core.v14.work_context.get_work_context_store", return_value=self.store), \
                patch("core.v14.work_context_ide.collect_ide_evidence", return_value={}):
            client = TestClient(dash.app, base_url="http://localhost:8000")
            client.cookies.set(ask_session.COOKIE_NAME, raw)
            resp = client.get("/api/work_context", headers={"Origin": "http://localhost:8000"})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()["work_context"]
        self.assertIsNone(body["workspace"]["value"])
        self.assertIsNone(body["ide"]["value"])


# -- 6. The architecture is still ready for a future IDE adapter, Cursor still not implemented -------
class TestCursorStillNotImplemented(unittest.TestCase):
    def test_9_no_cursor_adapter_is_registered(self):
        names = [a.name for a in wc_ide._ADAPTERS]
        self.assertNotIn("Cursor", names)
        self.assertEqual(names, ["VS Code"])

    def test_10_the_adapter_contract_is_still_generic(self):
        import inspect
        sig = inspect.signature(wc_ide.IDEAdapter.collect)
        self.assertEqual(list(sig.parameters), ["self"])


if __name__ == "__main__":
    unittest.main()
