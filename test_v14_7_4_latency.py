"""V14.7.4 — Cognitive OS latency characterization and safe latency behaviour.

Measured facts (see DOOM_V14_ACCEPTANCE_REPORT.md): pipeline overhead is ~40 ms; the local model dominates; the OS
makes exactly ONE model call per conversational request (same as V8). These tests guard those facts and the
timeout / slow-request behaviour. Run with .venv/Scripts/python.exe (dashboard imports).
"""
import getpass
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import proactive.config  # noqa: E402
from test_v11_8_end_to_end_integration import V118TestBase, OWNER  # noqa: E402
from test_v12_1_response_intelligence import FakeLocalModel  # noqa: E402
from core.v12.adaptive_learning import AdaptiveLearning, LearningStore  # noqa: E402
from core.v12.cognitive_orchestrator import V12CognitiveOrchestrator  # noqa: E402
from core.v12.doom_os import DoomOS  # noqa: E402
from core.v12.integrations import ConnectorSandbox  # noqa: E402
from core.v13 import cognitive_os_rollout as R  # noqa: E402
from core.v13.cognitive_os_rollout import CognitiveOSRollout  # noqa: E402
from core.v14 import local_identity as li  # noqa: E402
from models.base_provider import ProviderTimeoutError  # noqa: E402
from orchestration.conversation import respond  # noqa: E402
from orchestration.conversation.respond import use_respond_provider_for_tests, reset_respond_provider_for_tests  # noqa: E402
from tools import os_latency_report as tool  # noqa: E402

IDENT = types.SimpleNamespace(owner_id=OWNER, session_id="s" * 64)


class TestSlowRequestVisibility(unittest.TestCase):

    def setUp(self):
        self.env = patch.dict(os.environ, {"DOOM_COGNITIVE_OS": "1"})
        self.env.start()
        self.addCleanup(self.env.stop)
        fake = MagicMock()
        fake.handle_text.return_value = types.SimpleNamespace(text="ok")
        self.rollout = CognitiveOSRollout(factory=lambda: fake)
        self.v8 = MagicMock(return_value="v8")

    def test_L1_default_threshold_is_above_the_model_timeout(self):
        self.assertGreater(R.SLOW_REQUEST_MS, respond.MODEL_TIMEOUT_SEC * 1000)

    def test_L2_fast_requests_are_not_counted_slow(self):
        for _ in range(5):
            self.rollout.route("hi", "en", "text", self.v8, identity=IDENT)
        st = self.rollout.status()
        self.assertEqual((st["slow_requests"], st["slow_threshold_ms"]), (0, R.SLOW_REQUEST_MS))

    def test_L3_a_request_over_the_threshold_is_counted_once(self):
        with patch.object(R, "SLOW_REQUEST_MS", 0.0):
            self.rollout.route("hi", "en", "text", self.v8, identity=IDENT)
        st = self.rollout.status()
        self.assertEqual(st["slow_requests"], 1)
        self.assertEqual(st["routes"]["cognitive"], 1)

    def test_L4_v13_status_keys_are_preserved(self):
        for key in ("mode", "state", "last_error", "init_ms", "init_count", "routes", "latency_ms", "last_issue"):
            self.assertIn(key, self.rollout.status())


class OSBase(V118TestBase):
    def setUp(self):
        super().setUp()
        self.model = FakeLocalModel(["OK."] * 400)
        use_respond_provider_for_tests(self.model)
        enrollment = {"v": 1, "owner_id": OWNER, "os_user": getpass.getuser(), "enrollment_id": "a" * 32}
        self._owner = patch.object(proactive.config, "OWNER_ID", OWNER)
        self._owner.start()
        li.use_local_identity_resolver_for_tests(li.LocalIdentityResolver(enrollment_loader=lambda: dict(enrollment)))
        self.ident, reason = li.identity_for_local_request("voice")
        self.assertIsNotNone(self.ident, reason)
        self.box = ConnectorSandbox(OWNER).__enter__()
        self.os = DoomOS(owner_id=self.ident.owner_id, session_id=self.ident.session_id,
                         orchestrator=V12CognitiveOrchestrator(learning=AdaptiveLearning(store=LearningStore())),
                         registry=self.box.registry)

    def tearDown(self):
        self.os.shutdown()
        self.box.__exit__(None, None, None)
        li.use_local_identity_resolver_for_tests(None)
        self._owner.stop()
        reset_respond_provider_for_tests()
        super().tearDown()

    def ask(self, text):
        with self.spy.hooks():
            return self.os.handle_text(text, owner_id=self.ident.owner_id, session_id=self.ident.session_id)


