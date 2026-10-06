"""V14.3.3 approval execution + voice/console request creation for workspace file actions.

    voice/console utterance ──► exact stored subject ──► canonical ApprovalRequest (PostgreSQL)
         dashboard APPROVE ──► approve ──► redeem the one-time grant ──► execute the STORED
                              subject through the V7.4 filesystem kernel ──► verify the outcome

Rules this module enforces (and tests prove):
- The approved subject is authoritative and is executed exactly: nothing is re-planned,
  re-parsed or substituted after approval. The executor never accepts a plan hash as authority;
  it needs the single-use grant returned by ``approve`` and redeems it atomically.
- The grant is created, redeemed and discarded inside ``approve_and_execute``; it is never
  returned, logged, stored in clear or sent to a browser.
- Only filesystem CREATE_DIRECTORY / WRITE_FILE / COPY_FILE (MEDIUM). Execution goes through
  ``proactive.computer.fs.kernel.execute_fs_action`` with approval state APPROVED, so the kernel's
  own gates still apply: capability flags, Cost Guard, mandatory allowed roots (none configured =
  refuse), absolute canonical paths, escape / symlink checks, secret-file names, 64 KB write cap,
  atomic writes, emergency stop. No shell, no process spawning, no network, no browser, no computer.
- Execution is verified against the real filesystem; a failed verification is reported, never
  retried and never replaced by a different action.
- Everything is off unless DOOM_V14_APPROVALS_ENABLED=1 AND the owner has enabled the filesystem
  capability and configured allowed roots. This module never sets any flag.
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from core.v14 import approvals as ap
from core.v14 import local_identity as li
from core.v14 import security_audit

SUBJECT_KIND = "workspace_action"
FS_ACTIONS = ("CREATE_DIRECTORY", "WRITE_FILE", "COPY_FILE")
_PARAM_KEYS = {
    "CREATE_DIRECTORY": frozenset({"path"}),
    "WRITE_FILE": frozenset({"path", "content"}),
    "COPY_FILE": frozenset({"path", "dest_path", "source_sha256"}),
}
MAX_UTTERANCE_CHARS = 72_000
MAX_PATH_CHARS = 400
_HEX64 = re.compile(r"^[0-9a-f]{64}$")

# --- deterministic grammar (no LLM, no planner) ----------------------------------------------------

_Q = r"""(?:"[^"\n]+"|'[^'\n]+'|[^\s"']+)"""
_PRE = r"^\s*(?:please\s+)?"
_MKDIR = re.compile(
    _PRE + r"(?:create|make)\s+(?:a\s+|the\s+)?(?:new\s+)?(?:folder|directory)\s+(?:called\s+|named\s+)?(?P<path>"
    + _Q + r")\s*[.!?]*\s*$", re.I)
_WRITE = re.compile(
    _PRE + r"(?:write|create|save)\s+(?:a\s+|the\s+)?(?:new\s+)?file\s+(?:called\s+|named\s+)?(?P<path>" + _Q
    + r")\s+(?:with|containing)\s+(?:the\s+)?(?:(?:text|content|contents)\s+)?(?P<content>.+?)\s*$", re.I | re.S)
_COPY = re.compile(
    _PRE + r"copy\s+(?:the\s+)?(?:file\s+)?(?P<src>" + _Q + r")\s+to\s+(?:the\s+)?(?:file\s+)?(?P<dst>" + _Q
    + r")\s*[.!?]*\s*$", re.I)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass(frozen=True)
class FileIntent:
    action: str
    path: str
    dest_path: str = ""
    content: str = ""


def _clean_token(token: str) -> str:
    token = token.strip()
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        return token[1:-1].strip()
    return token.rstrip(".!?,;:")  # spoken sentence punctuation after an unquoted path


