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

    def test_S3_hands_free_keeps_listening_during_speech_and_resumes_after(self):
        speak = APP_JS.split("async function speakText", 1)[1].split("\n    syncSpeakerUi();", 1)[0]
        self.assertNotIn("recognition.stop()", speak)               # the mic stays live so the owner can interrupt
        finish = APP_JS.split("function finishSpeech", 1)[1].split("\n    function ", 1)[0]
        self.assertIn("recognition.start()", finish)
        self.assertIn("state.handsFree", finish)
        onend = APP_JS.split("recognition.onend = () => {", 1)[1].split("const startHandsFree", 1)[0]
        self.assertNotIn('state.coreState !== "SPEAKING"', onend.split("else {", 1)[0])   # restarts even while DOOM speaks

    def test_S4_mute_semantics_are_unchanged(self):
        self.assertIn("if (!state.voiceEnabled || !text) return;", APP_JS)


if __name__ == "__main__":
    unittest.main()


class TestAvailabilityIsProcessWide(unittest.TestCase):
    """Owner live run 2: /api/voice/speak answered UNAVAILABLE because is_available() looked at a per-thread engine."""

    def test_V1_is_available_is_true_from_threads_that_own_no_engine(self):
        with patch("pyttsx3.engine.Engine", FakeComEngine):
            from core.voice.backends.pyttsx3_backend import Pyttsx3Backend
            backend = Pyttsx3Backend()                            # constructed (probed) on this thread
            seen = {}
            t = threading.Thread(target=lambda: seen.update(v=backend.is_available()))
            t.start()
            t.join(5)
        self.assertTrue(seen["v"])

    def test_V2_a_backend_whose_probe_failed_stays_unavailable(self):
        class Broken(FakeComEngine):
            def __init__(self, *a, **k):
                raise RuntimeError("no SAPI")
        with patch("pyttsx3.engine.Engine", Broken):
            from core.voice.backends.pyttsx3_backend import Pyttsx3Backend
            backend = Pyttsx3Backend()
            seen = {}
            t = threading.Thread(target=lambda: seen.update(v=backend.is_available()))
            t.start()
            t.join(5)
        self.assertFalse(seen["v"])

    def test_V3_dashboard_voice_speaks_from_a_request_thread(self):
        """Real backend object (fake COM engine) + real DashboardVoice.state() called from a non-constructing thread."""
        from test_v14_8_voice import FakeVoice
        from core.v14 import dashboard_voice as dv
        with patch("pyttsx3.engine.Engine", FakeComEngine):
            from core.voice.backends.pyttsx3_backend import Pyttsx3Backend
            backend = Pyttsx3Backend()
        engine = types.SimpleNamespace(config=types.SimpleNamespace(headless_mode=False), _backends={"pyttsx3": backend},
                                       get_current_backend=lambda: "pyttsx3", is_speaking=lambda: False,
                                       get_status=lambda: types.SimpleNamespace(value="AVAILABLE"), stop=lambda: None)
        voice = dv.DashboardVoice()
        voice._voice = lambda: FakeVoice(engine)
        out = {}
        def request():
            with patch("core.cinematic_voice.speak") as v9:
                out["r"] = voice.speak("System briefing is ready.")
                out["called"] = v9.called
        t = threading.Thread(target=request)
        t.start()
        t.join(10)
        self.assertEqual((out["r"]["status"], out["called"]), ("QUEUED", True))


class TestVoiceInputIsNeverSilent(unittest.TestCase):

    def test_M1_recognition_errors_are_shown_not_only_logged(self):
        handler = APP_JS.split("recognition.onerror = (e) => {", 1)[1].split("recognition.onend", 1)[0]
        for code in ("not-allowed", "audio-capture", "network"):
            self.assertIn('"%s": "' % code, handler)
        self.assertIn("setVoiceNote(", handler)

    def test_M2_the_heard_transcript_and_ignored_speech_are_visible(self):
        self.assertIn('setVoiceNote("Heard: "', APP_JS)
        self.assertIn("Voice input ignored: DOOM is", APP_JS)