class TestPipelineCharacteristics(OSBase):

    def test_C1_exactly_one_model_call_per_conversational_request(self):
        for prompt in ("What is the capital of France?", "Explain what a hash function is.", "tell me a joke"):
            before = len(self.model.calls)
            self.ask(prompt)
            self.assertEqual(len(self.model.calls) - before, 1, prompt)

    def test_C2_the_model_prompt_is_bounded_like_v8(self):
        self.ask("What is the capital of France?")
        call = self.model.calls[-1]
        self.assertLessEqual(len(call["system_prompt"] or ""), respond.MAX_SYSTEM_PROMPT_CHARS)
        self.assertLess(len(call["prompt"]), 2048 + 512)

    def test_C3_requests_that_execute_a_plan_make_no_extra_model_call(self):
        with patch.dict(os.environ, {"PROACTIVE_V8_ENABLED": "true"}):
            before = len(self.model.calls)
            reply = self.ask("what is my cpu usage?")
        self.assertEqual(len(self.model.calls), before, "system status is answered from telemetry, not the model")
        self.assertEqual(reply.route, "cognitive")

    def test_C4_pipeline_overhead_stays_within_an_order_of_magnitude_budget(self):
        # Novel prompts miss the Context Fusion caches, so each request pays database reads (and, with the V5 pool's
        # single idle connection, new connections): measured ~0.3 s at 2.5x the reference host, ~40 ms with cached context.
        # The budget scales with the host's measured slowdown so a throttled laptop does not fail a guard whose
        # purpose is to catch order-of-magnitude regressions (an accidental model call, a retry loop, a leak).
        slowdown = max(1.0, tool.host_speed_ms() / tool.REFERENCE_LOOP_MS)
        self.ask("warm up")
        samples = []
        for i in range(25):
            t = time.perf_counter()
            self.ask(f"What is topic {i}?")
            samples.append((time.perf_counter() - t) * 1000)
        self.assertLess(statistics.median(samples), 1500 * slowdown, (slowdown, samples))

    def test_C5_a_model_timeout_gives_a_bounded_answer_and_the_next_request_works(self):
        timing_out = FakeLocalModel(exc=ProviderTimeoutError("slow"))
        use_respond_provider_for_tests(timing_out)
        t = time.perf_counter()
        reply = self.ask("What is the capital of France?")
        self.assertEqual(len(timing_out.calls), 1, "a timed-out call is never silently retried")
        self.assertLess(time.perf_counter() - t, 30)
        self.assertEqual(reply.route, "cognitive")
        self.assertIn("time", reply.text.lower())
        self.assertNotIn("Traceback", reply.text)
        use_respond_provider_for_tests(FakeLocalModel(["Paris."]))
        self.assertEqual(self.ask("What is the capital of France?").text, "Paris.")

    def test_C6_a_timeout_never_reruns_the_request_on_another_pipeline(self):
        v8 = MagicMock(return_value="v8 reply")
        rollout = CognitiveOSRollout(factory=lambda: self.os)
        use_respond_provider_for_tests(FakeLocalModel(exc=ProviderTimeoutError("slow")))
        with patch.dict(os.environ, {"DOOM_COGNITIVE_OS": "1"}):
            out = rollout.route("What is the capital of France?", "en", "text", v8, identity=self.ident)
        self.assertEqual(out.route, "cognitive")
        v8.assert_not_called()
        self.assertEqual(rollout.status()["routes"]["cognitive_error"], 0)


