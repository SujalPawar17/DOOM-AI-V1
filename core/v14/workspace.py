"""V14.1 workspace confinement for filesystem operations.

Paths are resolved to canonical real paths (symlinks and ``..`` resolved) *before*
authorization, and must stay inside the canonical workspace root. Authorization is never
based on the raw request string.
"""

from __future__ import annotations

import os
import re
from typing import Iterable

_SENSITIVE = re.compile(r"(^|[\\/])(\.env[^\\/]*|\.git|\.ssh|.*\.(pem|key|pfx|p12)|id_rsa[^\\/]*|"
                        r"[^\\/]*(secret|credential|vault)[^\\/]*)$", re.I)


class WorkspaceViolation(PermissionError):
    """A path resolves outside its workspace or names a sensitive file."""


def canonical(path: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def resolve_within(root: str, candidate: str, *, allow_root: bool = True) -> str:
    """Return the real path of ``candidate`` (relative to ``root`` unless absolute) if it
    stays inside ``root``; raise WorkspaceViolation otherwise."""
    if not root:
        raise WorkspaceViolation("NO_WORKSPACE")
    text = str(candidate or "").strip().strip('"').strip("'")
    if "\x00" in text:
        raise WorkspaceViolation("NUL_IN_PATH")
    base = canonical(root)
    joined = text if os.path.isabs(text) else os.path.join(base, text)
    real = canonical(joined)
    try:
        inside = os.path.commonpath([base, real]) == base
    except ValueError:  # different drives
        inside = False
    if not inside or (real == base and not allow_root):
        raise WorkspaceViolation("OUTSIDE_WORKSPACE")
    return real


def is_sensitive(path: str) -> bool:
    return bool(_SENSITIVE.search(os.path.normpath(str(path or ""))))


def resolve_readable(root: str, candidate: str) -> str:
    real = resolve_within(root, candidate)
    rel = os.path.relpath(real, canonical(root))
    if any(is_sensitive(part) for part in [rel] + rel.split(os.sep)):
        raise WorkspaceViolation("SENSITIVE_FILE")
    return real


def within_any(roots: Iterable[str], candidate: str) -> str:
    """Resolve ``candidate`` (absolute) inside any of ``roots``; raise otherwise."""
    for root in roots:
        try:
            return resolve_within(root, candidate)
        except WorkspaceViolation:
            continue
    raise WorkspaceViolation("OUTSIDE_ALLOWED_ROOTS")
