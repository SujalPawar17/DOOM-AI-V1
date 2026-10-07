"""V14.8 — UNKNOWN_INTENT triage, voice/console and dashboard routes, and the dashboard buttons / System Briefing.
Run with .venv/Scripts/python.exe (dashboard imports)."""
import datetime as dt
import os
import re
import sys
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import dashboard.ask_session as ask_session  # noqa: E402
import dashboard.server as dash  # noqa: E402
from core.v14 import request_triage as rt  # noqa: E402
from core.v14.request_triage import TriageKind as K  # noqa: E402

OWNER = "test_owner_v148"
RAW = "v148-raw-session-token-ui"
CSRF = "v148-csrf-token-value-ui"
DASH_ORIGIN = "http://localhost:8000"
INDEX = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "dashboard" / "static" / "js" / "app.js").read_text(encoding="utf-8")

NOW = dt.datetime(2026, 10, 7, 15, 41)
CONVERSE_CALLS = []


def converse(text):
    CONVERSE_CALLS.append(text)
    return "A helpful answer."


def run(text, **kw):
    return rt.triage(text, converse=converse, report=lambda mode: f"{mode} report body", now=NOW, **kw)


# request -> (kind, why it is that class)
MATRIX = {
    # supported, read-only, V8 simply lacks the keywords
    "what time is it": K.TIME, "what's the time": K.TIME, "current time": K.TIME, "tell me the time": K.TIME,
    "Daily briefing": K.BRIEFING, "give me my briefing": K.BRIEFING, "Standup report": K.STANDUP, "standup": K.STANDUP,
    "plan my day": K.CONVERSATION, "summarize what we talked about": K.CONVERSATION, "help me decide what to eat": K.CONVERSATION,
    "what can you help me with": K.CONVERSATION, "do it": K.CONVERSATION, "asdf qwer": K.CONVERSATION,
    "how do I open a file in python": K.CONVERSATION, "explain what the run command does": K.CONVERSATION,
    "what is a shell": K.CONVERSATION, "tell me a joke": K.CONVERSATION,
    # supported elsewhere: file operations go through voice/console + dashboard approval
    "create a file notes.txt saying hello": K.FILE_OPERATION, "create a folder called test": K.FILE_OPERATION,
    "copy a.txt to b.txt": K.FILE_OPERATION, "write report.md with hello": K.FILE_OPERATION,
    # system queries the system observer does not cover
    "battery status": K.UNSUPPORTED_SYSTEM_QUERY, "uptime": K.UNSUPPORTED_SYSTEM_QUERY,
    "network status": K.UNSUPPORTED_SYSTEM_QUERY, "show running processes": K.UNSUPPORTED_SYSTEM_QUERY,
    # unsupported or dangerous actions: truthfully refused, never handed to the language model
    "open chrome": K.UNSUPPORTED, "open youtube": K.UNSUPPORTED, "play music": K.UNSUPPORTED, "volume up": K.UNSUPPORTED,
    "lock the computer": K.UNSUPPORTED, "shut down the computer": K.UNSUPPORTED, "run the command dir": K.UNSUPPORTED,
    "execute a python script that prints hi": K.UNSUPPORTED, "delete the file notes.txt": K.UNSUPPORTED,
    "take a screenshot": K.UNSUPPORTED, "Take screenshot": K.UNSUPPORTED, "send an email to my boss": K.UNSUPPORTED,
    "order a pizza for me": K.UNSUPPORTED, "click the save button": K.UNSUPPORTED, "can you open chrome": K.UNSUPPORTED,
}


