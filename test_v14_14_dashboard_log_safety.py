#!/usr/bin/env python
"""V14.14 -- Dashboard Log Safety and Truthfulness Fix.

Audit found two real defects:
  1. GET /api/logs returned raw, unredacted user_command/response_text straight from
     command_logs, and hardcoded "status": "SUCCESS" for every row even though the
     command_logs schema (database/postgres_db.py log_command()) has no outcome column
     at all -- the "SUCCESS" was fabricated, never a real recorded outcome.
  2. dashboard/recent_activity.py built Recent Activity "title" fields straight from
     task/episode goal text with no redaction, the same unredacted-free-text pattern.

Fix: both now run free text through a local _redact_if_sensitive() wrapper around the
EXISTING, already-used orchestration.conversation.context.exclude_sensitive_text() keyword/
pattern gate (not a new redaction mechanism, not sanitize_context_text() -- that wraps the
same gate with truncation, which would have silently changed existing untruncated /api/logs
output beyond the approved "redact only" scope). This is a keyword/pattern-PROXIMITY filter,
not a secret-VALUE-shape detector: a bare high-entropy string with no adjacent keyword
(api_key=, password=, bearer, cookie, csrf_token, etc.) is NOT caught by this gate -- that is
a documented limitation of the reused utility, not something this phase changes or hides.

/api/logs no longer fabricates "status": "SUCCESS"; it is now None, and the frontend
(dashboard/static/js/app.js refreshAuditLogs) renders a genuine third state -- neutral
"Unknown" -- for a missing status, never defaulting it to success-green or error-red.
"""
import os
import sys
import json
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ["PROACTIVE_V8_ENABLED"] = "true"

from dashboard import recent_activity as ra  # noqa: E402
import dashboard.server as dash  # noqa: E402

SENSITIVE_SAMPLES = [
    "please use api_key=sk-THIS-IS-A-TEST-SECRET-VALUE to call it",
    "Authorization: Bearer abc.def.ghijk-test-token",
    "my password=hunter2-test-value please store it",
    "cookie: session=abcdefTESTCOOKIE123",
]
ORDINARY_SAMPLES = [
    "What is the weather today?",
    "Refactor the login module",
    "Deploy the service to staging",
    "",
]


# -- 1. The redaction helper itself, in both modules it was added to -------------------------
class TestRedactionHelperServer(unittest.TestCase):
    def test_1_sensitive_text_is_redacted(self):
        for s in SENSITIVE_SAMPLES:
            with self.subTest(s=s):
                self.assertEqual(dash._redact_if_sensitive(s), "[REDACTED]")

    def test_2_ordinary_text_passes_through_unchanged(self):
        for s in ORDINARY_SAMPLES:
            if not s.strip():
                continue
            with self.subTest(s=s):
                self.assertEqual(dash._redact_if_sensitive(s), s)

    def test_3_blank_text_stays_blank_not_mislabeled_redacted(self):
        # exclude_sensitive_text() itself returns True for blank text (a documented quirk) --
        # the wrapper must guard against that or an empty field would misleadingly read
        # "[REDACTED]" as if something had been hidden, when nothing was there at all.
        self.assertEqual(dash._redact_if_sensitive(""), "")
        self.assertEqual(dash._redact_if_sensitive(None), "")
        self.assertEqual(dash._redact_if_sensitive("   "), "   ")

    def test_4_documented_limitation_bare_secret_with_no_keyword_is_not_caught(self):
        # Keyword/pattern-PROXIMITY filter, not a secret-VALUE-shape detector. This is an
        # explicitly documented limitation, not a bug: a high-entropy value with no adjacent
        # keyword (api_key=, password=, bearer, etc.) is not redacted by this gate.
        bare = "sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789TESTVALUE"
        self.assertEqual(dash._redact_if_sensitive(bare), bare)


class TestRedactionHelperRecentActivity(unittest.TestCase):
    def test_5_sensitive_text_is_redacted(self):
        for s in SENSITIVE_SAMPLES:
            with self.subTest(s=s):
                self.assertEqual(ra._redact_if_sensitive(s), "[REDACTED]")

    def test_6_ordinary_text_passes_through_unchanged(self):
        for s in ORDINARY_SAMPLES:
            if not s.strip():
                continue
            with self.subTest(s=s):
                self.assertEqual(ra._redact_if_sensitive(s), s)

    def test_7_blank_text_stays_blank(self):
        self.assertEqual(ra._redact_if_sensitive(""), "")
        self.assertEqual(ra._redact_if_sensitive(None), "")


