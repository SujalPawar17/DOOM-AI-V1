#!/usr/bin/env python
"""DOOM V14.1 — production security hardening tests (refusal-oriented, HARD $0).

Safety: no test executes a real shell command, browser, pyautogui action, camera or
arbitrary file operation. Every dangerous primitive is replaced by a mock that fails the
test if it is reached, and filesystem cases use throwaway temporary directories only.
V14 modules are imported inside the tests that need them, so the suite can also be run
against the unhardened V13 code to show which contracts fail there.
"""

import ast
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import dashboard.ask_session as ask_session  # noqa: E402
import dashboard.server as dash  # noqa: E402
import ide.server as ide  # noqa: E402

DASH_ORIGIN = "http://localhost:8000"
IDE_ORIGIN = "http://localhost:8500"
OWNER = "sujal"
RAW = "test-raw-session-token"
CSRF = "test-csrf-token-value"


def _row(expires_in=3600.0, revoked=False, owner=OWNER):
    return {"owner_id": owner, "session_id_hash": ask_session.hash_session_token(RAW), "csrf_token": CSRF,
            "expires_at": time.time() + expires_in, "revoked_at": "x" if revoked else None}


def _boom(*_a, **_k):
    raise AssertionError("dangerous primitive reached")


class Base(unittest.TestCase):
    """Valid session row served by a patched store; nothing touches the real ASK table."""

    row = None

    def setUp(self):
        from tools.developer_tools import APITesterTool, ProjectScaffolderTool
        from tools.terminal_tools import ExecuteTerminalCommandTool
        from tools.workstation_modes import CodeModeTool, LockdownTool, ScreenVisionTool
        from memory.manager import memory_manager
        self.row = _row()
        self.tmp = tempfile.mkdtemp(prefix="doom_v141_")
        self.ws = os.path.join(self.tmp, "ws")              # IDE workspace
        self.agent_ws = os.path.join(self.tmp, "agent_ws")  # agent workspace
        os.makedirs(self.ws)
        os.makedirs(self.agent_ws)
        # Hazard guards: any dangerous primitive reached by a request fails the test instead of acting.
        self._patches = [
            patch.object(ask_session.proactive_store, "get_ask_session",
                         side_effect=lambda h: self.row if h == self.row["session_id_hash"] else None),
            patch("subprocess.run", side_effect=_boom), patch("subprocess.Popen", side_effect=_boom),
            patch.object(LockdownTool, "_execute_impl", side_effect=_boom),
            patch.object(CodeModeTool, "_execute_impl", side_effect=_boom),
            patch.object(ScreenVisionTool, "_execute_impl", side_effect=_boom),
            patch.object(ExecuteTerminalCommandTool, "_execute_impl", side_effect=_boom),
            patch.object(ProjectScaffolderTool, "_execute_impl", side_effect=_boom),
            patch.object(APITesterTool, "_execute_impl", side_effect=_boom),
            patch.object(memory_manager, "store", side_effect=_boom),
            patch.object(dash.postgres_manager, "save_semantic_fact", side_effect=_boom),
            patch.dict(os.environ, {"DOOM_AGENT_WORKSPACE": self.agent_ws}),
        ]
        for p in self._patches:
            p.start()
        self.dash = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.ide = TestClient(ide.app, base_url=IDE_ORIGIN)

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    @staticmethod
    def auth(origin=DASH_ORIGIN, csrf=True):
        headers = {"Origin": origin}
        if csrf:
            headers["X-DOOM-CSRF"] = CSRF
        return headers

    def login(self, client):
        client.cookies.set(ask_session.COOKIE_NAME, RAW)

    def outside(self, name="outside.txt"):
        return os.path.join(self.tmp, "OUTSIDE", name)


# --- network: authentication / CSRF / origin / CORS / WebSocket -------------------------------

