"""Defects found by the owner's live run: (A) a clock question hit the local model and timed out as a raw "[V8] ..." line;
(B) V9's pyttsx3 backend hung because SAPI engines are thread-affine and the V9 queue worker is not the constructing thread.
Run with .venv/Scripts/python.exe. Software-side evidence only: whether the speakers actually sound is owner-verified."""
import datetime as dt
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from test_v14_8_triage_ui import RouteBase, prep  # noqa: E402  (session/CSRF fixtures for the dashboard route)

from core.v14 import request_triage as rt  # noqa: E402

APP_JS = (ROOT / "dashboard" / "static" / "js" / "app.js").read_text(encoding="utf-8")
NOON = dt.datetime(2026, 10, 8, 16, 15)


class TestDeterministicTime(unittest.TestCase):

    def test_T1_every_clock_phrasing_is_answered_without_a_model(self):
        for text in ("what is current time", "what is the current time?", "current time", "What time is it", "what's the time",
                     "tell me the time", "what time is it right now"):
            out = rt.deterministic_answer(text, now=NOON)
            self.assertIsNotNone(out, text)
            self.assertEqual((out.kind, out.text), (rt.TriageKind.TIME, "It's 4:15 PM."), text)

    def test_T2_other_requests_are_not_claimed(self):
        for text in ("what is the capital of France", "open chrome", "what is a time zone", "explain time complexity",
                     "set a timer for five minutes"):
            self.assertIsNone(rt.deterministic_answer(text, now=NOON), text)

    def test_T3_briefing_and_standup_are_deterministic_too(self):
        out = rt.deterministic_answer("daily briefing", report=lambda m: "REPORT " + m)
        self.assertEqual((out.kind, out.text), (rt.TriageKind.BRIEFING, "REPORT briefing"))
        self.assertEqual(rt.deterministic_answer("standup report", report=lambda m: "R " + m).kind, rt.TriageKind.STANDUP)


class TestDashboardRouteDoesNotNeedTheModel(RouteBase):

    def test_R1_the_clock_is_answered_before_the_classifier_and_the_executor(self):
        with patch("orchestration.production.prepare_v8_request", side_effect=AssertionError("classifier must not run")), \
                patch("orchestration.executor.execute_plan", side_effect=AssertionError("executor must not run")), \
                patch("core.v14.request_triage._default_converse", side_effect=AssertionError("no model for the clock")):
            body = self.client.post("/api/proactive/v8/command", headers=self.h, json={"goal": "what is current time"}).json()
        self.assertEqual((body["ok"], body["status"], body["kind"]), (True, "TRIAGED", "TIME"))
        self.assertRegex(body["response"], r"^It's \d{1,2}:\d{2} (AM|PM)\.$")
        self.assertNotIn("[V8]", body["response"])

    def test_R2_a_local_model_timeout_is_reported_truthfully_not_as_a_raw_code(self):
        result = types.SimpleNamespace(status=types.SimpleNamespace(value="LOCAL_MODEL_TIMEOUT"))
        plan = types.SimpleNamespace(plan_risk="LOW", approval_required=False)
        with patch("orchestration.production.prepare_v8_request", return_value=prep("OK", "CONVERSATION", plan)), \
                patch("orchestration.authorization.medium_computer_approvable", return_value=(False, "NOT_MEDIUM")), \
                patch("orchestration.executor.execute_plan", return_value=result), \
                patch("orchestration.production.format_v8_execution", return_value="[V8] LOCAL_MODEL_TIMEOUT"):
            r = self.client.post("/api/proactive/v8/command", headers=self.h, json={"goal": "tell me about the moon"})
        body = r.json()
        self.assertEqual(r.status_code, 200)
        self.assertFalse(body["ok"], "a timeout must not look like success")
        self.assertEqual(body["diagnostic"], "LOCAL_MODEL_TIMEOUT")
        self.assertNotIn("[V8]", body["response"])
        self.assertIn("didn't respond in time", body["response"])

    def test_R3_a_genuine_answer_is_left_untouched(self):
        result = types.SimpleNamespace(status=types.SimpleNamespace(value="SUCCESS"))
        plan = types.SimpleNamespace(plan_risk="LOW", approval_required=False)
        with patch("orchestration.production.prepare_v8_request", return_value=prep("OK", "CONVERSATION", plan)), \
                patch("orchestration.authorization.medium_computer_approvable", return_value=(False, "NOT_MEDIUM")), \
                patch("orchestration.executor.execute_plan", return_value=result), \
                patch("orchestration.production.format_v8_execution", return_value="The moon is Earth's natural satellite."):
            body = self.client.post("/api/proactive/v8/command", headers=self.h, json={"goal": "tell me about the moon"}).json()
        self.assertEqual((body["ok"], body["response"]), (True, "The moon is Earth's natural satellite."))


class TestConsoleAndVoiceEntry(unittest.TestCase):

    def test_C1_voice_and_console_clock_questions_skip_the_v8_model_path(self):
        import core.commands as commands
        with patch.object(commands.doom_core, "process_request", side_effect=AssertionError("no V8 call for the clock")):
            reply = commands._v8_process("what is current time", "en", "voice")
        self.assertRegex(reply, r"^It's \d{1,2}:\d{2} (AM|PM)\.$")

    def test_C2_a_timeout_line_from_v8_becomes_a_readable_message(self):
        import core.commands as commands
        with patch.object(commands.doom_core, "process_request", return_value="[V8] LOCAL_MODEL_TIMEOUT"):
            reply = commands._v8_process("tell me about the moon", "en", "voice")
        self.assertNotIn("[V8]", reply)
        self.assertIn("didn't respond in time", reply)


