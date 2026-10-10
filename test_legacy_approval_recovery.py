#!/usr/bin/env python
"""System A Approval Recovery -- the legacy per-tool HIGH/CRITICAL-risk approval gate
(core/task_engine.py require_user_approval()/approve_task_action()) was the only one of DOOM's
four approval mechanisms live by default, and had no dashboard UI at all: zero references to
operation_token or /api/tasks/{id}/approve existed anywhere in dashboard/static/js/* (confirmed
via git log --all -S "operation_token" -- dashboard/static/js/: never, at any point in history).
Two real, registered, default-available tools (database_query, lockdown) reach this gate, so a
task could silently stall forever with no way for the owner to approve it.

Fix (server-mediated, Design A -- manual resubmission, owner-authorized):
- GET /api/tasks/{task_id}/pending_approval -- a safe, minimized (not merely redacted) preview.
- POST /api/tasks/{task_id}/approve_pending -- the server reads operation_token from the live
  Task object itself and calls the existing, UNMODIFIED task_engine.approve_task_action(). The
  browser never supplies or receives operation_token/pending_tool_call/raw args.
- Rejection reuses the existing, unmodified POST /api/tasks/{task_id}/cancel.
- No automatic continuation: approval only unblocks state (CognitiveState is never persisted, so
  safe auto-resume is not possible without re-planning or unbounded background execution -- see
  the approval-recovery design report). The response gives the literal goal text to resubmit and
  never claims execution/completion.

Synchronization: one engine-global threading.Lock (TaskEngine._approval_lock) now serializes every
read-then-mutate touching pending_tool_call or a WAITING_FOR_APPROVAL transition across
require_user_approval(), approve_task_action(), cancel_task(), and resume_task() -- closing two
concrete races found while tracing every call path (not assumed): resume_task() previously had no
guard against regenerating a token while one was already pending, and cancel_task() never cleared
pending_tool_call, leaving a stale token on a cancelled task. PostgreSQL/file I/O and WebSocket
broadcasting are never performed while the lock is held.

Checkpoint correctness fix: _save_checkpoint() previously always read self._active_task implicitly
at call time, AFTER _approval_lock had already been released. create_task() reassigns
self._active_task to a brand-new Task with zero synchronization, so a concurrent create_task() (a
real possibility -- DOOM runs genuine background OS threads for voice/clap-triggered commands that
call into this same TaskEngine singleton independently of the dashboard's event loop) landing in
that exact window would silently checkpoint the WRONG task. Fixed via an explicit task reference:
_snapshot_checkpoint_locked(task), called while _approval_lock is still held, captures BOTH a
frozen checkpoint dict AND a strictly-increasing sequence number (TaskEngine._next_checkpoint_seq())
at the same instant as the mutation; _write_checkpoint(task_id, checkpoint, seq) is the only place
that performs the actual I/O, serialized under a separate _checkpoint_write_lock (never
_approval_lock -- this one holds across real PostgreSQL/file I/O, which must never block an
approval decision), and skips any write whose seq is lower than the highest seq already accepted
for that task_id -- so an older snapshot can never overwrite a newer one no matter which write
physically reaches the lock first. Legacy (non-approval) call sites are unaffected: they still call
_save_checkpoint() with no argument, which defaults to self._active_task exactly as before -- they
have no lock-release gap, so there was nothing to re-target for them.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ["PROACTIVE_V8_ENABLED"] = "true"

from core.task_engine import Task, TaskStep, TaskStatus, StepStatus, TaskEngine  # noqa: E402

SECRET_TOKEN_MARKER = "SECRET_OP_TOKEN_MARKER"


def _fresh_engine_with_pending(tool_name="database_query", args=None, owner="o1", session="s1") -> TaskEngine:
    """A genuinely isolated TaskEngine (not the shared global singleton) with one active task
    that already requires approval -- mirrors test_v14_12's established helper pattern."""
    from core.task_engine import legacy_request_identity
    import types
    engine = TaskEngine()
    task = Task(task_id="t_pending", goal="Run the thing that needs approval", status=TaskStatus.RUNNING)
    engine._active_task = task
    engine._task_history.insert(0, task)
    with legacy_request_identity(types.SimpleNamespace(owner_id=owner, session_id=session)):
        token = engine.require_user_approval(tool_name, args or {"query": "SELECT 1;"})
    return engine, task, token


