"""Isolated, authenticated dashboard persistence integration harness.

This deliberately starts only harness-owned dashboard processes on ephemeral
loopback ports.  It does not use the physical microphone, the owner's browser,
or production owner credentials.  The JSON result contains assertions only;
it never prints unlock secrets, cookies, CSRF values, owner IDs, or transcript
content.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from orchestration.reminders import delete_test_owner
from orchestration.owner_tasks import delete_test_owner as delete_test_tasks, owns as task_is_owned
from orchestration.owner_settings import delete_test_owner as delete_test_timezone_owner


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _request(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 60.0,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    payload = None
    sent_headers = dict(headers or {})
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        sent_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=payload, method=method, headers=sent_headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            return int(response.status), json.loads(raw or "{}"), dict(response.headers.items())
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw or "{}")
        except json.JSONDecodeError:
            parsed = {"raw": raw[:200]}
        return int(exc.code), parsed, dict(exc.headers.items())


def _wait_until_healthy(base_url: str, process: subprocess.Popen[bytes], timeout: float = 25.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            # /api/health is deliberately behind the general authenticated
            # dashboard boundary.  This tiny public route is the supported
            # readiness/status route and exposes no owner or transcript data.
            status, body, _ = _request(base_url + "/api/conversation/mode", timeout=2.0)
            if status == 200 and body.get("ok"):
                return True
        except (OSError, ValueError, urllib.error.URLError):
            pass
        time.sleep(0.15)
    return False


def _start_dashboard(port: int, owner_id: str, unlock_secret: str, *, pending_fixture: bool = False) -> subprocess.Popen[bytes]:
    origin = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment.update({
        "DOOM_OWNER_ID": owner_id,
        "DOOM_ASK_UNLOCK": unlock_secret,
        "DOOM_ASK_ALLOWED_ORIGINS": origin,
        "DOOM_DASHBOARD_PORT": str(port),
        "DOOM_DASHBOARD_TEST_MODE": "1",
        "DOOM_DASHBOARD_NO_BROWSER": "1",
        "DOOM_ASK_UNLOCK_PROMPTS_DISABLED": "1",
    })
    if pending_fixture:
        environment["DOOM_HARNESS_TEST_PENDING_APPROVAL"] = "1"
    # stdout/stderr intentionally stay private: server logs can contain normal
    # request text and are unnecessary for this assertion-only harness.
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "dashboard.server:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _stop_dashboard(process: subprocess.Popen[bytes] | None) -> bool:
    if process is None:
        return True
    if process.poll() is not None:
        return True
    process.terminate()
    try:
        process.wait(timeout=12)
        return True
    except subprocess.TimeoutExpired:
        # This is restricted to the Popen object created by this harness.
        process.kill()
        process.wait(timeout=8)
        return True


@dataclass(frozen=True)
class AuthenticatedClient:
    base_url: str
    origin: str
    cookie: str
    csrf: str

    @property
    def read_headers(self) -> dict[str, str]:
        return {"Origin": self.origin, "Cookie": self.cookie}

    @property
    def write_headers(self) -> dict[str, str]:
        # This is the existing ASK CSRF header, intentionally not a harness
        # bypass or a compatibility alias.
        return {"Origin": self.origin, "Cookie": self.cookie, "X-DOOM-CSRF": self.csrf}


def _authenticate(base_url: str, origin: str, unlock_secret: str) -> AuthenticatedClient | None:
    status, body, response_headers = _request(
        base_url + "/api/proactive/session",
        method="POST",
        body={"unlock_secret": unlock_secret},
        headers={"Origin": origin},
    )
    cookie_line = response_headers.get("set-cookie", "")
    cookie = cookie_line.split(";", 1)[0].strip()
    csrf = str(body.get("csrf") or "")
    if status != 200 or not body.get("ok") or not cookie or not csrf:
        return None
    return AuthenticatedClient(base_url, origin, cookie, csrf)


def _contains_marker(payload: dict[str, Any], marker: str) -> bool:
    return marker in json.dumps(payload, ensure_ascii=False)


def _run_reminder_journey() -> dict[str, Any]:
    """Small authenticated HTTP journey used to diagnose reminder stages alone."""
    started = time.monotonic()
    timings: dict[str, int] = {}
    progress = os.getenv("DOOM_HARNESS_PROGRESS") == "1"
    def stage(name: str) -> None:
        timings[name] = round((time.monotonic() - started) * 1000)
        if progress:
            print(json.dumps({"stage": name, "elapsed_ms": timings[name]}), flush=True)

    suffix = secrets.token_hex(10)
    owner_a, owner_b = "v1426_test_owner_" + suffix, "v1426_other_owner_" + suffix
    secret_a, secret_b = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    port_a, port_b = _free_port(), _free_port()
    a = b = None
    client_a = client_b = None
    reminder_one = reminder_two = ""
    result: dict[str, Any] = {key: False for key in (
        "started", "authentication", "public_isolation", "created", "due", "restart_persistence",
        "completed", "cancelled", "owner_isolation", "shutdown", "cleanup",
    )}
    result["stage_timings_ms"] = timings
    try:
        a = _start_dashboard(port_a, owner_a, secret_a)
        base_a = f"http://127.0.0.1:{port_a}"
        if not _wait_until_healthy(base_a, a): return result
        stage("server_a_started")
        result["started"] = True
        public_status, _, _ = _request(base_a + "/api/reminders", headers={"Origin": base_a}, timeout=8)
        result["public_isolation"] = public_status == 401
        client_a = _authenticate(base_a, base_a, secret_a)
        result["authentication"] = client_a is not None
        if client_a is None: return result
        stage("ask_authenticated")
        due_at = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        ids = []
        for label in ("complete", "cancel"):
            status, body, _ = _request(base_a + "/api/reminders", method="POST", headers=client_a.write_headers,
                                       body={"title": "Generated " + label + " reminder", "due_at": due_at, "timezone": "UTC"}, timeout=8)
            if status == 200 and body.get("ok"):
                ids.append(str((body.get("reminder") or {}).get("reminder_id") or ""))
        reminder_one, reminder_two = (ids + ["", ""])[:2]
        result["created"] = bool(reminder_one and reminder_two)
        status, listed, _ = _request(base_a + "/api/reminders?limit=10", headers=client_a.read_headers, timeout=8)
        due_ids = {str(row.get("reminder_id")) for row in listed.get("reminders", []) if row.get("status") == "DUE"}
        result["due"] = status == 200 and {reminder_one, reminder_two}.issubset(due_ids)
        stage("created_and_due")
        _stop_dashboard(a); a = None
        stage("server_a_stopped_for_restart")
        a = _start_dashboard(port_a, owner_a, secret_a)
        if not _wait_until_healthy(base_a, a): return result
        client_a = _authenticate(base_a, base_a, secret_a)
        if client_a is None: return result
        status, after_restart, _ = _request(base_a + "/api/reminders?limit=10", headers=client_a.read_headers, timeout=8)
        result["restart_persistence"] = status == 200 and {reminder_one, reminder_two}.issubset({str(row.get("reminder_id")) for row in after_restart.get("reminders", [])})
        stage("restart_verified")
        complete_status, complete_body, _ = _request(base_a + "/api/reminders/" + urllib.parse.quote(reminder_one) + "/complete", method="POST", body={}, headers=client_a.write_headers, timeout=8)
        cancel_status, cancel_body, _ = _request(base_a + "/api/reminders/" + urllib.parse.quote(reminder_two) + "/cancel", method="POST", body={}, headers=client_a.write_headers, timeout=8)
        result["completed"] = complete_status == 200 and bool(complete_body.get("ok"))
        result["cancelled"] = cancel_status == 200 and bool(cancel_body.get("ok"))
        _stop_dashboard(a); a = None
        b = _start_dashboard(port_b, owner_b, secret_b)
        base_b = f"http://127.0.0.1:{port_b}"
        if _wait_until_healthy(base_b, b):
            client_b = _authenticate(base_b, base_b, secret_b)
            if client_b:
                status, rows, _ = _request(base_b + "/api/reminders?limit=10", headers=client_b.read_headers, timeout=8)
                cross_status, _, _ = _request(base_b + "/api/reminders/" + urllib.parse.quote(reminder_one) + "/complete", method="POST", body={}, headers=client_b.write_headers, timeout=8)
                result["owner_isolation"] = status == 200 and not rows.get("reminders") and cross_status == 404
        stage("owner_isolation_verified")
        return result
    finally:
        for proc, client in ((a, client_a), (b, client_b)):
            if proc is not None and client is not None and proc.poll() is None:
                try: _request(client.base_url + "/api/proactive/session/logout", method="POST", body={}, headers=client.write_headers, timeout=5)
                except Exception: pass
        stopped = _stop_dashboard(a) and _stop_dashboard(b)
        result["shutdown"] = bool(stopped)
        try:
            delete_test_owner(owner_a); delete_test_owner(owner_b)
            result["cleanup"] = True
        except Exception as exc:
            result["cleanup"] = False
            result["cleanup_error_type"] = type(exc).__name__
        stage("cleanup_complete")


def _run_task_journey() -> dict[str, Any]:
    """Exercise owner-bound tasks using only harness-owned loopback servers.

    ``None`` means a case was not reached; it is deliberately distinct from a
    completed assertion that evaluated to ``False``.
    """
    keys = (
        "started", "owner_a_authenticated", "owner_b_authenticated", "created",
        "listed", "retrieved", "natural_task_list", "natural_task_status", "natural_task_created", "natural_task_duplicate_denied", "natural_task_cancelled", "cross_owner_direct_id_denied", "csrf_denied",
        "origin_denied", "public_denied", "legacy_routes_quarantined",
        "checkpoint_restore_denied_without_checkpoint", "cancelled",
        "durable_registry_after_restart", "checkpoint_task_recovered_after_restart", "private_list_recovered_after_restart",
        "pending_approval_fixture", "approval", "rejection", "shutdown", "cleanup",
    )
    result: dict[str, Any] = {key: None for key in keys}
    result["not_tested"] = []
    progress = os.getenv("DOOM_HARNESS_PROGRESS") == "1"
    stages: list[str] = []
    def stage(name: str) -> None:
        stages.append(name)
        if progress:
            print(json.dumps({"scope": "tasks", "stage": name}), flush=True)
    result["stages"] = stages
    suffix = secrets.token_hex(8)
    owner_a, owner_b = "v1431_task_test_" + suffix, "v1431_task_test_" + suffix + "b"
    secret_a, secret_b = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    port_a, port_b = _free_port(), _free_port()
    proc_a = proc_b = None
    client_a = client_b = None
    task_id = ""
    try:
        proc_a = _start_dashboard(port_a, owner_a, secret_a, pending_fixture=True)
        stage("server_a_started")
        base_a = f"http://127.0.0.1:{port_a}"
        if not _wait_until_healthy(base_a, proc_a):
            return result
        result["started"] = True
        client_a = _authenticate(base_a, base_a, secret_a)
        stage("owner_a_authenticated")
        result["owner_a_authenticated"] = client_a is not None
        if client_a is None:
            return result
        status, body, _ = _request(base_a + "/api/private/tasks", method="POST", body={"goal": "Generated isolated task"}, headers=client_a.write_headers, timeout=8)
        task_id = str(body.get("task_id") or "")
        result["created"] = status == 200 and bool(task_id)
        stage("task_created")
        if not result["created"]:
            return result
        status, body, _ = _request(base_a + "/api/private/tasks", headers=client_a.read_headers, timeout=8)
        result["listed"] = status == 200 and task_id in json.dumps(body)
        status, _, _ = _request(base_a + "/api/private/tasks/" + urllib.parse.quote(task_id), headers=client_a.read_headers, timeout=8)
        result["retrieved"] = status == 200
        status, body, _ = _request(base_a + "/api/conversation/private", method="POST", body={"goal": "show my tasks"}, headers=client_a.write_headers, timeout=8)
        result["natural_task_list"] = status == 200 and body.get("status") == "TASK_LIST" and task_id in str(body.get("response") or "")
        status, body, _ = _request(base_a + "/api/conversation/private", method="POST", body={"goal": f"What is the status of task {task_id}?"}, headers=client_a.write_headers, timeout=8)
        result["natural_task_status"] = status == 200 and body.get("status") == "TASK_STATUS" and task_id in str(body.get("response") or "")
        status, body, _ = _request(base_a + "/api/conversation/private", method="POST", body={"goal": "Create a task to review isolated task integration"}, headers=client_a.write_headers, timeout=8)
        natural_task_id = str(body.get("task_id") or "")
        result["natural_task_created"] = status == 200 and body.get("status") == "TASK_CREATED" and bool(natural_task_id)
        status, body, _ = _request(base_a + "/api/conversation/private", method="POST", body={"goal": "Create a task to review isolated task integration"}, headers=client_a.write_headers, timeout=8)
        result["natural_task_duplicate_denied"] = status == 200 and body.get("status") == "TASK_DUPLICATE"
        if natural_task_id:
            status, body, _ = _request(base_a + "/api/conversation/private", method="POST", body={"goal": f"Cancel my task {natural_task_id}"}, headers=client_a.write_headers, timeout=8)
            result["natural_task_cancelled"] = status == 200 and body.get("status") == "TASK_CANCELLED"
        status, _, _ = _request(base_a + "/api/private/tasks/" + urllib.parse.quote(task_id) + "/cancel", method="POST", body={}, headers={"Origin": base_a, "Cookie": client_a.cookie}, timeout=8)
        result["csrf_denied"] = status in (401, 403)
        invalid_origin_headers = dict(client_a.write_headers)
        invalid_origin_headers["Origin"] = "http://invalid-origin.test"
        status, _, _ = _request(base_a + "/api/private/tasks/" + urllib.parse.quote(task_id) + "/cancel", method="POST", body={}, headers=invalid_origin_headers, timeout=8)
        result["origin_denied"] = status in (401, 403)
        status, _, _ = _request(base_a + "/api/private/tasks", headers={"Origin": base_a}, timeout=8)
        result["public_denied"] = status == 401
        legacy_cases = (
            ("GET", "/api/tasks"), ("GET", "/api/tasks/resumable"),
            ("GET", f"/api/tasks/{urllib.parse.quote(task_id)}"),
            ("GET", f"/api/tasks/{urllib.parse.quote(task_id)}/pending_approval"),
            ("POST", f"/api/tasks/{urllib.parse.quote(task_id)}/resume"),
            ("POST", f"/api/tasks/{urllib.parse.quote(task_id)}/approve"),
            ("POST", f"/api/tasks/{urllib.parse.quote(task_id)}/approve_pending"),
            ("POST", f"/api/tasks/{urllib.parse.quote(task_id)}/cancel"),
        )
        result["legacy_routes_quarantined"] = all(
            _request(base_a + path, method=method, body={} if method == "POST" else None, headers=client_a.write_headers if method == "POST" else client_a.read_headers, timeout=8)[0] == 410
            for method, path in legacy_cases
        )
        status, _, _ = _request(base_a + "/api/private/tasks/" + urllib.parse.quote(task_id) + "/resume", method="POST", body={}, headers=client_a.write_headers, timeout=8)
        result["checkpoint_restore_denied_without_checkpoint"] = status in (404, 409)
        status, body, _ = _request(base_a + "/api/private/test-fixtures/pending-approval", method="POST", body={}, headers=client_a.write_headers, timeout=8)
        approval_task_id = str(body.get("task_id") or "")
        result["pending_approval_fixture"] = status == 200 and bool(approval_task_id) and body.get("status") == "WAITING_FOR_APPROVAL"
        if result["pending_approval_fixture"]:
            status, body, _ = _request(base_a + "/api/private/tasks/" + urllib.parse.quote(approval_task_id) + "/approve", method="POST", body={}, headers=client_a.write_headers, timeout=8)
            result["approval"] = status == 200 and bool(body.get("ok")) and body.get("status") == "APPROVED"
        status, body, _ = _request(base_a + "/api/private/test-fixtures/pending-approval", method="POST", body={}, headers=client_a.write_headers, timeout=8)
        rejection_task_id = str(body.get("task_id") or "")
        if status == 200 and rejection_task_id:
            status, body, _ = _request(base_a + "/api/private/tasks/" + urllib.parse.quote(rejection_task_id) + "/reject", method="POST", body={}, headers=client_a.write_headers, timeout=8)
            result["rejection"] = status == 200 and bool(body.get("ok")) and body.get("status") == "CANCELLED"
        proc_b = _start_dashboard(port_b, owner_b, secret_b)
        stage("server_b_started")
        base_b = f"http://127.0.0.1:{port_b}"
        if _wait_until_healthy(base_b, proc_b):
            client_b = _authenticate(base_b, base_b, secret_b)
            result["owner_b_authenticated"] = client_b is not None
            if client_b is not None:
                paths = ("", "/cancel", "/resume", "/approve", "/reject")
                statuses = []
                for suffix_path in paths:
                    url = base_b + "/api/private/tasks/" + urllib.parse.quote(task_id) + suffix_path
                    method = "GET" if not suffix_path else "POST"
                    status, _, _ = _request(url, method=method, body={} if method == "POST" else None, headers=client_b.write_headers if method == "POST" else client_b.read_headers, timeout=8)
                    statuses.append(status)
                result["cross_owner_direct_id_denied"] = all(status == 404 for status in statuses)
        _stop_dashboard(proc_a)
        stage("server_a_stopped_for_restart")
        proc_a = _start_dashboard(port_a, owner_a, secret_a)
        stage("server_a_restarted")
        if _wait_until_healthy(base_a, proc_a):
            stage("server_a_restart_healthy")
            client_a = _authenticate(base_a, base_a, secret_a)
            stage("owner_a_reauthenticated")
            result["durable_registry_after_restart"] = bool(client_a and task_is_owned(owner_a, task_id))
            stage("registry_checked_after_restart")
            if client_a is not None:
                # Registry ownership is PostgreSQL-backed.  The task object
                # itself is not in the new engine's history, but cancellation
                # wrote an existing TaskEngine checkpoint, so lookup may
                # legitimately recover it from that checkpoint.
                status, _, _ = _request(base_a + "/api/private/tasks/" + urllib.parse.quote(task_id), headers=client_a.read_headers, timeout=8)
                result["checkpoint_task_recovered_after_restart"] = status == 200
                stage("task_retrieved_after_restart")
                status, body, _ = _request(base_a + "/api/private/tasks", headers=client_a.read_headers, timeout=8)
                result["private_list_recovered_after_restart"] = status == 200 and task_id in json.dumps(body)
                stage("task_listed_after_restart")
                status, body, _ = _request(base_a + "/api/private/tasks/" + urllib.parse.quote(task_id) + "/cancel", method="POST", body={}, headers=client_a.write_headers, timeout=8)
                result["cancelled"] = status == 200 and bool(body.get("ok"))
                stage("restart_checks_complete")
        return result
    finally:
        result["subprocess_exit_codes"] = {
            "owner_a": None if proc_a is None else proc_a.poll(),
            "owner_b": None if proc_b is None else proc_b.poll(),
        }
        result["shutdown"] = _stop_dashboard(proc_a) and _stop_dashboard(proc_b)
        try:
            delete_test_tasks(owner_a)
            delete_test_tasks(owner_b)
            result["cleanup"] = True
        except Exception as exc:
            result["cleanup"] = False
            result["cleanup_error_type"] = type(exc).__name__


def _run_timezone_journey() -> dict[str, Any]:
    """Bounded authenticated timezone API test with generated owners only."""
    keys = ("started", "authenticated", "saved", "csrf_denied", "origin_denied",
            "natural_reminder_created", "natural_reminder_duplicate_denied", "natural_reminder_completed", "natural_reminder_cancelled",
            "natural_reminder_iso_date_created",
            "cross_owner_isolation", "cross_owner_action_denied", "public_mutation_denied",
            "restart_persistence", "shutdown", "cleanup")
    result: dict[str, Any] = {key: None for key in keys}
    started_at = time.monotonic()
    progress = os.getenv("DOOM_HARNESS_PROGRESS") == "1"
    stages: list[str] = []

    def stage(name: str) -> None:
        """Emit redacted progress for bounded, isolated harness diagnosis."""
        stages.append(name)
        if progress:
            print(json.dumps({
                "stage": name,
                "elapsed_ms": round((time.monotonic() - started_at) * 1000),
            }), flush=True)

    result["stages"] = stages
    suffix = secrets.token_hex(8)
    owner_a, owner_b = "v1431_test_owner_" + suffix, "v1431_test_owner_" + suffix + "b"
    secret_a, secret_b = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    port_a, port_b = _free_port(), _free_port()
    proc_a = proc_b = None
    try:
        proc_a = _start_dashboard(port_a, owner_a, secret_a)
        base_a = f"http://127.0.0.1:{port_a}"
        stage("server_a_started")
        if not _wait_until_healthy(base_a, proc_a): return result
        result["started"] = True
        stage("server_a_healthy")
        client_a = _authenticate(base_a, base_a, secret_a)
        result["authenticated"] = client_a is not None
        if client_a is None: return result
        stage("owner_a_authenticated")
        status, body, _ = _request(base_a + "/api/owner/timezone", method="POST", body={"timezone":"Asia/Kolkata"}, headers=client_a.write_headers, timeout=8)
        result["saved"] = status == 200 and body.get("ok") is True
        stage("timezone_saved")
        status, body, _ = _request(base_a + "/api/conversation/private", method="POST", body={"goal":"Remind me tomorrow at 9 AM to review integration code"}, headers=client_a.write_headers, timeout=8)
        first_reminder_id = str(body.get("reminder_id") or "")
        result["natural_reminder_created"] = status == 200 and body.get("status") == "REMINDER_SCHEDULED" and bool(first_reminder_id)
        stage("natural_reminder_created")
        status, body, _ = _request(base_a + "/api/conversation/private", method="POST", body={"goal":"Remind me tomorrow at 9 AM to review integration code"}, headers=client_a.write_headers, timeout=8)
        result["natural_reminder_duplicate_denied"] = status == 200 and body.get("status") == "REMINDER_CLARIFICATION" and "already exists" in str(body.get("response") or "")
        stage("natural_reminder_duplicate_checked")
        if first_reminder_id:
            status, body, _ = _request(base_a + "/api/conversation/private", method="POST", body={"goal": f"Complete my reminder {first_reminder_id}"}, headers=client_a.write_headers, timeout=8)
            result["natural_reminder_completed"] = status == 200 and body.get("status") == "REMINDER_COMPLETED"
        stage("natural_reminder_completed")
        status, body, _ = _request(base_a + "/api/conversation/private", method="POST", body={"goal":"Remind me tomorrow at 10 AM to cancel integration code review"}, headers=client_a.write_headers, timeout=8)
        second_reminder_id = str(body.get("reminder_id") or "")
        if second_reminder_id:
            status, body, _ = _request(base_a + "/api/conversation/private", method="POST", body={"goal": f"Cancel my reminder {second_reminder_id}"}, headers=client_a.write_headers, timeout=8)
            result["natural_reminder_cancelled"] = status == 200 and body.get("status") == "REMINDER_CANCELLED"
        stage("natural_reminder_cancelled")
        # A future explicit ISO date is deterministic and still uses Owner A's
        # saved timezone; it never uses the test host/browser timezone.
        future_date = (datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(days=2)).date().isoformat()
        status, body, _ = _request(
            base_a + "/api/conversation/private", method="POST",
            body={"goal": f"Remind me on {future_date} at 11 AM to verify explicit date scheduling"},
            headers=client_a.write_headers, timeout=8,
        )
        result["natural_reminder_iso_date_created"] = (
            status == 200 and body.get("status") == "REMINDER_SCHEDULED"
        )
        stage("natural_reminder_iso_date_created")
        status, _, _ = _request(base_a + "/api/owner/timezone", method="POST", body={"timezone":"UTC"}, headers={"Origin":base_a,"Cookie":client_a.cookie}, timeout=8)
        result["csrf_denied"] = status in (401,403)
        stage("csrf_checked")
        bad_headers = dict(client_a.write_headers); bad_headers["Origin"] = "http://invalid-origin.test"
        status, _, _ = _request(base_a + "/api/owner/timezone", method="POST", body={"timezone":"UTC"}, headers=bad_headers, timeout=8)
        result["origin_denied"] = status in (401,403)
        stage("origin_checked")
        proc_b = _start_dashboard(port_b, owner_b, secret_b)
        base_b = f"http://127.0.0.1:{port_b}"
        stage("server_b_started")
        if _wait_until_healthy(base_b, proc_b):
            client_b = _authenticate(base_b, base_b, secret_b)
            if client_b is not None:
                status, body, _ = _request(base_b + "/api/owner/timezone", headers=client_b.read_headers, timeout=8)
                result["cross_owner_isolation"] = status == 200 and body.get("timezone") == ""
                if first_reminder_id:
                    status, body, _ = _request(
                        base_b + "/api/conversation/private", method="POST",
                        body={"goal": f"Complete my reminder {first_reminder_id}"},
                        headers=client_b.write_headers, timeout=8,
                    )
                    result["cross_owner_action_denied"] = (
                        status == 200 and body.get("status") == "REMINDER_NOT_CHANGED"
                    )
        stage("cross_owner_checked")
        if second_reminder_id:
            status, _body, _ = _request(
                base_a + "/api/reminders/" + urllib.parse.quote(second_reminder_id) + "/cancel",
                method="POST", body={}, headers={"Origin": base_a}, timeout=8,
            )
            endpoint_denied = status == 401
            status, body, _ = _request(
                base_a + "/api/converse", method="POST",
                body={"goal": "Open Notepad", "conversation_id": "public_reminder_test_" + suffix},
                headers={"Origin": base_a}, timeout=8,
            )
            # Public conversation is deliberately tool-free: this established
            # action-shaped request is rejected by request triage without an
            # inference turn.  The direct reminder endpoint must also reject
            # an anonymous mutation attempt.
            result["public_mutation_denied"] = (
                endpoint_denied and status == 200 and body.get("kind") == "UNSUPPORTED"
            )
        stage("public_mutation_checked")
        _stop_dashboard(proc_a)
        proc_a = _start_dashboard(port_a, owner_a, secret_a)
        stage("server_a_restarted")
        if _wait_until_healthy(base_a, proc_a):
            client_a = _authenticate(base_a, base_a, secret_a)
            if client_a is not None:
                status, body, _ = _request(base_a + "/api/owner/timezone", headers=client_a.read_headers, timeout=8)
                result["restart_persistence"] = status == 200 and body.get("timezone") == "Asia/Kolkata"
        stage("restart_checked")
        return result
    finally:
        result["subprocess_exit_codes"] = {
            "owner_a": None if proc_a is None else proc_a.poll(),
            "owner_b": None if proc_b is None else proc_b.poll(),
        }
        result["shutdown"] = _stop_dashboard(proc_a) and _stop_dashboard(proc_b)
        try:
            delete_test_timezone_owner(owner_a); delete_test_timezone_owner(owner_b)
            delete_test_owner(owner_a); delete_test_owner(owner_b)
            result["cleanup"] = True
        except Exception as exc:
            result["cleanup"] = False; result["cleanup_error_type"] = type(exc).__name__
        stage("cleanup_complete")


def run() -> dict[str, Any]:
    """Run real ASK/authenticated persistence checks, returning redacted evidence."""
    if os.getenv("DOOM_HARNESS_SCOPE") == "reminders":
        return _run_reminder_journey()
    if os.getenv("DOOM_HARNESS_SCOPE") == "tasks":
        return _run_task_journey()
    if os.getenv("DOOM_HARNESS_SCOPE") == "timezone":
        return _run_timezone_journey()
    suffix = secrets.token_hex(12)
    owner_a = "v1426_test_owner_" + suffix
    owner_b = "v1426_other_owner_" + suffix
    # Generated locally per invocation. Never emit either secret.
    unlock_a = secrets.token_urlsafe(32)
    unlock_b = secrets.token_urlsafe(32)
    marker = "v1424marker" + suffix
    thread = "integration_" + suffix
    port_a, port_b = _free_port(), _free_port()
    process_a: subprocess.Popen[bytes] | None = None
    process_b: subprocess.Popen[bytes] | None = None
    client_a: AuthenticatedClient | None = None
    client_b: AuthenticatedClient | None = None
    fact_key = ""
    preference_key = ""
    results: dict[str, Any] = {
        "started": False,
        "isolated_owner_namespace": owner_a != owner_b and owner_a.startswith("v1426_test_owner_"),
        "authentication": False,
        "private_mode": False,
        "transcript_committed": False,
        "history_retrieval": False,
        "search": False,
        "restart_persistence": False,
        "public_private_isolation": False,
        "cross_owner_isolation": False,
        "selective_thread_deletion": False,
        "saved_fact_committed": False,
        "saved_fact_listed": False,
        "saved_fact_search": False,
        "saved_fact_conversation_retrieval": False,
        "saved_fact_restart_persistence": False,
        "saved_fact_cross_owner_isolation": False,
        "saved_fact_selective_forget": False,
        "preference_committed": False,
        "preference_retrieval": False,
        "preference_restart_persistence": False,
        "preference_cross_owner_isolation": False,
        "preference_selective_forget": False,
        "public_preference_isolation": False,
        "reminder_committed": False,
        "reminder_due": False,
        "reminder_restart_persistence": False,
        "reminder_cross_owner_isolation": False,
        "reminder_cancelled": False,
        "cleanup_confirmed": False,
        "dashboard_shutdown": False,
    }
    try:
        process_a = _start_dashboard(port_a, owner_a, unlock_a)
        base_a = f"http://127.0.0.1:{port_a}"
        origin_a = base_a
        if not _wait_until_healthy(base_a, process_a):
            return results
        results["started"] = True
        client_a = _authenticate(base_a, origin_a, unlock_a)
        results["authentication"] = client_a is not None
        if client_a is None:
            return results

        mode_status, mode, _ = _request(base_a + "/api/conversation/mode", headers=client_a.read_headers)
        results["private_mode"] = mode_status == 200 and mode.get("mode") == "private" and bool(mode.get("private_available"))

        # Explicit facts use their own authenticated, CSRF-protected endpoint;
        # this is intentionally not a side effect of the transcript request.
        save_status, saved_fact, _ = _request(
            base_a + "/api/conversation/memories/save", method="POST",
            body={"content": f"my favorite color is {marker}"}, headers=client_a.write_headers,
        )
        results["saved_fact_committed"] = save_status == 200 and bool(saved_fact.get("ok")) and saved_fact.get("status") in {"SAVED", "UPDATED"}
        if not results["saved_fact_committed"]:
            return results
        facts_status, facts, _ = _request(base_a + "/api/conversation/memories?limit=10", headers=client_a.read_headers)
        matching_facts = [row for row in facts.get("memories", []) if marker in str(row.get("content") or "")]
        fact_key = str(matching_facts[0].get("fact_key") or "") if matching_facts else ""
        results["saved_fact_listed"] = facts_status == 200 and bool(fact_key)
        fact_search_url = base_a + "/api/conversation/memories?" + urllib.parse.urlencode({"query": marker, "limit": 10})
        fact_search_status, fact_search, _ = _request(fact_search_url, headers=client_a.read_headers)
        results["saved_fact_search"] = fact_search_status == 200 and _contains_marker(fact_search, marker)
        recall_status, recalled, _ = _request(
            base_a + "/api/conversation/private", method="POST",
            body={"goal": "What is my favorite color?", "thread_id": thread, "language": "en"}, headers=client_a.write_headers,
        )
        results["saved_fact_conversation_retrieval"] = recall_status == 200 and _contains_marker(recalled, marker)

        pref_save_status, pref_saved, _ = _request(
            base_a + "/api/conversation/memories/save", method="POST",
            body={"content": "my preferred reply language is Marathi"}, headers=client_a.write_headers,
        )
        results["preference_committed"] = pref_save_status == 200 and bool(pref_saved.get("ok"))
        pref_rows_status, pref_rows, _ = _request(base_a + "/api/conversation/memories?limit=10", headers=client_a.read_headers)
        preference_rows = [row for row in pref_rows.get("memories", []) if "preferred reply language" in str(row.get("content") or "").lower()]
        preference_key = str(preference_rows[0].get("fact_key") or "") if preference_rows else ""
        pref_status, prefs, _ = _request(base_a + "/api/conversation/preferences", headers=client_a.read_headers)
        results["preference_retrieval"] = pref_rows_status == 200 and pref_status == 200 and bool(preference_key) and prefs.get("preferences", {}).get("reply_language") == "mr"
        public_pref_status, _public_prefs, _ = _request(base_a + "/api/conversation/preferences", headers={"Origin": origin_a})
        results["public_preference_isolation"] = public_pref_status == 401

        reminder_due = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        reminder_status, reminder, _ = _request(
            base_a + "/api/reminders", method="POST",
            body={"title": "Generated integration reminder", "due_at": reminder_due, "timezone": "UTC"}, headers=client_a.write_headers,
        )
        reminder_id = str((reminder.get("reminder") or {}).get("reminder_id") or "")
        results["reminder_committed"] = reminder_status == 200 and bool(reminder.get("ok")) and bool(reminder_id)
        listed_status, listed_reminders, _ = _request(base_a + "/api/reminders?limit=10", headers=client_a.read_headers)
        results["reminder_due"] = listed_status == 200 and any(row.get("reminder_id") == reminder_id and row.get("status") == "DUE" for row in listed_reminders.get("reminders", []))

        submit_status, submitted, _ = _request(
            base_a + "/api/conversation/private",
            method="POST",
            # This is a verified-memory reply, so the integration harness does
            # not need to spend an unbounded local-model turn merely to test
            # database persistence.
            body={"goal": "What is my favorite color?", "thread_id": thread, "language": "en"},
            headers=client_a.write_headers,
        )
        results["transcript_committed"] = submit_status == 200 and bool(submitted.get("transcript_persisted"))
        if not results["transcript_committed"]:
            return results

        history_url = base_a + "/api/conversation/history?" + urllib.parse.urlencode({"thread_id": thread, "limit": 10})
        history_status, history, _ = _request(history_url, headers=client_a.read_headers)
        results["history_retrieval"] = history_status == 200 and _contains_marker(history, marker)

        search_url = base_a + "/api/conversation/history/search?" + urllib.parse.urlencode({"thread_id": thread, "query": marker, "limit": 10})
        search_status, search, _ = _request(search_url, headers=client_a.read_headers)
        results["search"] = search_status == 200 and _contains_marker(search, marker)

        # Public conversation gets a separate browser-scoped temporary context.
        # Use an action-shaped prompt so triage refuses deterministically rather
        # than allocating a local-model inference slot for this isolation test.
        public_status, public_reply, _ = _request(
            base_a + "/api/converse", method="POST",
            body={"goal": "Open my previous private test phrase.", "conversation_id": "public_" + suffix},
            headers={"Origin": origin_a},
        )
        results["public_private_isolation"] = public_status == 200 and not _contains_marker(public_reply, marker)

        # Restart precisely the harness-owned process, retaining the same owner
        # config and database.  A fresh real ASK session is required afterwards.
        if not _stop_dashboard(process_a):
            return results
        process_a = _start_dashboard(port_a, owner_a, unlock_a)
        if not _wait_until_healthy(base_a, process_a):
            return results
        client_a = _authenticate(base_a, origin_a, unlock_a)
        if client_a is None:
            return results
        restart_status, restart_history, _ = _request(history_url, headers=client_a.read_headers)
        results["restart_persistence"] = restart_status == 200 and _contains_marker(restart_history, marker)
        restart_facts_status, restart_facts, _ = _request(base_a + "/api/conversation/memories?limit=10", headers=client_a.read_headers)
        results["saved_fact_restart_persistence"] = restart_facts_status == 200 and _contains_marker(restart_facts, marker)
        restart_pref_status, restart_prefs, _ = _request(base_a + "/api/conversation/preferences", headers=client_a.read_headers)
        results["preference_restart_persistence"] = restart_pref_status == 200 and restart_prefs.get("preferences", {}).get("reply_language") == "mr"
        restart_reminder_status, restart_reminders, _ = _request(base_a + "/api/reminders?limit=10", headers=client_a.read_headers)
        results["reminder_restart_persistence"] = restart_reminder_status == 200 and any(row.get("reminder_id") == reminder_id and row.get("status") == "DUE" for row in restart_reminders.get("reminders", []))

        # A separately authenticated, separately configured owner process must
        # see no transcript in the same database, even when it knows thread ID.
        process_b = _start_dashboard(port_b, owner_b, unlock_b)
        base_b = f"http://127.0.0.1:{port_b}"
        origin_b = base_b
        if _wait_until_healthy(base_b, process_b):
            client_b = _authenticate(base_b, origin_b, unlock_b)
            if client_b is not None:
                other_url = base_b + "/api/conversation/history?" + urllib.parse.urlencode({"thread_id": thread, "limit": 10})
                other_status, other_history, _ = _request(other_url, headers=client_b.read_headers)
                results["cross_owner_isolation"] = other_status == 200 and not _contains_marker(other_history, marker) and not other_history.get("exchanges")
                other_facts_status, other_facts, _ = _request(base_b + "/api/conversation/memories?limit=10", headers=client_b.read_headers)
                results["saved_fact_cross_owner_isolation"] = other_facts_status == 200 and not _contains_marker(other_facts, marker) and not other_facts.get("memories")
                other_pref_status, other_prefs, _ = _request(base_b + "/api/conversation/preferences", headers=client_b.read_headers)
                results["preference_cross_owner_isolation"] = other_pref_status == 200 and not other_prefs.get("preferences")
                other_reminder_status, other_reminders, _ = _request(base_b + "/api/reminders?limit=10", headers=client_b.read_headers)
                results["reminder_cross_owner_isolation"] = other_reminder_status == 200 and not other_reminders.get("reminders")

        delete_status, deleted, _ = _request(
            base_a + "/api/conversation/history/delete",
            method="POST", body={"thread_id": thread}, headers=client_a.write_headers,
        )
        verify_status, after_delete, _ = _request(history_url, headers=client_a.read_headers)
        results["selective_thread_deletion"] = (
            delete_status == 200 and int(deleted.get("deleted_turns") or 0) > 0
            and verify_status == 200 and not _contains_marker(after_delete, marker)
            and not after_delete.get("exchanges")
        )
        forget_status, forgotten, _ = _request(
            base_a + "/api/conversation/memories/forget", method="POST",
            body={"fact_key": fact_key}, headers=client_a.write_headers,
        )
        verify_facts_status, after_forget, _ = _request(base_a + "/api/conversation/memories?limit=10", headers=client_a.read_headers)
        results["saved_fact_selective_forget"] = (
            bool(fact_key) and forget_status == 200 and bool(forgotten.get("ok"))
            and verify_facts_status == 200 and not _contains_marker(after_forget, marker)
        )
        pref_forget_status, pref_forgotten, _ = _request(
            base_a + "/api/conversation/memories/forget", method="POST",
            body={"fact_key": preference_key}, headers=client_a.write_headers,
        )
        no_pref_status, no_prefs, _ = _request(base_a + "/api/conversation/preferences", headers=client_a.read_headers)
        results["preference_selective_forget"] = (
            bool(preference_key) and pref_forget_status == 200 and bool(pref_forgotten.get("ok"))
            and no_pref_status == 200 and "reply_language" not in no_prefs.get("preferences", {})
        )
        reminder_cancel_status, reminder_cancelled, _ = _request(
            base_a + "/api/reminders/" + urllib.parse.quote(reminder_id) + "/cancel", method="POST", body={}, headers=client_a.write_headers,
        )
        after_cancel_status, after_cancel, _ = _request(base_a + "/api/reminders?limit=10", headers=client_a.read_headers)
        results["reminder_cancelled"] = (reminder_cancel_status == 200 and bool(reminder_cancelled.get("ok")) and after_cancel_status == 200
                                         and any(row.get("reminder_id") == reminder_id and row.get("status") == "CANCELLED" for row in after_cancel.get("reminders", [])))
        results["cleanup_confirmed"] = (results["selective_thread_deletion"] and results["saved_fact_selective_forget"]
                                        and results["preference_selective_forget"] and results["reminder_cancelled"])
        return results
    finally:
        # Belt-and-suspenders cleanup remains owner/thread narrowed.  It can
        # never issue a global delete phrase or target a non-generated thread.
        if client_a is not None and process_a is not None and process_a.poll() is None:
            try:
                _request(
                    client_a.base_url + "/api/conversation/history/delete",
                    method="POST", body={"thread_id": thread}, headers=client_a.write_headers, timeout=8.0,
                )
                if fact_key:
                    _request(
                        client_a.base_url + "/api/conversation/memories/forget",
                        method="POST", body={"fact_key": fact_key}, headers=client_a.write_headers, timeout=8.0,
                    )
                if preference_key:
                    _request(
                        client_a.base_url + "/api/conversation/memories/forget",
                        method="POST", body={"fact_key": preference_key}, headers=client_a.write_headers, timeout=8.0,
                    )
                _request(client_a.base_url + "/api/proactive/session/logout", method="POST", body={}, headers=client_a.write_headers, timeout=8.0)
            except (OSError, ValueError, urllib.error.URLError):
                pass
        if client_b is not None and process_b is not None and process_b.poll() is None:
            try:
                _request(client_b.base_url + "/api/proactive/session/logout", method="POST", body={}, headers=client_b.write_headers, timeout=8.0)
            except (OSError, ValueError, urllib.error.URLError):
                pass
        stopped_b = _stop_dashboard(process_b)
        stopped_a = _stop_dashboard(process_a)
        try:
            # The reminder module permits this narrow generated-owner cleanup
            # only for this harness namespace; it is not a dashboard feature.
            delete_test_owner(owner_a)
            delete_test_owner(owner_b)
        except Exception:
            results["cleanup_confirmed"] = False
        results["dashboard_shutdown"] = bool(stopped_a and stopped_b)


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