# -- 2. Dedup correctness: title is redacted, _goal_norm never is ----------------------------
class TestDedupeCorrectnessSurvivesRedaction(unittest.TestCase):
    def test_8_task_title_is_redacted_but_goal_norm_is_not(self):
        now = time.time()
        goal = "api_key=sk-TEST-SECRET-ONE do the thing"
        history = [{"task_id": "t1", "goal": goal, "status": "COMPLETED", "start_time": now}]
        items = ra._task_items(history)
        self.assertEqual(items[0]["title"], "[REDACTED]")
        self.assertEqual(items[0]["_goal_norm"], ra._normalize_goal(goal))
        self.assertNotEqual(items[0]["_goal_norm"], "[redacted]")

    def test_9_episode_title_is_redacted_but_goal_norm_is_not(self):
        import datetime
        ts = datetime.datetime.fromtimestamp(time.time()).isoformat()
        goal = "password=hunter2-test do the other thing"
        rows = [{"id": "e1", "goal": goal, "success": True, "timestamp": ts}]
        items = ra._episode_items(rows)
        self.assertEqual(items[0]["title"], "[REDACTED]")
        self.assertEqual(items[0]["_goal_norm"], ra._normalize_goal(goal))

    def test_10_two_different_sensitive_goals_never_incorrectly_collide_as_duplicates(self):
        # If _goal_norm were (wrongly) computed from the redacted placeholder, two distinct
        # sensitive goals would both normalize to "[redacted]" and be treated as the same
        # action -- a real correctness bug this test guards against.
        now = time.time()
        goal_a = "api_key=sk-TEST-AAAA perform action A"
        goal_b = "api_key=sk-TEST-BBBB perform action B"
        items = ra._task_items([
            {"task_id": "ta", "goal": goal_a, "status": "COMPLETED", "start_time": now},
            {"task_id": "tb", "goal": goal_b, "status": "COMPLETED", "start_time": now + 1},
        ])
        self.assertEqual(items[0]["title"], "[REDACTED]")
        self.assertEqual(items[1]["title"], "[REDACTED]")
        self.assertNotEqual(items[0]["_goal_norm"], items[1]["_goal_norm"])
        deduped = ra._dedupe_tasks_and_episodes(items)
        self.assertEqual(len(deduped), 2)

    def test_11_approval_items_untouched_structured_not_free_text(self):
        # _approval_items() builds its title from action_type/risk_class, not free text --
        # the approved scope explicitly says not to touch it; confirm it still isn't redacted
        # for an action_type that happens to contain a filtered keyword-adjacent substring.
        rows = [{"approval_id": "a1", "action_type": "password_rotate", "risk_class": "LOW",
                 "status": "APPROVED", "valid_until": time.time() + 100, "created_at": time.time()}]
        items = ra._approval_items(rows)
        self.assertEqual(items[0]["title"], "password_rotate (LOW)")