def parse_file_intent(text: Any) -> Optional[FileIntent]:
    """A workspace file command, or None (anything else flows through the normal pipeline)."""
    if type(text) is not str or not text.strip() or len(text) > MAX_UTTERANCE_CHARS:
        return None
    m = _WRITE.match(text)
    if m:
        content = m.group("content").strip()
        if len(content) >= 2 and content[0] == content[-1] and content[0] in "\"'":
            content = content[1:-1]
        return FileIntent("WRITE_FILE", _clean_token(m.group("path")), content=content)
    m = _MKDIR.match(text)
    if m:
        return FileIntent("CREATE_DIRECTORY", _clean_token(m.group("path")))
    m = _COPY.match(text)
    if m:
        return FileIntent("COPY_FILE", _clean_token(m.group("src")), dest_path=_clean_token(m.group("dst")))
    return None


# --- readiness / paths -----------------------------------------------------------------------------

def execution_ready() -> Tuple[bool, str]:
    """Is workspace-file approval + execution enabled here? (never enables anything itself)"""
    if not ap.approvals_enabled():
        return False, "APPROVALS_DISABLED"
    from proactive.computer.fs.paths import allowed_roots
    from proactive.computer.policy import filesystem_allowed
    if not filesystem_allowed():
        return False, "FILESYSTEM_DISABLED"
    if not allowed_roots():
        return False, "FS_ROOTS_NOT_CONFIGURED"
    return True, "OK"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _max_write() -> int:
    from proactive.computer.policy import fs_max_write_bytes
    return int(fs_max_write_bytes())


def resolve_workspace_path(raw: Any) -> Tuple[Optional[str], str]:
    """Canonical absolute path inside the allowed roots, or (None, reason). Relative paths resolve
    against the FIRST allowed root. Uses the filesystem kernel's own canonicalize/scope/escape rules."""
    from proactive.computer.fs.paths import (
        allowed_roots, canonicalize, escape_if_unproven, is_sensitive_name, scope_status,
    )
    from proactive.computer.fs.types import Status
    roots = allowed_roots()
    if not roots:
        return None, "FS_ROOTS_NOT_CONFIGURED"
    if type(raw) is not str:
        return None, "PATH_INVALID"
    text = raw.strip()
    if not text or "\x00" in text or len(text) > MAX_PATH_CHARS or _CONTROL.search(text):
        return None, "PATH_INVALID"
    if text.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:(?![\\/])", text):
        return None, "PATH_INVALID"          # rooted-without-drive / drive-relative forms
    candidate = text if os.path.isabs(text) else str(roots[0] / text)
    resolved, status = canonicalize(candidate)
    if status is not Status.SUCCESS or resolved is None:
        return None, status.value
    scope = scope_status(resolved)
    if scope is not Status.SUCCESS:
        return None, scope.value
    if escape_if_unproven(candidate, resolved) is not None:
        return None, Status.PATH_ESCAPE_BLOCKED.value
    if is_sensitive_name(resolved):
        return None, Status.SENSITIVE_FILE_BLOCKED.value
    return str(resolved), "OK"


class SubjectRejected(Exception):
    """Fixed reason code only."""


def build_subject(intent: FileIntent) -> Dict[str, Any]:
    """The exact, canonical subject that will be stored, hashed, approved and executed."""
    if intent.action not in FS_ACTIONS:
        raise SubjectRejected("ACTION_NOT_SUPPORTED")
    path, why = resolve_workspace_path(intent.path)
    if path is None:
        raise SubjectRejected(why)
    if intent.action == "CREATE_DIRECTORY":
        params: Dict[str, Any] = {"path": path}
    elif intent.action == "WRITE_FILE":
        if _CONTROL.search(intent.content):
            raise SubjectRejected("CONTENT_INVALID")
        if len(intent.content.encode("utf-8")) > _max_write():
            raise SubjectRejected("FILE_TOO_LARGE")
        params = {"path": path, "content": intent.content}
    else:
        dest, why = resolve_workspace_path(intent.dest_path)
        if dest is None:
            raise SubjectRejected(why)
        src = Path(path)
        if not src.is_file():
            raise SubjectRejected("SOURCE_NOT_FOUND")
        if src.stat().st_size > _max_write():
            raise SubjectRejected("FILE_TOO_LARGE")
        if Path(dest).exists():
            raise SubjectRejected("DEST_EXISTS")
        params = {"path": path, "dest_path": dest, "source_sha256": _sha256(src.read_bytes())}
    return {"capability": "filesystem", "action": intent.action, "parameters": params}