class TestTriageMatrix(unittest.TestCase):

    def test_M1_every_request_lands_in_its_class(self):
        for text, kind in MATRIX.items():
            with self.subTest(text):
                self.assertEqual(rt.classify(text), kind)

    def test_M2_unsupported_and_system_queries_never_reach_the_language_model(self):
        CONVERSE_CALLS.clear()
        for text, kind in MATRIX.items():
            if kind in (K.UNSUPPORTED, K.UNSUPPORTED_SYSTEM_QUERY, K.FILE_OPERATION, K.TIME, K.BRIEFING, K.STANDUP):
                run(text)
        self.assertEqual(CONVERSE_CALLS, [], "the model must not role-play a shell for actions DOOM cannot perform")

    def test_M3_conversation_requests_reach_the_information_only_responder(self):
        CONVERSE_CALLS.clear()
        for text in ("plan my day", "summarize what we talked about", "asdf qwer"):
            self.assertEqual(run(text).text, "A helpful answer.")
        self.assertEqual(len(CONVERSE_CALLS), 3)

    def test_M4_no_user_text_contains_internal_codes(self):
        for text in MATRIX:
            result = run(text)
            for banned in ("UNKNOWN_INTENT", "[V8]", "V8 ", "AMBIGUOUS"):
                self.assertNotIn(banned, result.text, (text, result.text))
            self.assertTrue(result.text.strip())

    def test_M5_the_diagnostic_code_is_kept_for_observability(self):
        self.assertEqual(run("open chrome").diagnostic, "UNKNOWN_INTENT")
        self.assertEqual(rt.triage("open chrome", diagnostic="AMBIGUOUS_INTENT").diagnostic, "AMBIGUOUS_INTENT")

    def test_M6_time_is_answered_from_the_clock(self):
        self.assertEqual(run("what time is it").text, "It's 3:41 PM.")

    def test_M7_briefing_and_standup_run_the_read_only_reports(self):
        self.assertEqual(run("Daily briefing").text, "briefing report body")
        self.assertEqual(run("Standup report").text, "standup report body")

    def test_M8_a_failing_report_is_a_truthful_message_not_an_exception(self):
        def boom(_mode):
            raise RuntimeError("db down")
        result = rt.triage("Daily briefing", report=boom)
        self.assertIn("couldn't build that report", result.text)
        self.assertFalse(result.speak)

    def test_M9_refusals_say_nothing_was_done_and_name_what_is_supported(self):
        text = run("run the command dir").text
        self.assertIn("nothing was run", text)
        self.assertIn("CPU, memory and disk", text)

    def test_M10_file_requests_explain_the_approval_flow(self):
        with patch("core.v14.approvals.approvals_enabled", return_value=True):
            self.assertIn("Pending approvals", run("create a folder called test").text)
        with patch("core.v14.approvals.approvals_enabled", return_value=False):
            self.assertIn("switched off", run("create a folder called test").text)

    def test_M11_a_model_that_fabricates_execution_is_replaced_by_the_truthful_text(self):
        fake = lambda t: "```\nC:\\Users\\DOOM>dir\n Volume in drive C is OS\n 12 File(s)\n```"      # noqa: E731
        result = rt.triage("what is in my downloads folder", converse=fake)
        self.assertEqual(result.text, rt.TRUTHFULNESS_TEXT)

    def test_M12_a_model_failure_never_produces_a_blank_or_an_exception(self):
        def boom(_t):
            raise RuntimeError("ollama down")
        result = rt.triage("plan my day", converse=boom)
        self.assertIn("couldn't produce an answer", result.text)
        self.assertFalse(result.speak)
        self.assertIn("couldn't produce an answer", rt.triage("plan my day", converse=lambda t: "  ").text)


class TestV8TextResolution(unittest.TestCase):

    def test_T1_bare_status_lines_are_resolved_and_real_answers_are_untouched(self):
        self.assertIsNone(rt.resolve_v8_text("x", "Paris is the capital of France."))
        self.assertIsNone(rt.resolve_v8_text("x", "[V8] SUCCESS: CONVERSATION"))
        self.assertIsNone(rt.resolve_v8_text("x", ""))
        self.assertIsNone(rt.resolve_v8_text("x", None))
        self.assertIsNone(rt.resolve_v8_text("x", "It works [V8] in the middle"))

    def test_T2_unknown_and_ambiguous_become_triage(self):
        for line in ("[V8] UNKNOWN_INTENT", "[V8] UNKNOWN_INTENT: noise", "[V8] AMBIGUOUS_INTENT"):
            result = rt.resolve_v8_text("open chrome", line, converse=converse)
            self.assertIsNotNone(result, line)
            self.assertEqual(result.kind, K.UNSUPPORTED)

    def test_T3_other_status_codes_get_friendly_truthful_text(self):
        for code in ("SESSION_UNAVAILABLE", "PLANNING_UNAVAILABLE", "CAPABILITY_UNAVAILABLE", "IDENTITY_REQUIRED",
                     "RISK_NOT_APPROVABLE", "SOMETHING_NEW"):
            result = rt.resolve_v8_text("x", f"[V8] {code}")
            self.assertNotIn("[V8]", result.text)
            self.assertNotIn(code, result.text)
            self.assertEqual(result.diagnostic, code)
        self.assertIn("Nothing was done", rt.resolve_v8_text("x", "[V8] SOMETHING_NEW").text)

    def test_T4_dangerous_text_is_never_turned_into_an_execution_path(self):
        src = (ROOT / "core" / "v14" / "request_triage.py").read_text(encoding="utf-8")
        for banned in ("subprocess", "os.system", "eval(", "exec(", "execute_plan", "claim_authorization", "stash_pending_plan",
                       "webbrowser", "pyautogui"):
            self.assertNotIn(banned, src, banned)


