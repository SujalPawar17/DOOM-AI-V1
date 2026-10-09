#!/usr/bin/env python
"""V14.11 -- Real Activity Intelligence: a read-only, deduplicated Recent Activity projection over
existing canonical records (task history, episodic memory, proactive approvals).

Audit found: core.task_engine's Task history includes the CURRENTLY ACTIVE task (inserted into
history immediately on creation, mutated in place) -- filtering to terminal statuses only is load-
bearing, not cosmetic, or the still-active task (already shown by the Active Task card) would be
duplicated and could show a stale mid-transition status. Task.created_at/updated_at are "%H:%M:%S"
strings with no date component and cannot be converted to a genuine timestamp -- start_time (a real
time.time() float) is used instead. list_hud_approvals() never selects a creation timestamp (only
valid_until) -- a new, separate, additive method (list_recent_approvals_for_activity) was added
rather than touching that existing, tested function. Proactive approvals are genuinely owner-scoped
at the SQL layer; task history and episodic memory have no owner column at all (same as their
existing /api/tasks and /api/memory/episodes routes) -- documented, not silently assumed away.
"""
import os
import sys
import time
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ["PROACTIVE_V8_ENABLED"] = "true"

from dashboard import recent_activity as ra  # noqa: E402


def _iso(ts: float) -> str:
    import datetime
    return datetime.datetime.fromtimestamp(ts).isoformat()


# -- 1. Genuine activity appears correctly, with accurate lifecycle status ----------------------------
class TestTaskItemsFiltering(unittest.TestCase):
    def test_1_terminal_statuses_are_included_with_correct_labels(self):
        now = time.time()
        history = [
            {"task_id": "t1", "goal": "Refactor login", "status": "COMPLETED", "start_time": now - 10},
            {"task_id": "t2", "goal": "Deploy service", "status": "FAILED", "start_time": now - 20},
            {"task_id": "t3", "goal": "Partial thing", "status": "PARTIAL_SUCCESS", "start_time": now - 30},
            {"task_id": "t4", "goal": "Cancelled thing", "status": "CANCELLED", "start_time": now - 40},
        ]
        items = ra._task_items(history)
        labels = {it["id"]: it["status"] for it in items}
        self.assertEqual(labels["task:t1"], "Completed")
        self.assertEqual(labels["task:t2"], "Failed")
        self.assertEqual(labels["task:t3"], "Partially completed")
        self.assertEqual(labels["task:t4"], "Cancelled")

    def test_2_non_terminal_task_statuses_are_excluded(self):
        # This is the real bug the audit found: get_history_dicts() also contains the currently
        # ACTIVE task (same mutable object, inserted on creation). It must never appear here --
        # it's already shown by the separate Active Task card, and showing it here risks a stale,
        # mid-transition status.
        now = time.time()
        history = [
            {"task_id": "active1", "goal": "Still going", "status": "RUNNING", "start_time": now},
            {"task_id": "active2", "goal": "Just created", "status": "CREATED", "start_time": now},
            {"task_id": "active3", "goal": "Waiting", "status": "WAITING_FOR_APPROVAL", "start_time": now},
        ]
        items = ra._task_items(history)
        self.assertEqual(items, [])

    def test_3_a_task_missing_start_time_is_skipped_not_fabricated(self):
        history = [{"task_id": "t1", "goal": "No timestamp", "status": "COMPLETED", "start_time": None}]
        self.assertEqual(ra._task_items(history), [])

    def test_4_a_task_missing_goal_is_skipped(self):
        history = [{"task_id": "t1", "goal": "", "status": "COMPLETED", "start_time": time.time()}]
        self.assertEqual(ra._task_items(history), [])


class TestEpisodeItems(unittest.TestCase):
    def test_5_success_and_failure_map_correctly(self):
        now = time.time()
        rows = [
            {"id": "e1", "goal": "Did a thing", "success": True, "timestamp": _iso(now)},
            {"id": "e2", "goal": "Failed a thing", "success": False, "timestamp": _iso(now - 5)},
        ]
        items = ra._episode_items(rows)
        self.assertEqual(items[0]["status"], "Completed")
        self.assertEqual(items[1]["status"], "Failed")

    def test_6_an_unparseable_timestamp_is_skipped_not_fabricated(self):
        rows = [{"id": "e1", "goal": "Bad ts", "success": True, "timestamp": "not-a-date"}]
        self.assertEqual(ra._episode_items(rows), [])

    def test_7_a_missing_timestamp_is_skipped(self):
        rows = [{"id": "e1", "goal": "No ts", "success": True, "timestamp": None}]
        self.assertEqual(ra._episode_items(rows), [])