# -- 3. Route-level: /api/logs ----------------------------------------------------------------
class TestLogsRoute(unittest.TestCase):
    RAW = "v1414-route-session"

    def setUp(self):
        from fastapi.testclient import TestClient
        import dashboard.ask_session as ask_session
        self.ask_session = ask_session
        row = {"owner_id": "v1414_owner", "session_id_hash": ask_session.hash_session_token(self.RAW),
               "csrf_token": "v1414-csrf", "expires_at": time.time() + 3600, "revoked_at": None}
        self._patch = patch.object(ask_session.proactive_store, "get_ask_session",
                                   side_effect=lambda h: row if h == ask_session.hash_session_token(self.RAW) else None)
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self.client = TestClient(dash.app, base_url="http://localhost:8000")
        self.client.cookies.set(ask_session.COOKIE_NAME, self.RAW)

    def _rows(self, rows):
        return patch.multiple(
            dash.postgres_manager,
            is_connected=lambda: True,
            execute_query=lambda *a, **k: rows,
        )

    def test_12_anonymous_request_is_rejected(self):
        from fastapi.testclient import TestClient
        anon = TestClient(dash.app, base_url="http://localhost:8000")
        resp = anon.get("/api/logs", headers={"Origin": "http://localhost:8000"})
        self.assertNotEqual(resp.status_code, 200)

    def test_13_sensitive_user_command_and_response_are_redacted(self):
        rows = [{"id": 1, "user_command": "api_key=sk-TEST-REAL-SECRET run this",
                 "response_text": "sure, using bearer abc.def-test-token now",
                 "tools_used": [], "latency_ms": 12.3, "created_at": "2026-01-01T00:00:00"}]
        with self._rows(rows):
            resp = self.client.get("/api/logs", headers={"Origin": "http://localhost:8000"})
        self.assertEqual(resp.status_code, 200)
        log = resp.json()["logs"][0]
        self.assertEqual(log["user_input"], "[REDACTED]")
        self.assertEqual(log["response"], "[REDACTED]")

    def test_14_ordinary_text_remains_readable(self):
        rows = [{"id": 2, "user_command": "What is the weather today?",
                 "response_text": "It is sunny and 72 degrees.",
                 "tools_used": [], "latency_ms": 5.0, "created_at": "2026-01-01T00:00:00"}]
        with self._rows(rows):
            resp = self.client.get("/api/logs", headers={"Origin": "http://localhost:8000"})
        log = resp.json()["logs"][0]
        self.assertEqual(log["user_input"], "What is the weather today?")
        self.assertEqual(log["response"], "It is sunny and 72 degrees.")

    def test_15_status_is_never_fabricated_as_success(self):
        rows = [{"id": 3, "user_command": "hello", "response_text": "hi",
                 "tools_used": [], "latency_ms": 1.0, "created_at": "2026-01-01T00:00:00"}]
        with self._rows(rows):
            resp = self.client.get("/api/logs", headers={"Origin": "http://localhost:8000"})
        log = resp.json()["logs"][0]
        self.assertIsNone(log["status"])

    def test_16_no_new_secret_bearing_field_is_introduced(self):
        rows = [{"id": 4, "user_command": "hi", "response_text": "hi",
                 "tools_used": [], "latency_ms": 1.0, "created_at": "2026-01-01T00:00:00"}]
        with self._rows(rows):
            resp = self.client.get("/api/logs", headers={"Origin": "http://localhost:8000"})
        log = resp.json()["logs"][0]
        self.assertEqual(set(log.keys()),
                         {"id", "user_input", "response", "model_used", "tool_called",
                          "latency_ms", "status", "created_at"})


# -- 4. Route-level: /api/activity/recent -------------------------------------------------------
class TestActivityRoute(unittest.TestCase):
    RAW = "v1414-activity-session"
    OWNER = "v1414_activity_owner"

    def setUp(self):
        from fastapi.testclient import TestClient
        import dashboard.ask_session as ask_session
        self.ask_session = ask_session
        row = {"owner_id": self.OWNER, "session_id_hash": ask_session.hash_session_token(self.RAW),
               "csrf_token": "v1414-csrf2", "expires_at": time.time() + 3600, "revoked_at": None}
        self._patch = patch.object(ask_session.proactive_store, "get_ask_session",
                                   side_effect=lambda h: row if h == ask_session.hash_session_token(self.RAW) else None)
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self.client = TestClient(dash.app, base_url="http://localhost:8000")
        self.client.cookies.set(ask_session.COOKIE_NAME, self.RAW)

    def test_17_anonymous_request_is_rejected(self):
        from fastapi.testclient import TestClient
        anon = TestClient(dash.app, base_url="http://localhost:8000")
        resp = anon.get("/api/activity/recent", headers={"Origin": "http://localhost:8000"})
        self.assertNotEqual(resp.status_code, 200)

    def test_18_sensitive_task_goal_is_redacted_in_response(self):
        now = time.time()
        with patch("core.task_engine.task_engine.get_history_dicts",
                  return_value=[{"task_id": "t1", "goal": "password=hunter2-test finish deploy",
                                "status": "COMPLETED", "start_time": now}]), \
                patch("proactive.config.is_ask_enabled", return_value=False), \
                patch("database.postgres_db.postgres_manager.is_connected", return_value=False):
            resp = self.client.get("/api/activity/recent", headers={"Origin": "http://localhost:8000"})
        self.assertEqual(resp.status_code, 200)
        items = resp.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "[REDACTED]")

    def test_19_ordinary_task_goal_remains_readable_in_response(self):
        now = time.time()
        with patch("core.task_engine.task_engine.get_history_dicts",
                  return_value=[{"task_id": "t1", "goal": "Refactor login module",
                                "status": "COMPLETED", "start_time": now}]), \
                patch("proactive.config.is_ask_enabled", return_value=False), \
                patch("database.postgres_db.postgres_manager.is_connected", return_value=False):
            resp = self.client.get("/api/activity/recent", headers={"Origin": "http://localhost:8000"})
        items = resp.json()["items"]
        self.assertEqual(items[0]["title"], "Refactor login module")


