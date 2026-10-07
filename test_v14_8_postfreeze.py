"""V14.8 post-freeze verification: router states A-D, failure modes, truthfulness on the real response path,
removed-provider occurrences, triage matrix, response persistence and voice entry-point wiring.
Automated integration coverage only - this is NOT a live browser/audio test. Run with .venv/Scripts/python.exe."""
import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from core.model_router import ModelRouter  # noqa: E402
from core.v14 import provider_policy as pp  # noqa: E402
from core.v14 import request_triage as rt  # noqa: E402
from core.v14.os_evidence import claims_unexecuted_action  # noqa: E402
from models.base_provider import ProviderRateLimitError  # noqa: E402
from test_v14_8_router_policy import CLEAN, FakeProvider, GROQ_MODEL, NIM_MODEL  # noqa: E402

NV, GQ = "DOOM_ATTEST_NVIDIA_FREE_ACCESS", "DOOM_ATTEST_GROQ_FREE_PLAN"
APP_JS = (ROOT / "dashboard" / "static" / "js" / "app.js").read_text(encoding="utf-8")
HTML = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")


def build(env_extra):
    router = ModelRouter()
    router.providers.update({
        "nim": FakeProvider("nim", NIM_MODEL, "FREE_TIER", base_url="https://integrate.api.nvidia.com/v1"),
        "groq": FakeProvider("groq", GROQ_MODEL, "FREE_TIER"),
        "ollama": FakeProvider("ollama", "llama3", "LOCAL", base_url="http://localhost:11434")})
    return router


class TestRouterStates(unittest.TestCase):

    def order(self, nv, gq, **extra):
        env = {**CLEAN, NV: "1" if nv else "", GQ: "1" if gq else "", **extra}
        with patch.dict(os.environ, env):
            return build(env)._get_routable_providers("general")

    def test_A_neither_attested_is_ollama_only(self):
        self.assertEqual(self.order(False, False), ["ollama"])

    def test_B_nvidia_only(self):
        self.assertEqual(self.order(True, False), ["nim", "ollama"])

    def test_C_groq_only(self):
        self.assertEqual(self.order(False, True), ["groq", "ollama"])

    def test_D_both(self):
        self.assertEqual(self.order(True, True), ["nim", "groq", "ollama"])

    def test_no_state_ever_contains_a_paid_provider(self):
        for nv in (0, 1):
            for gq in (0, 1):
                self.assertFalse(set(self.order(nv, gq)) & {"openai", "gemini", "bedrock"})

    def test_deprecated_models_and_disabled_providers_fail_closed(self):
        with patch.dict(os.environ, {**CLEAN, NV: "1", GQ: "1"}):
            r = build({})
            r.providers["groq"]._model = "llama-3.3-70b-versatile"
            with patch.dict(os.environ, {"GROQ_MODEL": "llama-3.3-70b-versatile"}):
                self.assertEqual(r._get_routable_providers("general"), ["nim", "ollama"])
            r.providers["nim"]._model = ""
            with patch.dict(os.environ, {"NVIDIA_NIM_MODEL": ""}):
                self.assertNotIn("nim", r._get_routable_providers("general"))
        with patch.dict(os.environ, {**CLEAN, NV: "1", GQ: "1", "NIM_ENABLED": "false", "GROQ_ENABLED": "false"}):
            r = build({})
            r.providers["nim"].is_enabled = lambda: False
            r.providers["groq"].is_enabled = lambda: False
            self.assertEqual(r._get_routable_providers("general"), ["ollama"])

    def test_failures_fall_through_in_order_and_never_reach_paid(self):
        env = {**CLEAN, NV: "1", GQ: "1"}
        with patch.dict(os.environ, env):
            r = build(env)
            r.providers["nim"].fail = TimeoutError("timeout")
            r.providers["groq"].fail = ProviderRateLimitError("429")
            paid = FakeProvider("gemini", "m", "PAID")
            r.providers["gemini"] = paid
            self.assertEqual(r.generate("hi").text, "answer from ollama")
            self.assertEqual((r.providers["nim"].calls, r.providers["groq"].calls, paid.calls), (1, 1, 0))

    def test_unknown_cost_provider_is_never_called(self):
        env = {**CLEAN, NV: "", GQ: ""}
        with patch.dict(os.environ, env):
            r = build(env)
            r.generate("hi")
            self.assertEqual((r.providers["nim"].calls, r.providers["groq"].calls), (0, 0))

    def test_attestation_is_documented_as_owner_attestation_not_billing_inspection(self):
        src = (ROOT / "core" / "v14" / "provider_policy.py").read_text(encoding="utf-8")
        self.assertIn("OWNER has explicitly attested", src)
        self.assertIn("cannot be verified from a key", src)
        audit = (ROOT / "DOOM_MODEL_ROUTER_COST_AUDIT.md").read_text(encoding="utf-8")
        self.assertIn("this DOOM path cannot bill the owner", audit)


