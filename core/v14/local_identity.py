"""V14.2 trusted local identity for voice / console input (design: DOOM_V14_2_IDENTITY_DESIGN.md).

Trust source: an owner enrollment protected with Windows DPAPI (user scope), created
explicitly by the owner:

    python -m core.v14.local_identity enroll --owner <owner_id>

Only the enrolling Windows account can decrypt it; its owner must equal the configured
DOOM owner (proactive.config.OWNER_ID — the same owner the ASK unlock issues).

Per process and channel the resolver opens a local session (random session id, 12 h TTL)
and hands out an opaque grant signed with a process-ephemeral HMAC key. Every request
consumes a single-use ticket. Anything invalid fails closed with a fixed reason code;
no identity material is ever logged, printed or placed in errors. There is no network,
HTTP or IPC surface: the resolver is in-process only.
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from core.v14 import security_audit

CHANNELS = frozenset({"voice", "console"})
SESSION_TTL_SECONDS = 12 * 3600
MAX_SESSIONS = 16
MAX_TICKETS = 256
SCHEMA_VERSION = 1


class IdentityRefused(Exception):
    """Fixed reason code only; never carries identity material."""


# --- enrollment (DPAPI) ---------------------------------------------------------------------

def enrollment_path() -> str:
    override = (os.getenv("DOOM_LOCAL_IDENTITY_PATH") or "").strip()
    if override:
        return override
    local = os.getenv("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(local, "DOOM", "local_identity.dpapi")


def _configured_owner() -> str:
    from proactive.config import OWNER_ID
    return str(OWNER_ID or "").strip()


def _protect(plain: bytes) -> bytes:
    from proactive.vault import _dpapi_protect
    return _dpapi_protect(plain)


def _unprotect(cipher: bytes) -> bytes:
    from proactive.vault import _dpapi_unprotect
    return _dpapi_unprotect(cipher)


def enroll(owner_id: str, path: Optional[str] = None) -> str:
    """Owner-only, explicit: write the DPAPI-protected enrollment. Returns a status word."""
    owner = str(owner_id or "").strip()
    if not owner or len(owner) > 64 or "\x00" in owner:
        raise IdentityRefused("INVALID_OWNER")
    if owner != _configured_owner():
        raise IdentityRefused("OWNER_NOT_CONFIGURED_OWNER")
    payload = {"v": SCHEMA_VERSION, "owner_id": owner, "os_user": getpass.getuser(),
               "enrollment_id": secrets.token_hex(16), "enrolled_at": int(time.time())}
    target = path or enrollment_path()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = target + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(_protect(json.dumps(payload).encode("utf-8")))
    os.replace(tmp, target)
    security_audit.record("LOCAL_IDENTITY", "ALLOW", "ENROLLED")
    return "ENROLLED"


def load_enrollment(path: Optional[str] = None) -> Dict[str, object]:
    """Decrypt and validate the enrollment for the *current* OS user; raise IdentityRefused."""
    target = path or enrollment_path()
    if not os.path.isfile(target):
        raise IdentityRefused("LOCAL_IDENTITY_NOT_ENROLLED")
    try:
        with open(target, "rb") as fh:
            data = json.loads(_unprotect(fh.read()).decode("utf-8"))
    except IdentityRefused:
        raise
    except Exception:
        raise IdentityRefused("LOCAL_IDENTITY_UNREADABLE")  # other OS user / corrupt / not DPAPI
    if not isinstance(data, dict) or data.get("v") != SCHEMA_VERSION:
        raise IdentityRefused("LOCAL_IDENTITY_UNREADABLE")
    if not str(data.get("enrollment_id") or ""):
        raise IdentityRefused("LOCAL_IDENTITY_UNREADABLE")
    # Defense in depth only: getpass.getuser() derives from the environment/process state and is
    # NOT a security boundary. The Windows account binding is enforced by user-scoped DPAPI above.
    if str(data.get("os_user") or "") != getpass.getuser():
        raise IdentityRefused("OS_USER_MISMATCH")
    return data


def enrollment_fingerprint(path: Optional[str] = None) -> Optional[str]:
    """SHA-256 of the enrollment file's exact (encrypted) bytes, or None if it is missing or
    unreadable. Used to detect revocation / replacement without decrypting on every request:
    any byte change forces a full DPAPI reload and validation."""
    try:
        with open(path or enrollment_path(), "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


# --- resolver ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class LocalGrant:
    """Opaque, in-process credential for one local session. repr hides the token."""
    token: str

    def __repr__(self) -> str:
        return "LocalGrant(<redacted>)"


@dataclass
class _Session:
    owner_id: str
    session_id: str
    channel: str
    expires_at: float
    enrollment_id: str = ""
    enrollment_fp: Optional[str] = None
    revoked: bool = False


# --- V14.3.2: read-only origin description + session observers (additive) ----------------------

@dataclass(frozen=True)
class OriginSession:
    """Public, non-secret description of a local session. Carries no grant, ticket, key or
    enrollment payload — only what an approval needs to re-validate its origin."""
    owner_id: str
    channel: str
    session_id: str
    enrollment_id: str
    expires_at: float
    revoked: bool = False


SessionObserver = Callable[[str, OriginSession], None]
_OBSERVERS: List[SessionObserver] = []
_OBSERVERS_LOCK = threading.Lock()


def add_session_observer(observer: SessionObserver) -> None:
    """Be told when a local session opens or is revoked ("opened" / "revoked"). Observers
    must not raise; failures are swallowed so identity resolution never depends on them."""
    with _OBSERVERS_LOCK:
        if observer not in _OBSERVERS:
            _OBSERVERS.append(observer)


def remove_session_observer(observer: SessionObserver) -> None:
    with _OBSERVERS_LOCK:
        if observer in _OBSERVERS:
            _OBSERVERS.remove(observer)


def _describe(session: "_Session") -> OriginSession:
    return OriginSession(session.owner_id, session.channel, session.session_id, session.enrollment_id,
                         float(session.expires_at), bool(session.revoked))


def _notify(event: str, session: "_Session") -> None:
    with _OBSERVERS_LOCK:
        observers = list(_OBSERVERS)
    if not observers:
        return
    info = _describe(session)
    for observer in observers:
        try:
            observer(event, info)
        except Exception:
            security_audit.record("LOCAL_IDENTITY", "DENY", "OBSERVER_ERROR", session_event=event)


class LocalIdentityResolver:
    """The single canonical resolution path for voice / console identity."""

    def __init__(self, enrollment_loader: Optional[Callable[[], Dict[str, object]]] = None,
                 clock: Callable[[], float] = time.time, ttl: float = SESSION_TTL_SECONDS,
                 session_id_factory: Optional[Callable[[], str]] = None,
                 enrollment_fingerprint_fn: Optional[Callable[[], Optional[str]]] = None):
        self._loader = enrollment_loader or load_enrollment
        # R1: revocation check on every ticket issue / redemption. The default (DPAPI file)
        # loader uses a byte-exact fingerprint; a loader without one is fully re-validated
        # on every check (secure default).
        if enrollment_fingerprint_fn is not None:
            self._fingerprint = enrollment_fingerprint_fn
        else:
            self._fingerprint = enrollment_fingerprint if enrollment_loader is None else None
        self._clock = clock
        self._ttl = ttl
        # Production: random per session. Tests may inject a deterministic factory (like the clock).
        self._new_session_id = session_id_factory or (lambda: hashlib.sha256(secrets.token_bytes(32)).hexdigest())
        self._key = secrets.token_bytes(32)          # process-ephemeral; never persisted or printed
        self._lock = threading.Lock()
        self._sessions: "OrderedDict[str, _Session]" = OrderedDict()
        self._tickets: "OrderedDict[str, str]" = OrderedDict()   # ticket -> session_id (unused only)

    # grants
    def _sign(self, s: _Session) -> str:
        msg = f"{s.owner_id}|{s.session_id}|{s.channel}|{int(s.expires_at)}|{s.enrollment_id}".encode("utf-8")
        return hmac.new(self._key, msg, hashlib.sha256).hexdigest()

    def open_session(self, channel: str) -> LocalGrant:
        if channel not in CHANNELS:
            raise IdentityRefused("CHANNEL_NOT_LOCAL")
        fp_before = self._fingerprint() if self._fingerprint else None
        enrollment = self._loader()
        if self._fingerprint and self._fingerprint() != fp_before:
            raise IdentityRefused("ENROLLMENT_CHANGED")  # changed while loading: do not bind
        owner = str(enrollment.get("owner_id") or "")
        if not owner or owner != _configured_owner():
            raise IdentityRefused("OWNER_MISMATCH")
        session = _Session(owner, str(self._new_session_id()), channel, self._clock() + self._ttl,
                           enrollment_id=str(enrollment.get("enrollment_id") or ""), enrollment_fp=fp_before)
        with self._lock:
            self._sessions[session.session_id] = session
            while len(self._sessions) > MAX_SESSIONS:
                self._sessions.popitem(last=False)
        security_audit.record("LOCAL_IDENTITY", "ALLOW", "SESSION_OPENED", channel=channel)
        _notify("opened", session)
        return LocalGrant(f"{session.session_id}.{self._sign(session)}")

    def _check_enrollment(self, session: _Session) -> None:
        """R1: the enrollment this session was opened under must still be present, readable
        and unchanged. Otherwise the session is permanently revoked and the request refused,
        so a running process stops authenticating without a restart."""
        if self._fingerprint is not None:
            fp = self._fingerprint()
            if fp is not None and fp == session.enrollment_fp:
                return  # byte-identical enrollment, already validated for this session
        else:
            fp = None
        try:
            enrollment = self._loader()
        except IdentityRefused as exc:
            session.revoked = True
            security_audit.record("LOCAL_IDENTITY", "DENY", str(exc), channel=session.channel, phase="revocation_check")
            _notify("revoked", session)
            raise
        if (str(enrollment.get("enrollment_id") or "") != session.enrollment_id
                or str(enrollment.get("owner_id") or "") != session.owner_id
                or session.owner_id != _configured_owner()):
            session.revoked = True
            security_audit.record("LOCAL_IDENTITY", "DENY", "ENROLLMENT_CHANGED", channel=session.channel)
            _notify("revoked", session)
            raise IdentityRefused("ENROLLMENT_CHANGED")
        session.enrollment_fp = fp  # same enrollment, re-validated (e.g. identical blob rewritten)

    def issue_ticket(self, grant: LocalGrant) -> str:
        session = self._verify(grant)
        self._check_enrollment(session)
        ticket = secrets.token_hex(16)
        with self._lock:
            self._tickets[ticket] = session.session_id
            while len(self._tickets) > MAX_TICKETS:
                self._tickets.popitem(last=False)
        return ticket

    def resolve(self, grant: LocalGrant, ticket: str, channel: str):
        """Consume ``ticket`` and return an ExecutionIdentity, or raise IdentityRefused."""
        from orchestration.executor import ExecutionIdentity, validate_execution_identity
        if channel not in CHANNELS:
            raise IdentityRefused("CHANNEL_NOT_LOCAL")
        session = self._verify(grant)
        if session.channel != channel:
            raise IdentityRefused("CHANNEL_MISMATCH")
        self._check_enrollment(session)  # R1: an already-issued ticket cannot outlive revocation
        with self._lock:
            owner_of_ticket = self._tickets.pop(str(ticket or ""), None)
        if owner_of_ticket is None:
            raise IdentityRefused("TICKET_REPLAYED_OR_UNKNOWN")
        if owner_of_ticket != session.session_id:
            raise IdentityRefused("TICKET_SESSION_MISMATCH")
        identity = ExecutionIdentity(owner_id=session.owner_id, session_id=session.session_id, computer_session_id="")
        if validate_execution_identity(identity) is not None:
            raise IdentityRefused("IDENTITY_INVALID")
        return identity

    def _verify(self, grant: LocalGrant) -> _Session:
        token = getattr(grant, "token", "") if isinstance(grant, LocalGrant) else ""
        session_id, _, mac = str(token).partition(".")
        with self._lock:
            session = self._sessions.get(session_id)
        if session is None or not mac or not hmac.compare_digest(mac, self._sign(session)):
            raise IdentityRefused("GRANT_INVALID")
        if session.revoked:
            raise IdentityRefused("GRANT_REVOKED")
        if session.expires_at <= self._clock():
            raise IdentityRefused("GRANT_EXPIRED")
        return session

    def revoke_all(self) -> None:
        with self._lock:
            revoked = [s for s in self._sessions.values() if not s.revoked]
            for s in self._sessions.values():
                s.revoked = True
            self._tickets.clear()
        for s in revoked:
            _notify("revoked", s)

    def session_status(self, session_id: str) -> Optional[OriginSession]:
        """V14.3.2: read-only description of a session held by THIS process, or None."""
        with self._lock:
            session = self._sessions.get(str(session_id or ""))
            return _describe(session) if session is not None else None

    def state_sizes(self) -> Tuple[int, int]:
        with self._lock:
            return len(self._sessions), len(self._tickets)


# --- process-level channel identity (used by core.commands) -------------------------------------

_LOCK = threading.Lock()
_RESOLVER: Optional[LocalIdentityResolver] = None
_GRANTS: Dict[str, LocalGrant] = {}
_ATEXIT = False


def _resolver() -> LocalIdentityResolver:
    global _RESOLVER, _ATEXIT
    with _LOCK:
        if _RESOLVER is None:
            _RESOLVER = LocalIdentityResolver()
            if not _ATEXIT:
                import atexit
                atexit.register(reset_local_identity)
                _ATEXIT = True
        return _RESOLVER


def identity_for_local_request(source: str):
    """(ExecutionIdentity, "OK") for a trusted local request, else (None, reason_code).

    ``source`` is the existing input source ("voice" or "text"); nothing the caller
    supplies can choose the owner or the session."""
    channel = "voice" if source == "voice" else "console" if source == "text" else ""
    try:
        resolver = _resolver()
        with _LOCK:
            grant = _GRANTS.get(channel)
        try:
            ticket = resolver.issue_ticket(grant) if grant is not None else None
        except IdentityRefused:
            ticket = None                      # expired / revoked grant: reopen once
        if ticket is None:
            grant = resolver.open_session(channel)
            with _LOCK:
                _GRANTS[channel] = grant
            ticket = resolver.issue_ticket(grant)
        return resolver.resolve(grant, ticket, channel), "OK"
    except IdentityRefused as exc:
        reason = str(exc) or "IDENTITY_REFUSED"
    except Exception as exc:  # never leak details
        reason = f"IDENTITY_ERROR_{type(exc).__name__}"[:48]
    security_audit.record("LOCAL_IDENTITY", "DENY", reason, channel=channel or "unknown")
    return None, reason


def reset_local_identity() -> None:
    """Shutdown / restart: revoke every local session and drop the process key."""
    global _RESOLVER
    with _LOCK:
        resolver, _RESOLVER = _RESOLVER, None
        _GRANTS.clear()
    if resolver is not None:
        resolver.revoke_all()


def use_local_identity_resolver_for_tests(resolver: Optional[LocalIdentityResolver]) -> None:
    """Tests: install a resolver (e.g. with an in-memory enrollment loader) — it still goes
    through grants, tickets and owner checks — or None to reset."""
    global _RESOLVER
    reset_local_identity()
    with _LOCK:
        _RESOLVER = resolver


def local_session_info(session_id: str) -> Optional[OriginSession]:
    """V14.3.3: public, non-secret description of a local session held by THIS process, or None."""
    with _LOCK:
        resolver = _RESOLVER
    return resolver.session_status(session_id) if resolver is not None else None


# --- V14.3.2: origin verification for cross-channel approvals -----------------------------------

OriginLookup = Callable[[str], Optional[OriginSession]]


def verify_origin(owner_id: str, channel: str, session_id: str, enrollment_id: str, *,
                  session_lookup: Optional[OriginLookup] = None,
                  enrollment_loader: Optional[Callable[[], Dict[str, object]]] = None,
                  clock: Callable[[], float] = time.time) -> Tuple[bool, str]:
    """Is a stored approval origin still the owner's live, enrolled local session?

    Re-reads the CURRENT enrollment through the canonical DPAPI loader (no second identity
    system): missing / corrupt / other-OS-user / re-enrolled / owner-changed all fail. The
    session must be live: first this process's resolver, otherwise ``session_lookup`` (the
    cross-process origin registry). Unknown sessions fail closed. Returns (ok, reason_code)."""
    if channel not in CHANNELS:
        return False, "CHANNEL_NOT_LOCAL"
    for value in (owner_id, session_id, enrollment_id):
        if type(value) is not str or not value or "\x00" in value or len(value) > 128:
            return False, "ORIGIN_INCOMPLETE"
    try:
        enrollment = (enrollment_loader or load_enrollment)()
    except IdentityRefused as exc:
        return False, str(exc) or "LOCAL_IDENTITY_UNREADABLE"
    except Exception:
        return False, "LOCAL_IDENTITY_UNREADABLE"
    configured = _configured_owner()
    enrolled_owner = str(enrollment.get("owner_id") or "")
    if not configured or enrolled_owner != configured or owner_id != configured:
        return False, "OWNER_MISMATCH"
    current = str(enrollment.get("enrollment_id") or "")
    if not current or not hmac.compare_digest(current, enrollment_id):
        return False, "ENROLLMENT_CHANGED"
    with _LOCK:
        resolver = _RESOLVER
    status = resolver.session_status(session_id) if resolver is not None else None
    if status is None and session_lookup is not None:
        try:
            status = session_lookup(session_id)
        except Exception:
            return False, "SESSION_LOOKUP_FAILED"
    if status is None:
        return False, "SESSION_UNKNOWN"
    if status.revoked:
        return False, "SESSION_REVOKED"
    if status.expires_at <= clock():
        return False, "SESSION_EXPIRED"
    if (status.owner_id, status.channel, status.session_id) != (owner_id, channel, session_id):
        return False, "SESSION_MISMATCH"
    if not hmac.compare_digest(str(status.enrollment_id or ""), enrollment_id):
        return False, "ENROLLMENT_CHANGED"
    return True, "OK"


# --- owner CLI ----------------------------------------------------------------------------------

def _main(argv) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="DOOM V14.2 trusted local identity (owner use only)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("enroll", help="enroll this Windows account as the DOOM owner device")
    e.add_argument("--owner", required=True)
    sub.add_parser("status", help="check the enrollment (prints status words only)")
    sub.add_parser("revoke", help="delete the enrollment")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "enroll":
            print(enroll(args.owner))
        elif args.cmd == "status":
            data = load_enrollment()
            print("ENROLLED" if data.get("owner_id") == _configured_owner() else "OWNER_MISMATCH")
        elif args.cmd == "revoke":
            path = enrollment_path()
            if os.path.isfile(path):
                os.remove(path)
            print("REVOKED")
        return 0
    except IdentityRefused as exc:
        print(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