class TestLatencyTool(unittest.TestCase):

    def test_T1_percentile_and_summary(self):
        self.assertEqual(tool.percentile([10, 20, 30, 40, 50, 60, 70, 80, 90, 100.0], 0.5), 50)
        self.assertEqual(tool.percentile([10, 20, 30, 40, 50, 60, 70, 80, 90, 100.0], 0.95), 100.0)
        self.assertEqual(tool.summarize([]), {"n": 0})
        s = tool.summarize([1.0, 2.0, 3.0])
        self.assertEqual((s["n"], s["min_ms"], s["p50_ms"], s["max_ms"]), (3, 1.0, 2.0, 3.0))

    def test_T2_host_speed_is_a_positive_duration_and_scales_with_work(self):
        small, big = tool.host_speed_ms(10_000), tool.host_speed_ms(400_000)
        self.assertGreater(small, 0)
        self.assertGreater(big, small)

    def test_T3_model_latency_separates_cold_start_from_warm_runs(self):
        provider = MagicMock()
        ticks = iter([0.0, 5.0, 5.0, 5.1, 5.1, 5.2, 5.2, 5.3])
        with patch("models.ollama_provider.OllamaProvider", return_value=provider), \
                patch("core.cost_guard.invoke.authorize_llm_provider", return_value=types.SimpleNamespace(is_allow=True)), \
                patch.object(tool.time, "perf_counter", side_effect=lambda: next(ticks)):
            out = tool.model_latency(4)
        self.assertTrue(out["available"])
        self.assertEqual(out["first_ms"], 5000.0)
        self.assertEqual(out["warm"]["n"], 3)
        self.assertEqual(provider.generate.call_count, 4)
        self.assertEqual(provider.generate.call_args.kwargs["capability"], "v8_respond")
        self.assertEqual(provider.generate.call_args.kwargs["timeout"], 50)

    def test_T4_cost_guard_is_consulted_before_any_model_call(self):
        provider = MagicMock()
        with patch("models.ollama_provider.OllamaProvider", return_value=provider), \
                patch("core.cost_guard.invoke.authorize_llm_provider", return_value=types.SimpleNamespace(is_allow=False)):
            out = tool.model_latency(3)
        self.assertEqual((out["available"], out["reason"]), (False, "COST_GUARD_BLOCKED"))
        provider.generate.assert_not_called()

    def test_T5_model_failures_are_counted_not_raised(self):
        provider = MagicMock()
        provider.generate.side_effect = RuntimeError("down")
        with patch("models.ollama_provider.OllamaProvider", return_value=provider), \
                patch("core.cost_guard.invoke.authorize_llm_provider", return_value=types.SimpleNamespace(is_allow=True)):
            out = tool.model_latency(3)
        self.assertEqual((out["available"], out["reason"], out["errors"]), (False, "NO_RESPONSE", 3))

    def test_T6_report_flags_a_throttled_host(self):
        with patch.object(tool, "host_speed_ms", return_value=tool.REFERENCE_LOOP_MS * 4), \
                patch.object(tool, "model_latency", return_value={"available": False}):
            report = tool.build_report(1)
        self.assertTrue(report["host"]["throttled"])
        self.assertEqual(report["host"]["slowdown_vs_reference"], 4.0)

    def test_T7_the_tool_never_touches_the_database_identity_or_state(self):
        src = (ROOT / "tools" / "os_latency_report.py").read_text(encoding="utf-8")
        for banned in ("postgres", "local_identity", "subprocess", "os.system", "eval(", "exec(", "requests.", "socket",
                       "DOOM_COGNITIVE_OS", "environ["):
            self.assertNotIn(banned, src, banned)

    def test_T8_cli_prints_json(self):
        out = subprocess.run([sys.executable, str(ROOT / "tools" / "os_latency_report.py"), "--runs", "1"],
                             capture_output=True, text=True, cwd=str(ROOT), timeout=200,
                             env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "OLLAMA_URL": "http://127.0.0.1:9"})
        report = json.loads(out.stdout[out.stdout.index("{"):])
        self.assertIn("host", report)
        self.assertIn("model", report)


class TestPanelSlowRequests(unittest.TestCase):
    JS = ROOT / "dashboard" / "static" / "js" / "doom-os-panel.js"

    def test_U1_summary_mentions_slow_requests_only_when_present(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        code = ("const P=require(process.argv[1]);"
                "const a=P.summarize({rollout:{state:'READY',routes:{cognitive:3},slow_requests:2}});"
                "const b=P.summarize({rollout:{state:'READY',routes:{cognitive:3},slow_requests:0}});"
                "console.log(JSON.stringify({a,b}));")
        out = subprocess.run([node, "-e", code, str(self.JS)], capture_output=True, text=True, timeout=60)
        res = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertIn("slow requests 2", res["a"])
        self.assertNotIn("slow requests", res["b"])


if __name__ == "__main__":
    unittest.main()