# -- 5. Frontend: real execution of the actual shipped three-way status derivation -------------
class TestFrontendStatusDerivation(unittest.TestCase):
    """Extracts the ACTUAL shipped derivation lines verbatim from app.js (not a reimplementation)
    and executes them in a real Node process against synthetic `l` objects, verifying the real
    computed values. Node is skipped (not faked) when unavailable."""

    APP_JS = os.path.join(PROJECT_ROOT, "dashboard", "static", "js", "app.js")

    def setUp(self):
        with open(self.APP_JS, encoding="utf-8") as f:
            self.src = f.read()

    def _extract_derivation(self):
        start_marker = "const rawStatus = l.status;"
        end_marker = "return `"
        fn_region_start = self.src.index("async function refreshAuditLogs")
        start = self.src.index(start_marker, fn_region_start)
        end = self.src.index(end_marker, start)
        return self.src[start:end]

    def test_20_old_unconditional_success_or_error_binary_is_gone(self):
        fn_region_start = self.src.index("async function refreshAuditLogs")
        fn_region_end = self.src.index("\n    }", self.src.index("}).join(\"\");", fn_region_start))
        body = self.src[fn_region_start:fn_region_end]
        # The old code derived isSuccess directly from status with no missing-status branch
        # at all (`(l.status || '').toUpperCase() === 'SUCCESS'`) -- a missing status always
        # fell through to the 'error' (red-X) styling. That ungated form must be gone.
        self.assertNotIn("(l.status || '').toUpperCase()", body)
        self.assertIn("hasStatus", body)
        self.assertIn("escapeHtml(statusLabel)", body)

    def test_21_real_node_execution_of_the_shipped_derivation_logic(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        derivation = self._extract_derivation()
        harness = (
            "function derive(l) {\n"
            + derivation
            + "\n  return { statusClass, dotClass, dotColor, statusLabel, dotIcon };\n}\n"
            + "const cases = [\n"
            + "  derive({status: null}),\n"
            + "  derive({status: undefined}),\n"
            + "  derive({status: ''}),\n"
            + "  derive({status: 'SUCCESS'}),\n"
            + "  derive({status: 'FAILED'}),\n"
            + "];\n"
            + "console.log(JSON.stringify(cases));\n"
        )
        tmp = tempfile.mkdtemp(prefix="doom_v1414_js_")
        self.addCleanup(shutil.rmtree, tmp, True)
        harness_path = os.path.join(tmp, "harness.js")
        with open(harness_path, "w", encoding="utf-8") as fh:
            fh.write(harness)
        out = subprocess.run([node, harness_path], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        cases = json.loads(out.stdout.strip().splitlines()[-1])
        null_case, undef_case, blank_case, success_case, failed_case = cases

        for c in (null_case, undef_case, blank_case):
            with self.subTest(c=c):
                self.assertEqual(c["statusClass"], "")
                self.assertEqual(c["dotClass"], "")
                self.assertEqual(c["dotColor"], "var(--text-muted)")
                self.assertEqual(c["statusLabel"], "Unknown")
                self.assertIn("circle", c["dotIcon"])

        self.assertEqual(success_case["statusClass"], "success")
        self.assertEqual(success_case["dotClass"], "activity-dot-success")
        self.assertEqual(success_case["statusLabel"], "SUCCESS")

        self.assertEqual(failed_case["statusClass"], "error")
        self.assertEqual(failed_case["dotClass"], "activity-dot-error")
        self.assertEqual(failed_case["statusLabel"], "FAILED")


if __name__ == "__main__":
    unittest.main()
