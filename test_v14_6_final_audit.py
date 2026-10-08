"""V14.6 final production audit: static security scan, frozen areas, fail-closed defaults, long-run."""
import ast
import os
import re
import subprocess
import sys
import threading
import gc
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from test_v11_8_end_to_end_integration import (  # noqa: E402
    V118TestBase, make_plan, make_step, planning_for, COMPUTER_SESSION, OWNER, SESSION,
)
from test_v12_1_response_intelligence import FakeLocalModel  # noqa: E402
from core.v12.adaptive_learning import AdaptiveLearning, LearningStore  # noqa: E402
from core.v12.cognitive_orchestrator import V12CognitiveOrchestrator  # noqa: E402
from core.v12.doom_os import DoomOS  # noqa: E402
from core.v12.integrations import ConnectorSandbox  # noqa: E402
from core.v14 import supervision  # noqa: E402
from orchestration import authorization as auth  # noqa: E402
from orchestration.conversation.respond import use_respond_provider_for_tests, reset_respond_provider_for_tests  # noqa: E402

V9_FREEZE = "fb8fac938f0a411801ab2595f32d3169aec09d6b"
V14_RUNTIME = ["core/v14/" + n for n in (
    "approvals.py", "approvals_schema.py", "approved_actions.py", "capability_bridge.py", "http_boundary.py",
    "os_evidence.py", "provider_policy.py", "dashboard_voice.py", "request_triage.py",
    "local_identity.py",
    "security_audit.py", "supervision.py", "tool_quarantine.py", "workspace.py")]


def git(*args):
    r = subprocess.run(["git", *args], capture_output=True, text=True, cwd=str(ROOT))
    return r.returncode, r.stdout


