"""V14.1 quarantine of dangerous legacy (V3–V5) tools.

The legacy autonomous engine and the legacy dashboard routes execute tools only through
``tools.base.BaseTool.execute``. That choke point refuses every tool listed here unless
the call happens inside ``authorized_tool_scope`` — opened only by an authenticated,
explicit owner request (for example a dashboard workstation-mode button). The legacy
engine never opens a scope, so with or without PROACTIVE_V8_ENABLED it cannot reach
shell, subprocess, Python execution, file writes, app launch/kill, pyautogui,
webbrowser, camera or screen capture. Read-only tools are unaffected.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Optional

from core.v14 import security_audit

# tool name -> dangerous capability (evidence: V14.0 inventory of tools/*.py)
QUARANTINED_TOOLS = {
    "computer_open_app": "app_launch_shell",
    "computer_close_app": "process_kill",
    "computer_control_media": "pyautogui",
    "computer_stream_youtube": "webbrowser",
    "coding_write_script": "file_write",
    "coding_run_python": "python_exec",
    "developer_scaffold_project": "file_write",
    "filesystem_write_file": "file_write",
    "system_take_screenshot": "screen_capture",
    "system_lock_pc": "subprocess",
    "terminal_execute": "shell",
    "vision_scan_gesture": "camera",
    "vision_take_photo": "camera",
    "vision_analyze_screen": "screen_capture",
    "mode_code": "app_launch_shell",
    "mode_lockdown": "workstation_lock",
    "screen_analyze_and_explain": "screen_capture",
}

_SCOPE: ContextVar[Optional[str]] = ContextVar("doom_v14_tool_scope", default=None)


@contextmanager
def authorized_tool_scope(reason: str) -> Iterator[None]:
    """Allow quarantined tools for one explicit, already-authenticated owner request."""
    token = _SCOPE.set(str(reason or "authorized")[:64])
    try:
        yield
    finally:
        _SCOPE.reset(token)


def check(tool_name: str) -> Optional[str]:
    """Return the blocked capability, or None if the tool may run."""
    capability = QUARANTINED_TOOLS.get(str(tool_name or ""))
    if capability is None:
        return None
    scope = _SCOPE.get()
    if scope:
        security_audit.record("LEGACY_TOOL", "ALLOW", "AUTHORIZED_SCOPE", tool=tool_name, capability=capability,
                              scope=scope)
        return None
    security_audit.record("LEGACY_TOOL", "DENY", "QUARANTINED", tool=tool_name, capability=capability)
    return capability


def refusal(tool: Any) -> Any:
    """ToolResult refusing a quarantined tool, or None when execution is allowed."""
    capability = check(getattr(tool, "name", ""))
    if capability is None:
        return None
    from tools.base import ToolResult
    return ToolResult(success=False,
                      output=f"'{tool.name}' is disabled: {capability} requires an explicit, authenticated owner request.",
                      error="QUARANTINED", action="quarantined", exit_code=-1)