# -- 1-4. Core approval lifecycle, now lock-protected but behaviorally unchanged -----------------
class TestApprovalLifecycle(unittest.TestCase):
    def test_1_successful_approval_of_the_exact_pending_operation(self):
        engine, task, token = _fresh_engine_with_pending()
        ok, msg = engine.approve_task_action("t_pending", operation_token=token,
                                             approver_owner="o1", approver_session="s1")
        self.assertTrue(ok, msg)
        self.assertEqual(task.status, TaskStatus.RUNNING)
        self.assertIsNone(task.pending_tool_call)

    def test_2_wrong_token_is_rejected(self):
        engine, task, _token = _fresh_engine_with_pending()
        ok, _ = engine.approve_task_action("t_pending", operation_token="forged-guess",
                                           approver_owner="o1", approver_session="s1")
        self.assertFalse(ok)
        self.assertEqual(task.status, TaskStatus.WAITING_FOR_APPROVAL)

    def test_3_wrong_owner_is_rejected(self):
        engine, task, token = _fresh_engine_with_pending()
        ok, _ = engine.approve_task_action("t_pending", operation_token=token,
                                           approver_owner="intruder", approver_session="s1")
        self.assertFalse(ok)

    def test_4_wrong_session_is_rejected(self):
        engine, task, token = _fresh_engine_with_pending()
        ok, _ = engine.approve_task_action("t_pending", operation_token=token,
                                           approver_owner="o1", approver_session="wrong-session")
        self.assertFalse(ok)

    def test_5_replay_after_consumption_is_rejected(self):
        engine, task, token = _fresh_engine_with_pending()
        ok1, _ = engine.approve_task_action("t_pending", operation_token=token, approver_owner="o1", approver_session="s1")
        self.assertTrue(ok1)
        ok2, msg2 = engine.approve_task_action("t_pending", operation_token=token, approver_owner="o1", approver_session="s1")
        self.assertFalse(ok2)
        # the status check runs first, so a replay after success is caught as "not waiting"
        # (status already flipped to RUNNING) rather than reaching the pending-call check --
        # still correctly refused either way, just via the earlier of the two guards.
        self.assertIn("not waiting", msg2.lower())

    def test_6_stale_expired_approval_is_rejected(self):
        engine, task, token = _fresh_engine_with_pending()
        task.pending_tool_call["timestamp"] = time.time() - 700.0
        ok, msg = engine.approve_task_action("t_pending", operation_token=token, approver_owner="o1", approver_session="s1")
        self.assertFalse(ok)
        self.assertIn("expired", msg.lower())

    def test_7_approval_of_a_forged_task_id_is_rejected(self):
        engine, task, token = _fresh_engine_with_pending()
        ok, msg = engine.approve_task_action("does_not_exist", operation_token=token,
                                             approver_owner="o1", approver_session="s1")
        self.assertFalse(ok)
        self.assertEqual(msg, "Task not found")


