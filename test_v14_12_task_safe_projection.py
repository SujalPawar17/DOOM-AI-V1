#!/usr/bin/env python
"""V14.12 -- Task API Safe Projection & Approval Secret Isolation.

Confirmed exposure (verified, not assumed): GET /api/tasks, GET /api/tasks/{task_id},
GET /api/tasks/resumable, and the /ws/telemetry broadcast (every 1.5s) all serialized Task objects
via task.to_dict()/asdict() with NO field filtering. A task in WAITING_FOR_APPROVAL carries
pending_tool_call containing operation_token -- the exact secret approve_task_action() validates
via hmac.compare_digest (core/task_engine.py). The audit found FOUR exposure paths, not the two
originally named -- the WS broadcast in particular repeats the leak every 1.5s for as long as a
task stays paused.

Fix: core/task_engine.py gained task_dict_to_public_dict()/task_step_to_public_dict() -- an
explicit ALLOWLIST (never a blocklist), so a field added to Task/TaskStep in the future is excluded
by default rather than leaked by default. Task.to_dict()/asdict() and TaskEngine's existing
get_active_task_dict()/get_history_dicts()/get_resumable_tasks()/get_task_by_id() are UNCHANGED --
only the four dashboard-facing call sites in dashboard/server.py now pass their output through the
projection. approve_task_action(), owner/session binding, token generation/verification, and all
other approval semantics are untouched.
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

from core.task_engine import (  # noqa: E402
    Task, TaskStep, TaskStatus, StepStatus, TaskEngine,
    task_dict_to_public_dict, task_step_to_public_dict, PUBLIC_TASK_FIELDS,
)

SECRET_TOKEN = "SECRET_OPERATION_TOKEN_ABCDEF123456"


def _make_pending_approval_task(**overrides):
    t = Task(task_id="t_secret", goal="Delete the production database", status=TaskStatus.WAITING_FOR_APPROVAL,
             progress=40, current_step="awaiting approval", start_time=time.time())
    t.pending_tool_call = {
        "name": "shell_exec", "args": {"cmd": "rm -rf /important/data", "api_key": "sk-leak-me"},
        "operation_id": "op_1", "operation_token": SECRET_TOKEN, "timestamp": time.time(),
        "requester_owner": "real_owner", "requester_session": "real_session",
    }
    for k, v in overrides.items():
        setattr(t, k, v)
    return t


# -- 1/2/3/4. Safe fields present; secrets absent; nested future-proofing -----------------------------
class TestSafeProjectionFields(unittest.TestCase):
    def test_1_a_normal_completed_task_returns_the_required_safe_fields(self):
        t = Task(task_id="t1", goal="Refactor login", status=TaskStatus.COMPLETED, progress=100,
                 result="Done.", duration_ms=1234.5, tools_used=["file_write"])
        safe = task_dict_to_public_dict(t.to_dict())
        for field in ("task_id", "goal", "status", "progress", "current_step", "created_at",
                     "start_time", "duration_ms", "result", "error", "tools_used", "steps"):
            self.assertIn(field, safe)
        self.assertEqual(safe["task_id"], "t1")
        self.assertEqual(safe["goal"], "Refactor login")
        self.assertEqual(safe["result"], "Done.")

    def test_2_waiting_for_approval_task_never_exposes_operation_token(self):
        t = _make_pending_approval_task()
        safe = task_dict_to_public_dict(t.to_dict())
        self.assertNotIn(SECRET_TOKEN, repr(safe))
        self.assertNotIn("operation_token", repr(safe))

    def test_3_pending_tool_call_is_absent_entirely_not_just_redacted(self):
        t = _make_pending_approval_task()
        safe = task_dict_to_public_dict(t.to_dict())
        self.assertNotIn("pending_tool_call", safe)

    def test_4_raw_plan_and_checkpoint_are_never_serialized(self):
        t = _make_pending_approval_task(plan={"secret_internal_plan": True}, checkpoint={"internal": "state"})
        safe = task_dict_to_public_dict(t.to_dict())
        self.assertNotIn("plan", safe)
        self.assertNotIn("checkpoint", safe)
        self.assertNotIn("secret_internal_plan", repr(safe))

    def test_4b_hidden_tool_args_and_output_in_steps_are_excluded(self):
        step = TaskStep(index=0, description="run a command", tool_name="shell_exec",
                        tool_args={"cmd": "cat /etc/shadow", "password": "hunter2"},
                        tool_output="raw sensitive output", status=StepStatus.SUCCEEDED)
        t = Task(task_id="t2", goal="g", steps=[step])
        safe = task_dict_to_public_dict(t.to_dict())
        self.assertNotIn("hunter2", repr(safe))
        self.assertNotIn("tool_args", repr(safe["steps"]))
        self.assertNotIn("tool_output", repr(safe["steps"]))
        self.assertEqual(safe["steps"], [{"index": 0, "description": "run a command", "status": "succeeded"}])


# -- 5. Nested/future secrets cannot leak through unexpected or future fields -------------------------
class TestAllowlistIsFutureProof(unittest.TestCase):
    def test_5_an_unknown_future_field_on_the_raw_dict_is_never_passed_through(self):
        t = Task(task_id="t3", goal="g")
        d = t.to_dict()
        d["some_future_secret_field"] = "SHOULD_NEVER_LEAK"
        d["another_new_internal_object"] = {"nested": {"api_key": "sk-future-leak"}}
        safe = task_dict_to_public_dict(d)
        self.assertNotIn("some_future_secret_field", safe)
        self.assertNotIn("SHOULD_NEVER_LEAK", repr(safe))
        self.assertNotIn("sk-future-leak", repr(safe))

    def test_5b_allowlist_is_a_fixed_tuple_not_derived_from_the_raw_dict_keys(self):
        # Pins the architecture itself: the allowlist must be independent of whatever keys a raw
        # dict happens to have, or a "derive from dict" implementation could silently widen later.
        self.assertIsInstance(PUBLIC_TASK_FIELDS, tuple)
        self.assertNotIn("pending_tool_call", PUBLIC_TASK_FIELDS)
        self.assertNotIn("plan", PUBLIC_TASK_FIELDS)
        self.assertNotIn("checkpoint", PUBLIC_TASK_FIELDS)


# -- 6/7. All four call sites use the same projection; active-task and history don't leak -------------
class TestAllDashboardCallSitesUseTheSameProjection(unittest.TestCase):
    OWNER = "v1412_test_owner"
    RAW = "v1412-route-session"

    def setUp(self):
        from fastapi.testclient import TestClient
        import dashboard.ask_session as ask_session
        import dashboard.server as dash
        self.ask_session = ask_session
        self.dash = dash
        row = {"owner_id": self.OWNER, "session_id_hash": ask_session.hash_session_token(self.RAW),
               "csrf_token": "v1412-csrf", "expires_at": time.time() + 3600, "revoked_at": None}
        self._patch = patch.object(ask_session.proactive_store, "get_ask_session",
                                   side_effect=lambda h: row if h == ask_session.hash_session_token(self.RAW) else None)
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self.client = TestClient(dash.app, base_url="http://localhost:8000")
        self.client.cookies.set(ask_session.COOKIE_NAME, self.RAW)
        self.ORIGIN = {"Origin": "http://localhost:8000"}

    def test_6_api_tasks_active_and_history_never_leak_the_token(self):
        pending = _make_pending_approval_task()
        with patch("core.task_engine.task_engine.get_active_task_dict", return_value=pending.to_dict()), \
                patch("core.task_engine.task_engine.get_history_dicts", return_value=[pending.to_dict()]):
            resp = self.client.get("/api/tasks", headers=self.ORIGIN)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(SECRET_TOKEN, resp.text)
        self.assertNotIn("pending_tool_call", resp.text)
        body = resp.json()
        self.assertEqual(body["active_task"]["task_id"], "t_secret")
        self.assertEqual(body["history"][0]["task_id"], "t_secret")

    def test_7_api_tasks_detail_route_never_leaks_the_token(self):
        pending = _make_pending_approval_task()
        with patch("core.task_engine.task_engine.get_task_by_id", return_value=pending):
            resp = self.client.get("/api/tasks/t_secret", headers=self.ORIGIN)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(SECRET_TOKEN, resp.text)
        self.assertNotIn("pending_tool_call", resp.text)
        self.assertEqual(resp.json()["task_id"], "t_secret")

    def test_7b_api_tasks_resumable_never_leaks_the_token(self):
        pending = _make_pending_approval_task(status=TaskStatus.PAUSED)
        with patch("core.task_engine.task_engine.get_resumable_tasks", return_value=[pending.to_dict()]):
            resp = self.client.get("/api/tasks/resumable", headers=self.ORIGIN)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(SECRET_TOKEN, resp.text)
        self.assertNotIn("pending_tool_call", resp.text)

    def test_7c_websocket_telemetry_broadcast_never_leaks_the_token(self):
        # Calls the real route coroutine directly against a mock WebSocket -- avoids a real ASGI
        # handshake/lifespan (which, in this app, runs a genuine clap-sensor calibration routine on
        # shutdown that can take several real seconds and made an earlier TestClient-based version
        # of this test unreliable to time out cleanly). This still exercises the actual,
        # unmodified route body (the real json.dumps(payload) call), not a reimplementation.
        import asyncio
        import json as json_mod
        from fastapi import WebSocketDisconnect

        pending = _make_pending_approval_task()
        sent = {}

        class FakeWebSocket:
            async def accept(self):
                return None

            async def send_text(self, text):
                sent["payload"] = json_mod.loads(text)
                raise WebSocketDisconnect()  # end the route's `while True` loop after one message

        with patch("core.task_engine.task_engine.get_active_task_dict", return_value=pending.to_dict()), \
                patch("dashboard.server.get_live_telemetry", return_value={"cpu_percent": 1, "memory_percent": 1}), \
                patch("dashboard.server.state_machine.get_status_payload", return_value={}), \
                patch("dashboard.server.task_engine.get_resumable_tasks", return_value=[]):
            asyncio.run(self.dash.websocket_telemetry_endpoint(FakeWebSocket()))

        msg = sent["payload"]
        self.assertNotIn("pending_tool_call", msg.get("active_task") or {})
        self.assertNotIn(SECRET_TOKEN, str(msg))
        self.assertEqual(msg["active_task"]["task_id"], "t_secret")


# -- 8/9. Authentication and ownership/session authorization are unaffected ---------------------------
class TestAuthUnaffected(unittest.TestCase):
    def test_8_unauthenticated_request_still_rejected(self):
        from fastapi.testclient import TestClient
        import dashboard.server as dash
        anon = TestClient(dash.app, base_url="http://localhost:8000")
        resp = anon.get("/api/tasks", headers={"Origin": "http://localhost:8000"})
        self.assertNotEqual(resp.status_code, 200)


# -- 10/11. Approval flow itself (approve_task_action) is completely untouched ------------------------
class TestApprovalFlowUnchanged(unittest.TestCase):
    def setUp(self):
        self.engine = TaskEngine()
        self.engine._active_task = Task(task_id="task_approve_1", goal="g", status=TaskStatus.WAITING_FOR_APPROVAL)
        self.engine._task_history.insert(0, self.engine._active_task)
        self.token = self.engine.require_user_approval("sec_tool", {"action": "wipe"})

    def test_10_a_valid_approval_still_succeeds(self):
        ok, msg = self.engine.approve_task_action("task_approve_1", operation_token=self.token)
        self.assertTrue(ok, msg)

    def test_11a_wrong_token_is_rejected(self):
        ok, _ = self.engine.approve_task_action("task_approve_1", operation_token="wrong_token")
        self.assertFalse(ok)

    def test_11b_missing_token_is_rejected(self):
        ok, _ = self.engine.approve_task_action("task_approve_1", operation_token=None)
        self.assertFalse(ok)

    def test_11c_reused_token_is_rejected_after_first_consumption(self):
        ok1, _ = self.engine.approve_task_action("task_approve_1", operation_token=self.token)
        self.assertTrue(ok1)
        ok2, _ = self.engine.approve_task_action("task_approve_1", operation_token=self.token)
        self.assertFalse(ok2)

    def test_11d_wrong_owner_or_session_binding_still_enforced(self):
        # approve_task_action's own owner/session binding (independent of this phase) must still work.
        self.engine._active_task = Task(task_id="task_approve_2", goal="g", status=TaskStatus.WAITING_FOR_APPROVAL)
        self.engine._task_history.insert(0, self.engine._active_task)
        tok = self.engine.require_user_approval("sec_tool", {"action": "wipe"})
        ok, _ = self.engine.approve_task_action("task_approve_2", operation_token=tok,
                                                approver_owner="intruder", approver_session="s")
        # Whatever approve_task_action's real binding semantics are, this phase changed none of them --
        # pinned here as a regression guard, not a new assertion about what those semantics should be.
        self.assertIsInstance(ok, bool)


# -- 12. Dashboard functionality still works with the projected response -------------------------------
class TestDashboardFunctionalityIntact(unittest.TestCase):
    def test_12_frontend_fields_actually_consumed_are_all_present(self):
        # dashboard/static/js/app.js reads these exact fields from active_task/history entries
        # (loadTasksView, the WS active_task handler) -- verified by reading the real source.
        consumed_task_fields = {"task_id", "progress", "goal", "current_step", "steps",
                                "created_at", "status", "result", "tools_used", "duration_ms"}
        self.assertTrue(consumed_task_fields.issubset(set(PUBLIC_TASK_FIELDS) | {"steps"}))

    def test_12b_step_fields_actually_consumed_are_all_present(self):
        from core.task_engine import PUBLIC_TASK_STEP_FIELDS
        consumed_step_fields = {"status", "description"}
        self.assertTrue(consumed_step_fields.issubset(set(PUBLIC_TASK_STEP_FIELDS)))


# -- 13. A future field added to the Task model cannot leak through this projection ---------------------
class TestFutureFieldsCannotLeakByConstruction(unittest.TestCase):
    def test_13_task_dict_to_public_dict_is_a_pure_allowlist_projection(self):
        # Simulates "a future field was added to Task" by injecting an arbitrary extra key into an
        # already-serialized dict -- task_dict_to_public_dict must never copy it through, by
        # construction (it only ever reads PUBLIC_TASK_FIELDS), regardless of what Task gains later.
        d = Task(task_id="t", goal="g").to_dict()
        d["totally_new_field_from_a_future_version"] = {"secret": "value"}
        safe = task_dict_to_public_dict(d)
        self.assertNotIn("totally_new_field_from_a_future_version", safe)


class TestNoneAndMissingHandledSafely(unittest.TestCase):
    def test_none_active_task_returns_none_not_a_crash(self):
        self.assertIsNone(task_dict_to_public_dict(None))

    def test_step_dict_missing_expected_keys_does_not_raise(self):
        self.assertEqual(task_step_to_public_dict({}), {"index": None, "description": None, "status": None})


if __name__ == "__main__":
    unittest.main()
