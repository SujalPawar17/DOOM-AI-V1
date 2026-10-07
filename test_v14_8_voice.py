"""V14.8 — dashboard voice: responses reach the V9 voice engine, mute is respected, failures are visible.
Run with .venv/Scripts/python.exe (dashboard imports)."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import dashboard.ask_session as ask_session  # noqa: E402
import dashboard.server as dash  # noqa: E402
from core.v14 import dashboard_voice as dv  # noqa: E402

OWNER = "test_owner_v148"
RAW = "v148-raw-session-token"
CSRF = "v148-csrf-token-value"
DASH_ORIGIN = "http://localhost:8000"
APP_JS = ROOT / "dashboard" / "static" / "js" / "app.js"


class FakeEngine:
    def __init__(self, available=True, speaking=False):
        self.config = type("C", (), {"headless_mode": False})()
        self.available = available
        self._speaking = speaking
        self.stopped = 0
        backend = MagicMock()
        backend.is_available.return_value = available
        backend.is_allowed.return_value = available
        self._backends = {"pyttsx3": backend}

    def get_current_backend(self):
        return "pyttsx3"

    def is_speaking(self):
        return self._speaking

    def stop(self):
        self.stopped += 1


class FakeVoice:
    def __init__(self, engine):
        self._voice_engine = engine


def make_voice(engine=None, clock=None):
    engine = engine or FakeEngine()
    voice = dv.DashboardVoice(clock=clock or time.monotonic)
    voice._voice = lambda: FakeVoice(engine)             # instance override of the lazy accessor
    return voice, engine


class TestSpokenText(unittest.TestCase):

    def test_S1_markdown_code_and_internal_tags_are_not_read_aloud(self):
        said = dv.spoken_text("[V8] **Hello** `there`\n```python\nprint(1)\n```\n> quote # head")
        self.assertNotIn("print", said)
        self.assertNotIn("[V8]", said)
        for ch in "*`#>":
            self.assertNotIn(ch, said)
        self.assertIn("Hello", said)
        self.assertIn("Code is shown on screen", said)

    def test_S2_output_is_bounded_at_a_sentence_boundary(self):
        long_text = ("This is a sentence. " * 100).strip()
        said = dv.spoken_text(long_text)
        self.assertLessEqual(len(said), dv.MAX_SPOKEN_CHARS)
        self.assertTrue(said.endswith("."))

    def test_S3_empty_and_non_text_input(self):
        for value in (None, "", "   ", 0, [], "```x```"):
            said = dv.spoken_text(value)
            self.assertIsInstance(said, str)
        self.assertEqual(dv.spoken_text(None), "")


class TestDashboardVoice(unittest.TestCase):

    def test_V1_enabled_response_reaches_the_v9_speak_pipeline_once(self):
        voice, _engine = make_voice()
        with patch("core.cinematic_voice.speak") as v9:
            out = voice.speak("System status is nominal, Boss.")
        v9.assert_called_once()
        self.assertEqual(v9.call_args.args[0], "System status is nominal, Boss.")
        self.assertEqual(out["status"], "QUEUED")
        self.assertEqual(out["backend"], "pyttsx3")

    def test_V2_muted_suppresses_speech_and_never_reaches_v9(self):
        voice, _engine = make_voice()
        voice.set_muted(True)
        with patch("core.cinematic_voice.speak") as v9:
            out = voice.speak("Hello")
        v9.assert_not_called()
        self.assertEqual(out["status"], "MUTED")

    def test_V3_muting_silences_the_engine_and_unmuting_restores_it(self):
        voice, engine = make_voice()
        self.assertFalse(engine.config.headless_mode)
        voice.set_muted(True)
        self.assertTrue(engine.config.headless_mode, "V9's own switch silences ALL speech in this process")
        self.assertGreaterEqual(engine.stopped, 1, "anything being spoken is stopped")
        voice.set_muted(False)
        self.assertFalse(engine.config.headless_mode, "the original V9 state is restored")

    def test_V4_a_previously_headless_engine_stays_headless_after_unmute(self):
        voice, engine = make_voice()
        engine.config.headless_mode = True
        voice.set_muted(True)
        voice.set_muted(False)
        self.assertTrue(engine.config.headless_mode)

    def test_V5_duplicate_within_the_window_is_suppressed_then_allowed(self):
        now = [100.0]
        voice, _engine = make_voice(clock=lambda: now[0])
        with patch("core.cinematic_voice.speak") as v9:
            self.assertEqual(voice.speak("Same words")["status"], "QUEUED")
            self.assertEqual(voice.speak("Same words")["status"], "DUPLICATE")
            now[0] += dv.DUPLICATE_WINDOW_S + 1
            self.assertEqual(voice.speak("Same words")["status"], "QUEUED")
        self.assertEqual(v9.call_count, 2)

    def test_V6_an_unavailable_local_engine_is_reported_not_swallowed(self):
        voice, _engine = make_voice(FakeEngine(available=False))
        with patch("core.cinematic_voice.speak") as v9:
            out = voice.speak("Hello")
        v9.assert_not_called()
        self.assertEqual((out["status"], out["reason"]), ("UNAVAILABLE", "NO_LOCAL_TTS_BACKEND"))

    def test_V7_a_speak_exception_is_reported_as_error(self):
        voice, _engine = make_voice()
        with patch("core.cinematic_voice.speak", side_effect=RuntimeError("audio device gone")):
            out = voice.speak("Hello")
        self.assertEqual((out["status"], out["reason"]), ("ERROR", "RuntimeError"))

    def test_V8_empty_text_is_not_sent_to_v9(self):
        voice, _engine = make_voice()
        with patch("core.cinematic_voice.speak") as v9:
            self.assertEqual(voice.speak("   ")["status"], "EMPTY")
            self.assertEqual(voice.speak("```code only```")["status"], "QUEUED")      # becomes "Code is shown on screen."
        self.assertEqual(v9.call_count, 1)

    def test_V9_nothing_ever_unmutes_by_itself(self):
        voice, _engine = make_voice()
        voice.set_muted(True)
        for _ in range(5):
            voice.speak("hello")
            voice.state()
        self.assertTrue(voice.is_muted())

    def test_V10_state_reports_muted_speaking_backend_and_availability(self):
        voice, _engine = make_voice(FakeEngine(speaking=True))
        st = voice.state()
        self.assertEqual((st["muted"], st["speaking"], st["backend"], st["available"]), (False, True, "pyttsx3", True))

    def test_V11_the_module_uses_only_the_v9_pipeline_and_no_cloud_tts(self):
        src = (ROOT / "core" / "v14" / "dashboard_voice.py").read_text(encoding="utf-8")
        for banned in ("edge_tts", "gtts", "elevenlabs", "requests", "urllib", "subprocess", "socket"):
            self.assertNotIn(banned, src, banned)
        self.assertIn("core.cinematic_voice", src)


class RouteBase(unittest.TestCase):
    def setUp(self):
        self.row = {"owner_id": OWNER, "session_id_hash": ask_session.hash_session_token(RAW), "csrf_token": CSRF,
                    "expires_at": time.time() + 3600, "revoked_at": None}
        self.voice, self.engine = make_voice()
        self.patches = [
            patch.object(ask_session.proactive_store, "get_ask_session",
                         side_effect=lambda h: self.row if h == ask_session.hash_session_token(RAW) else None),
            patch.object(dv, "_VOICE", self.voice),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(self.patches)])
        self.client = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.client.cookies.set(ask_session.COOKIE_NAME, RAW)
        self.h = {"Origin": DASH_ORIGIN, "X-DOOM-CSRF": CSRF}


class TestVoiceRoutes(RouteBase):

    def test_R1_routes_need_an_owner_session(self):
        anonymous = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.assertEqual(anonymous.get("/api/voice/state", headers={"Origin": DASH_ORIGIN}).status_code, 401)
        self.assertEqual(anonymous.post("/api/voice/speak", headers=self.h, json={"text": "x"}).status_code, 401)

    def test_R2_posts_need_csrf_and_a_trusted_origin(self):
        no_csrf = self.client.post("/api/voice/speak", headers={"Origin": DASH_ORIGIN}, json={"text": "x"})
        bad_origin = self.client.post("/api/voice/speak", headers={"Origin": "http://evil.example", "X-DOOM-CSRF": CSRF},
                                      json={"text": "x"})
        self.assertEqual((no_csrf.status_code, bad_origin.status_code), (403, 403))

    def test_R3_speak_route_queues_on_v9_when_enabled(self):
        with patch("core.cinematic_voice.speak") as v9:
            r = self.client.post("/api/voice/speak", headers=self.h, json={"text": "Systems nominal."})
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json()["ok"], r.json()["status"]), (True, "QUEUED"))
        v9.assert_called_once()

    def test_R4_speak_route_does_nothing_when_muted(self):
        self.assertEqual(self.client.post("/api/voice/mute", headers=self.h, json={"muted": True}).json()["muted"], True)
        with patch("core.cinematic_voice.speak") as v9:
            r = self.client.post("/api/voice/speak", headers=self.h, json={"text": "Systems nominal."})
        v9.assert_not_called()
        self.assertEqual(r.json()["status"], "MUTED")

    def test_R5_only_an_explicit_request_unmutes(self):
        self.client.post("/api/voice/mute", headers=self.h, json={"muted": True})
        self.assertTrue(self.client.get("/api/voice/state", headers={"Origin": DASH_ORIGIN}).json()["muted"])
        self.client.post("/api/voice/mute", headers=self.h, json={"muted": False})
        self.assertFalse(self.client.get("/api/voice/state", headers={"Origin": DASH_ORIGIN}).json()["muted"])

    def test_R6_unavailable_engine_is_a_visible_failure_not_a_silent_one(self):
        voice, _ = make_voice(FakeEngine(available=False))
        with patch.object(dv, "_VOICE", voice):
            r = self.client.post("/api/voice/speak", headers=self.h, json={"text": "Hello"})
        self.assertEqual((r.json()["ok"], r.json()["status"], r.json()["reason"]), (False, "UNAVAILABLE", "NO_LOCAL_TTS_BACKEND"))

    def test_R7_oversized_text_is_rejected(self):
        r = self.client.post("/api/voice/speak", headers=self.h, json={"text": "x" * (dv.MAX_REQUEST_CHARS + 1)})
        self.assertEqual(r.status_code, 413)

    def test_R8_the_cloud_edge_tts_endpoint_is_retired(self):
        with patch.dict(sys.modules, {"edge_tts": None}):
            r = self.client.get("/api/tts?text=hello", headers={"Origin": DASH_ORIGIN})
        self.assertEqual(r.status_code, 410)
        self.assertEqual(r.json()["status"], "tts_retired")
        src = (ROOT / "dashboard" / "server.py").read_text(encoding="utf-8")
        self.assertNotIn("import edge_tts", src)
        self.assertNotIn("speech.platform.bing.com", src)


HARNESS = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const start = src.indexOf("    function setSpeakerEnabled(on) {");
const mid = src.indexOf("    let speechPollTimer = null;");
const end = src.indexOf("    syncSpeakerUi();\n    syncMicUi();");
if (start < 0 || mid < 0 || end < 0) { console.log(JSON.stringify({ crashed: "markers" })); process.exit(0); }
const code = src.slice(start, src.indexOf("    function setMicEnabled(on) {")) + src.slice(mid, end);
const calls = []; const notes = {}; let fetchReply = { ok: true, json: async () => ({ status: "QUEUED" }) };
const els = {};
const document = { getElementById: id => els[id] || (els[id] = { textContent: "", attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } }) };
const state = { voiceEnabled: true, coreState: "IDLE", musicPlaying: false, musicVolume: 1, handsFree: false };
const coreStateText = { textContent: "" };
const musicAudio = { volume: 1 }; const synthGain = null; const synthContext = null;
const fetch = async (url, opts) => { calls.push([url, opts && opts.method || "GET", opts && opts.body || null]); return typeof fetchReply === "function" ? fetchReply(url) : fetchReply; };
const persistAudioPrefs = () => {}; const syncSpeakerUi = () => {};
let lastSpokenText = ""; let lastSpokenTime = 0; const commandInFlight = false; const recognition = null;
const factory = new Function("document", "state", "coreStateText", "musicAudio", "synthGain", "synthContext", "fetch",
  "persistAudioPrefs", "syncSpeakerUi", "recognition", "commandInFlight", "setTimeout", "clearTimeout",
  "let lastSpokenText = ''; let lastSpokenTime = 0;\n" + code + "\nreturn { speakText, setSpeakerEnabled, setVoiceNote, finishSpeech };");
const fakeTimers = []; const setTimeoutF = (f, ms) => { fakeTimers.push(f); return fakeTimers.length; }; const clearTimeoutF = () => {};
const api = factory(document, state, coreStateText, musicAudio, synthGain, synthContext, fetch, persistAudioPrefs,
                    syncSpeakerUi, recognition, commandInFlight, setTimeoutF, clearTimeoutF);
const note = () => (els["voice-status"] || {}).textContent || "";
(async () => {
  const out = {};
  state.voiceEnabled = false; calls.length = 0;
  out.muted = await api.speakText("hello there"); out.mutedCalls = calls.length;
  state.voiceEnabled = true; calls.length = 0;
  out.enabled = await api.speakText("System status is nominal, Boss."); out.enabledCalls = calls.map(c => c[0] + " " + c[1]);
  out.enabledBody = JSON.parse(calls[0][2]).text; out.stateWhileSpeaking = state.coreState;
  calls.length = 0; out.dup = await api.speakText("System status is nominal, Boss."); out.dupCalls = calls.length;
  state.coreState = "IDLE"; fetchReply = { ok: true, json: async () => ({ status: "UNAVAILABLE", reason: "NO_LOCAL_TTS_BACKEND" }) };
  out.unavailable = await api.speakText("Another response"); out.unavailableNote = note(); out.stateAfterFailure = state.coreState;
  fetchReply = { ok: false, json: async () => ({}) }; state.coreState = "IDLE";
  out.httpError = await api.speakText("Third response"); out.httpErrorNote = note();
  fetchReply = () => { throw new Error("net"); }; state.coreState = "IDLE";
  out.netError = await api.speakText("Fourth response"); out.netErrorNote = note();
  calls.length = 0; fetchReply = { ok: true, json: async () => ({ muted: true }) };
  api.setSpeakerEnabled(false); await new Promise(r => setTimeout(r, 20));
  out.muteCall = calls.map(c => c[0] + " " + c[2]); out.muteNote = note(); out.stateAfterMute = state.voiceEnabled;
  console.log(JSON.stringify(out));
  process.exit(0);
})().catch(e => { console.log(JSON.stringify({ crashed: String(e) })); process.exit(0); });
"""