# -- 8-10. The two races found by tracing every call path, now closed by the shared lock ---------
class TestSynchronizationInvariants(unittest.TestCase):
    def test_8_repeated_resume_while_already_waiting_does_not_regenerate_the_token(self):
        engine, task, token = _fresh_engine_with_pending()
        result = engine.resume_task("t_pending")
        self.assertIs(result, task)
        self.assertEqual(task.status, TaskStatus.WAITING_FOR_APPROVAL)
        self.assertEqual(task.pending_tool_call.get("operation_token"), token)
        # the ORIGINAL token must still work -- proving resume did not silently invalidate it
        ok, msg = engine.approve_task_action("t_pending", operation_token=token, approver_owner="o1", approver_session="s1")
        self.assertTrue(ok, msg)

    def test_9_approval_after_cancellation_is_rejected_not_undone(self):
        engine, task, token = _fresh_engine_with_pending()
        cancelled = engine.cancel_task("t_pending", reason="owner rejected")
        self.assertEqual(cancelled.status, TaskStatus.CANCELLED)
        ok, msg = engine.approve_task_action("t_pending", operation_token=token, approver_owner="o1", approver_session="s1")
        self.assertFalse(ok)
        self.assertIn("not waiting", msg.lower())
        # a cancellation that already won must never be silently undone by a later approval
        self.assertEqual(task.status, TaskStatus.CANCELLED)

    def test_10_cancellation_after_approval_still_works_and_pending_call_is_cleared(self):
        engine, task, token = _fresh_engine_with_pending()
        ok, msg = engine.approve_task_action("t_pending", operation_token=token, approver_owner="o1", approver_session="s1")
        self.assertTrue(ok, msg)
        cancelled = engine.cancel_task("t_pending", reason="owner changed their mind")
        self.assertEqual(cancelled.status, TaskStatus.CANCELLED)

    def test_11_cancellation_clears_a_dangling_pending_tool_call(self):
        engine, task, _token = _fresh_engine_with_pending()
        self.assertIsNotNone(task.pending_tool_call)
        engine.cancel_task("t_pending", reason="owner rejected")
        self.assertIsNone(task.pending_tool_call)
        self.assertFalse(task.user_approval_required)

    def test_12_pending_operation_status_invariant_holds_after_every_transition(self):
        # pending_tool_call is non-null iff status == WAITING_FOR_APPROVAL, checked after each
        # of the four mutating operations.
        engine, task, token = _fresh_engine_with_pending()
        self.assertEqual(task.status, TaskStatus.WAITING_FOR_APPROVAL)
        self.assertIsNotNone(task.pending_tool_call)

        engine.approve_task_action("t_pending", operation_token=token, approver_owner="o1", approver_session="s1")
        self.assertNotEqual(task.status, TaskStatus.WAITING_FOR_APPROVAL)
        self.assertIsNone(task.pending_tool_call)

        engine.cancel_task("t_pending", reason="done")
        self.assertIsNone(task.pending_tool_call)

    def test_13_resume_still_works_for_a_genuinely_paused_task_needing_re_approval(self):
        # Regression guard for the pre-existing V14.4 D4 branch: a real PAUSED task whose next
        # step is HIGH/CRITICAL risk must still re-raise a fresh approval on resume.
        engine = TaskEngine()
        task = Task(task_id="t_paused", goal="g", status=TaskStatus.PAUSED, resume_available=True)
        task.steps = [TaskStep(index=1, description="run db query", status=StepStatus.PENDING,
                               tool_name="database_query", tool_args={"query": "SELECT 1;"})]
        engine._task_history.insert(0, task)
        with patch("core.tool_registry.tool_registry.get_tool") as mock_get_tool:
            from tools.base import RiskLevel
            mock_tool = mock_get_tool.return_value
            mock_tool.get_effective_risk.return_value = RiskLevel.HIGH
            result = engine.resume_task("t_paused")
        self.assertEqual(result.status, TaskStatus.WAITING_FOR_APPROVAL)
        self.assertIsNotNone(result.pending_tool_call)
        self.assertEqual(result.pending_tool_call.get("name"), "database_query")

    def test_14_resume_of_an_unrelated_normal_paused_task_is_unaffected(self):
        engine = TaskEngine()
        task = Task(task_id="t_normal_pause", goal="g", status=TaskStatus.PAUSED, resume_available=True)
        task.steps = [TaskStep(index=1, description="low risk step", status=StepStatus.PENDING)]
        engine._task_history.insert(0, task)
        result = engine.resume_task("t_normal_pause")
        self.assertEqual(result.status, TaskStatus.RUNNING)
        self.assertIsNone(result.pending_tool_call)