PROTECTED_MUTATIONS = [
    ("post", "/api/command", {"goal": "hello"}),
    ("post", "/api/modes/lockdown", None),
    ("post", "/api/agent/write_code_file", {"file_path": "x.txt", "content": "x"}),
    ("post", "/api/agent/run_code_terminal", {"command": "echo hi"}),
    ("post", "/api/tasks/t1/approve", {"operation_token": "abc"}),
    ("post", "/api/v2/memory", {"content": "x"}),
    ("post", "/api/settings/briefing_time", {"time": "08:00"}),
    ("post", "/api/dev/scaffold", {"project_name": "p", "template": "fastapi"}),
]
PROTECTED_READS = ["/api/logs", "/api/memory/facts", "/api/memory/profile", "/api/v2/memory", "/api/agent/read_file?path=x",
                   "/api/tasks"]


class TestAuthentication(Base):

    def test_01_missing_session_refused(self):
        mutations = [(m, p, dict(b, file_path=self.outside("w.txt")) if p.endswith("write_code_file") else b)
                     for m, p, b in PROTECTED_MUTATIONS]
        with patch.object(dash.doom_core, "process_request", side_effect=_boom):
            for method, path, body in mutations:
                with self.subTest(path=path):
                    r = getattr(self.dash, method)(path, json=body, headers=self.auth())
                    self.assertEqual(r.status_code, 401, f"{path}: {r.status_code}")
            for path in PROTECTED_READS:
                with self.subTest(path=path):
                    self.assertEqual(self.dash.get(path, headers={"Origin": DASH_ORIGIN}).status_code, 401)
        self.assertFalse(os.path.exists(self.outside("w.txt")))

    def test_02_invalid_session_refused(self):
        self.dash.cookies.set(ask_session.COOKIE_NAME, "forged-token")
        with patch.object(dash.doom_core, "process_request", side_effect=_boom):
            self.assertEqual(self.dash.post("/api/command", json={"goal": "x"}, headers=self.auth()).status_code, 401)

    def test_03_expired_and_revoked_sessions_refused(self):
        self.login(self.dash)
        for row in (_row(expires_in=-1), _row(revoked=True)):
            self.row = row
            with patch.object(dash.doom_core, "process_request", side_effect=_boom):
                self.assertEqual(self.dash.post("/api/command", json={"goal": "x"}, headers=self.auth()).status_code, 401)

    def test_04_missing_and_invalid_csrf_refused(self):
        self.login(self.dash)
        with patch.object(dash.doom_core, "process_request", side_effect=_boom):
            self.assertEqual(self.dash.post("/api/command", json={"goal": "x"},
                                            headers=self.auth(csrf=False)).status_code, 403)
            bad = dict(self.auth(), **{"X-DOOM-CSRF": "wrong"})
            self.assertEqual(self.dash.post("/api/command", json={"goal": "x"}, headers=bad).status_code, 403)

    def test_05_valid_session_csrf_and_origin_accepted(self):
        self.login(self.dash)
        with patch.object(dash.doom_core, "process_request", return_value="ok") as core:
            r = self.dash.post("/api/command", json={"goal": "hello"}, headers=self.auth())
        self.assertEqual(r.status_code, 200, r.text)
        core.assert_called_once()

    def test_06_missing_and_foreign_origin_refused(self):
        self.login(self.dash)
        with patch.object(dash.doom_core, "process_request", side_effect=_boom):
            no_origin = {"X-DOOM-CSRF": CSRF}
            self.assertEqual(self.dash.post("/api/command", json={"goal": "x"}, headers=no_origin).status_code, 403)
            evil = self.auth(origin="https://evil.example")
            self.assertEqual(self.dash.post("/api/command", json={"goal": "x"}, headers=evil).status_code, 403)

    def test_07_cors_is_an_explicit_allowlist(self):
        for app in (dash.app, ide.app):
            cors = [m for m in app.user_middleware if m.cls.__name__ == "CORSMiddleware"]
            self.assertEqual(len(cors), 1)
            opts = getattr(cors[0], "kwargs", None) or getattr(cors[0], "options", {})
            origins = opts.get("allow_origins")
            self.assertNotIn("*", origins)
        r = self.dash.options("/api/command", headers={"Origin": "https://evil.example",
                                                       "Access-Control-Request-Method": "POST"})
        self.assertNotIn("access-control-allow-origin", {k.lower() for k in r.headers})

    def test_08_wildcard_cors_configuration_rejected(self):
        from core.v14.http_boundary import safe_origins
        self.assertEqual(safe_origins(["*", "null", "http://localhost:8000/", ""]), frozenset({"http://localhost:8000"}))

    def test_09_websocket_foreign_origin_and_missing_session_refused(self):
        from starlette.websockets import WebSocketDisconnect
        for headers, login in (({"Origin": "https://evil.example"}, True), ({"Origin": DASH_ORIGIN}, False)):
            client = TestClient(dash.app, base_url=DASH_ORIGIN)
            if login:
                self.login(client)
            with self.subTest(headers=headers, login=login), self.assertRaises(WebSocketDisconnect):
                with client.websocket_connect("/ws/telemetry", headers=headers) as ws:
                    ws.receive_text()

    def test_10_ask_plane_unchanged(self):
        r = self.dash.post("/api/proactive/session", json={"unlock_secret": "wrong"}, headers={"Origin": DASH_ORIGIN})
        self.assertIn(r.status_code, (401, 503))
        self.assertEqual(self.dash.get("/api/proactive/session", headers={"Origin": DASH_ORIGIN}).status_code, 401)
        self.assertEqual(self.dash.post("/api/proactive/computer/sessions", json={},
                                        headers={"Origin": DASH_ORIGIN}).status_code, 401)

    def test_11_session_cookie_reaches_every_api_route(self):
        self.assertEqual(ask_session.COOKIE_PATH, "/")