def validate_subject(subject: Any) -> Tuple[str, Dict[str, Any]]:
    """Strict re-validation of a STORED subject right before execution. Raises SubjectRejected."""
    if type(subject) is not dict or set(subject) != {"capability", "action", "parameters"}:
        raise SubjectRejected("SUBJECT_SHAPE")
    if subject["capability"] != "filesystem" or subject["action"] not in FS_ACTIONS:
        raise SubjectRejected("ACTION_NOT_SUPPORTED")
    action, params = subject["action"], subject["parameters"]
    if type(params) is not dict or set(params) != _PARAM_KEYS[action]:
        raise SubjectRejected("SUBJECT_SHAPE")
    if any(type(v) is not str for v in params.values()):
        raise SubjectRejected("SUBJECT_SHAPE")
    for key in ("path", "dest_path"):
        if key in params:
            canonical, why = resolve_workspace_path(params[key])
            # relative or non-canonical stored paths are refused: the subject must already be exact
            if canonical is None or os.path.normcase(canonical) != os.path.normcase(params[key]):
                raise SubjectRejected(why if canonical is None else "PATH_NOT_CANONICAL")
    if action == "WRITE_FILE":
        if _CONTROL.search(params["content"]) or len(params["content"].encode("utf-8")) > _max_write():
            raise SubjectRejected("CONTENT_INVALID")
    if action == "COPY_FILE" and not _HEX64.match(params["source_sha256"]):
        raise SubjectRejected("SUBJECT_SHAPE")
    return action, params


# --- voice / console request creation --------------------------------------------------------------

_REFUSALS = {
    "APPROVALS_DISABLED": "Approvals are turned off.",
    "FILESYSTEM_DISABLED": "File operations are not enabled, so I can't queue that.",
    "FS_ROOTS_NOT_CONFIGURED": "No workspace folder is configured for file operations.",
    "PATH_NOT_ALLOWED": "That location is outside the workspace.",
    "PATH_DENIED": "That location is not allowed.",
    "PATH_ESCAPE_BLOCKED": "That path leaves the workspace.",
    "PATH_INVALID": "That path isn't valid.",
    "SENSITIVE_FILE_BLOCKED": "I won't touch secret or key files.",
    "FILE_TOO_LARGE": "That is larger than the file size limit.",
    "CONTENT_INVALID": "That content can't be written.",
    "SOURCE_NOT_FOUND": "I can't find the source file.",
    "DEST_EXISTS": "The destination already exists.",
}


def _refusal(code: str) -> str:
    return "[V14.3.3] " + _REFUSALS.get(code, "I can't queue that request.")


def _origin_registry(registry: Any) -> Tuple[Any, str]:
    if registry is not None:
        return registry, "OK"
    reg, status = ap.get_origin_session_registry()
    if reg is None:
        return None, status.value
    li.add_session_observer(reg.observer())  # publish revocation / shutdown of local sessions
    return reg, "OK"