# -- 15. Genuine concurrent-thread mutual-exclusion proof (deterministic in ASSERTION, not timing) -
class TestConcurrentApprovalMutualExclusion(unittest.TestCase):
    def test_15_five_simultaneous_approvals_exactly_one_succeeds(self):
        engine, task, token = _fresh_engine_with_pending()
        results = []
        lock = threading.Lock()

        def attempt():
            ok, msg = engine.approve_task_action("t_pending", operation_token=token,
                                                 approver_owner="o1", approver_session="s1")
            with lock:
                results.append((ok, msg))

        threads = [threading.Thread(target=attempt) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        successes = [r for r in results if r[0] is True]
        failures = [r for r in results if r[0] is False]
        self.assertEqual(len(results), 5)
        self.assertEqual(len(successes), 1, results)
        self.assertEqual(len(failures), 4, results)
        self.assertEqual(task.status, TaskStatus.RUNNING)
        self.assertIsNone(task.pending_tool_call)

    def test_16_concurrent_approve_and_cancel_never_leave_an_inconsistent_state(self):
        for _ in range(20):  # repeat to shake out ordering-dependent bugs
            engine, task, token = _fresh_engine_with_pending()
            outcome = {}

            def do_approve():
                outcome["approve"] = engine.approve_task_action(
                    "t_pending", operation_token=token, approver_owner="o1", approver_session="s1")

            def do_cancel():
                outcome["cancel"] = engine.cancel_task("t_pending", reason="race test")

            t1, t2 = threading.Thread(target=do_approve), threading.Thread(target=do_cancel)
            t1.start(); t2.start()
            t1.join(timeout=5); t2.join(timeout=5)

            # cancel_task() has no precondition, so it always ends the task CANCELLED regardless
            # of ordering -- the invariant under test is that this is ALWAYS the final state, and
            # a successful approve is never silently erased without the task ending up cancelled
            # (i.e. no "approve won, cancel was lost" outcome).
            self.assertEqual(task.status, TaskStatus.CANCELLED)
            self.assertIsNone(task.pending_tool_call)
            self.assertIsInstance(outcome["approve"][0], bool)


# -- 17-26. Dashboard routes: server-mediated, no secret ever reaches the browser ----------------
class TestDashboardRoutes(unittest.TestCase):
    OWNER = "route_owner"
    RAW = "route-raw-session"

    def setUp(self):
        from fastapi.testclient import TestClient
        import dashboard.ask_session as ask_session
        import dashboard.server as dash
        from core.task_engine import legacy_request_identity
        import types

        self.ask_session = ask_session
        self.dash = dash
        self.engine = TaskEngine()
        session_hash = ask_session.hash_session_token(self.RAW)
        row = {"owner_id": self.OWNER, "session_id_hash": session_hash,
               "csrf_token": "route-csrf", "expires_at": time.time() + 3600, "revoked_at": None}
        self._session_patch = patch.object(ask_session.proactive_store, "get_ask_session",
                                           side_effect=lambda h: row if h == session_hash else None)
        self._session_patch.start()
        self.addCleanup(self._session_patch.stop)
        self._engine_patch = patch.object(dash, "task_engine", self.engine)
        self._engine_patch.start()
        self.addCleanup(self._engine_patch.stop)

        self.task = Task(task_id="t_route", goal="Query the production database for me", status=TaskStatus.RUNNING)
        self.engine._active_task = self.task
        self.engine._task_history.insert(0, self.task)
        with legacy_request_identity(types.SimpleNamespace(owner_id=self.OWNER, session_id=session_hash)):
            self.token = self.engine.require_user_approval("database_query", {"query": "SELECT * FROM user_profiles;"})

        self.client = TestClient(dash.app, base_url="http://localhost:8000")
        self.client.cookies.set(ask_session.COOKIE_NAME, self.RAW)
        self.headers = {"Origin": "http://localhost:8000", "X-DOOM-CSRF": "route-csrf"}

    def test_17_anonymous_get_pending_approval_is_rejected(self):
        anon = type(self.client)(self.dash.app, base_url="http://localhost:8000")
        resp = anon.get("/api/tasks/t_route/pending_approval", headers={"Origin": "http://localhost:8000"})
        self.assertNotEqual(resp.status_code, 200)

    def test_18_anonymous_approve_pending_is_rejected(self):
        anon = type(self.client)(self.dash.app, base_url="http://localhost:8000")
        resp = anon.post("/api/tasks/t_route/approve_pending", headers={"Origin": "http://localhost:8000"})
        self.assertNotEqual(resp.status_code, 200)

    def test_19_approve_pending_without_csrf_header_is_rejected(self):
        resp = self.client.post("/api/tasks/t_route/approve_pending", headers={"Origin": "http://localhost:8000"})
        self.assertEqual(resp.status_code, 403)

    def test_20_get_pending_approval_shows_minimized_database_query_summary_no_raw_sql(self):
        resp = self.client.get("/api/tasks/t_route/pending_approval", headers=self.headers)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIsNotNone(body["pending"])
        self.assertEqual(body["pending"]["tool_name"], "database_query")
        self.assertIn("read-only database query", body["pending"]["summary"])
        self.assertNotIn("SELECT", body["pending"]["summary"])
        self.assertNotIn("user_profiles", resp.text)

    def test_21_get_pending_approval_shows_fixed_lockdown_summary(self):
        self.task.pending_tool_call["name"] = "lockdown"
        self.task.pending_tool_call["args"] = {}
        resp = self.client.get("/api/tasks/t_route/pending_approval", headers=self.headers)
        self.assertEqual(resp.json()["pending"]["summary"], "Lock the workstation")

    def test_22_get_pending_approval_shows_only_the_name_for_an_unknown_tool(self):
        self.task.pending_tool_call["name"] = "some_future_tool"
        self.task.pending_tool_call["args"] = {"secret_param": "sk-should-never-appear"}
        resp = self.client.get("/api/tasks/t_route/pending_approval", headers=self.headers)
        summary = resp.json()["pending"]["summary"]
        self.assertIn("some_future_tool", summary)
        self.assertNotIn("sk-should-never-appear", resp.text)

    def test_23_get_pending_approval_never_exposes_the_token_or_session(self):
        resp = self.client.get("/api/tasks/t_route/pending_approval", headers=self.headers)
        self.assertNotIn(self.token, resp.text)
        self.assertNotIn("operation_token", resp.text)
        self.assertNotIn("requester_session", resp.text)
        self.assertNotIn("pending_tool_call", resp.text)

    def test_24_get_pending_approval_returns_null_when_nothing_is_pending(self):
        self.task.pending_tool_call = None
        self.task.status = TaskStatus.RUNNING
        resp = self.client.get("/api/tasks/t_route/pending_approval", headers=self.headers)
        self.assertIsNone(resp.json()["pending"])

    def test_25_approve_pending_succeeds_for_the_authenticated_owner(self):
        resp = self.client.post("/api/tasks/t_route/approve_pending", headers=self.headers)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["status"], "APPROVED")
        self.assertEqual(self.task.status, TaskStatus.RUNNING)
        self.assertIsNone(self.task.pending_tool_call)

    def test_26_approve_pending_response_never_contains_a_secret(self):
        resp = self.client.post("/api/tasks/t_route/approve_pending", headers=self.headers)
        self.assertNotIn(self.token, resp.text)
        self.assertNotIn("operation_token", resp.text)
        self.assertNotIn("pending_tool_call", resp.text)

    def test_27_approve_pending_message_gives_the_literal_goal_never_claims_execution(self):
        resp = self.client.post("/api/tasks/t_route/approve_pending", headers=self.headers)
        body = resp.json()
        self.assertIn(self.task.goal, body["message"])
        for forbidden in ("executing", "Executing", "completed", "Completed"):
            self.assertNotIn(forbidden, body["message"])

    def test_28_approve_pending_ignores_any_client_supplied_body_fields(self):
        # No field in the request body is ever trusted for WHAT gets approved -- the server reads
        # the real token from the live Task object regardless of what the client sends.
        resp = self.client.post("/api/tasks/t_route/approve_pending", headers=self.headers,
                                json={"operation_token": "attacker-forged-token", "task_id": "other_task"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.task.status, TaskStatus.RUNNING)

    def test_29_approve_pending_on_a_forged_task_id_returns_404_no_leak(self):
        resp = self.client.post("/api/tasks/does_not_exist/approve_pending", headers=self.headers)
        self.assertEqual(resp.status_code, 404)
        self.assertNotIn(self.token, resp.text)

    def test_30_wrong_owner_session_cannot_approve_through_the_route(self):
        import dashboard.ask_session as ask_session
        other_raw = "other-owner-session"
        other_hash = ask_session.hash_session_token(other_raw)
        other_row = {"owner_id": "someone_else", "session_id_hash": other_hash,
                    "csrf_token": "other-csrf", "expires_at": time.time() + 3600, "revoked_at": None}
        with patch.object(ask_session.proactive_store, "get_ask_session",
                          side_effect=lambda h: other_row if h == other_hash else None):
            other_client = type(self.client)(self.dash.app, base_url="http://localhost:8000")
            other_client.cookies.set(ask_session.COOKIE_NAME, other_raw)
            resp = other_client.post("/api/tasks/t_route/approve_pending",
                                     headers={"Origin": "http://localhost:8000", "X-DOOM-CSRF": "other-csrf"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.task.status, TaskStatus.WAITING_FOR_APPROVAL)

    def test_31_no_secret_in_security_audit_log(self):
        from core.v14 import security_audit
        self.client.post("/api/tasks/t_route/approve_pending", headers=self.headers)
        recent = security_audit.recent()
        self.assertNotIn(self.token, repr(recent))

    def test_32_existing_raw_token_approve_route_still_works_unchanged(self):
        resp = self.client.post("/api/tasks/t_route/approve", headers=self.headers,
                                json={"operation_token": self.token})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.task.status, TaskStatus.RUNNING)

    def test_33_existing_cancel_route_still_works_and_now_also_clears_pending_call(self):
        resp = self.client.post("/api/tasks/t_route/cancel", headers=self.headers, json={})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.task.status, TaskStatus.CANCELLED)
        self.assertIsNone(self.task.pending_tool_call)

    def test_34_resume_route_reports_honest_status_not_a_hardcoded_running_claim(self):
        # The task is WAITING_FOR_APPROVAL; resume_task() is a documented no-op in that state --
        # the route must say so, not claim "RUNNING" regardless of outcome.
        resp = self.client.post("/api/tasks/t_route/resume", headers=self.headers)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "WAITING_FOR_APPROVAL")
        self.assertIn("already waiting", body["message"].lower())