# --- shell ---------------------------------------------------------------------------------------

class TestShell(Base):

    def test_12_dashboard_ide_shell_and_file_routes_removed(self):
        self.login(self.dash)
        with patch("subprocess.run", side_effect=_boom):
            for path, body in (("/api/ide/run", {"command": "echo"}), ("/api/ide/write", {"path": self.outside(), "content": "x"})):
                self.assertIn(self.dash.post(path, json=body, headers=self.auth()).status_code, (404, 405))
            for path in ("/api/ide/read?path=x", "/api/ide/files"):
                self.assertIn(self.dash.get(path, headers=self.auth()).status_code, (404, 405))
        self.assertFalse(os.path.exists(self.outside()))

    def test_13_agent_terminal_fails_closed_even_when_authenticated(self):
        from tools.terminal_tools import ExecuteTerminalCommandTool
        self.login(self.dash)
        with patch.object(ExecuteTerminalCommandTool, "_execute_impl", side_effect=_boom), \
                patch("subprocess.run", side_effect=_boom):
            r = self.dash.post("/api/agent/run_code_terminal", json={"command": "echo hi"}, headers=self.auth())
        self.assertEqual(r.status_code, 403)

    def test_14_ide_terminal_requires_session(self):
        with patch("subprocess.run", side_effect=_boom):
            r = self.ide.post("/api/terminal/run", json={"command": "echo hi"}, headers=self.auth(IDE_ORIGIN))
        self.assertEqual(r.status_code, 401)

    def test_15_ide_terminal_disabled_by_default(self):
        self.login(self.ide)
        with patch.dict(os.environ, {"DOOM_IDE_TERMINAL_ENABLED": ""}), patch("subprocess.run", side_effect=_boom):
            r = self.ide.post("/api/terminal/run", json={"command": "echo hi"}, headers=self.auth(IDE_ORIGIN))
        self.assertEqual(r.status_code, 403)

    def test_16_ide_terminal_when_enabled_needs_csrf_and_stays_in_workspace(self):
        self.login(self.ide)
        fake = MagicMock(returncode=0, stdout="hi", stderr="")
        with patch.dict(os.environ, {"DOOM_IDE_TERMINAL_ENABLED": "1"}), patch.object(ide, "WORKSPACE_ROOT", self.ws), \
                patch("subprocess.run", return_value=fake) as run:
            self.assertEqual(self.ide.post("/api/terminal/run", json={"command": "echo hi"},
                                           headers=self.auth(IDE_ORIGIN, csrf=False)).status_code, 403)
            self.assertEqual(self.ide.post("/api/terminal/run", json={"command": "echo hi", "cwd": "C:\\Windows"},
                                           headers=self.auth(IDE_ORIGIN)).status_code, 403)
            run.assert_not_called()
            r = self.ide.post("/api/terminal/run", json={"command": "echo hi"}, headers=self.auth(IDE_ORIGIN))
        self.assertEqual(r.status_code, 200, r.text)
        args, kwargs = run.call_args
        self.assertIsInstance(args[0], list, "argument vector, not a shell string")
        self.assertNotIn("shell", kwargs)
        self.assertEqual(os.path.realpath(kwargs["cwd"]), os.path.realpath(self.ws))
        self.assertTrue(kwargs.get("timeout"))

    def test_17_ide_websocket_terminal_removed(self):
        self.assertNotIn("/ws/terminal", [getattr(r, "path", "") for r in ide.app.routes])