# -- 2. Pending approvals labeled correctly; stale PENDING relabeled from its own valid_until field ---
class TestApprovalItems(unittest.TestCase):
    def test_8_each_lifecycle_status_maps_to_an_honest_label(self):
        now = time.time()
        rows = [
            {"approval_id": "a1", "action_type": "write_file", "risk_class": "LOW", "status": "PENDING",
             "valid_until": now + 300, "created_at": now},
            {"approval_id": "a2", "action_type": "write_file", "risk_class": "LOW", "status": "APPROVED",
             "valid_until": now + 300, "created_at": now - 10},
            {"approval_id": "a3", "action_type": "write_file", "risk_class": "LOW", "status": "REJECTED",
             "valid_until": now + 300, "created_at": now - 20},
        ]
        items = ra._approval_items(rows)
        labels = {it["id"]: it["status"] for it in items}
        self.assertEqual(labels["approval:a1"], "Pending approval")
        self.assertEqual(labels["approval:a2"], "Approved")
        self.assertEqual(labels["approval:a3"], "Rejected")

    def test_9_a_stale_pending_past_its_own_valid_until_is_relabeled_expired(self):
        now = time.time()
        rows = [{"approval_id": "a1", "action_type": "write_file", "risk_class": "LOW", "status": "PENDING",
                "valid_until": now - 100, "created_at": now - 500}]
        items = ra._approval_items(rows)
        self.assertEqual(items[0]["status"], "Expired")

    def test_10_a_still_valid_pending_is_not_relabeled(self):
        now = time.time()
        rows = [{"approval_id": "a1", "action_type": "write_file", "risk_class": "LOW", "status": "PENDING",
                "valid_until": now + 100, "created_at": now}]
        items = ra._approval_items(rows)
        self.assertEqual(items[0]["status"], "Pending approval")

    def test_11_a_row_missing_created_at_is_skipped_not_fabricated(self):
        rows = [{"approval_id": "a1", "action_type": "x", "risk_class": "LOW", "status": "APPROVED",
                "valid_until": time.time(), "created_at": None}]
        self.assertEqual(ra._approval_items(rows), [])


# -- 3. Duplicate-event handling ------------------------------------------------------------------------
class TestDeduplication(unittest.TestCase):
    def test_12_same_goal_close_in_time_keeps_task_drops_episode(self):
        now = time.time()
        items = [
            {"id": "task:t1", "category": "task", "status": "Completed", "title": "Refactor login",
             "timestamp": now, "source": "task_engine", "_goal_norm": "refactor login"},
            {"id": "episode:e1", "category": "episode", "status": "Completed", "title": "Refactor login",
             "timestamp": now + 3, "source": "episodic_memory", "_goal_norm": "refactor login"},
        ]
        result = ra._dedupe_tasks_and_episodes(items)
        ids = [it["id"] for it in result]
        self.assertIn("task:t1", ids)
        self.assertNotIn("episode:e1", ids)

    def test_13_same_goal_far_apart_in_time_keeps_both(self):
        now = time.time()
        items = [
            {"id": "task:t1", "category": "task", "status": "Completed", "title": "Refactor login",
             "timestamp": now, "source": "task_engine", "_goal_norm": "refactor login"},
            {"id": "episode:e1", "category": "episode", "status": "Completed", "title": "Refactor login",
             "timestamp": now - 5000, "source": "episodic_memory", "_goal_norm": "refactor login"},
        ]
        result = ra._dedupe_tasks_and_episodes(items)
        ids = [it["id"] for it in result]
        self.assertIn("task:t1", ids)
        self.assertIn("episode:e1", ids)

    def test_14_different_goals_close_in_time_keeps_both(self):
        now = time.time()
        items = [
            {"id": "task:t1", "category": "task", "status": "Completed", "title": "Refactor login",
             "timestamp": now, "source": "task_engine", "_goal_norm": "refactor login"},
            {"id": "episode:e1", "category": "episode", "status": "Completed", "title": "Deploy service",
             "timestamp": now + 1, "source": "episodic_memory", "_goal_norm": "deploy service"},
        ]
        result = ra._dedupe_tasks_and_episodes(items)
        self.assertEqual(len(result), 2)