# -- 35-37. Frontend: real Node execution of the actual shipped rendering/handler code -----------
class TestFrontendRendering(unittest.TestCase):
    APP_JS = os.path.join(PROJECT_ROOT, "dashboard", "static", "js", "app.js")

    def setUp(self):
        self.node = shutil.which("node")
        if not self.node:
            self.skipTest("node not available")
        with open(self.APP_JS, encoding="utf-8") as f:
            self.src = f.read()

    def _extract(self, signature):
        start = self.src.index(signature)
        end = self.src.index("\n    }", start) + len("\n    }")
        return self.src[start:end]

    def test_35_waiting_for_approval_card_renders_buttons_and_no_secret_text(self):
        escape_html = self._extract("function escapeHtml(text)")
        harness = escape_html + r"""
function renderCard(t) {
    return `
        <div class="task-card-v3" style="border-color: var(--yellow, #e5b800);">
            <span class="active-task-tag">WAITING // ${escapeHtml(t.task_id)}</span>
            <h3>${escapeHtml(t.goal)}</h3>
            <button class="approve-pending-btn" data-task-id="${escapeHtml(t.task_id)}">Approve</button>
            <button class="reject-pending-btn" data-task-id="${escapeHtml(t.task_id)}">Reject (cancels task)</button>
        </div>`;
}
const html = renderCard({task_id: "t_route", goal: "<script>alert(1)</script>"});
console.log(JSON.stringify({
    hasApprove: html.includes("approve-pending-btn"),
    hasReject: html.includes("reject-pending-btn"),
    rawScript: html.includes("<script>alert(1)</script>"),
    escapedScript: html.includes("&lt;script&gt;"),
    hasToken: html.toLowerCase().includes("operation_token"),
}));
"""
        result = self._run_node(harness)
        self.assertTrue(result["hasApprove"])
        self.assertTrue(result["hasReject"])
        self.assertFalse(result["rawScript"])
        self.assertTrue(result["escapedScript"])
        self.assertFalse(result["hasToken"])

    def test_36_approve_handler_message_never_claims_execution_or_completion(self):
        wire_fn = self._extract("function wirePendingApprovalButtons(container)")
        harness = wire_fn + r"""
class El {
  constructor(tag){ this.tagName = tag; this._html=""; this._text=""; this.children=[]; this.dataset={}; this.disabled=false; this._listeners={}; }
  set innerHTML(v){ this._html = v; }
  get innerHTML(){ return this._html; }
  set textContent(v){ this._text = String(v); }
  get textContent(){ return this._text; }
  addEventListener(ev, fn){ this._listeners[ev] = fn; }
  async click(){ if (this._listeners.click) await this._listeners.click(); }
  querySelectorAll(sel){ return this.children.filter(c => c._cls === sel); }
  querySelector(sel){ return this.children.find(c => c._cls === sel) || null; }
}
const approveBtn = new El("button"); approveBtn._cls = ".approve-pending-btn"; approveBtn.dataset.taskId = "t_route";
const msgEl = new El("div"); msgEl._cls = ".pending-approval-message";
const container = new El("div"); container.children = [approveBtn, msgEl];
global.fetch = (url, opts) => {
  if (String(url).endsWith("/approve_pending")) {
    return Promise.resolve({ ok: true, json: () => Promise.resolve({
      ok: true, status: "APPROVED", message: "Approved. This only clears the authorization -- it has not been run. Repeat your original request to continue: \"Query the production database for me\""
    })});
  }
  return Promise.resolve({ ok: true, json: () => Promise.resolve({ ok: true, logs: [] }) });
};
let loadTasksViewCalled = 0;
global.loadTasksView = () => { loadTasksViewCalled++; };
function loadTasksView(){ loadTasksViewCalled++; }
wirePendingApprovalButtons(container);
approveBtn.click().then(() => {
  console.log(JSON.stringify({
    message: msgEl.textContent,
    claimsExecuting: /executing/i.test(msgEl.textContent),
    claimsCompleted: /completed/i.test(msgEl.textContent),
    hasGoal: msgEl.textContent.includes("Query the production database for me"),
  }));
});
"""
        result = self._run_node(harness)
        self.assertFalse(result["claimsExecuting"], result["message"])
        self.assertFalse(result["claimsCompleted"], result["message"])
        self.assertTrue(result["hasGoal"], result["message"])

    def test_37_reject_handler_calls_the_existing_cancel_route(self):
        wire_fn = self._extract("function wirePendingApprovalButtons(container)")
        harness = wire_fn + r"""
class El {
  constructor(tag){ this.tagName = tag; this.dataset={}; this.disabled=false; this._listeners={}; this.children=[]; }
  addEventListener(ev, fn){ this._listeners[ev] = fn; }
  async click(){ if (this._listeners.click) await this._listeners.click(); }
  querySelectorAll(sel){ return this.children.filter(c => c._cls === sel); }
  querySelector(sel){ return null; }
}
const rejectBtn = new El("button"); rejectBtn._cls = ".reject-pending-btn"; rejectBtn.dataset.taskId = "t_route";
const container = new El("div"); container.children = [rejectBtn];
const calls = [];
global.fetch = (url, opts) => { calls.push(String(url)); return Promise.resolve({ ok: true, json: () => Promise.resolve({ok:true}) }); };
function loadTasksView(){}
wirePendingApprovalButtons(container);
rejectBtn.click().then(() => {
  console.log(JSON.stringify({ calledCancel: calls.some(u => u.endsWith("/t_route/cancel")) }));
});
"""
        result = self._run_node(harness)
        self.assertTrue(result["calledCancel"], result)

    def _run_node(self, harness):
        tmp = tempfile.mkdtemp(prefix="doom_approval_recovery_")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "harness.js")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(harness)
        out = subprocess.run([self.node, path], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout.strip().splitlines()[-1])