class FakeComEngine:
    """Models SAPI5: an engine only works on the thread that created it."""
    created = []

    def __init__(self, *a, **k):
        self.owner = threading.get_ident()
        self.said = []
        self.stopped = 0
        FakeComEngine.created.append(self)

    def setProperty(self, *a):
        pass

    def getProperty(self, name):
        return []

    def say(self, text):
        self.said.append(text)

    def runAndWait(self):
        if threading.get_ident() != self.owner:
            raise TimeoutError("COM apartment violation (hangs on real SAPI)")

    def stop(self):
        self.stopped += 1


class TestPyttsx3ThreadAffinity(unittest.TestCase):

    def setUp(self):
        FakeComEngine.created = []
        self.patch = patch("pyttsx3.engine.Engine", FakeComEngine)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        from core.voice.backends.pyttsx3_backend import Pyttsx3Backend
        self.backend = Pyttsx3Backend()                           # constructed on THIS thread (as VoiceEngine does)

    def run_in_thread(self, fn):
        out = {}
        t = threading.Thread(target=lambda: out.update(v=fn()))
        t.start()
        t.join(10)
        self.assertFalse(t.is_alive(), "speech thread hung")
        return out["v"]

    def test_A1_the_queue_worker_thread_gets_its_own_engine_and_speaks(self):
        from core.voice.backends.base import BackendStatus
        status = self.run_in_thread(lambda: self.backend.synthesize("DOOM voice test."))
        self.assertEqual(status, BackendStatus.AVAILABLE)
        worker_engines = [e for e in FakeComEngine.created if e.said]
        self.assertEqual(len(worker_engines), 1)
        self.assertEqual(worker_engines[0].said, ["DOOM voice test."])
        self.assertNotEqual(worker_engines[0].owner, threading.get_ident())

    def test_A2_a_thread_reuses_its_engine_across_utterances(self):
        def twice():
            self.backend.synthesize("one")
            return self.backend.synthesize("two")
        self.run_in_thread(twice)
        spoken = [e for e in FakeComEngine.created if e.said]
        self.assertEqual([e.said for e in spoken], [["one", "two"]])

    def test_A3_the_constructing_thread_can_still_speak(self):
        from core.voice.backends.base import BackendStatus
        self.assertEqual(self.backend.synthesize("hello"), BackendStatus.AVAILABLE)

    def test_A4_stop_while_idle_is_a_no_op(self):
        self.backend.stop()
        self.assertEqual(sum(e.stopped for e in FakeComEngine.created), 0, "a stale stop() silences the next utterance")

    def test_A5_stop_never_blocks_the_caller_even_if_the_engine_stop_hangs(self):
        release = threading.Event()
        entered = threading.Event()

        class Hanging(FakeComEngine):
            def runAndWait(self):
                entered.set()
                release.wait(10)

            def stop(self):
                release.wait(10)

        with patch("pyttsx3.engine.Engine", Hanging):
            from core.voice.backends.pyttsx3_backend import Pyttsx3Backend
            backend = Pyttsx3Backend()
            t = threading.Thread(target=lambda: backend.synthesize("long text"), daemon=True)
            t.start()
            self.assertTrue(entered.wait(5))
            started = time.monotonic()
            backend.stop()
            self.assertLess(time.monotonic() - started, 4.0)
            release.set()
            t.join(5)

    def test_A6_cost_guard_still_gates_the_backend(self):
        from core.voice.backends.base import BackendStatus
        with patch("core.voice.backends.pyttsx3_backend.cost_guard") as guard:
            guard.authorize.return_value = MagicMock(is_allow=False)
            self.assertEqual(self.backend.synthesize("blocked"), BackendStatus.BLOCKED)


class TestVoiceStateAndUi(unittest.TestCase):

    def test_S1_state_exposes_the_engine_audio_status(self):
        from test_v14_8_voice import FakeEngine, make_voice
        voice, engine = make_voice()
        engine.get_status = lambda: types.SimpleNamespace(value="FAILED")
        self.assertEqual(voice.state()["audio_status"], "FAILED")

    def test_S2_the_ui_surfaces_a_failed_speech_engine(self):
        self.assertIn('lastAudioStatus === "FAILED"', APP_JS)
        self.assertIn("Voice error: the local speech engine failed", APP_JS)

    def test_S3_hands_free_listening_is_paused_while_speaking_and_resumed_after(self):
        speak = APP_JS.split("async function speakText", 1)[1].split("\n    syncSpeakerUi();", 1)[0]
        self.assertIn("recognition.stop()", speak)
        finish = APP_JS.split("function finishSpeech", 1)[1].split("\n    function ", 1)[0]
        self.assertIn("recognition.start()", finish)
        self.assertIn("state.handsFree", finish)

    def test_S4_mute_semantics_are_unchanged(self):
        self.assertIn("if (!state.voiceEnabled || !text) return;", APP_JS)


if __name__ == "__main__":
    unittest.main()