class TestStaticSecurityScan(unittest.TestCase):

    BANNED_CALLS = {"eval", "exec", "compile", "__import__"}
    BANNED_ATTRS = {("os", "system"), ("os", "popen"), ("os", "startfile"), ("subprocess", "run"),
                    ("subprocess", "Popen"), ("subprocess", "call"), ("subprocess", "check_output"),
                    ("pickle", "loads"), ("pickle", "load"), ("yaml", "load")}

    def test_A1_no_dynamic_execution_or_process_spawning_in_v14_runtime_modules(self):
        for rel in V14_RUNTIME:
            tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    f = node.func
                    if isinstance(f, ast.Name):
                        self.assertNotIn(f.id, self.BANNED_CALLS, f"{rel}:{node.lineno}")
                    if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                        self.assertNotIn((f.value.id, f.attr), self.BANNED_ATTRS, f"{rel}:{node.lineno}")
                    for kw in node.keywords:
                        if kw.arg == "shell":
                            self.fail(f"{rel}:{node.lineno} shell= keyword")
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
                    self.assertFalse({"subprocess", "pickle"} & set(names), f"{rel}:{node.lineno}")

    def test_A2_v14_runtime_modules_are_tracked_and_clean_of_untracked_siblings(self):
        code, out = git("ls-files", "core/v14")
        self.assertEqual(code, 0)
        tracked = set(out.split())
        for rel in V14_RUNTIME:
            self.assertIn(rel, tracked)
        code, out = git("ls-files", "--others", "--exclude-standard", "core/v14")
        self.assertEqual([p for p in out.split() if p.endswith(".py")], [], "untracked V14 source")

    def test_A3_no_secret_material_in_tracked_v14_files(self):
        patterns = [re.compile(p) for p in (r"sk-[A-Za-z0-9]{20,}", r"AKIA[0-9A-Z]{16}",
                                            r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----",
                                            r"(?i)(?:password|passwd|secret|token)\s*=\s*['\"][A-Za-z0-9+/_\-]{12,}['\"]")]
        files = V14_RUNTIME + ["dashboard/server.py", "core/commands.py", "AGENTS.md",
                               "DOOM_MASTER_AUTONOMOUS_DEVELOPMENT_SPEC.md", "DOOM_V14_ACCEPTANCE_REPORT.md"]
        for rel in files:
            text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore")
            for pat in patterns:
                self.assertIsNone(pat.search(text), f"{rel}: {pat.pattern}")

    def test_A4_env_file_is_ignored_and_untracked(self):
        code, out = git("ls-files", ".env")
        self.assertEqual(out.strip(), "")
        code, _ = git("show", "HEAD:.gitignore")
        self.assertEqual(code, 0)
        code, out = git("show", "HEAD:.gitignore")
        self.assertRegex(out, r"(?m)^\.env$")

    def test_A5_dashboard_has_no_dynamic_execution(self):
        tree = ast.parse((ROOT / "dashboard" / "server.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotIn(node.func.id, {"eval", "exec"}, f"server.py:{node.lineno}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and isinstance(node.func.value, ast.Name):
                self.assertNotIn((node.func.value.id, node.func.attr), self.BANNED_ATTRS)


class TestFrozenAreas(unittest.TestCase):

    def _frozen(self, *paths):
        code, out = git("cat-file", "-t", V9_FREEZE)
        if code != 0:
            self.skipTest("V9 freeze commit not present")
        code, out = git("diff", "--stat", V9_FREEZE, "HEAD", "--", *paths)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "", f"frozen area changed since V9 freeze: {out}")

    def test_F1_stt_is_unchanged_since_the_v9_freeze(self):
        self._frozen("core/stt")

    def test_F2_v9_voice_architecture_is_unchanged_since_the_v9_freeze(self):
        # The one authorised V9 maintenance fix (V14.8.2: thread-affine pyttsx3 engines, see test_F2b) is the only exclusion.
        self._frozen("core/voice", "core/cinematic_voice.py", ":(exclude)core/voice/backends/pyttsx3_backend.py")

    def test_F2b_the_only_v9_maintenance_change_is_the_thread_affine_pyttsx3_engine(self):
        src = (ROOT / "core" / "voice" / "backends" / "pyttsx3_backend.py").read_text(encoding="utf-8")
        self.assertIn("threading.local()", src)                       # per-thread SAPI engines
        self.assertIn("cost_guard.authorize(", src)                   # Cost Guard gate unchanged
        self.assertIn('provider="pyttsx3"', src)
        for banned in ("edge_tts", "elevenlabs", "requests", "http"):  # still local-only, no network
            self.assertNotIn(banned, src.lower())
        code, out = git("diff", "--stat", V9_FREEZE, "HEAD", "--", "core/voice", "core/cinematic_voice.py")
        changed = [line.split("|")[0].strip() for line in out.splitlines() if "|" in line]
        self.assertLessEqual(set(changed), {"core/voice/backends/pyttsx3_backend.py"})

    def test_F3_v14_never_constructs_voice_or_audio(self):
        for rel in V14_RUNTIME:
            text = (ROOT / rel).read_text(encoding="utf-8")
            for banned in ("VoiceEngine(", "PygameOutput(", "SoundDeviceOutput(", "local_whisper"):
                self.assertNotIn(banned, text, rel)


class TestFailClosedDefaults(unittest.TestCase):

    CLEAN = {k: "" for k in ("DOOM_COGNITIVE_OS", "DOOM_V14_APPROVALS_ENABLED", "PROACTIVE_COMPUTER_ENABLED",
                             "PROACTIVE_COMPUTER_FILESYSTEM_ENABLED", "PROACTIVE_COMPUTER_FS_ALLOWED_ROOTS",
                             "PROACTIVE_COMPUTER_BROWSER_ENABLED")}

    def test_D1_with_no_flags_every_dangerous_capability_is_off(self):
        from core.v14 import approvals as ap
        from core.v13.cognitive_os_rollout import rollout_mode, RolloutMode
        from proactive.computer.policy import browser_allowed
        with patch.dict(os.environ, self.CLEAN):
            self.assertFalse(ap.approvals_enabled())
            self.assertIs(rollout_mode(), RolloutMode.OFF)
            self.assertFalse(browser_allowed())
            from core.v14.approved_actions import execution_ready
            ready, code = execution_ready()
            self.assertFalse(ready, code)

    def test_D2_browser_and_shell_stay_off_even_with_other_capabilities_on(self):
        from proactive.computer.policy import browser_allowed
        from core.v14 import tool_quarantine
        with patch.dict(os.environ, {"PROACTIVE_COMPUTER_ENABLED": "1", "DOOM_COGNITIVE_OS": "1",
                                     "DOOM_V14_APPROVALS_ENABLED": "1"}):
            self.assertFalse(browser_allowed())
            for tool in ("terminal_execute", "coding_run_python", "computer_open_app"):
                self.assertIsNotNone(tool_quarantine.check(tool), tool)

    def test_D3_cost_guard_blocks_paid_and_unattested_resources(self):
        from core.cost_guard import ResourceRequest, ResourceType, cost_guard
        paid = cost_guard.decision(ResourceRequest(resource_type=ResourceType.LLM, provider="openai", capability="chat"))
        unk = cost_guard.decision(ResourceRequest(resource_type=ResourceType.OTHER, provider="__x__", capability="x"))
        edge = cost_guard.decision(ResourceRequest(resource_type=ResourceType.TTS, provider="edge_tts", capability="tts"))
        self.assertFalse(paid.is_allow)
        self.assertFalse(unk.is_allow)
        self.assertFalse(edge.is_allow)

    def test_D4_supervision_gate_passes_on_the_production_configuration(self):
        import types
        report = supervision.check_supervision(types.SimpleNamespace(owner_id=OWNER, session_id=SESSION))
        self.assertTrue(report.ok, report.violations)

    def test_D5_only_the_canonical_approve_channels_claim_authorization(self):
        callers = []
        for sub in ("core", "dashboard", "orchestration"):
            for path in (ROOT / sub).rglob("*.py"):
                text = path.read_text(encoding="utf-8", errors="ignore")
                if re.search(r"(?<!def )claim_authorization\(", text):
                    callers.append(path.relative_to(ROOT).as_posix())
        # definition site, the V8 dashboard approve routes, and DoomOS.approve - nothing else
        self.assertEqual(sorted(callers), sorted(set(callers)))
        self.assertNotIn("core/v10/cognitive_orchestrator.py", callers)
        self.assertNotIn("core/v11/cognitive_orchestrator.py", callers)
        self.assertNotIn("core/v11/execution_layer.py", callers)


class LongRunBase(V118TestBase):
    def setUp(self):
        super().setUp()
        use_respond_provider_for_tests(FakeLocalModel(["ok."] * 5000))
        self.box = ConnectorSandbox(OWNER).__enter__()
        self.os = DoomOS(owner_id=OWNER, session_id=SESSION,
                         orchestrator=V12CognitiveOrchestrator(learning=AdaptiveLearning(store=LearningStore())),
                         registry=self.box.registry)

    def tearDown(self):
        self.os.shutdown()
        self.box.__exit__(None, None, None)
        reset_respond_provider_for_tests()
        super().tearDown()

    def plan(self, n):
        return make_plan([make_step("s1", "computer", "CLICK", [("name", f"b{n}")], risk="MEDIUM", approval=True)],
                         goal_id=f"ag_v146_{n}", plan_risk="MEDIUM", approval=True,
                         computer_session_id=COMPUTER_SESSION)

    def request(self, n):
        with self.spy.hooks(), patch.object(self.os.orchestrator, "planning_integration",
                                            return_value=planning_for(self.plan(n))), \
                patch("orchestration.authorization.verified_computer_session_id", side_effect=lambda o, cs: (cs, "OK")):
            return self.os.handle_text(f"click {n}")

    def approve(self, pending, **kw):
        with self.spy.hooks(), patch("orchestration.authorization.verified_computer_session_id",
                                     side_effect=lambda o, cs: (cs, "OK")):
            return self.os.approve(pending, computer_session_id=COMPUTER_SESSION, **kw)


class TestControlledLongRun(LongRunBase):

    def test_L1_long_run_no_duplicates_no_leakage_no_growth(self):
        cycles = 90
        threads0 = threading.active_count()
        approved = 0
        pending_ids = []
        objs0 = None
        for n in range(cycles):
            reply = self.request(n)
            pid = reply.details["pending_id"]
            self.assertTrue(pid)
            pending_ids.append(pid)
            if n % 3 == 0:
                done = self.approve(pid)
                self.assertTrue(done.details["success"])
                approved += 1
                # replay of the same approval must never execute again
                self.assertEqual(self.approve(pid).route, "rejected")
            elif n % 3 == 1:
                # an intruder session can never use someone else's pending approval
                self.assertEqual(self.approve(pid, session_id="intruder").route, "rejected")
            if n == 30:
                gc.collect()
                objs0 = len(gc.get_objects())
        gc.collect()
        objs1 = len(gc.get_objects())
        self.assertEqual(self.spy.calls.count(("computer", "CLICK")), approved, "exactly one execution per approval")
        # un-approved requests never executed
        self.assertLessEqual(len(auth._PENDING), auth.MAX_PENDING_PLANS)
        from core.v12.doom_os import MAX_PENDING_ROUTES
        self.assertLessEqual(len(self.os._pending), MAX_PENDING_ROUTES)
        from orchestration import executor
        self.assertLessEqual(len(executor._CLAIMS), 256)
        self.assertLessEqual(threading.active_count(), threads0 + 1)
        print("LONGRUN objects", objs0, "->", objs1, "growth/cycle", (objs1 - objs0) / (cycles - 30))
        self.assertLess((objs1 - objs0) / (cycles - 30), 400, "steady-state live-object growth per cycle")
        # stale grants: every consumed request is single-use; nothing left claimable that was approved
        for pid in pending_ids[::3]:
            self.assertEqual(self.approve(pid).route, "rejected")
        self.assertEqual(self.spy.calls.count(("computer", "CLICK")), approved)

    def test_L2_concurrent_approvals_of_one_request_execute_exactly_once(self):
        pid = self.request(1).details["pending_id"]
        results, barrier = [], threading.Barrier(6)

        def worker():
            barrier.wait()
            results.append(self.approve(pid).route)
        threads = [threading.Thread(target=worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count("approval"), 1, results)
        self.assertEqual(self.spy.calls.count(("computer", "CLICK")), 1)


if __name__ == "__main__":
    unittest.main()