# -- 4. Chronological ordering, empty activity, unavailable sources, stable partial failure -----------
class TestBuildRecentActivity(unittest.TestCase):
    def test_15_items_are_sorted_newest_first(self):
        now = time.time()
        with patch("core.task_engine.task_engine.get_history_dicts",
                  return_value=[{"task_id": "t1", "goal": "Older", "status": "COMPLETED", "start_time": now - 100},
                               {"task_id": "t2", "goal": "Newer", "status": "COMPLETED", "start_time": now - 10}]), \
                patch("proactive.config.is_ask_enabled", return_value=False), \
                patch("database.postgres_db.postgres_manager.is_connected", return_value=False):
            result = ra.build_recent_activity("owner1")
        self.assertEqual([it["id"] for it in result["items"]], ["task:t2", "task:t1"])

    def test_16_genuinely_empty_activity_returns_no_fabricated_rows(self):
        with patch("core.task_engine.task_engine.get_history_dicts", return_value=[]), \
                patch("proactive.config.is_ask_enabled", return_value=False), \
                patch("database.postgres_db.postgres_manager.is_connected", return_value=False):
            result = ra.build_recent_activity("owner1")
        self.assertEqual(result["items"], [])
        self.assertEqual(result["sources"]["approvals"], "disabled")
        self.assertEqual(result["sources"]["episodes"], "unavailable")

    def test_17_a_failing_source_is_marked_unavailable_but_does_not_break_the_others(self):
        now = time.time()
        with patch("core.task_engine.task_engine.get_history_dicts",
                  side_effect=RuntimeError("boom")), \
                patch("proactive.config.is_ask_enabled", return_value=False), \
                patch("database.postgres_db.postgres_manager.is_connected", return_value=True), \
                patch("database.postgres_db.postgres_manager.get_recent_episodes",
                      return_value=[{"id": "e1", "goal": "Still works", "success": True, "timestamp": _iso(now)}]):
            result = ra.build_recent_activity("owner1")
        self.assertEqual(result["sources"]["tasks"], "unavailable")
        self.assertEqual(result["sources"]["episodes"], "ok")
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["id"], "episode:e1")

    def test_18_approvals_disabled_by_default_is_reported_honestly_not_as_an_error(self):
        with patch("core.task_engine.task_engine.get_history_dicts", return_value=[]), \
                patch("proactive.config.is_ask_enabled", return_value=False), \
                patch("database.postgres_db.postgres_manager.is_connected", return_value=False):
            result = ra.build_recent_activity("owner1")
        self.assertEqual(result["sources"]["approvals"], "disabled")

    def test_19_limit_is_respected_and_bounded(self):
        now = time.time()
        many = [{"task_id": f"t{i}", "goal": f"Task {i}", "status": "COMPLETED", "start_time": now - i}
               for i in range(50)]
        with patch("core.task_engine.task_engine.get_history_dicts", return_value=many[:ra.RAW_FETCH_LIMIT]), \
                patch("proactive.config.is_ask_enabled", return_value=False), \
                patch("database.postgres_db.postgres_manager.is_connected", return_value=False):
            result = ra.build_recent_activity("owner1", limit=999)
        self.assertLessEqual(len(result["items"]), ra.MAX_LIMIT)