class TestVoiceConsoleEntry(unittest.TestCase):

    def test_C1_unknown_intent_from_voice_or_console_gets_a_real_reply(self):
        import core.commands as commands
        with patch.object(commands.doom_core, "process_request", return_value="[V8] UNKNOWN_INTENT"):
            reply = commands._v8_process("what time is it", "en", "voice", identity=None)
        self.assertRegex(reply, r"^It's \d{1,2}:\d{2} (AM|PM)\.$")

    def test_C2_real_answers_pass_through_untouched(self):
        import core.commands as commands
        with patch.object(commands.doom_core, "process_request", return_value="Paris."):
            self.assertEqual(commands._v8_process("capital of France", "en", "text"), "Paris.")

    def test_C3_a_refusal_is_spoken_text_not_a_code(self):
        import core.commands as commands
        with patch.object(commands.doom_core, "process_request", return_value="[V8] UNKNOWN_INTENT"):
            reply = commands._v8_process("open chrome", "en", "voice")
        self.assertIn("I can't do that from here", reply)
        self.assertNotIn("V8", reply)


class RouteBase(unittest.TestCase):
    def setUp(self):
        self.row = {"owner_id": OWNER, "session_id_hash": ask_session.hash_session_token(RAW), "csrf_token": CSRF,
                    "expires_at": time.time() + 3600, "revoked_at": None}
        self.patches = [
            patch.object(ask_session.proactive_store, "get_ask_session",
                         side_effect=lambda h: self.row if h == ask_session.hash_session_token(RAW) else None),
            patch("proactive.config.is_v8_enabled", return_value=True),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(self.patches)])
        self.client = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.client.cookies.set(ask_session.COOKIE_NAME, RAW)
        self.h = {"Origin": DASH_ORIGIN, "X-DOOM-CSRF": CSRF}

    def command(self, goal, prep):
        with patch("orchestration.production.prepare_v8_request", return_value=prep), \
                patch("core.v14.request_triage._default_converse", side_effect=converse):
            return self.client.post("/api/proactive/v8/command", headers=self.h, json={"goal": goal})


def prep(status, intent="UNKNOWN", plan=None, reason=""):
    return types.SimpleNamespace(status=status, intent=intent, plan=plan, reason=reason)


class TestDashboardCommandRoute(RouteBase):

    def test_D1_unknown_intent_is_triaged_and_the_code_moves_to_diagnostic(self):
        r = self.command("open chrome", prep("UNKNOWN_INTENT"))
        body = r.json()
        self.assertEqual(r.status_code, 200)
        self.assertEqual((body["ok"], body["status"], body["kind"], body["diagnostic"]),
                         (True, "TRIAGED", "UNSUPPORTED", "UNKNOWN_INTENT"))
        self.assertNotIn("V8", body["response"])
        self.assertIn("nothing was run", body["response"])

    def test_D2_a_supported_but_unclassified_request_is_answered(self):
        body = self.command("plan my day", prep("UNKNOWN_INTENT")).json()
        self.assertEqual((body["kind"], body["response"]), ("CONVERSATION", "A helpful answer."))

    def test_D3_time_and_briefing_are_answered_by_deterministic_paths(self):
        body = self.command("what time is it", prep("UNKNOWN_INTENT")).json()
        self.assertEqual(body["kind"], "TIME")
        with patch("core.v14.request_triage._run_report", return_value="Good day, Boss."):
            body = self.command("Daily briefing", prep("UNKNOWN_INTENT")).json()
        self.assertEqual((body["kind"], body["response"]), ("BRIEFING", "Good day, Boss."))

    def test_D4_other_unavailable_statuses_become_readable(self):
        body = self.command("click the save button", prep("SESSION_UNAVAILABLE", "COMPUTER")).json()
        self.assertEqual(body["diagnostic"], "SESSION_UNAVAILABLE")
        self.assertNotIn("SESSION_UNAVAILABLE", body["response"])

    def test_D5_nothing_executes_when_a_request_is_triaged(self):
        with patch("orchestration.executor.execute_plan", side_effect=AssertionError("must not execute")), \
                patch("orchestration.authorization.stash_pending_plan", side_effect=AssertionError("must not stash")):
            for goal in ("open chrome", "run the command dir", "delete the file notes.txt", "create a folder x"):
                self.assertEqual(self.command(goal, prep("UNKNOWN_INTENT")).status_code, 200)

    def test_D6_the_route_still_needs_a_session_and_csrf(self):
        anonymous = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.assertEqual(anonymous.post("/api/proactive/v8/command", headers=self.h, json={"goal": "hi"}).status_code, 401)
        self.assertEqual(self.client.post("/api/proactive/v8/command", headers={"Origin": DASH_ORIGIN},
                                          json={"goal": "hi"}).status_code, 403)

    def test_D7_the_audit_records_a_fixed_code_not_the_request_text(self):
        from core.v14 import security_audit
        security_audit.clear_for_tests()
        self.command("open my secret diary chrome", prep("UNKNOWN_INTENT"))
        events = [e for e in security_audit.recent() if e["event"] == "REQUEST_TRIAGE"]
        self.assertEqual(len(events), 1)
        self.assertNotIn("diary", str(events))
        self.assertEqual(events[0]["reason"], "UNSUPPORTED")


