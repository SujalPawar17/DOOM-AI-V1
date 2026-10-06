"""V14.3.1 canonical approval contract and shared PostgreSQL store.

One authoritative object, ``ApprovalRequest``, for every approval-required action.
It generalizes the V12.3 two-phase pattern (core/v12/integrations/framework.py):

    PENDING --approve--> APPROVED --redeem--> CONSUMED
    PENDING --> REJECTED | REVOKED | EXPIRED | INVALIDATED
    APPROVED --> REVOKED | EXPIRED | INVALIDATED

Security contract:
- The STORED subject is authoritative. ``subject_hash`` is a deterministic SHA-256 of the
  canonical subject; it is re-computed from the stored subject on approve and redeem.
  Redeem returns the stored subject, which is what later phases execute (never re-planned).
- Approval issues an unpredictable, single-use ``authorization_id`` (256-bit). Only its
  SHA-256 is persisted. A subject hash alone never authorizes anything.
- Every transition is a row-locked (SELECT ... FOR UPDATE) compare-and-set in one
  transaction, so exactly one concurrent approve / redeem can win.
- Bound to the owner, the ORIGINATING channel / session / enrollment and the subject.
  The approving channel is recorded separately and is never the originating session.
  Voice can never approve (no speaker verification); in V14.3 only the dashboard approves.
- Requests from local channels (voice / console) are re-validated against their origin
  on approve and redeem via an injected ``origin_validator``; without one they fail closed.
- Voice may only originate the owner-approved workspace file actions
  (filesystem CREATE_DIRECTORY / WRITE_FILE / COPY_FILE, MEDIUM).
- TTL 120 s (same as V8 AUTHORIZATION_TTL_SECONDS and V12.3 APPROVAL_TTL_SECONDS),
  enforced on fetch, list, approve and redeem; expired rows are purgeable.

Feature flag: ``DOOM_V14_APPROVALS_ENABLED=1`` (default OFF). With the flag off the
production accessor returns no store and nothing touches the database. This phase does
not migrate any existing runtime path.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.v14 import security_audit
from core.v14.local_identity import OriginSession, verify_origin
from core.v14.approvals_schema import (
    DEFAULT_ORIGIN_TABLE, DEFAULT_TABLE, approval_ddl, origin_session_ddl, valid_table_name,
)

APPROVALS_FLAG = "DOOM_V14_APPROVALS_ENABLED"

APPROVAL_TTL_SECONDS = 120          # V8 orchestration.authorization + V12.3 framework policy
MAX_TTL_SECONDS = 300               # upper bound for any caller-supplied TTL
MAX_PENDING_PER_OWNER = 64
MAX_SUBJECT_BYTES = 192 * 1024      # canonical JSON; later phases cap file content at 64 KB
MAX_LIST = 50
PURGE_RETENTION_SECONDS = 3600      # terminal / expired rows kept this long for audit

ORIGIN_CHANNELS = frozenset({"voice", "console", "dashboard"})
LOCAL_ORIGIN_CHANNELS = frozenset({"voice", "console"})
APPROVING_CHANNELS = frozenset({"dashboard"})
SUBJECT_KINDS = frozenset({"v8_plan", "connector", "computer_v12", "legacy_tool", "workspace_action"})
APPROVABLE_RISKS = frozenset({"LOW", "MEDIUM"})          # HIGH / CRITICAL are never approvable
VOICE_APPROVABLE_ACTIONS = frozenset({
    "filesystem.CREATE_DIRECTORY",
    "filesystem.WRITE_FILE",
    "filesystem.COPY_FILE",
})

_SUBJECT_DOMAIN = "doom.v14.approval.v1"
_ID_MAX = 128
_ACTION_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_APPROVAL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def approvals_enabled() -> bool:
    return os.getenv(APPROVALS_FLAG, "").strip() == "1"


class ApprovalStatus(str, Enum):
    OK = "OK"
    DISABLED = "APPROVALS_DISABLED"
    STORE_UNAVAILABLE = "APPROVAL_STORE_UNAVAILABLE"
    STORE_ERROR = "APPROVAL_STORE_ERROR"
    INVALID_REQUEST = "APPROVAL_INVALID_REQUEST"
    INVALID_SUBJECT = "APPROVAL_INVALID_SUBJECT"
    ACTION_NOT_APPROVABLE = "APPROVAL_ACTION_NOT_APPROVABLE"
    CHANNEL_NOT_ALLOWED = "APPROVAL_CHANNEL_NOT_ALLOWED"
    CAPACITY = "APPROVAL_CAPACITY"
    NOT_FOUND = "APPROVAL_NOT_FOUND"
    NOT_APPROVED = "APPROVAL_NOT_APPROVED"
    INVALID_STATE = "APPROVAL_INVALID_STATE"
    EXPIRED = "APPROVAL_EXPIRED"
    CONSUMED = "APPROVAL_CONSUMED"
    REJECTED = "APPROVAL_REJECTED"
    REVOKED = "APPROVAL_REVOKED"
    INVALIDATED = "APPROVAL_INVALIDATED"
    AUTHORIZATION_INVALID = "APPROVAL_AUTHORIZATION_INVALID"
    SUBJECT_MISMATCH = "APPROVAL_SUBJECT_MISMATCH"
    ORIGIN_INVALID = "APPROVAL_ORIGIN_INVALID"


_STATE_STATUS = {
    "CONSUMED": ApprovalStatus.CONSUMED,
    "REJECTED": ApprovalStatus.REJECTED,
    "REVOKED": ApprovalStatus.REVOKED,
    "EXPIRED": ApprovalStatus.EXPIRED,
    "INVALIDATED": ApprovalStatus.INVALIDATED,
}

# Allowed transitions (from -> to). Anything else is refused.
TRANSITIONS = {
    "PENDING": frozenset({"APPROVED", "REJECTED", "REVOKED", "EXPIRED", "INVALIDATED"}),
    "APPROVED": frozenset({"CONSUMED", "REVOKED", "EXPIRED", "INVALIDATED"}),
}


def transition_allowed(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(str(current or ""), frozenset())


# --- subject binding -------------------------------------------------------------------------

def canonical_subject(subject: Any) -> str:
    """Deterministic JSON for a subject (JSON-native types only; no implicit coercion)."""
    if not isinstance(subject, dict) or not subject:
        raise ValueError("subject must be a non-empty object")
    text = json.dumps(subject, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    if len(text.encode("utf-8")) > MAX_SUBJECT_BYTES:
        raise ValueError("subject too large")
    return text


def subject_hash(subject_kind: str, subject: Any) -> str:
    canonical = canonical_subject(subject)
    return hashlib.sha256(f"{_SUBJECT_DOMAIN}|{subject_kind}|{canonical}".encode("utf-8")).hexdigest()


def _hash_text(subject_kind: str, canonical: str) -> str:
    return hashlib.sha256(f"{_SUBJECT_DOMAIN}|{subject_kind}|{canonical}".encode("utf-8")).hexdigest()


def _authorization_hash(authorization_id: str) -> str:
    return hashlib.sha256(f"{_SUBJECT_DOMAIN}|authorization|{authorization_id}".encode("utf-8")).hexdigest()


# --- policy (checked at create AND re-checked at approve / redeem) -------------------------------

def _browser_allowed() -> bool:
    """The existing browser gate stays authoritative; any doubt means not allowed."""
    try:
        from proactive.computer.policy import browser_allowed
        return bool(browser_allowed())
    except Exception:
        return False


def policy_violation(origin_channel: str, action: str, risk: str, subject: Any) -> str:
    """'' when the request is allowed by V14.3 policy, else a fixed reason code."""
    if risk not in APPROVABLE_RISKS:
        return "RISK_NOT_APPROVABLE"
    declared = ""
    if isinstance(subject, dict) and "capability" in subject and "action" in subject:
        declared = f"{subject.get('capability')}.{subject.get('action')}"
        if declared != action:
            return "SUBJECT_ACTION_MISMATCH"
    if origin_channel == "voice":
        if action not in VOICE_APPROVABLE_ACTIONS or risk != "MEDIUM" or not declared:
            return "VOICE_ACTION_NOT_APPROVABLE"
    if action.startswith("browser.") and not _browser_allowed():
        return "BROWSER_DISABLED"
    return ""


_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _safe_text(value: Any, limit: int = 160) -> str:
    text = _CONTROL.sub("", str(value if value is not None else ""))
    return text if len(text) <= limit else text[: limit - 1] + "…"


def safe_description(action: str, subject: Any) -> Dict[str, Any]:
    """Human-readable, non-sensitive description. Never includes file content."""
    params = subject.get("parameters") if isinstance(subject, dict) else None
    params = params if isinstance(params, dict) else {}
    path = _safe_text(params.get("path"))
    if action == "filesystem.CREATE_DIRECTORY":
        return {"summary": f"Create folder {path}", "path": path}
    if action == "filesystem.WRITE_FILE":
        content = params.get("content")
        size = len(content.encode("utf-8")) if isinstance(content, str) else 0
        return {"summary": f"Write {size} bytes to {path}", "path": path, "content_bytes": size}
    if action == "filesystem.COPY_FILE":
        dest = _safe_text(params.get("dest_path"))
        return {"summary": f"Copy {path} to {dest}", "path": path, "dest_path": dest}
    return {"summary": _safe_text(action, 64)}


class OriginCheckUnavailable(Exception):
    """The origin could not be checked right now (e.g. registry down). Fails closed without
    invalidating the request."""


# --- value objects -----------------------------------------------------------------------------

@dataclass(frozen=True)
class ApprovalRequest:
    approval_id: str
    owner_id: str
    origin_channel: str
    origin_session_id: str
    origin_enrollment_id: str
    subject_kind: str
    action: str
    risk: str
    subject_hash: str
    state: str
    created_unix_ms: int
    expires_unix_ms: int
    decided_unix_ms: int = 0
    approver_channel: str = ""
    approver_session_id: str = ""
    consumed_unix_ms: int = 0
    reason: str = ""
    version: int = 1

    def __repr__(self) -> str:
        return (f"ApprovalRequest(approval_id={self.approval_id!r}, action={self.action!r}, "
                f"state={self.state!r}, origin_channel={self.origin_channel!r})")


@dataclass(frozen=True)
class ApprovalGrant:
    """Single-use authorization returned once by ``approve``. Never persisted in clear."""
    approval_id: str
    authorization_id: str

    def __repr__(self) -> str:
        return f"ApprovalGrant(approval_id={self.approval_id!r}, authorization_id=<redacted>)"


@dataclass(frozen=True)
class RedeemedApproval:
    """Result of a successful redeem: the authoritative stored subject to execute."""
    request: ApprovalRequest
    subject: Dict[str, Any]

    def __repr__(self) -> str:
        return f"RedeemedApproval(request={self.request!r}, subject=<redacted>)"


OriginValidator = Callable[[ApprovalRequest], bool]

_COLUMNS = (
    "approval_id, owner_id, origin_channel, origin_session_id, origin_enrollment_id, subject_kind, "
    "action, risk, subject_hash, state, created_unix_ms, expires_unix_ms, decided_unix_ms, "
    "approver_channel, approver_session_id, consumed_unix_ms, reason, version, subject, authorization_hash"
)


def _row_to_request(row: Tuple[Any, ...]) -> ApprovalRequest:
    return ApprovalRequest(
        approval_id=str(row[0]), owner_id=str(row[1]), origin_channel=str(row[2]),
        origin_session_id=str(row[3]), origin_enrollment_id=str(row[4]), subject_kind=str(row[5]),
        action=str(row[6]), risk=str(row[7]), subject_hash=str(row[8]).strip(), state=str(row[9]),
        created_unix_ms=int(row[10]), expires_unix_ms=int(row[11]), decided_unix_ms=int(row[12]),
        approver_channel=str(row[13]), approver_session_id=str(row[14]), consumed_unix_ms=int(row[15]),
        reason=str(row[16]), version=int(row[17]),
    )


def _clean_id(value: Any) -> Optional[str]:
    if type(value) is not str:
        return None
    if not value or value != value.strip() or "\x00" in value or len(value) > _ID_MAX:
        return None
    return value


class _Refused(Exception):
    """Internal: abort the transaction body with a status (state change already decided)."""

    def __init__(self, status: ApprovalStatus, commit: bool = False):
        super().__init__(status.value)
        self.status = status
        self.commit = commit


# --- store -------------------------------------------------------------------------------------

class PostgresApprovalStore:
    """Canonical approval store on the existing PostgresManager (get_connection /
    release_connection), following the V8.7 ledger store conventions."""

    def __init__(self, manager: Any, *, table: str = DEFAULT_TABLE,
                 clock: Callable[[], float] = time.time,
                 origin_validator: Optional[OriginValidator] = None) -> None:
        if not valid_table_name(table):
            raise ValueError("invalid approval table name")
        self._db = manager
        self._table = table
        self._clock = clock
        self._origin_validator = origin_validator

    # -- infrastructure --------------------------------------------------------------------

    def _now_ms(self) -> int:
        return int(self._clock() * 1000)

    def _sql(self, text: str):
        from psycopg2 import sql
        return sql.SQL(text).format(t=sql.Identifier(self._table))

    def _run(self, body: Callable[[Any], Any]) -> Tuple[Any, ApprovalStatus]:
        """One transaction. ``body`` returns (value, status) or raises _Refused."""
        conn = self._db.get_connection() if self._db is not None else None
        if not conn:
            return None, ApprovalStatus.STORE_UNAVAILABLE
        cur = None
        try:
            cur = conn.cursor()
            try:
                value, status = body(cur)
            except _Refused as refused:
                if refused.commit:
                    conn.commit()
                else:
                    conn.rollback()
                return None, refused.status
            conn.commit()
            return value, status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return None, ApprovalStatus.STORE_ERROR
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass
            self._db.release_connection(conn)

    def ensure_schema(self) -> bool:
        def body(cur):
            for stmt in approval_ddl(self._table):
                cur.execute(stmt)
            return True, ApprovalStatus.OK
        ok, status = self._run(body)
        return bool(ok) and status is ApprovalStatus.OK

    def _lock_row(self, cur: Any, approval_id: str, owner_id: str) -> Tuple[ApprovalRequest, str, str]:
        cur.execute(self._sql(f"SELECT {_COLUMNS} FROM {{t}} WHERE approval_id = %s FOR UPDATE"), (approval_id,))
        row = cur.fetchone()
        if row is None:
            raise _Refused(ApprovalStatus.NOT_FOUND)
        req = _row_to_request(row)
        if req.owner_id != owner_id:
            security_audit.record("APPROVAL", "DENY", "OWNER_MISMATCH", approval=approval_id)
            raise _Refused(ApprovalStatus.NOT_FOUND)  # no cross-owner existence oracle
        return req, str(row[18]), str(row[19] or "")

    def _set_state(self, cur: Any, req: ApprovalRequest, target: str, *, reason: str = "",
                   extra_sql: str = "", extra_args: Tuple[Any, ...] = ()) -> None:
        if not transition_allowed(req.state, target):
            raise _Refused(ApprovalStatus.INVALID_STATE)
        cur.execute(
            self._sql("UPDATE {t} SET state = %s, reason = %s, version = version + 1" + extra_sql
                      + " WHERE approval_id = %s AND state = %s AND version = %s"),
            (target, str(reason)[:48], *extra_args, req.approval_id, req.state, req.version),
        )
        if cur.rowcount != 1:  # lost a race (should not happen under FOR UPDATE)
            raise _Refused(ApprovalStatus.INVALID_STATE)

    def _expire_if_due(self, cur: Any, req: ApprovalRequest, now_ms: int) -> None:
        if req.state in TRANSITIONS and req.expires_unix_ms <= now_ms:
            self._set_state(cur, req, "EXPIRED", reason="ttl")
            security_audit.record("APPROVAL", "DENY", "EXPIRED", approval=req.approval_id)
            raise _Refused(ApprovalStatus.EXPIRED, commit=True)

    def _check_integrity_and_origin(self, cur: Any, req: ApprovalRequest, stored_subject: str) -> None:
        if not hmac.compare_digest(_hash_text(req.subject_kind, stored_subject), req.subject_hash):
            self._set_state(cur, req, "INVALIDATED", reason="subject_integrity")
            security_audit.record("APPROVAL", "DENY", "SUBJECT_INTEGRITY", approval=req.approval_id)
            raise _Refused(ApprovalStatus.INVALIDATED, commit=True)
        try:
            violation = policy_violation(req.origin_channel, req.action, req.risk, json.loads(stored_subject))
        except ValueError:
            violation = "SUBJECT_UNREADABLE"
        if violation:  # defense in depth: a row that no longer satisfies policy is never approved
            self._set_state(cur, req, "INVALIDATED", reason="policy")
            security_audit.record("APPROVAL", "DENY", violation, approval=req.approval_id)
            raise _Refused(ApprovalStatus.INVALIDATED, commit=True)
        if req.origin_channel in LOCAL_ORIGIN_CHANNELS:
            validator = self._origin_validator
            if validator is None:
                security_audit.record("APPROVAL", "DENY", "ORIGIN_UNVERIFIABLE", approval=req.approval_id)
                raise _Refused(ApprovalStatus.ORIGIN_INVALID)
            try:
                live = bool(validator(req))
            except Exception:
                security_audit.record("APPROVAL", "DENY", "ORIGIN_CHECK_ERROR", approval=req.approval_id)
                raise _Refused(ApprovalStatus.ORIGIN_INVALID)
            if not live:
                self._set_state(cur, req, "INVALIDATED", reason="origin_invalid")
                security_audit.record("APPROVAL", "DENY", "ORIGIN_INVALID", approval=req.approval_id,
                                      channel=req.origin_channel)
                raise _Refused(ApprovalStatus.INVALIDATED, commit=True)

    # -- create ----------------------------------------------------------------------------

    def create(self, *, owner_id: str, origin_channel: str, origin_session_id: str,
               origin_enrollment_id: str = "", subject_kind: str, action: str, risk: str,
               subject: Dict[str, Any], ttl_seconds: Optional[float] = None
               ) -> Tuple[Optional[ApprovalRequest], ApprovalStatus]:
        owner = _clean_id(owner_id)
        session = _clean_id(origin_session_id)
        channel = str(origin_channel or "")
        if owner is None or session is None or channel not in ORIGIN_CHANNELS:
            return None, ApprovalStatus.INVALID_REQUEST
        enrollment = str(origin_enrollment_id or "")
        if channel in LOCAL_ORIGIN_CHANNELS and _clean_id(enrollment) is None:
            return None, ApprovalStatus.INVALID_REQUEST  # local origins must carry their enrollment
        if enrollment and _clean_id(enrollment) is None:
            return None, ApprovalStatus.INVALID_REQUEST
        if subject_kind not in SUBJECT_KINDS or type(action) is not str or not _ACTION_RE.match(action):
            return None, ApprovalStatus.INVALID_REQUEST
        if risk not in APPROVABLE_RISKS:
            return None, ApprovalStatus.ACTION_NOT_APPROVABLE
        try:
            canonical = canonical_subject(subject)
        except (TypeError, ValueError):
            return None, ApprovalStatus.INVALID_SUBJECT
        violation = policy_violation(channel, action, risk, subject)
        if violation:
            security_audit.record("APPROVAL", "DENY", violation, action=action, channel=channel)
            return None, ApprovalStatus.ACTION_NOT_APPROVABLE
        ttl = APPROVAL_TTL_SECONDS if ttl_seconds is None else float(ttl_seconds)
        if not (0 < ttl <= MAX_TTL_SECONDS):
            return None, ApprovalStatus.INVALID_REQUEST
        now_ms = self._now_ms()
        req = ApprovalRequest(
            approval_id=secrets.token_hex(16), owner_id=owner, origin_channel=channel,
            origin_session_id=session, origin_enrollment_id=enrollment, subject_kind=subject_kind,
            action=action, risk=risk, subject_hash=_hash_text(subject_kind, canonical), state="PENDING",
            created_unix_ms=now_ms, expires_unix_ms=now_ms + int(ttl * 1000),
        )

        def body(cur):
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{self._table}|{owner}",))
            cur.execute(self._sql("SELECT COUNT(*) FROM {t} WHERE owner_id = %s AND state = 'PENDING' "
                                  "AND expires_unix_ms > %s"), (owner, now_ms))
            if int(cur.fetchone()[0]) >= MAX_PENDING_PER_OWNER:
                raise _Refused(ApprovalStatus.CAPACITY)
            cur.execute(
                self._sql("INSERT INTO {t} (approval_id, owner_id, origin_channel, origin_session_id, "
                          "origin_enrollment_id, subject_kind, action, risk, subject, subject_hash, state, "
                          "created_unix_ms, expires_unix_ms) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"),
                (req.approval_id, req.owner_id, req.origin_channel, req.origin_session_id,
                 req.origin_enrollment_id, req.subject_kind, req.action, req.risk, canonical,
                 req.subject_hash, req.state, req.created_unix_ms, req.expires_unix_ms),
            )
            return req, ApprovalStatus.OK

        created, status = self._run(body)
        security_audit.record("APPROVAL", "ALLOW" if created else "DENY",
                              "CREATED" if created else status.value, action=action, channel=channel)
        return created, status

    # -- read ------------------------------------------------------------------------------

    def fetch(self, approval_id: str, owner_id: str) -> Tuple[Optional[ApprovalRequest], ApprovalStatus]:
        """Owner-scoped fetch. A due request is transitioned to EXPIRED and returned as such."""
        aid, owner = _clean_approval_id(approval_id), _clean_id(owner_id)
        if aid is None or owner is None:
            return None, ApprovalStatus.NOT_FOUND
        now_ms = self._now_ms()

        def body(cur):
            req, _subject, _auth = self._lock_row(cur, aid, owner)
            if req.state in TRANSITIONS and req.expires_unix_ms <= now_ms:
                self._set_state(cur, req, "EXPIRED", reason="ttl")
                cur.execute(self._sql(f"SELECT {_COLUMNS} FROM {{t}} WHERE approval_id = %s"), (aid,))
                req = _row_to_request(cur.fetchone())
            return req, ApprovalStatus.OK

        return self._run(body)

    def list_pending(self, owner_id: str, limit: int = 20) -> Tuple[List[ApprovalRequest], ApprovalStatus]:
        owner = _clean_id(owner_id)
        if owner is None:
            return [], ApprovalStatus.INVALID_REQUEST
        cap = max(1, min(int(limit or 20), MAX_LIST))
        now_ms = self._now_ms()

        def body(cur):
            cur.execute(self._sql(f"SELECT {_COLUMNS} FROM {{t}} WHERE owner_id = %s AND state = 'PENDING' "
                                  "AND expires_unix_ms > %s ORDER BY created_unix_ms DESC LIMIT %s"),
                        (owner, now_ms, cap))
            return [_row_to_request(r) for r in cur.fetchall()], ApprovalStatus.OK

        rows, status = self._run(body)
        return (rows or []), status

    def pending_views(self, owner_id: str, limit: int = 20) -> Tuple[List[Dict[str, Any]], ApprovalStatus]:
        """Owner's live PENDING requests as safe dashboard metadata: no subject content, no
        grant or grant hash, no enrollment id, no session ids."""
        owner = _clean_id(owner_id)
        if owner is None:
            return [], ApprovalStatus.INVALID_REQUEST
        cap = max(1, min(int(limit or 20), MAX_LIST))
        now_ms = self._now_ms()

        def body(cur):
            cur.execute(self._sql(f"SELECT {_COLUMNS} FROM {{t}} WHERE owner_id = %s AND state = 'PENDING' "
                                  "AND expires_unix_ms > %s ORDER BY created_unix_ms DESC LIMIT %s"),
                        (owner, now_ms, cap))
            views = []
            for row in cur.fetchall():
                req = _row_to_request(row)
                try:
                    subject = json.loads(str(row[18]))
                except ValueError:
                    subject = {}
                views.append({
                    "approval_id": req.approval_id,
                    "action": req.action,
                    "risk": req.risk,
                    "origin_channel": req.origin_channel,
                    "created_unix_ms": req.created_unix_ms,
                    "expires_unix_ms": req.expires_unix_ms,
                    "description": safe_description(req.action, subject),
                })
            return views, ApprovalStatus.OK

        views, status = self._run(body)
        return (views or []), status

    # -- decisions -------------------------------------------------------------------------

    def approve(self, approval_id: str, owner_id: str, *, approver_channel: str,
                approver_session_id: str) -> Tuple[Optional[ApprovalGrant], ApprovalStatus]:
        """Approving-channel decision. Returns the single-use grant (only its hash is stored).
        ``approver_session_id`` must be the dashboard's hashed session id (the ASK row's
        ``session_id_hash``), never the raw session cookie."""
        aid, owner = _clean_approval_id(approval_id), _clean_id(owner_id)
        approver_session = _clean_id(approver_session_id)
        if aid is None or owner is None:
            return None, ApprovalStatus.NOT_FOUND
        if approver_channel not in APPROVING_CHANNELS:  # voice can never approve
            security_audit.record("APPROVAL", "DENY", "CHANNEL_NOT_ALLOWED", approval=aid,
                                  channel=str(approver_channel)[:16])
            return None, ApprovalStatus.CHANNEL_NOT_ALLOWED
        if approver_session is None:
            return None, ApprovalStatus.INVALID_REQUEST
        now_ms = self._now_ms()
        authorization_id = secrets.token_urlsafe(32)

        def body(cur):
            req, stored_subject, _auth = self._lock_row(cur, aid, owner)
            if req.state != "PENDING":
                raise _Refused(_STATE_STATUS.get(req.state, ApprovalStatus.INVALID_STATE))
            self._expire_if_due(cur, req, now_ms)
            self._check_integrity_and_origin(cur, req, stored_subject)
            self._set_state(cur, req, "APPROVED", reason="approved",
                            extra_sql=", authorization_hash = %s, decided_unix_ms = %s, "
                                      "approver_channel = %s, approver_session_id = %s",
                            extra_args=(_authorization_hash(authorization_id), now_ms,
                                        approver_channel, approver_session))
            return ApprovalGrant(aid, authorization_id), ApprovalStatus.OK

        grant, status = self._run(body)
        security_audit.record("APPROVAL", "ALLOW" if grant else "DENY", "APPROVED" if grant else status.value,
                              approval=aid, approver_channel=approver_channel)
        return grant, status

    def reject(self, approval_id: str, owner_id: str, *, approver_channel: str,
               approver_session_id: str) -> ApprovalStatus:
        aid, owner = _clean_approval_id(approval_id), _clean_id(owner_id)
        approver_session = _clean_id(approver_session_id)
        if aid is None or owner is None:
            return ApprovalStatus.NOT_FOUND
        if approver_channel not in APPROVING_CHANNELS:
            return ApprovalStatus.CHANNEL_NOT_ALLOWED
        if approver_session is None:
            return ApprovalStatus.INVALID_REQUEST
        now_ms = self._now_ms()

        def body(cur):
            req, _subject, _auth = self._lock_row(cur, aid, owner)
            if req.state != "PENDING":
                raise _Refused(_STATE_STATUS.get(req.state, ApprovalStatus.INVALID_STATE))
            self._expire_if_due(cur, req, now_ms)
            self._set_state(cur, req, "REJECTED", reason="rejected",
                            extra_sql=", decided_unix_ms = %s, approver_channel = %s, approver_session_id = %s",
                            extra_args=(now_ms, approver_channel, approver_session))
            return True, ApprovalStatus.OK

        _ok, status = self._run(body)
        security_audit.record("APPROVAL", "ALLOW" if status is ApprovalStatus.OK else "DENY", f"REJECT_{status.value}",
                              approval=aid)
        return status

    def revoke(self, approval_id: str, owner_id: str) -> ApprovalStatus:
        """Owner withdraws a PENDING or APPROVED (not yet redeemed) request."""
        return self._terminal(approval_id, owner_id, "REVOKED", "revoked")

    def invalidate(self, approval_id: str, owner_id: str, reason: str = "invalidated") -> ApprovalStatus:
        return self._terminal(approval_id, owner_id, "INVALIDATED", reason)

    def _terminal(self, approval_id: str, owner_id: str, target: str, reason: str) -> ApprovalStatus:
        aid, owner = _clean_approval_id(approval_id), _clean_id(owner_id)
        if aid is None or owner is None:
            return ApprovalStatus.NOT_FOUND
        now_ms = self._now_ms()

        def body(cur):
            req, _subject, _auth = self._lock_row(cur, aid, owner)
            if req.state not in TRANSITIONS:
                raise _Refused(_STATE_STATUS.get(req.state, ApprovalStatus.INVALID_STATE))
            self._expire_if_due(cur, req, now_ms)
            self._set_state(cur, req, target, reason=reason)
            return True, ApprovalStatus.OK

        _ok, status = self._run(body)
        security_audit.record("APPROVAL", "ALLOW" if status is ApprovalStatus.OK else "DENY",
                              f"{target}_{status.value}"[:48], approval=aid)
        return status

    def invalidate_origin(self, owner_id: str, *, origin_session_id: str = "",
                          origin_enrollment_id: str = "", reason: str = "origin_revoked") -> Tuple[int, ApprovalStatus]:
        """Invalidate every open request from an origin session or enrollment (e.g. on
        revocation or re-enrollment). Returns the number of requests invalidated."""
        owner = _clean_id(owner_id)
        session = str(origin_session_id or "")
        enrollment = str(origin_enrollment_id or "")
        if owner is None or (not session and not enrollment):
            return 0, ApprovalStatus.INVALID_REQUEST

        def body(cur):
            cur.execute(
                self._sql("UPDATE {t} SET state = 'INVALIDATED', reason = %s, version = version + 1 "
                          "WHERE owner_id = %s AND state IN ('PENDING', 'APPROVED') "
                          "AND ((%s <> '' AND origin_session_id = %s) OR (%s <> '' AND origin_enrollment_id = %s))"),
                (str(reason)[:48], owner, session, session, enrollment, enrollment),
            )
            return int(cur.rowcount or 0), ApprovalStatus.OK

        count, status = self._run(body)
        security_audit.record("APPROVAL", "ALLOW", "ORIGIN_INVALIDATED", count=int(count or 0))
        return int(count or 0), status

    # -- redeem ----------------------------------------------------------------------------

    def redeem(self, grant: ApprovalGrant, owner_id: str, expected_subject_hash: str
               ) -> Tuple[Optional[RedeemedApproval], ApprovalStatus]:
        """Consume an APPROVED request exactly once and return the stored subject.
        Requires the single-use grant; a subject hash alone is never sufficient."""
        if type(grant) is not ApprovalGrant or type(grant.authorization_id) is not str or not grant.authorization_id:
            return None, ApprovalStatus.AUTHORIZATION_INVALID
        aid, owner = _clean_approval_id(grant.approval_id), _clean_id(owner_id)
        if aid is None or owner is None:
            return None, ApprovalStatus.NOT_FOUND
        expected = str(expected_subject_hash or "")
        now_ms = self._now_ms()
        presented = _authorization_hash(grant.authorization_id)

        def body(cur):
            req, stored_subject, stored_auth = self._lock_row(cur, aid, owner)
            if req.state == "PENDING":
                raise _Refused(ApprovalStatus.NOT_APPROVED)
            if req.state != "APPROVED":
                raise _Refused(_STATE_STATUS.get(req.state, ApprovalStatus.INVALID_STATE))
            self._expire_if_due(cur, req, now_ms)
            if not stored_auth or not hmac.compare_digest(presented, stored_auth):
                security_audit.record("APPROVAL", "DENY", "AUTHORIZATION_INVALID", approval=aid)
                raise _Refused(ApprovalStatus.AUTHORIZATION_INVALID)
            if not expected or not hmac.compare_digest(expected, req.subject_hash):
                security_audit.record("APPROVAL", "DENY", "SUBJECT_MISMATCH", approval=aid)
                raise _Refused(ApprovalStatus.SUBJECT_MISMATCH)
            self._check_integrity_and_origin(cur, req, stored_subject)
            self._set_state(cur, req, "CONSUMED", reason="consumed",
                            extra_sql=", consumed_unix_ms = %s", extra_args=(now_ms,))
            consumed = replace(req, state="CONSUMED", consumed_unix_ms=now_ms, reason="consumed",
                               version=req.version + 1)
            return RedeemedApproval(consumed, json.loads(stored_subject)), ApprovalStatus.OK

        redeemed, status = self._run(body)
        security_audit.record("APPROVAL", "ALLOW" if redeemed else "DENY",
                              "CONSUMED" if redeemed else status.value, approval=aid)
        return redeemed, status

    # -- maintenance -----------------------------------------------------------------------

    def expire_due(self) -> Tuple[int, ApprovalStatus]:
        now_ms = self._now_ms()

        def body(cur):
            cur.execute(self._sql("UPDATE {t} SET state = 'EXPIRED', reason = 'ttl', version = version + 1 "
                                  "WHERE state IN ('PENDING', 'APPROVED') AND expires_unix_ms <= %s"), (now_ms,))
            return int(cur.rowcount or 0), ApprovalStatus.OK

        count, status = self._run(body)
        return int(count or 0), status

    def purge(self, retention_seconds: float = PURGE_RETENTION_SECONDS) -> Tuple[int, ApprovalStatus]:
        """Delete rows whose expiry is older than the retention window. Every request
        (terminal or not) expires within MAX_TTL_SECONDS, so live requests are never deleted
        and terminal ones are kept ``retention_seconds`` past expiry for audit."""
        cutoff = self._now_ms() - int(max(0.0, float(retention_seconds)) * 1000)

        def body(cur):
            cur.execute(self._sql("DELETE FROM {t} WHERE expires_unix_ms <= %s"), (cutoff,))
            return int(cur.rowcount or 0), ApprovalStatus.OK

        count, status = self._run(body)
        return int(count or 0), status


def _clean_approval_id(value: Any) -> Optional[str]:
    if type(value) is not str or not _APPROVAL_ID_RE.match(value):
        return None
    return value


# --- production accessor (feature-flagged; no runtime path uses it yet) --------------------

_STORE_LOCK = threading.Lock()
_STORE: Optional[PostgresApprovalStore] = None


class PostgresOriginSessionRegistry:
    """Cross-process liveness of V14.2 local sessions (V14.3.2).

    The process that owns a local session publishes "opened" / "revoked" (see
    ``local_identity.add_session_observer``); the approving process looks the session up.
    Identity fields are written once (a re-publish can never rebind owner / enrollment) and
    revocation is sticky. Lookups raise OriginCheckUnavailable when the store cannot be read,
    so an outage never looks like a definite answer."""

    def __init__(self, manager: Any, *, table: str = DEFAULT_ORIGIN_TABLE,
                 clock: Callable[[], float] = time.time) -> None:
        if not valid_table_name(table):
            raise ValueError("invalid origin session table name")
        self._db = manager
        self._table = table
        self._clock = clock

    def _sql(self, text: str):
        from psycopg2 import sql
        return sql.SQL(text).format(t=sql.Identifier(self._table))

    def _execute(self, query, params: Tuple[Any, ...], fetch: bool = False):
        conn = self._db.get_connection() if self._db is not None else None
        if not conn:
            raise OriginCheckUnavailable("ORIGIN_REGISTRY_UNAVAILABLE")
        cur = None
        try:
            cur = conn.cursor()
            cur.execute(query, params)
            row = cur.fetchone() if fetch else None
            conn.commit()
            return row
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise OriginCheckUnavailable("ORIGIN_REGISTRY_ERROR")
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass
            self._db.release_connection(conn)

    def ensure_schema(self) -> bool:
        try:
            for stmt in origin_session_ddl(self._table):
                self._execute(stmt, ())
            return True
        except OriginCheckUnavailable:
            return False

    def publish(self, event: str, session: OriginSession) -> None:
        if type(session) is not OriginSession or session.channel not in LOCAL_ORIGIN_CHANNELS:
            return
        for value in (session.session_id, session.owner_id, session.enrollment_id):
            if _clean_id(value) is None:
                return
        now_ms = int(self._clock() * 1000)
        revoked = bool(session.revoked) or event == "revoked"
        self._execute(
            self._sql("INSERT INTO {t} (session_id, owner_id, channel, enrollment_id, expires_unix_ms, revoked, "
                      "updated_unix_ms) VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (session_id) DO UPDATE SET "
                      "revoked = {t}.revoked OR EXCLUDED.revoked, updated_unix_ms = EXCLUDED.updated_unix_ms"),
            (session.session_id, session.owner_id, session.channel, session.enrollment_id,
             int(float(session.expires_at) * 1000), revoked, now_ms),
        )

    def observer(self) -> Callable[[str, OriginSession], None]:
        """A local_identity session observer that publishes here (raises are swallowed there)."""
        return self.publish

    def lookup(self, session_id: str) -> Optional[OriginSession]:
        sid = _clean_id(session_id)
        if sid is None:
            return None
        row = self._execute(self._sql("SELECT owner_id, channel, session_id, enrollment_id, expires_unix_ms, revoked "
                                      "FROM {t} WHERE session_id = %s"), (sid,), fetch=True)
        if row is None:
            return None
        return OriginSession(str(row[0]), str(row[1]), str(row[2]), str(row[3]), int(row[4]) / 1000.0, bool(row[5]))

    def purge(self, retention_seconds: float = PURGE_RETENTION_SECONDS) -> None:
        cutoff = int(self._clock() * 1000) - int(max(0.0, float(retention_seconds)) * 1000)
        self._execute(self._sql("DELETE FROM {t} WHERE expires_unix_ms <= %s"), (cutoff,))


def production_origin_validator(registry: Optional[PostgresOriginSessionRegistry], *,
                                enrollment_loader: Optional[Callable[[], Dict[str, Any]]] = None,
                                clock: Callable[[], float] = time.time) -> OriginValidator:
    """Origin validator backed by the canonical V14.2 identity (local_identity.verify_origin):
    current DPAPI enrollment + owner + enrollment id + live session (this process first,
    then the origin registry). Unknown / revoked / changed origins return False (the store
    INVALIDATES); an unreadable registry raises (the store refuses without invalidating)."""

    def validate(req: ApprovalRequest) -> bool:
        ok, reason = verify_origin(req.owner_id, req.origin_channel, req.origin_session_id,
                                   req.origin_enrollment_id,
                                   session_lookup=registry.lookup if registry is not None else None,
                                   enrollment_loader=enrollment_loader, clock=clock)
        if reason == "SESSION_LOOKUP_FAILED":
            raise OriginCheckUnavailable(reason)
        if not ok:
            security_audit.record("APPROVAL", "DENY", f"ORIGIN_{reason}"[:48], approval=req.approval_id)
        return ok

    return validate


_REGISTRY: Optional[PostgresOriginSessionRegistry] = None


def get_origin_session_registry() -> Tuple[Optional[PostgresOriginSessionRegistry], ApprovalStatus]:
    """The production origin registry, or (None, DISABLED) while the flag is off."""
    global _REGISTRY
    if not approvals_enabled():
        return None, ApprovalStatus.DISABLED
    with _STORE_LOCK:
        if _REGISTRY is None:
            from database.postgres_db import postgres_manager
            registry = PostgresOriginSessionRegistry(postgres_manager)
            if not registry.ensure_schema():
                return None, ApprovalStatus.STORE_UNAVAILABLE
            _REGISTRY = registry
        return _REGISTRY, ApprovalStatus.OK


MAINTENANCE_INTERVAL_S = 60.0
_MAINT_LOCK = threading.Lock()
_MAINT_LAST = 0.0


def maintain_approvals(*, force: bool = False, clock: Callable[[], float] = time.monotonic) -> bool:
    """V14.5: bounded, throttled lifecycle maintenance of the canonical stores.

    Applies the stores' own retention contract: PENDING / APPROVED rows past their TTL become
    EXPIRED (never executable), and rows (and origin-session rows) expired for longer than
    PURGE_RETENTION_SECONDS are deleted. Live requests are never touched (every request expires
    within MAX_TTL_SECONDS). At most once per MAINTENANCE_INTERVAL_S per process; never raises;
    a no-op while the feature flag is off. Returns True when it ran."""
    global _MAINT_LAST
    if not approvals_enabled():
        return False
    now = clock()
    with _MAINT_LOCK:
        if not force and _MAINT_LAST and now - _MAINT_LAST < MAINTENANCE_INTERVAL_S:
            return False
        _MAINT_LAST = now
    with _STORE_LOCK:
        store, registry = _STORE, _REGISTRY
    try:
        if store is not None:
            store.expire_due()
            store.purge()
        if registry is not None:
            registry.purge()
    except Exception:
        return False
    return True


def get_approval_store(origin_validator: Optional[OriginValidator] = None
                       ) -> Tuple[Optional[PostgresApprovalStore], ApprovalStatus]:
    """The canonical store, or (None, DISABLED) while DOOM_V14_APPROVALS_ENABLED is not '1'.

    Schema initialization (V14.3.2 decision): lazy and idempotent on first use with the flag
    on, like the V8.7 ledger store — CREATE ... IF NOT EXISTS only, never at import time,
    never while the flag is off. The production store re-validates local origins with
    ``production_origin_validator`` unless a validator is supplied."""
    global _STORE
    if not approvals_enabled():
        return None, ApprovalStatus.DISABLED
    if origin_validator is None:
        registry, status = get_origin_session_registry()
        if registry is None:
            return None, status
        origin_validator = production_origin_validator(registry)
    with _STORE_LOCK:
        if _STORE is None:
            from database.postgres_db import postgres_manager
            store = PostgresApprovalStore(postgres_manager, origin_validator=origin_validator)
            if not store.ensure_schema():
                return None, ApprovalStatus.STORE_UNAVAILABLE
            _STORE = store
        result = _STORE
    maintain_approvals()
    return result, ApprovalStatus.OK


def reset_approval_store_for_tests() -> None:
    global _STORE, _REGISTRY
    with _STORE_LOCK:
        _STORE = None
        _REGISTRY = None