class TestBrowserSpeechLogic(unittest.TestCase):
    """Runs the REAL speakText / setSpeakerEnabled source from app.js in node with a recording fetch."""

    def test_J1_speaking_logic(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        tmp = tempfile.mkdtemp(prefix="doom_v148_js_")
        self.addCleanup(shutil.rmtree, tmp, True)
        harness = os.path.join(tmp, "h.js")
        Path(harness).write_text(HARNESS, encoding="utf-8")
        out = subprocess.run([node, harness, str(APP_JS)], capture_output=True, text=True, timeout=90)
        res = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertNotIn("crashed", res, res)
        self.assertEqual((res.get("muted"), res["mutedCalls"]), (None, 0), "muted = text only, no network call at all")
        self.assertEqual(res["enabledCalls"], ["/api/voice/speak POST"])
        self.assertEqual(res["enabledBody"], "System status is nominal, Boss.")
        self.assertEqual(res["stateWhileSpeaking"], "SPEAKING")
        self.assertEqual((res["dup"]["status"], res["dupCalls"]), ("DUPLICATE", 0))
        self.assertEqual(res["unavailable"]["status"], "UNAVAILABLE")
        self.assertIn("Voice unavailable", res["unavailableNote"])
        self.assertEqual(res["stateAfterFailure"], "IDLE", "a failed playback never leaves the UI stuck in SPEAKING")
        self.assertIn("Voice error", res["httpErrorNote"])
        self.assertIn("Voice error", res["netErrorNote"])
        self.assertEqual(res["muteCall"], ['/api/voice/mute {"muted":true}'])
        self.assertIn("muted", res["muteNote"].lower())
        self.assertFalse(res["stateAfterMute"])


class TestEveryResponsePathSpeaks(unittest.TestCase):
    """Static map of the browser's response paths: each final assistant response calls speakText (which honours mute)."""

    @classmethod
    def setUpClass(cls):
        cls.src = APP_JS.read_text(encoding="utf-8")

    def body(self, name):
        i = self.src.index(name)
        return self.src[i:i + 6000]

    def test_P1_typed_and_microphone_commands_both_end_in_executeGoal_and_speak(self):
        self.assertIn("executeGoal(cleanPrompt)", self.src, "microphone transcripts use the same pipeline as typed text")
        self.assertIn("executeGoal(commandInput.value)", self.src)
        self.assertRegex(self.body("async function executeGoal"), r"if \(data\.response\) speakText\(data\.response\)")

    def test_P2_system_briefing_and_standup_buttons_speak(self):
        self.assertRegex(self.body("async function triggerWorkstationMode"), r"speakText\(finalText\)")

    def test_P3_quick_chips_for_briefing_and_standup_use_the_real_actions(self):
        self.assertRegex(self.body('document.querySelectorAll(".quick-chip")'), r"triggerWorkstationMode\(mode\)")

    def test_P4_approval_results_and_scheduled_briefings_speak(self):
        self.assertRegex(self.body("async function postV8Authorize"), r"speakText\(data\.response\)")
        self.assertIn('msg.type === "scheduled_briefing"', self.src)
        self.assertRegex(self.src, r'scheduled_briefing"\) \{\s*speakText\(')

    def test_P5_no_cloud_audio_element_is_used_for_speech_any_more(self):
        self.assertNotIn("/api/tts", self.src)
        self.assertNotIn("new Audio(ttsUrl)", self.src)
        self.assertIn("/api/voice/speak", self.src)

    def test_P6_output_voice_and_microphone_are_independent_states(self):
        self.assertIn("voiceEnabled", self.src)
        self.assertIn("handsFree", self.src)
        self.assertNotRegex(self.src, r"state\.handsFree\s*=\s*state\.voiceEnabled")
        self.assertNotRegex(self.src, r"state\.voiceEnabled\s*=\s*state\.handsFree")
        html = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("VOICE OUT", html)
        self.assertIn("MIC IN", html)

    def test_P7_the_ui_never_unmutes_by_itself(self):
        starts = [m.start() for m in re.finditer(r"state\.voiceEnabled\s*=", self.src)]
        self.assertTrue(starts)
        for pos in starts:
            line = self.src[self.src.rfind("\n", 0, pos) + 1:self.src.index("\n", pos)]
            self.assertTrue("!!on" in line or "true" in line and "saved" in line.lower() or "savedSpeaker" in self.src[pos - 200:pos + 80],
                            line)

    def test_P8_speech_finishing_does_not_restart_the_microphone_while_a_command_is_in_flight(self):
        self.assertIn("!commandInFlight", self.body("function finishSpeech"))


if __name__ == "__main__":
    unittest.main()