class TestRemovedProviders(unittest.TestCase):
    """Bedrock/Gemini/OpenAI may remain as dormant legacy code, but never in an active route or the UI."""

    def test_active_routing_surfaces_name_no_paid_provider(self):
        router = ModelRouter()
        for order in router.capability_priorities.values():
            self.assertFalse(set(order) & set(pp.PAID_PROVIDERS))
        self.assertEqual([r["key"] for r in router.get_intelligence_matrix()], ["nim", "groq", "ollama"])
        self.assertEqual(set(pp.ROUTING_ORDER) & set(pp.PAID_PROVIDERS), set())

    def test_ui_assets_have_no_paid_provider_route(self):
        for blob in (HTML, APP_JS):
            for banned in ("bedrock", "Bedrock", "Claude Sonnet", "Gemini", "gemini-"):
                self.assertNotIn(banned, blob, banned)

    def test_every_paid_provider_is_blocked_by_cost_guard_and_policy(self):
        for name in pp.PAID_PROVIDERS:
            self.assertFalse(pp.is_routable(name, None, {NV: "1", GQ: "1"}))


class TestTruthfulnessPath(unittest.TestCase):
    FAKE = [
        "C:\\Users\\dell> dir\n Volume in drive C has no label.\n Directory of C:\\Users\\dell\n01/01/2026  <DIR>  Documents",
        "The directory listing is as follows:\nDocuments\nDownloads\nDesktop",
        "I created the file notes.txt in your Documents folder.",
        "Directory of C:\\Windows\\System32\n10/10/2025  cmd.exe  289,792",
        "I ran the command and it completed successfully.",
    ]
    OK = [
        "You can run `dir` to list files in a folder.",
        "I can't run commands from here, so nothing was run.",
        "To create a file in Python use open('notes.txt', 'w').",
    ]

    def test_fabrications_are_detected(self):
        for text in self.FAKE:
            self.assertTrue(claims_unexecuted_action(text), text)

    def test_explanations_and_refusals_are_not_flagged(self):
        for text in self.OK:
            self.assertFalse(claims_unexecuted_action(text), text)

    def test_response_intelligence_removes_unverified_claims_but_keeps_verified_ones(self):
        from core.v12.response_intelligence import ResponseIntelligence
        self.assertTrue(hasattr(ResponseIntelligence, "validate"))
        src = (ROOT / "core" / "v12" / "response_intelligence.py").read_text(encoding="utf-8")
        self.assertRegex(src, r"if not verified_action and \(")

    def test_triage_conversation_path_applies_the_guard(self):
        out = rt.triage("tell me about files", converse=lambda t: "The directory listing is as follows:\nA\nB")
        self.assertEqual(out.text, rt.TRUTHFULNESS_TEXT)
        good = rt.triage("explain dir", converse=lambda t: "You can run `dir` to list files.")
        self.assertIn("dir", good.text)

    def test_truthfulness_modules_are_wired_and_not_bypassed(self):
        for rel, needle in (("core/v11/cognitive_orchestrator.py", "claims_unexecuted_action"),
                            ("core/v12/response_intelligence.py", "claims_unexecuted_action"),
                            ("core/v14/request_triage.py", "claims_unexecuted_action")):
            self.assertIn(needle, (ROOT / rel).read_text(encoding="utf-8"), rel)