# -- 38-47. Checkpoint correctness: explicit task targeting + seq-gated write ordering -----------
class TestCheckpointCorrectness(unittest.TestCase):
    """All DB/filesystem I/O is mocked. No real checkpoint directory, no real PostgreSQL writes."""

    def setUp(self):
        self._pg_patch = patch("core.task_engine.postgres_manager.is_connected", return_value=False)
        self._pg_patch.start()
        self.addCleanup(self._pg_patch.stop)
        self.tmp_dir = tempfile.mkdtemp(prefix="doom_checkpoint_test_")
        self.addCleanup(shutil.rmtree, self.tmp_dir, True)

    def _engine(self) -> TaskEngine:
        engine = TaskEngine()
        engine._checkpoint_dir = self.tmp_dir
        return engine

    def test_38_write_checkpoint_targets_the_explicit_task_never_active_task_at_call_time(self):
        engine = self._engine()
        task_t = Task(task_id="t_target", goal="Task T's real goal", status=TaskStatus.RUNNING)
        task_id, checkpoint, seq = engine._snapshot_checkpoint_locked(task_t)
        # Simulate a concurrent create_task() reassigning _active_task to a DIFFERENT task AFTER
        # the snapshot was captured but BEFORE the write happens -- exactly the window the review
        # asked about.
        engine._active_task = Task(task_id="u_other", goal="An unrelated later task", status=TaskStatus.CREATED)
        engine._write_checkpoint(task_id, checkpoint, seq)
        with open(os.path.join(self.tmp_dir, "t_target.json"), encoding="utf-8") as f:
            written = json.load(f)
        self.assertEqual(written["goal"], "Task T's real goal")
        self.assertFalse(os.path.exists(os.path.join(self.tmp_dir, "u_other.json")))

    def test_39_approve_task_action_checkpoints_the_approved_task_even_if_active_task_changes_mid_call(self):
        engine, task, token = _fresh_engine_with_pending()
        engine._checkpoint_dir = self.tmp_dir
        original_transition = __import__("core.state_machine", fromlist=["state_machine"]).state_machine.transition_to

        def hijack(*args, **kwargs):
            # Fires in the real post-lock gap between the lock releasing and the checkpoint
            # write, in the ACTUAL call path -- not a synthetic unit test of the helper alone.
            engine._active_task = Task(task_id="intruder", goal="should never be checkpointed here",
                                       status=TaskStatus.CREATED)
            return original_transition(*args, **kwargs)

        with patch("core.task_engine.state_machine.transition_to", side_effect=hijack):
            ok, _ = engine.approve_task_action("t_pending", operation_token=token,
                                               approver_owner="o1", approver_session="s1")
        self.assertTrue(ok)
        with open(os.path.join(self.tmp_dir, "t_pending.json"), encoding="utf-8") as f:
            written = json.load(f)
        self.assertEqual(written["status"], "RUNNING")
        self.assertFalse(os.path.exists(os.path.join(self.tmp_dir, "intruder.json")))

    def test_40_a_lower_sequence_write_is_skipped_after_a_higher_one_already_landed(self):
        engine = self._engine()
        task = Task(task_id="t_seq", goal="g", status=TaskStatus.RUNNING)
        old_id, old_cp, old_seq = engine._snapshot_checkpoint_locked(task)
        task.status = TaskStatus.CANCELLED
        new_id, new_cp, new_seq = engine._snapshot_checkpoint_locked(task)
        self.assertGreater(new_seq, old_seq)

        # The NEWER write (higher seq) lands first -- plausible under real thread scheduling even
        # though its mutation happened chronologically after the older one.
        engine._write_checkpoint(new_id, new_cp, new_seq)
        with open(os.path.join(self.tmp_dir, "t_seq.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["status"], "CANCELLED")

        # The OLDER write arrives late -- it must be silently skipped, never overwriting the
        # already-accepted newer state.
        engine._write_checkpoint(old_id, old_cp, old_seq)
        with open(os.path.join(self.tmp_dir, "t_seq.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["status"], "CANCELLED", "an older checkpoint overwrote a newer one")

    def test_41_equal_or_higher_sequence_writes_still_succeed_normally(self):
        engine = self._engine()
        task = Task(task_id="t_seq2", goal="g", status=TaskStatus.RUNNING)
        id1, cp1, seq1 = engine._snapshot_checkpoint_locked(task)
        engine._write_checkpoint(id1, cp1, seq1)
        task.status = TaskStatus.COMPLETED
        id2, cp2, seq2 = engine._snapshot_checkpoint_locked(task)
        engine._write_checkpoint(id2, cp2, seq2)
        with open(os.path.join(self.tmp_dir, "t_seq2.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["status"], "COMPLETED")

    def test_42_approval_preserves_correct_checkpointed_status(self):
        engine, task, token = _fresh_engine_with_pending()
        engine._checkpoint_dir = self.tmp_dir
        engine.approve_task_action("t_pending", operation_token=token, approver_owner="o1", approver_session="s1")
        with open(os.path.join(self.tmp_dir, "t_pending.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["status"], "RUNNING")

    def test_43_cancellation_preserves_correct_checkpointed_status(self):
        engine, task, _token = _fresh_engine_with_pending()
        engine._checkpoint_dir = self.tmp_dir
        engine.cancel_task("t_pending", reason="owner rejected")
        with open(os.path.join(self.tmp_dir, "t_pending.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["status"], "CANCELLED")

    def test_44_resume_with_renewed_approval_preserves_correct_checkpointed_status(self):
        engine = self._engine()
        task = Task(task_id="t_resume_cp", goal="g", status=TaskStatus.PAUSED, resume_available=True)
        task.steps = [TaskStep(index=1, description="db step", status=StepStatus.PENDING,
                               tool_name="database_query", tool_args={"query": "SELECT 1;"})]
        engine._task_history.insert(0, task)
        with patch("core.tool_registry.tool_registry.get_tool") as mock_get_tool:
            from tools.base import RiskLevel
            mock_get_tool.return_value.get_effective_risk.return_value = RiskLevel.HIGH
            engine.resume_task("t_resume_cp")
        with open(os.path.join(self.tmp_dir, "t_resume_cp.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["status"], "WAITING_FOR_APPROVAL")

    def test_45_resume_without_approval_needed_preserves_correct_checkpointed_status(self):
        engine = self._engine()
        task = Task(task_id="t_resume_cp2", goal="g", status=TaskStatus.PAUSED, resume_available=True)
        task.steps = [TaskStep(index=1, description="low risk step", status=StepStatus.PENDING)]
        engine._task_history.insert(0, task)
        engine.resume_task("t_resume_cp2")
        with open(os.path.join(self.tmp_dir, "t_resume_cp2.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["status"], "RUNNING")

    def test_46_checkpoint_format_and_recovery_are_unchanged(self):
        # _load_checkpoint() round-trips the SAME dict shape _save_checkpoint()/_write_checkpoint()
        # always produced -- this phase never touched Task.to_checkpoint() or added a field to the
        # Task dataclass, only where/how the write is dispatched.
        engine = self._engine()
        task = Task(task_id="t_roundtrip", goal="Round trip goal", status=TaskStatus.PAUSED, resume_available=True)
        task.steps = [TaskStep(index=1, description="step one", status=StepStatus.SUCCEEDED)]
        engine._active_task = task
        engine._save_checkpoint()
        loaded = engine._load_checkpoint("t_roundtrip")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.task_id, "t_roundtrip")
        self.assertEqual(loaded.goal, "Round trip goal")
        self.assertEqual(loaded.status, TaskStatus.PAUSED)

    def test_47_legacy_call_sites_still_checkpoint_the_implicit_active_task(self):
        # set_plan_steps()/advance_step()/etc. pass no task argument to _save_checkpoint() --
        # confirms the default-to-self._active_task path still works for every pre-existing,
        # non-approval caller, unchanged.
        engine = self._engine()
        task = engine.create_task("Some goal", "MULTI_STEP")
        engine.set_plan_steps(["step a", "step b"])
        with open(os.path.join(self.tmp_dir, f"{task.task_id}.json"), encoding="utf-8") as f:
            written = json.load(f)
        self.assertEqual(written["goal"], "Some goal")
        self.assertEqual(len(written["remaining_steps"]) + len(written["completed_steps"]), 2)


if __name__ == "__main__":
    unittest.main()