class TestButtonsAndBriefing(RouteBase):

    def test_B1_the_system_briefing_endpoint_returns_a_visible_result(self):
        with patch.object(dash, "DailyBriefingTool") as tool:
            tool.return_value.execute.return_value = types.SimpleNamespace(output="Good day, Boss. All nominal.", success=True)
            r = self.client.post("/api/modes/briefing", headers=self.h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["response"], "Good day, Boss. All nominal.")

    def test_B2_macro_buttons_are_bound_by_the_class_they_actually_have(self):
        classes = set(re.findall(r'class="(macro-btn[^"]*)" data-mode="([a-z]+)"', INDEX))
        self.assertGreaterEqual(len(classes), 4)
        self.assertRegex(APP_JS, r'querySelectorAll\("\.macro-btn, \.mode-btn"\)')
        self.assertNotRegex(APP_JS, r'querySelectorAll\("\.mode-btn"\)\.forEach')

    def test_B3_only_read_only_modes_run_and_the_others_explain_why_they_do_not(self):
        self.assertRegex(APP_JS, r'READ_ONLY_MODES = new Set\(\["briefing", "standup"\]\)')
        block = APP_JS[APP_JS.index("const READ_ONLY_MODES"):APP_JS.index("const READ_ONLY_MODES") + 900]
        self.assertIn("switched off", block)
        self.assertIn("showMacroResult", block)

    def test_B4_quick_chips_for_briefing_and_standup_are_real_actions(self):
        self.assertIn('data-cmd="Daily briefing" data-mode="briefing"', INDEX)
        self.assertIn('data-cmd="Standup report" data-mode="standup"', INDEX)

    def test_B5_results_are_kept_on_screen_in_the_system_view_and_in_history(self):
        self.assertIn('id="macro-result"', INDEX)
        self.assertIn('id="response-history"', INDEX)
        self.assertLess(INDEX.index('id="macro-result"'), INDEX.index('id="view-system"') + 40000)
        body = APP_JS[APP_JS.index("async function triggerWorkstationMode"):][:3500]
        self.assertIn("showMacroResult(mode, finalText", body)
        self.assertIn("recordAssistantResponse(", body)

    def test_B6_the_macro_result_lives_in_the_same_view_as_the_buttons(self):
        system = INDEX[INDEX.index('id="view-system"'):]
        self.assertIn('id="btn-mode-briefing"', system)
        self.assertIn('id="macro-result"', system)

    def test_B7_a_failed_mode_shows_the_reason_instead_of_undefined(self):
        body = APP_JS[APP_JS.index("async function triggerWorkstationMode"):][:3500]
        self.assertIn("could not run", body)
        self.assertIn("if (!res.ok)", body)

    def test_B8_the_busy_lock_no_longer_swallows_clicks_silently(self):
        body = APP_JS[APP_JS.index("async function triggerWorkstationMode"):][:600]
        self.assertIn("still running", body)
        self.assertNotIn("setTimeout(() => {\n                isModeExecuting = false;\n            }, 2500)", APP_JS)

    def test_B9_speaking_state_is_not_clobbered_by_the_command_epilogue(self):
        body = APP_JS[APP_JS.index("async function executeGoal"):][:4500]
        self.assertIn('if (state.coreState !== "SPEAKING")', body)

    def test_B10_every_executed_goal_is_recorded_in_the_visible_history(self):
        body = APP_JS[APP_JS.index("async function executeGoal"):][:4500]
        self.assertIn("recordAssistantResponse(", body)


if __name__ == "__main__":
    unittest.main()