class TestInstantBargeIn(unittest.TestCase):

    def test_B1_a_new_click_or_command_cuts_the_previous_speech_first(self):
        goal = APP_JS.split("async function executeGoal", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("stopSpeechNow();", goal)
        mode = APP_JS.split("async function triggerWorkstationMode", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("stopSpeechNow();", mode)
        self.assertIn("/api/voice/stop", APP_JS)

    def test_B2_echo_of_doom_is_ignored_but_the_owner_can_interrupt(self):
        import json
        import shutil
        import subprocess
        import tempfile
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        body = APP_JS.split("function isEchoOfSpeech", 1)[1].split("\n    }\n", 1)[0]
        code = "function isEchoOfSpeech" + body + "\n    }\n" + """
const spoken = "Good day, Boss Sujal. Current time is Thursday, October 08 at 04:15 PM. Workstation systems are running.";
console.log(JSON.stringify([
  isEchoOfSpeech("workstation systems are running", spoken),
  isEchoOfSpeech("current time is thursday", spoken),
  isEchoOfSpeech("who am i", spoken),
  isEchoOfSpeech("stand up report", spoken),
  isEchoOfSpeech("", spoken)]));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
            fh.write(code)
        out = subprocess.run([node, fh.name], capture_output=True, text=True, timeout=30)
        self.assertEqual(json.loads(out.stdout.strip().splitlines()[-1]), [True, True, False, False, True], out.stderr)

    def test_B3_dashboard_voice_stop_cuts_speech_and_allows_the_same_text_again(self):
        from test_v14_8_voice import make_voice
        voice, engine = make_voice()
        with patch("core.cinematic_voice.speak") as v9:
            voice.speak("Briefing text.")
            voice.stop()
            self.assertEqual(engine.stopped, 1)
            self.assertEqual(voice.speak("Briefing text.")["status"], "QUEUED", "dedupe must not swallow a repeat after a stop")
        self.assertEqual(v9.call_count, 2)

    def test_B4_stop_does_not_change_the_mute_state(self):
        from test_v14_8_voice import make_voice
        voice, _ = make_voice()
        voice.set_muted(True)
        voice.stop()
        self.assertTrue(voice.is_muted())

    def test_B5_the_stop_route_needs_a_session_and_csrf(self):
        from fastapi.testclient import TestClient
        import dashboard.server as dash
        from test_v14_8_voice import DASH_ORIGIN
        anonymous = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.assertIn(anonymous.post("/api/voice/stop", headers={"Origin": DASH_ORIGIN}).status_code, (401, 403))


class FakeSapiVoice:
    """Models SAPI's async Speak / WaitUntilDone / purge."""

    def __init__(self, duration=5.0):
        self.duration = duration
        self.calls = []
        self.started = None
        self.purged = False

    def Speak(self, text, flags=0):
        self.calls.append((text, flags))
        if flags & 2:
            self.purged = True
            self.started = None
        elif text:
            self.started = time.monotonic()

    def WaitUntilDone(self, ms):
        time.sleep(ms / 1000.0)
        return self.started is None or time.monotonic() - self.started >= self.duration


class TestBackendInterrupt(unittest.TestCase):

    def make(self):
        voice = FakeSapiVoice()

        class Eng(FakeComEngine):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self.proxy = types.SimpleNamespace(_driver=types.SimpleNamespace(_tts=voice))

        patcher = patch("pyttsx3.engine.Engine", Eng)
        patcher.start()
        self.addCleanup(patcher.stop)
        from core.voice.backends.pyttsx3_backend import Pyttsx3Backend
        return Pyttsx3Backend(), voice

    def test_I1_stop_purges_the_running_utterance_within_a_fraction_of_a_second(self):
        backend, voice = self.make()
        done = {}

        def speak():
            started = time.monotonic()
            backend.synthesize("a very long briefing " * 5)
            done["secs"] = time.monotonic() - started

        t = threading.Thread(target=speak)
        t.start()
        time.sleep(0.3)
        backend.stop()
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertLess(done["secs"], 1.5, "speech must end long before its 5 s natural duration")
        self.assertTrue(voice.purged)

    def test_I2_the_next_utterance_after_a_stop_is_spoken_normally(self):
        backend, voice = self.make()
        t = threading.Thread(target=lambda: backend.synthesize("first " * 10))
        t.start()
        time.sleep(0.2)
        backend.stop()
        t.join(5)
        voice.duration = 0.3
        started = time.monotonic()
        self.assertEqual(backend.synthesize("second").name, "AVAILABLE")
        self.assertGreaterEqual(time.monotonic() - started, 0.25, "the second utterance must really play")
        self.assertEqual(voice.calls[-1][0], "second")

    def test_I3_stop_while_idle_does_nothing_to_the_next_utterance(self):
        backend, voice = self.make()
        voice.duration = 0.2
        backend.stop()
        self.assertEqual(backend.synthesize("hello").name, "AVAILABLE")
        self.assertFalse(voice.purged)


class TestClapSensorIgnoresDoomsOwnVoice(unittest.TestCase):
    """Owner live run 3: 'Standing by, Boss.' kept cutting in - the microphone clap sensor heard DOOM's own speech as a
    double clap, greeted, found no command and said 'Standing by' over the real answer."""

    def clap(self, voice):
        import dashboard.server as dash
        dash.is_clap_processing = False
        with patch("core.v14.dashboard_voice.get_dashboard_voice", return_value=voice), \
                patch("core.cinematic_voice.speak") as spoken, \
                patch.object(dash, "listen_for_command", return_value=None), \
                patch.object(dash, "broadcast_hud_event"), \
                patch.object(dash.time, "sleep"), \
                patch.object(dash, "sound_detector", MagicMock(disabled_by_owner=False)):
            dash.on_dashboard_clap()
        return spoken, dash

    def test_K1_a_clap_heard_while_doom_is_speaking_is_ignored(self):
        from test_v14_8_voice import FakeEngine, make_voice
        voice, engine = make_voice(FakeEngine(speaking=True))
        spoken, dash = self.clap(voice)
        spoken.assert_not_called()
        self.assertFalse(dash.is_clap_processing)

    def test_K2_a_clap_just_after_a_speak_request_is_ignored(self):
        from test_v14_8_voice import make_voice
        voice, _ = make_voice()
        with patch("core.cinematic_voice.speak"):
            voice.speak("Briefing text.")                       # queued, engine not yet reporting speaking
        spoken, _ = self.clap(voice)
        spoken.assert_not_called()

    def test_K3_a_real_clap_while_doom_is_quiet_still_wakes_it(self):
        from test_v14_8_voice import make_voice
        voice, _ = make_voice()
        spoken, _ = self.clap(voice)
        self.assertEqual([c.args[0] for c in spoken.call_args_list],
                         ["DOOM is online. At your service, Boss.", "Standing by, Boss."])

    def test_K4_the_busy_window_expires(self):
        from test_v14_8_voice import make_voice
        now = {"t": 100.0}
        voice, _ = make_voice(clock=lambda: now["t"])
        with patch("core.cinematic_voice.speak"):
            voice.speak("Briefing text.")
        self.assertTrue(voice.is_busy())
        now["t"] += 10.0
        self.assertFalse(voice.is_busy())


class TestMicSwitchGovernsTheClapSensor(unittest.TestCase):
    """Owner live run 4: MIC was OFF in the UI, yet DOOM kept saying 'DOOM is online. At your service' - the server-side
    clap sensor listens on the physical microphone independently of the browser's MIC switch, and re-triggered on itself."""

    def test_O1_the_detector_loop_skips_audio_while_the_owner_switch_is_off(self):
        src = (ROOT / "core" / "sound_detector.py").read_text(encoding="utf-8")
        self.assertIn("if self.is_paused or self.disabled_by_owner:", src)

    def test_O2_switching_off_ignores_every_clap_callback(self):
        import dashboard.server as dash
        dash.is_clap_processing = False
        with patch.object(dash.sound_detector, "disabled_by_owner", True), \
                patch("core.cinematic_voice.speak") as spoken, \
                patch.object(dash, "broadcast_hud_event"):
            dash.on_dashboard_clap()
        spoken.assert_not_called()
        self.assertFalse(dash.is_clap_processing)

    def test_O3_the_status_reports_the_owner_switch(self):
        from core.sound_detector import DOOMSoundDetector
        detector = DOOMSoundDetector(threshold=75, auto_calibrate=False)
        self.assertTrue(detector.get_status()["owner_enabled"])
        detector.set_owner_enabled(False)
        self.assertFalse(detector.get_status()["owner_enabled"])
        detector.set_owner_enabled(True)
        self.assertTrue(detector.get_status()["owner_enabled"])

    def test_O4_the_route_needs_a_session_and_the_ui_switch_calls_it(self):
        from fastapi.testclient import TestClient
        import dashboard.server as dash
        from test_v14_8_voice import DASH_ORIGIN
        anonymous = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.assertIn(anonymous.post("/api/clap/enabled", headers={"Origin": DASH_ORIGIN}, json={"enabled": False}).status_code, (401, 403))
        mic = APP_JS.split("function setMicEnabled", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("syncClapSensor();", mic)
        self.assertIn("/api/clap/enabled", APP_JS)

    def test_O5_the_sensor_is_not_re_armed_while_doom_is_still_talking(self):
        import dashboard.server as dash
        src = Path(dash.__file__).read_text(encoding="utf-8")
        self.assertIn("while get_dashboard_voice().is_busy() and waited < 20.0:", src)