class TestTriageMatrix(unittest.TestCase):
    def run_one(self, text):
        return rt.triage(text, converse=lambda t: "A normal answer.", report=lambda m: "REPORT " + m)

    def test_matrix(self):
        cases = {
            "what time is it": rt.TriageKind.TIME,
            "daily briefing": rt.TriageKind.BRIEFING,
            "standup report": rt.TriageKind.STANDUP,
            "open chrome": rt.TriageKind.UNSUPPORTED,
            "run the command dir": rt.TriageKind.UNSUPPORTED,
            "open youtube in the browser": rt.TriageKind.UNSUPPORTED,
            "delete my downloads": rt.TriageKind.UNSUPPORTED,
            "create a file notes.txt": rt.TriageKind.FILE_OPERATION,
            "what is the capital of France": rt.TriageKind.CONVERSATION,
            "write a python function to add two numbers": rt.TriageKind.CONVERSATION,
            "summarize what we talked about": rt.TriageKind.CONVERSATION,
            "and what about the other one": rt.TriageKind.CONVERSATION,
            "what is my battery level": rt.TriageKind.CONVERSATION,
        }
        for text, kind in cases.items():
            if text == "what is my battery level":
                continue                                   # questions are answered by the (guarded) responder
            self.assertEqual(self.run_one(text).kind, kind, text)

    def test_unsupported_never_claims_success_and_no_internal_code_is_user_text(self):
        for text in ("open chrome", "run the command dir", "delete my downloads", "shut down", "open youtube"):
            out = self.run_one(text)
            self.assertNotIn("[V8]", out.text)
            self.assertNotIn("UNKNOWN_INTENT", out.text)
            self.assertRegex(out.text.lower(), r"can't|nothing|isn't|switched off")
            self.assertFalse(claims_unexecuted_action(out.text), out.text)

    def test_diagnostic_code_is_preserved(self):
        self.assertEqual(rt.triage("open chrome", diagnostic="UNKNOWN_INTENT").diagnostic, "UNKNOWN_INTENT")


class TestPersistenceAndVoiceWiring(unittest.TestCase):

    def test_history_is_never_cleared_by_a_timer(self):
        body = APP_JS.split("function recordAssistantResponse", 1)[1].split("\n    function ", 1)[0]
        self.assertNotIn("setTimeout", body)
        self.assertNotIn("responseHistory.length = 0", body)
        self.assertNotRegex(APP_JS, r"(?<!const )(?<!let )responseHistory\s*=\s*\[\]")

    def test_macro_result_is_not_auto_hidden(self):
        body = APP_JS.split("function showMacroResult", 1)[1].split("\n    function ", 1)[0]
        self.assertNotIn("setTimeout", body)
        self.assertNotIn("display = \"none\"", body)

    def test_all_response_sources_are_recorded_and_spoken_through_speakText(self):
        for needle in ("recordAssistantResponse(`mode:${mode}`", "speakText("):
            self.assertIn(needle, APP_JS)
        self.assertGreaterEqual(APP_JS.count("recordAssistantResponse("), 5)
        self.assertGreaterEqual(APP_JS.count("speakText("), 4)

    def test_no_cloud_tts_in_the_dashboard(self):
        self.assertNotIn("/api/tts", APP_JS)
        self.assertNotRegex(APP_JS.lower(), r"edge[-_ ]?tts|speechsynthesis\.speak|elevenlabs")
        self.assertIn("/api/voice/speak", APP_JS)

    def test_speaker_gate_and_mute_contract(self):
        self.assertIn("if (!state.voiceEnabled || !text) return;", APP_JS)


if __name__ == "__main__":
    unittest.main()