def queue_workspace_request(text: Any, source: str, identity: Any, *, store: Any = None,
                            registry: Any = None) -> Optional[str]:
    """Handle a workspace file command from a trusted local origin. Returns the reply text, or
    None when the utterance is not a file command (or approvals are off), so the normal pipeline
    runs unchanged. Never approves, never executes."""
    if not ap.approvals_enabled():
        return None
    intent = parse_file_intent(text)
    if intent is None:
        return None
    channel = "voice" if source == "voice" else "console" if source == "text" else ""
    if not channel or getattr(identity, "owner_id", "") == "" or getattr(identity, "session_id", "") == "":
        return _refusal("IDENTITY_REQUIRED")
    ready, why = execution_ready()
    if not ready:
        security_audit.record("WORKSPACE_REQUEST", "DENY", why, channel=channel)
        return _refusal(why)
    try:
        subject = build_subject(intent)
    except SubjectRejected as exc:
        security_audit.record("WORKSPACE_REQUEST", "DENY", str(exc), channel=channel, action=intent.action)
        return _refusal(str(exc))
    info = li.local_session_info(identity.session_id)
    if (info is None or info.revoked or info.channel != channel or info.owner_id != identity.owner_id
            or not info.enrollment_id):
        security_audit.record("WORKSPACE_REQUEST", "DENY", "ORIGIN_NOT_LIVE", channel=channel)
        return _refusal("IDENTITY_REQUIRED")
    reg, rwhy = _origin_registry(registry)
    if reg is None:
        return _refusal("APPROVALS_DISABLED" if rwhy == "APPROVALS_DISABLED" else "STORE_UNAVAILABLE")
    try:
        reg.publish("opened", info)  # the approving process must be able to see this session
    except Exception:
        security_audit.record("WORKSPACE_REQUEST", "DENY", "ORIGIN_PUBLISH_FAILED", channel=channel)
        return _refusal("STORE_UNAVAILABLE")
    if store is None:
        store, swhy = ap.get_approval_store()
        if store is None:
            return _refusal("STORE_UNAVAILABLE")
    req, status = store.create(
        owner_id=identity.owner_id, origin_channel=channel, origin_session_id=identity.session_id,
        origin_enrollment_id=info.enrollment_id, subject_kind=SUBJECT_KIND,
        action=f"filesystem.{intent.action}", risk="MEDIUM", subject=subject)
    if req is None:
        security_audit.record("WORKSPACE_REQUEST", "DENY", status.value, channel=channel, action=intent.action)
        return "[V14.3.3] I couldn't queue that request."
    security_audit.record("WORKSPACE_REQUEST", "ALLOW", "QUEUED", channel=channel, action=intent.action,
                          approval=req.approval_id)
    summary = ap.safe_description(req.action, subject).get("summary", "file action")
    minutes = max(1, int((req.expires_unix_ms - req.created_unix_ms) / 60000))
    return f"[V14.3.3] Queued for your approval on the dashboard: {summary}. It expires in {minutes} min."


# --- approve -> redeem -> execute stored subject -> verify -------------------------------------------

@dataclass(frozen=True)
class DecisionOutcome:
    status: "ap.ApprovalStatus"      # result of the approval step itself
    workspace: bool                  # True when this approval executes a workspace action
    approved: bool = False           # the request really moved to APPROVED
    executed: bool = False
    verified: bool = False
    outcome: str = ""                # fixed code only
    blocked: str = ""                # workspace execution not enabled: nothing was approved


def _verify(action: str, params: Dict[str, Any]) -> bool:
    """Independent check of the real filesystem against the APPROVED subject."""
    path = Path(params["path"])
    if action == "CREATE_DIRECTORY":
        return path.is_dir() and not path.is_symlink()
    if action == "WRITE_FILE":
        return path.is_file() and _sha256(path.read_bytes()) == _sha256(params["content"].encode("utf-8"))
    dest = Path(params["dest_path"])
    return dest.is_file() and _sha256(dest.read_bytes()) == params["source_sha256"]


