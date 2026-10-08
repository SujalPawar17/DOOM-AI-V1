"""V14.9 IDE adapters for Work Context — read-only, no control of the IDE, nothing executed inside it.

An IDEAdapter answers one question: "what does the IDE's own window tell us about what's open?" It
never writes to the IDE, never sends it keystrokes, never automates it. Today there is exactly one
adapter (VSCodeProcessAdapter), verified empirically against a real, running VS Code instance before
being written (see V14_9_WORK_CONTEXT_REPORT.md): enumerate `Code.exe` processes and read the one
real top-level window's title (VS Code's child/renderer/utility/language-server processes all report
an empty title; exactly the main window has one). VS Code's title convention is
"<file> - <folder> - Visual Studio Code" (optionally prefixed with an unsaved-changes "* " marker and
suffixed with "[Administrator]"/a remote-window tag) — this gives an active file NAME and a workspace
folder NAME, never a guessed full path.

Cursor and Antigravity are NOT implemented: their window-title conventions have not been verified on
this machine, and inventing one would violate "do not assume APIs that have not been verified." A
future adapter only needs to implement IDEAdapter.collect(); nothing else in this module changes.
"""

from __future__ import annotations

import os
import re
import subprocess
from abc import ABC, abstractmethod
from typing import Dict, Optional

PROBE_TIMEOUT_S = 3.0

# "file.py - DOOM - Visual Studio Code", "* file.py - DOOM - Visual Studio Code [Administrator]",
# or just "DOOM - Visual Studio Code" when no file is open.
_VSCODE_TITLE = re.compile(
    r"^(?:●\s*|\*\s*)?(?P<rest>.+?)\s+-\s+Visual Studio Code(?:\s*\[[^\]]*\])?\s*$")


class IDEAdapter(ABC):
    name: str = "unknown"

    @abstractmethod
    def collect(self) -> Dict[str, str]:
        """Best-effort, read-only evidence: any of {"ide", "workspace", "current_file"}. Never
        raises; returns {} when nothing can be verified (ambiguous, not running, not Windows, ...)."""
        raise NotImplementedError


def _run_powershell(script: str, timeout: float = PROBE_TIMEOUT_S) -> str:
    """A FIXED script with no external input interpolated anywhere -- read-only process inspection,
    nothing resembling the owner-gated IDE terminal (core/commands and ide/server.py) which this is
    not and must never become."""
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
    )
    return proc.stdout or ""


_TITLED_WINDOWS_SCRIPT = (
    "Get-Process -Name 'Code' -ErrorAction SilentlyContinue | "
    "Where-Object { $_.MainWindowTitle } | "
    "Select-Object -ExpandProperty MainWindowTitle"
)


class VSCodeProcessAdapter(IDEAdapter):
    name = "VS Code"

    def collect(self) -> Dict[str, str]:
        if os.name != "nt":
            return {}
        try:
            out = _run_powershell(_TITLED_WINDOWS_SCRIPT)
        except Exception:
            return {}
        titles = [line.strip() for line in out.splitlines() if line.strip()]
        if len(titles) != 1:
            return {}  # none running, or more than one window: too ambiguous to attribute reliably
        m = _VSCODE_TITLE.match(titles[0])
        if not m:
            return {}
        rest = m.group("rest")
        parts = [p.strip() for p in rest.split(" - ") if p.strip()]
        evidence: Dict[str, str] = {"ide": self.name}
        if len(parts) >= 2:
            evidence["current_file"] = parts[0]
            evidence["workspace"] = parts[-1]
        elif len(parts) == 1:
            evidence["workspace"] = parts[0]
        return evidence


def _resolve_workspace_root(workspace_name: str) -> Optional[str]:
    """A workspace NAME (e.g. "DOOM") is only ever turned into a real path by matching it against
    paths the owner already explicitly configured (DOOM_WORKSPACE_ROOT / DOOM_IDE_WORKSPACE_ROOTS /
    DOOM_GIT_REPO) -- never guessed, never a new default root invented for this feature."""
    candidates = []
    for env_name in ("DOOM_WORKSPACE_ROOT", "DOOM_GIT_REPO"):
        v = os.getenv(env_name, "").strip()
        if v:
            candidates.append(v)
    raw = os.getenv("DOOM_IDE_WORKSPACE_ROOTS", "").strip()
    if raw:
        candidates.extend(p for p in raw.split(os.pathsep) if p.strip())
    for path in candidates:
        if os.path.isdir(path) and os.path.basename(os.path.abspath(path)) == workspace_name:
            return os.path.abspath(path)
    return None


_ADAPTERS = (VSCodeProcessAdapter(),)


def collect_ide_evidence() -> Dict[str, str]:
    """Try each registered adapter; the first that returns anything wins (today there is only one).
    Adds resolved_workspace_root when the reported workspace name matches a configured root."""
    for adapter in _ADAPTERS:
        try:
            evidence = adapter.collect()
        except Exception:
            evidence = {}
        if evidence:
            workspace = evidence.get("workspace")
            if workspace:
                root = _resolve_workspace_root(workspace)
                if root:
                    evidence["resolved_workspace_root"] = root
            return evidence
    return {}