# -- 5. Authenticated vs unauthenticated; session/ownership isolation; no secret leakage ---------------
class TestRouteAuthAndSecurity(unittest.TestCase):
    OWNER = "v1411_test_owner"
    RAW = "v1411-route-session"

    def setUp(self):
        from fastapi.testclient import TestClient
        import dashboard.ask_session as ask_session
        import dashboard.server as dash
        self.ask_session = ask_session
        self.dash = dash
        row = {"owner_id": self.OWNER, "session_id_hash": ask_session.hash_session_token(self.RAW),
               "csrf_token": "v1411-csrf", "expires_at": time.time() + 3600, "revoked_at": None}
        self._patch = patch.object(ask_session.proactive_store, "get_ask_session",
                                   side_effect=lambda h: row if h == ask_session.hash_session_token(self.RAW) else None)
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self.client = TestClient(dash.app, base_url="http://localhost:8000")
        self.client.cookies.set(ask_session.COOKIE_NAME, self.RAW)

    def test_20_anonymous_request_is_rejected(self):
        from fastapi.testclient import TestClient
        anon = TestClient(self.dash.app, base_url="http://localhost:8000")
        resp = anon.get("/api/activity/recent", headers={"Origin": "http://localhost:8000"})
        self.assertNotEqual(resp.status_code, 200)

    def test_21_authenticated_request_succeeds_with_the_canonical_shape(self):
        resp = self.client.get("/api/activity/recent", headers={"Origin": "http://localhost:8000"})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["ok"])
        self.assertIn("items", body)
        self.assertIn("sources", body)

    def test_22_approvals_source_is_queried_with_the_real_authenticated_owner_id(self):
        with patch("proactive.config.is_ask_enabled", return_value=True), \
                patch.object(self.ask_session.proactive_store, "list_recent_approvals_for_activity") as m:
            m.return_value = []
            self.client.get("/api/activity/recent", headers={"Origin": "http://localhost:8000"})
        m.assert_called_once()
        self.assertEqual(m.call_args[0][0], self.OWNER)

    def test_23_no_secret_shaped_fields_in_the_response(self):
        resp = self.client.get("/api/activity/recent", headers={"Origin": "http://localhost:8000"})
        raw = resp.text.lower()
        for forbidden in ("csrf", "param_hash", "binding_hash", "decision_session_id", "action_hash",
                         "operation_token", "pending_tool_call", "session_id_hash", "password", "secret"):
            self.assertNotIn(forbidden, raw)

    def test_24_no_action_execution_or_approval_side_effects(self):
        import orchestration.authorization as auth_mod
        import orchestration.executor as exec_mod
        with patch.object(auth_mod, "stash_pending_plan", side_effect=AssertionError("must not be called")), \
                patch.object(exec_mod, "execute_plan", side_effect=AssertionError("must not be called")):
            resp = self.client.get("/api/activity/recent", headers={"Origin": "http://localhost:8000"})
        self.assertEqual(resp.status_code, 200)


# -- 6. Current Work remains a completely separate concept ---------------------------------------------
class TestCurrentWorkStaysSeparate(unittest.TestCase):
    def test_25_recent_activity_module_never_imports_work_context(self):
        import ast
        src_path = os.path.join(PROJECT_ROOT, "dashboard", "recent_activity.py")
        with open(src_path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        imported_modules = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported_modules.append(node.module)
            elif isinstance(node, ast.Import):
                imported_modules.extend(a.name for a in node.names)
        self.assertFalse(any("work_context" in m for m in imported_modules), imported_modules)


# -- 7. Frontend wiring: no duplicate-fetch risk, no secret-free structural checks ----------------------
class TestFrontendWiring(unittest.TestCase):
    def setUp(self):
        app_js_path = os.path.join(PROJECT_ROOT, "dashboard", "static", "js", "app.js")
        with open(app_js_path, encoding="utf-8") as f:
            self.src = f.read()

    def test_26_loadRecentActivity_is_called_exactly_once_not_on_every_home_switch(self):
        # Called more than once would duplicate rows, since the function only ever appends.
        self.assertEqual(self.src.count("loadRecentActivity();"), 1)
        # And specifically NOT inside switchDOOMView's home branch (that would double-call it).
        switch_start = self.src.index("function switchDOOMView")
        switch_end = self.src.index("\n    }", switch_start)
        self.assertNotIn("loadRecentActivity", self.src[switch_start:switch_end])

    def test_27_a_locked_or_failed_fetch_never_fabricates_a_row(self):
        fn_start = self.src.index("async function loadRecentActivity")
        fn_end = self.src.index("\n    }", self.src.index("} catch (e) {", fn_start))
        body = self.src[fn_start:fn_end]
        self.assertIn("401", body)
        self.assertIn("403", body)
        # Both early-return paths must precede any feed.appendChild call.
        unauth_idx = body.index("401")
        append_idx = body.index("feed.appendChild")
        self.assertLess(unauth_idx, append_idx)

    def test_28_addHomeActivity_client_side_mechanism_is_untouched(self):
        fn_start = self.src.index("function addHomeActivity(text)")
        fn_end = self.src.index("\n    }", fn_start)
        body = self.src[fn_start:fn_end]
        self.assertIn("feed.insertBefore(item, feed.firstChild)", body)
        self.assertIn("while (feed.children.length > 5)", body)


if __name__ == "__main__":
    unittest.main()