# --- filesystem ----------------------------------------------------------------------------------

class TestFilesystem(Base):

    def setUp(self):
        super().setUp()
        self._root = patch.object(ide, "WORKSPACE_ROOT", self.ws)
        self._root.start()

    def tearDown(self):
        self._root.stop()
        super().tearDown()

    def test_18_ide_filesystem_requires_session(self):
        for path, body in (("/api/fs/write", {"path": "a.txt", "content": "x"}), ("/api/fs/create", {"path": "b"}),
                           ("/api/fs/delete", {"path": "a.txt"}), ("/api/fs/rename", {"old_path": "a", "new_path": "b"})):
            with self.subTest(path=path):
                self.assertEqual(self.ide.post(path, json=body, headers=self.auth(IDE_ORIGIN)).status_code, 401)
        for path in ("/api/fs/read?path=a.txt", "/api/fs/tree", "/api/workspace/info"):
            self.assertEqual(self.ide.get(path, headers={"Origin": IDE_ORIGIN}).status_code, 401)
        self.assertEqual(os.listdir(self.ws), [])

    def test_19_absolute_path_outside_workspace_refused(self):
        self.login(self.ide)
        target = self.outside()
        r = self.ide.post("/api/fs/write", json={"path": target, "content": "x"}, headers=self.auth(IDE_ORIGIN))
        self.assertEqual(r.status_code, 403)
        self.assertFalse(os.path.exists(target))

    def test_20_traversal_refused(self):
        self.login(self.ide)
        for path in ("../escape.txt", "sub/../../escape.txt", "..\\escape.txt"):
            with self.subTest(path=path):
                r = self.ide.post("/api/fs/write", json={"path": path, "content": "x"}, headers=self.auth(IDE_ORIGIN))
                self.assertEqual(r.status_code, 403)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "escape.txt")))

    def test_21_delete_rename_upload_outside_refused(self):
        self.login(self.ide)
        with patch("shutil.rmtree", side_effect=_boom), patch("os.remove", side_effect=_boom), \
                patch("os.rename", side_effect=_boom):
            self.assertEqual(self.ide.post("/api/fs/delete", json={"path": self.outside()},
                                           headers=self.auth(IDE_ORIGIN)).status_code, 403)
            self.assertEqual(self.ide.post("/api/fs/rename", json={"old_path": "a.txt", "new_path": self.outside()},
                                           headers=self.auth(IDE_ORIGIN)).status_code, 403)
        r = self.ide.post("/api/fs/upload", data={"target_dir": ""}, headers=self.auth(IDE_ORIGIN),
                          files={"files": ("../evil.txt", b"x")})
        self.assertIn(r.status_code, (200, 403))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "evil.txt")))

    def test_22_symlink_escape_refused(self):
        outside_dir = tempfile.mkdtemp(prefix="doom_v141_out_")
        link = os.path.join(self.ws, "link")
        try:
            os.symlink(outside_dir, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            try:  # Windows without symlink privilege: a directory junction escapes the same way
                import _winapi
                _winapi.CreateJunction(outside_dir, link)
            except (ImportError, OSError):
                shutil.rmtree(outside_dir, ignore_errors=True)
                self.skipTest("neither symlinks nor junctions are permitted for this user")
        try:
            self.login(self.ide)
            r = self.ide.post("/api/fs/write", json={"path": "link/escape.txt", "content": "x"}, headers=self.auth(IDE_ORIGIN))
            self.assertEqual(r.status_code, 403)
            self.assertFalse(os.path.exists(os.path.join(outside_dir, "escape.txt")))
        finally:
            shutil.rmtree(outside_dir, ignore_errors=True)

    def test_23_inside_workspace_allowed(self):
        self.login(self.ide)
        r = self.ide.post("/api/fs/write", json={"path": "notes/a.txt", "content": "hello"}, headers=self.auth(IDE_ORIGIN))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(Path(self.ws, "notes", "a.txt").read_text(encoding="utf-8"), "hello")
        r = self.ide.get("/api/fs/read?path=notes/a.txt", headers={"Origin": IDE_ORIGIN})
        self.assertEqual(r.json()["content"], "hello")

    def test_24_workspace_open_outside_allowlist_refused(self):
        self.login(self.ide)
        with patch.dict(os.environ, {"DOOM_IDE_WORKSPACE_ROOTS": self.ws}):
            r = self.ide.post("/api/workspace/open", json={"path": tempfile.gettempdir()}, headers=self.auth(IDE_ORIGIN))
        self.assertEqual(r.status_code, 403)

    def test_25_agent_write_confined_to_agent_workspace(self):
        self.login(self.dash)
        with patch.dict(os.environ, {"DOOM_AGENT_WORKSPACE": self.agent_ws}), \
                patch.object(dash.postgres_manager, "is_connected", return_value=False):
            bad = self.dash.post("/api/agent/write_code_file", json={"file_path": self.outside(), "content": "x"},
                                 headers=self.auth())
            good = self.dash.post("/api/agent/write_code_file", json={"file_path": "gen/a.py", "content": "print(1)"},
                                  headers=self.auth())
        self.assertEqual(bad.status_code, 403)
        self.assertFalse(os.path.exists(self.outside()))
        self.assertEqual(good.status_code, 200, good.text)
        self.assertTrue(Path(self.agent_ws, "gen", "a.py").exists())

    def test_26_agent_read_refuses_secrets_and_outside_paths(self):
        self.login(self.dash)
        for path in (".env", str(ROOT / ".env"), self.outside(), "../outside.txt"):
            with self.subTest(path=path):
                r = self.dash.get("/api/agent/read_file", params={"path": path}, headers={"Origin": DASH_ORIGIN})
                self.assertEqual(r.status_code, 403)

    def test_27_dev_endpoints_fail_closed_by_default(self):
        from tools.developer_tools import APITesterTool, ProjectScaffolderTool
        self.login(self.dash)
        with patch.dict(os.environ, {"DOOM_DEV_ENDPOINTS_ENABLED": ""}), \
                patch.object(APITesterTool, "_execute_impl", side_effect=_boom), \
                patch.object(ProjectScaffolderTool, "_execute_impl", side_effect=_boom):
            for path, body in (("/api/dev/test_endpoint", {"url": "http://127.0.0.1:1", "method": "GET"}),
                               ("/api/dev/scaffold", {"project_name": "p", "template": "fastapi"}),
                               ("/api/dev/generate_types", {"schema_text": "{}"})):
                with self.subTest(path=path):
                    self.assertEqual(self.dash.post(path, json=body, headers=self.auth()).status_code, 403)


# --- legacy engine quarantine --------------------------------------------------------------------

QUARANTINED = ["computer_open_app", "computer_close_app", "computer_control_media", "computer_stream_youtube",
               "coding_write_script", "coding_run_python", "developer_scaffold_project", "filesystem_write_file",
               "system_take_screenshot", "system_lock_pc", "terminal_execute", "vision_scan_gesture",
               "vision_take_photo", "vision_analyze_screen", "mode_code", "mode_lockdown", "screen_analyze_and_explain"]


class TestLegacyQuarantine(unittest.TestCase):

    def setUp(self):
        from core.tool_registry import tool_registry
        self.registry = tool_registry

    def test_28_every_dangerous_legacy_tool_refuses_without_authorization(self):
        for name in QUARANTINED:
            tool = self.registry.get_tool(name)
            self.assertIsNotNone(tool, name)
            with self.subTest(tool=name), patch.object(type(tool), "_execute_impl", side_effect=_boom):
                res = tool.execute()
                self.assertFalse(res.success)
                self.assertEqual(res.error, "QUARANTINED")

    def test_29_open_application_pyautogui_and_webbrowser_blocked(self):
        with patch("subprocess.run", side_effect=_boom), patch("webbrowser.open", side_effect=_boom), \
                patch.dict(sys.modules, {"pyautogui": MagicMock(press=MagicMock(side_effect=_boom))}):
            self.assertEqual(self.registry.get_tool("computer_open_app").execute(app_name="notepad").error, "QUARANTINED")
            self.assertEqual(self.registry.get_tool("computer_control_media").execute(action="play").error, "QUARANTINED")
            self.assertEqual(self.registry.get_tool("computer_stream_youtube").execute(query="x").error, "QUARANTINED")

    def test_30_authorized_scope_allows_and_propagates_to_nested_tools(self):
        from core.v14.tool_quarantine import authorized_tool_scope
        from tools.base import ToolResult
        from tools.system_tools import TakeScreenshotTool
        with patch.object(TakeScreenshotTool, "_execute_impl", return_value=ToolResult(True, "shot.png")) as shot, \
                authorized_tool_scope("test:owner-request"):
            res = self.registry.get_tool("screen_analyze_and_explain").execute()
        self.assertTrue(res.success, res.output)
        shot.assert_called_once()

    def test_31_safe_tools_unaffected(self):
        self.assertNotIn("filesystem_read_file", QUARANTINED)
        res = self.registry.get_tool("system_get_status").execute()
        self.assertNotEqual(res.error, "QUARANTINED")

    def test_32_legacy_engine_default_cannot_reach_dangerous_tool(self):
        # The legacy bridge executes tools only through BaseTool.execute (static) -> quarantine choke point.
        src = (ROOT / "core" / "cognition" / "bridge.py").read_text(encoding="utf-8")
        self.assertIn("tool_obj.execute(", src)
        self.assertNotIn("_execute_impl(", src)
        with patch.dict(os.environ, {"PROACTIVE_V8_ENABLED": ""}), patch("subprocess.run", side_effect=_boom):
            self.assertEqual(self.registry.get_tool("terminal_execute").execute(command="echo hi").error, "QUARANTINED")


class TestModesRoute(Base):

    def test_33_mode_route_runs_only_for_authenticated_owner(self):
        from tools.base import ToolResult
        from tools.workstation_modes import LockdownTool
        with patch.object(LockdownTool, "_execute_impl", return_value=ToolResult(True, "locked")) as impl:
            self.assertEqual(self.dash.post("/api/modes/lockdown", headers=self.auth()).status_code, 401)
            impl.assert_not_called()
            self.login(self.dash)
            r = self.dash.post("/api/modes/lockdown", headers=self.auth())
        self.assertEqual(r.status_code, 200, r.text)
        impl.assert_called_once()


# --- legacy approval -----------------------------------------------------------------------------

class TestLegacyApproval(Base):

    def _waiting_task(self, requester_session=""):
        from core.task_engine import task_engine, TaskStatus
        task = MagicMock()
        task.task_id = "task_v141"
        task.status = TaskStatus.WAITING_FOR_APPROVAL
        task.pending_tool_call = {"timestamp": time.time(), "operation_token": "tok123",
                                  "requester_owner": OWNER, "requester_session": requester_session}
        return task_engine, task

    def test_34_token_is_mandatory_and_bound(self):
        engine, task = self._waiting_task()
        with patch.object(engine, "get_task_by_id", return_value=task), patch.object(engine, "_save_checkpoint"), \
                patch.object(engine, "_active_task", None):
            ok, msg = engine.approve_task_action("task_v141", operation_token=None, approver_owner=OWNER, approver_session="s")
            self.assertFalse(ok, msg)
            ok, _ = engine.approve_task_action("task_v141", operation_token="wrong", approver_owner=OWNER, approver_session="s")
            self.assertFalse(ok)
            ok, _ = engine.approve_task_action("task_v141", operation_token="tok123", approver_owner="intruder",
                                               approver_session="s")
            self.assertFalse(ok)

    def test_35_session_binding_staleness_and_duplicates(self):
        engine, task = self._waiting_task(requester_session="sess-A")
        with patch.object(engine, "get_task_by_id", return_value=task), patch.object(engine, "_save_checkpoint"), \
                patch.object(engine, "_active_task", None), patch("core.task_engine.state_machine"):
            ok, _ = engine.approve_task_action("task_v141", "tok123", approver_owner=OWNER, approver_session="sess-B")
            self.assertFalse(ok, "other session")
            task.pending_tool_call["timestamp"] = time.time() - 3600
            ok, _ = engine.approve_task_action("task_v141", "tok123", approver_owner=OWNER, approver_session="sess-A")
            self.assertFalse(ok, "stale")
            task.pending_tool_call["timestamp"] = time.time()
            ok, _ = engine.approve_task_action("task_v141", "tok123", approver_owner=OWNER, approver_session="sess-A")
            self.assertTrue(ok)
            ok, _ = engine.approve_task_action("task_v141", "tok123", approver_owner=OWNER, approver_session="sess-A")
            self.assertFalse(ok, "duplicate approval")

    def test_36_approval_route_requires_session(self):
        from core.task_engine import task_engine
        with patch.object(task_engine, "approve_task_action", side_effect=_boom):
            r = self.dash.post("/api/tasks/t1/approve", json={"operation_token": "x"}, headers=self.auth())
        self.assertEqual(r.status_code, 401)


# --- identity ------------------------------------------------------------------------------------

class TestIdentity(Base):

    def test_37_api_command_uses_session_identity_not_body_fields(self):
        self.login(self.dash)
        with patch.object(dash.doom_core, "process_request", return_value="ok") as core:
            self.dash.post("/api/command", json={"goal": "hi", "owner_id": "intruder", "session_id": "spoof"},
                           headers=self.auth())
        ident = core.call_args.kwargs.get("identity")
        self.assertIsNotNone(ident, "authenticated ASK identity propagated")
        self.assertEqual(ident.owner_id, OWNER)
        self.assertEqual(ident.session_id, self.row["session_id_hash"])

    def test_38_identity_less_voice_fails_safe(self):
        import core.commands as commands
        from core.tool_registry import tool_registry
        from core.v14 import local_identity
        # V14.2: "identity-less" = no trusted local enrollment. Pin that explicitly so the test
        # does not depend on whether this machine has a real DPAPI enrollment.
        def not_enrolled():
            raise local_identity.IdentityRefused("LOCAL_IDENTITY_NOT_ENROLLED")
        local_identity.use_local_identity_resolver_for_tests(
            local_identity.LocalIdentityResolver(enrollment_loader=not_enrolled))
        self.addCleanup(local_identity.use_local_identity_resolver_for_tests, None)
        spoken = []
        with patch.dict(os.environ, {"PROACTIVE_V8_ENABLED": "true", "DOOM_COGNITIVE_OS": ""}), \
                patch.object(commands, "speak", side_effect=lambda t, lang=None: spoken.append(t)), \
                patch.object(commands, "stop_speaking"), patch.object(tool_registry, "execute_tool", side_effect=_boom,
                                                                     create=True):
            out = commands.submit_user_input("open notepad", "en", source="voice")
        self.assertIn("IDENTITY_REQUIRED", out)
        self.assertEqual(len(spoken), 1)


# --- credentials / audit / bind ------------------------------------------------------------------

class TestCredentialsAuditBind(Base):

    def test_39_no_credential_default_in_database_module(self):
        tree = ast.parse((ROOT / "database" / "postgres_db.py").read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "getenv" and node.args
                    and isinstance(node.args[0], ast.Constant) and "PASS" in str(node.args[0].value).upper()):
                default = node.args[1] if len(node.args) > 1 else None
                self.assertTrue(default is None or (isinstance(default, ast.Constant) and default.value in ("", None)),
                                "no credential default")

    def test_40_missing_db_password_fails_closed(self):
        import database.postgres_db as pg
        env = {k: v for k, v in os.environ.items() if k != "DB_PASSWORD"}
        with patch.dict(os.environ, env, clear=True), patch.object(pg.PostgresManager, "_init_db", side_effect=_boom):
            mgr = pg.PostgresManager()
        self.assertFalse(mgr.is_connected())
        self.assertEqual(mgr.config_error, "DB_PASSWORD_NOT_CONFIGURED")

    def test_41_security_events_audited_without_secrets(self):
        from core.v14 import security_audit
        security_audit.clear_for_tests()
        self.login(self.dash)
        with patch.object(dash.doom_core, "process_request", side_effect=_boom):
            self.dash.post("/api/command", json={"goal": "x"}, headers=dict(self.auth(), **{"X-DOOM-CSRF": "wrong"}))
            self.dash.post("/api/agent/run_code_terminal", json={"command": "echo"}, headers=self.auth())
        events = security_audit.recent()
        self.assertTrue(any(e["decision"] == "DENY" and e["reason"] == "CSRF" for e in events), events)
        self.assertTrue(any(e["event"] == "AGENT_TERMINAL" and e["decision"] == "DENY" for e in events), events)
        blob = json.dumps(events)
        for secret in (RAW, CSRF, "wrong", "echo"):
            self.assertNotIn(secret, blob)

    def test_42_default_bind_is_loopback(self):
        from core.v14.http_boundary import bind_host
        with patch.dict(os.environ, {"X_HOST": ""}):
            self.assertEqual(bind_host("X_HOST"), "127.0.0.1")
        with patch.dict(os.environ, {"X_HOST": "0.0.0.0", "DOOM_ALLOW_NETWORK_BIND": ""}):
            self.assertEqual(bind_host("X_HOST"), "127.0.0.1")
        with patch.dict(os.environ, {"X_HOST": "0.0.0.0", "DOOM_ALLOW_NETWORK_BIND": "1"}):
            self.assertEqual(bind_host("X_HOST"), "0.0.0.0")
        for launcher in ("dashboard/run_dashboard.py", "ide/run_ide.py", "dashboard/server.py"):
            self.assertNotIn('"0.0.0.0"', (ROOT / launcher).read_text(encoding="utf-8-sig"), launcher)


# --- computer control (existing V8/V12.5 guarantees, re-verified) ------------------------------

class TestComputerControl(Base):

    def test_43_unauthenticated_computer_session_refused(self):
        self.assertEqual(self.dash.post("/api/proactive/computer/sessions", json={},
                                        headers={"Origin": DASH_ORIGIN}).status_code, 401)

    def test_44_stale_and_duplicate_computer_actions_refused(self):
        from core.v12.computer_interaction import (ComputerActionKind, ComputerIntent, ComputerInteractionController,
                                                   ComputerStatus, SimulatedUIBackend, UIRole)
        from core.v12.integrations.framework import IntegrationIdentity
        me = IntegrationIdentity("o", "s")
        ui = SimulatedUIBackend()
        pc = ComputerInteractionController(ui)
        try:
            intent = ComputerIntent("o", "s", ComputerActionKind.CLICK, "DOOM_TEST_BUTTON", UIRole.BUTTON,
                                    expect_label="Status", expect_value="CLICKED")
            plan, _ = pc.plan(intent)
            pending = pc.execute(plan, me)
            authorized, _ = pc.approvals.claim(pending.pending_id, me)
            self.assertTrue(pc.execute(plan, me, authorized).ok)
            self.assertEqual(pc.execute(plan, me, authorized).status, ComputerStatus.AUTHORIZATION_INVALID)
            plan2, _ = pc.plan(intent)
            pending2 = pc.execute(plan2, me)
            authorized2, _ = pc.approvals.claim(pending2.pending_id, me)
            ui.input_value = "changed after approval"
            self.assertEqual(pc.execute(plan2, me, authorized2).status, ComputerStatus.STALE_OBSERVATION)
            self.assertEqual(ui.clicks, 1, "exactly one real click overall")
        finally:
            pc.shutdown()


if __name__ == "__main__":
    unittest.main(verbosity=2)