def execute_redeemed(redeemed: Any, owner_id: str) -> Tuple[bool, bool, str]:
    """(executed, verified, outcome_code) for a REDEEMED approval. The only executable input is the
    ``RedeemedApproval`` that ``store.redeem`` returns after atomically consuming the one-time
    grant: a bare subject, a plan or a hash cannot be executed here."""
    from proactive.computer.actions.types import ApprovalState
    from proactive.computer.fs.kernel import execute_fs_action
    from proactive.computer.fs.types import FsActionRequest, FsActionType, Status
    if type(redeemed) is not ap.RedeemedApproval:
        return False, False, "NOT_REDEEMED"
    req, subject = redeemed.request, redeemed.subject
    if (req.state != "CONSUMED" or req.subject_kind != SUBJECT_KIND or req.owner_id != str(owner_id)
            or ap.subject_hash(req.subject_kind, subject) != req.subject_hash):
        return False, False, "NOT_REDEEMED"
    try:
        action, params = validate_subject(subject)
    except SubjectRejected as exc:
        return False, False, str(exc)
    if req.action != f"filesystem.{action}":
        return False, False, "SUBJECT_ACTION_MISMATCH"
    ready, why = execution_ready()
    if not ready:
        return False, False, why
    if action == "COPY_FILE":  # TOCTOU: the source must still be exactly what was approved
        try:
            if _sha256(Path(params["path"]).read_bytes()) != params["source_sha256"]:
                return False, False, "SOURCE_CHANGED"
        except OSError:
            return False, False, "SOURCE_NOT_FOUND"
    request = FsActionRequest(
        action_id=str(uuid.uuid4()), action_type=FsActionType(action), path=params["path"],
        owner_id=str(owner_id), dest_path=params.get("dest_path", ""),
        content=params["content"].encode("utf-8") if action == "WRITE_FILE" else b"",
        expected_exists=False if action == "CREATE_DIRECTORY" else None,
        approval_state=ApprovalState.APPROVED)
    result = execute_fs_action(request)
    if result.status is not Status.SUCCESS:
        return False, False, result.status.value
    try:
        verified = _verify(action, params)
    except OSError:
        verified = False
    return True, verified, "OK" if verified else "VERIFICATION_FAILED"


def approve_and_execute(store: Any, approval_id: str, owner_id: str, approver_session_id: str) -> DecisionOutcome:
    """Dashboard APPROVE. Workspace actions: approve -> redeem the one-time grant -> execute the
    stored subject -> verify. Other subjects keep V14.3.2 behaviour (approve only, nothing runs)."""
    request, status = store.fetch(approval_id, owner_id)
    if request is None or status is not ap.ApprovalStatus.OK:
        return DecisionOutcome(ap.ApprovalStatus.NOT_FOUND if request is None else status, False)
    if request.subject_kind != SUBJECT_KIND:
        grant, status = store.approve(approval_id, owner_id, approver_channel="dashboard",
                                      approver_session_id=approver_session_id)
        del grant  # grant stays server-side; nothing executes for other subject kinds
        return DecisionOutcome(status, False, approved=status is ap.ApprovalStatus.OK)
    ready, why = execution_ready()
    if not ready:  # do not burn an approval that could not run
        security_audit.record("APPROVAL_EXEC", "DENY", why, approval=request.approval_id)
        return DecisionOutcome(ap.ApprovalStatus.OK, True, blocked=why)
    grant, status = store.approve(approval_id, owner_id, approver_channel="dashboard",
                                  approver_session_id=approver_session_id)
    if grant is None:
        return DecisionOutcome(status, True)
    redeemed, rstatus = store.redeem(grant, owner_id, request.subject_hash)
    del grant  # single use: consumed by redeem, never returned
    if redeemed is None:
        return DecisionOutcome(ap.ApprovalStatus.OK, True, approved=True, outcome=rstatus.value)
    executed, verified, outcome = execute_redeemed(redeemed, owner_id)
    security_audit.record("APPROVAL_EXEC", "ALLOW" if verified else "DENY", outcome,
                          approval=request.approval_id, action=request.action,
                          executed=executed, verified=verified)
    return DecisionOutcome(ap.ApprovalStatus.OK, True, True, executed, verified, outcome)
