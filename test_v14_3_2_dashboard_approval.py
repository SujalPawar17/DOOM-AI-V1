"""V14.3.2 — trusted origin (V14.2 identity) + dashboard approval.

DB-backed tests use isolated, randomly named tables (created and dropped per run; the
canonical tables are never touched) and skip without PostgreSQL. HTTP tests go through the
real V14.1 boundary with a patched ASK session row (as test_v14_1_security.py does).
Nothing is executed: approval never reaches the executor, filesystem, browser or computer.
"""

import getpass
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import dashboard.ask_session as ask_session  # noqa: E402
import dashboard.server as dash  # noqa: E402
from core.v14 import approvals as ap  # noqa: E402
from core.v14 import local_identity as li  # noqa: E402
from core.v14 import security_audit  # noqa: E402
from core.v14.approvals import ApprovalStatus as S  # noqa: E402
from proactive.config import OWNER_ID  # noqa: E402

OWNER = str(OWNER_ID)
DASH_ORIGIN = "http://localhost:8000"
RAW = "v1432-raw-session-token"
CSRF = "v1432-csrf-token-value"
SESSION_HASH = ask_session.hash_session_token(RAW)
ENROLLMENT = "e" * 32


def _row(owner=OWNER):
    return {"owner_id": owner, "session_id_hash": SESSION_HASH, "csrf_token": CSRF,
            "expires_at": time.time() + 3600, "revoked_at": None}


def mem_enrollment(enrollment_id=ENROLLMENT, owner=OWNER):
    return {"v": 1, "owner_id": owner, "os_user": getpass.getuser(), "enrollment_id": enrollment_id}


def fs_subject(action="WRITE_FILE", path="notes/plan.txt", content="SECRET-FILE-BODY", dest=None):
    params = {"path": path}
    if action == "WRITE_FILE":
        params["content"] = content
    if dest:
        params["dest_path"] = dest
    return {"capability": "filesystem", "action": action, "parameters": params}


def _boom(*_a, **_k):
    raise AssertionError("execution path reached during approval")


def _pg():
    try:
        from database.postgres_db import postgres_manager
    except Exception:
        return None
    return postgres_manager if getattr(postgres_manager, "_connected", False) else None


MANAGER = _pg()


class DirectManager:
    def __init__(self, base):
        self._params = base._get_connection_params()

    def get_connection(self):
        import psycopg2
        return psycopg2.connect(**self._params)

    def release_connection(self, conn):
        try:
            conn.close()
        except Exception:
            pass


class DownManager:
    def get_connection(self):
        return None

    def release_connection(self, conn):
        pass


def _drop(db, *tables):
    from psycopg2 import sql
    conn = db.get_connection()
    try:
        cur = conn.cursor()
        for t in tables:
            cur.execute(sql.SQL("DROP TABLE IF EXISTS {t}").format(t=sql.Identifier(t)))
        conn.commit()
    finally:
        db.release_connection(conn)


def _exec(db, table, query, params=()):
    from psycopg2 import sql
    conn = db.get_connection()
    try:
        cur = conn.cursor()
        cur.execute(sql.SQL(query).format(t=sql.Identifier(table)), params)
        rows = cur.fetchall() if cur.description else None
        conn.commit()
        return rows
    finally:
        db.release_connection(conn)


# =============================================================================================
# 1. V14.2 identity accessor (no database)
# =============================================================================================

class TestOriginIdentity(unittest.TestCase):
    def setUp(self):
        self.enrollment = mem_enrollment()
        self.resolver = li.LocalIdentityResolver(enrollment_loader=lambda: self.enrollment)
        li.use_local_identity_resolver_for_tests(self.resolver)
        self.addCleanup(li.use_local_identity_resolver_for_tests, None)
        self.grant = self.resolver.open_session("voice")
        self.sid = self.grant.token.split(".", 1)[0]

    def verify(self, owner=OWNER, channel="voice", sid=None, enrollment=ENROLLMENT, loader=None, **kw):
        return li.verify_origin(owner, channel, sid or self.sid, enrollment,
                                enrollment_loader=loader or (lambda: self.enrollment), **kw)

    def test_I1_valid_origin_accepted(self):
        self.assertEqual(self.verify(), (True, "OK"))

    def test_I2_missing_enrollment_rejected(self):
        def missing():
            raise li.IdentityRefused("LOCAL_IDENTITY_NOT_ENROLLED")
        self.assertEqual(self.verify(loader=missing), (False, "LOCAL_IDENTITY_NOT_ENROLLED"))
        self.assertEqual(self.verify(loader=lambda: (_ for _ in ()).throw(OSError())),
                         (False, "LOCAL_IDENTITY_UNREADABLE"))

    def test_I3_reenrolled_or_changed_enrollment_rejected(self):
        self.enrollment = mem_enrollment("f" * 32)
        self.assertEqual(self.verify(), (False, "ENROLLMENT_CHANGED"))

    def test_I4_revoked_session_rejected(self):
        self.resolver.revoke_all()
        self.assertEqual(self.verify(), (False, "SESSION_REVOKED"))

    def test_I5_wrong_owner_rejected(self):
        self.assertEqual(self.verify(owner="intruder"), (False, "OWNER_MISMATCH"))
        self.enrollment = mem_enrollment(owner="intruder")
        self.assertEqual(self.verify(), (False, "OWNER_MISMATCH"))

    def test_I6_wrong_or_unknown_session_rejected(self):
        self.assertEqual(self.verify(sid="0" * 64), (False, "SESSION_UNKNOWN"))
        self.assertEqual(self.verify(channel="console"), (False, "SESSION_MISMATCH"))
        self.assertEqual(self.verify(channel="dashboard"), (False, "CHANNEL_NOT_LOCAL"))
        self.assertEqual(self.verify(enrollment=""), (False, "ORIGIN_INCOMPLETE"))

    def test_I7_expired_session_rejected(self):
        self.assertEqual(self.verify(clock=lambda: time.time() + li.SESSION_TTL_SECONDS + 5),
                         (False, "SESSION_EXPIRED"))

    def test_I8_cross_process_registry_lookup(self):
        li.use_local_identity_resolver_for_tests(None)  # this process does not know the session
        info = li.OriginSession(OWNER, "voice", "9" * 64, ENROLLMENT, time.time() + 600)
        self.assertEqual(self.verify(sid="9" * 64, session_lookup=lambda s: info if s == "9" * 64 else None),
                         (True, "OK"))
        revoked = li.OriginSession(OWNER, "voice", "9" * 64, ENROLLMENT, time.time() + 600, revoked=True)
        self.assertEqual(self.verify(sid="9" * 64, session_lookup=lambda s: revoked), (False, "SESSION_REVOKED"))
        other_enr = li.OriginSession(OWNER, "voice", "9" * 64, "d" * 32, time.time() + 600)
        self.assertEqual(self.verify(sid="9" * 64, session_lookup=lambda s: other_enr), (False, "ENROLLMENT_CHANGED"))

        def down(_s):
            raise RuntimeError("db down")
        self.assertEqual(self.verify(sid="9" * 64, session_lookup=down), (False, "SESSION_LOOKUP_FAILED"))

    def test_I9_real_dpapi_missing_corrupt_reenrolled(self):
        tmp = tempfile.mkdtemp(prefix="doom_v1432_")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "local_identity.dpapi")
        loader = lambda: li.load_enrollment(path)  # noqa: E731  canonical DPAPI loader
        self.assertEqual(self.verify(loader=loader)[1], "LOCAL_IDENTITY_NOT_ENROLLED")
        li.enroll(OWNER, path)
        real_id = li.load_enrollment(path)["enrollment_id"]
        self.assertEqual(li.verify_origin(OWNER, "voice", self.sid, real_id, enrollment_loader=loader)[1],
                         "ENROLLMENT_CHANGED", "the session was opened under a different enrollment")
        self.assertEqual(self.verify(loader=loader)[1], "ENROLLMENT_CHANGED")
        blob = bytearray(open(path, "rb").read())
        blob[len(blob) // 2] ^= 0xFF
        open(path, "wb").write(bytes(blob))
        self.assertEqual(self.verify(loader=loader)[1], "LOCAL_IDENTITY_UNREADABLE")
        li.enroll(OWNER, path)                  # re-enroll: a new enrollment id
        self.assertNotEqual(li.load_enrollment(path)["enrollment_id"], real_id)
        self.assertEqual(li.verify_origin(OWNER, "voice", self.sid, real_id, enrollment_loader=loader)[1],
                         "ENROLLMENT_CHANGED")

    def test_I10_observers_get_public_description_only(self):
        events = []
        obs = lambda e, info: events.append((e, info))  # noqa: E731
        li.add_session_observer(obs)
        self.addCleanup(li.remove_session_observer, obs)
        grant = self.resolver.open_session("console")
        self.resolver.revoke_all()
        kinds = [e for e, _ in events]
        self.assertIn("opened", kinds)
        self.assertIn("revoked", kinds)
        for _e, info in events:
            self.assertIs(type(info), li.OriginSession)
            self.assertNotIn(grant.token, repr(info))
            self.assertEqual(set(info.__dataclass_fields__),
                             {"owner_id", "channel", "session_id", "enrollment_id", "expires_at", "revoked"})

    def test_I11_observer_failure_never_breaks_identity(self):
        def broken(_e, _i):
            raise RuntimeError("observer bug")
        li.add_session_observer(broken)
        self.addCleanup(li.remove_session_observer, broken)
        self.assertIsNotNone(self.resolver.open_session("console"))


# =============================================================================================
# 2. Database-backed: registry, store policy and the HTTP routes
# =============================================================================================

@unittest.skipUnless(MANAGER is not None, "PostgreSQL not available")
class DBBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tag = secrets.token_hex(5)
        cls.req_table, cls.reg_table = f"t1432r_{tag}", f"t1432s_{tag}"
        cls.db = DirectManager(MANAGER)
        assert ap.PostgresApprovalStore(cls.db, table=cls.req_table).ensure_schema()
        assert ap.PostgresOriginSessionRegistry(cls.db, table=cls.reg_table).ensure_schema()

    @classmethod
    def tearDownClass(cls):
        _drop(cls.db, cls.req_table, cls.reg_table)

    def setUp(self):
        self.enrollment = mem_enrollment()
        self.resolver = li.LocalIdentityResolver(enrollment_loader=lambda: self.enrollment)
        li.use_local_identity_resolver_for_tests(self.resolver)
        self.addCleanup(li.use_local_identity_resolver_for_tests, None)
        self.registry = ap.PostgresOriginSessionRegistry(self.db, table=self.reg_table)
        self.store = self.make_store()
        self.voice_sid = self.resolver.open_session("voice").token.split(".", 1)[0]
        self.console_sid = self.resolver.open_session("console").token.split(".", 1)[0]

    def make_store(self, registry=None, db=None):
        validator = ap.production_origin_validator(registry or self.registry,
                                                   enrollment_loader=lambda: self.enrollment)
        return ap.PostgresApprovalStore(db or self.db, table=self.req_table, origin_validator=validator)

    def create(self, channel="voice", sid=None, action="filesystem.WRITE_FILE", subject=None, owner=OWNER,
               enrollment=ENROLLMENT, risk="MEDIUM", store=None):
        sid = sid or (self.voice_sid if channel == "voice" else self.console_sid if channel == "console"
                      else SESSION_HASH)
        return (store or self.store).create(owner_id=owner, origin_channel=channel, origin_session_id=sid,
                                            origin_enrollment_id=enrollment if channel != "dashboard" else "",
                                            subject_kind="v8_plan", action=action, risk=risk,
                                            subject=subject or fs_subject())

    def row(self, approval_id):
        rows = _exec(self.db, self.req_table, "SELECT state, origin_session_id, approver_session_id, "
                                              "approver_channel, authorization_hash FROM {t} WHERE approval_id = %s",
                     (approval_id,))
        return rows[0] if rows else None

    def insert_raw(self, **kw):
        """Insert a row that bypasses create() policy (simulates tampering / an old row)."""
        subject = kw.get("subject") or fs_subject()
        canonical = ap.canonical_subject(subject)
        now = int(time.time() * 1000)
        aid = secrets.token_hex(16)
        _exec(self.db, self.req_table,
              "INSERT INTO {t} (approval_id, owner_id, origin_channel, origin_session_id, origin_enrollment_id, "
              "subject_kind, action, risk, subject, subject_hash, state, created_unix_ms, expires_unix_ms) "
              "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'PENDING',%s,%s)",
              (aid, OWNER, kw.get("channel", "voice"), kw.get("sid", self.voice_sid), ENROLLMENT, "v8_plan",
               kw["action"], kw.get("risk", "MEDIUM"), canonical, ap._hash_text("v8_plan", canonical),
               now, now + 120_000))
        return aid


class TestRegistry(DBBase):
    def test_R1_publish_lookup_and_sticky_revoke(self):
        info = li.OriginSession(OWNER, "voice", "1" * 64, ENROLLMENT, time.time() + 600)
        self.registry.publish("opened", info)
        found = self.registry.lookup("1" * 64)
        self.assertEqual((found.owner_id, found.channel, found.enrollment_id, found.revoked),
                         (OWNER, "voice", ENROLLMENT, False))
        self.registry.publish("revoked", info)
        self.registry.publish("opened", info)  # a later re-publish can never un-revoke
        self.assertTrue(self.registry.lookup("1" * 64).revoked)
        self.assertIsNone(self.registry.lookup("2" * 64))

    def test_R2_republish_cannot_rebind_identity(self):
        self.registry.publish("opened", li.OriginSession(OWNER, "voice", "3" * 64, ENROLLMENT, time.time() + 600))
        self.registry.publish("opened", li.OriginSession("intruder", "voice", "3" * 64, "x" * 32, time.time() + 600))
        found = self.registry.lookup("3" * 64)
        self.assertEqual((found.owner_id, found.enrollment_id), (OWNER, ENROLLMENT))

    def test_R3_registry_rejects_non_local_or_malformed(self):
        self.registry.publish("opened", li.OriginSession(OWNER, "dashboard", "4" * 64, ENROLLMENT, time.time() + 9))
        self.registry.publish("opened", li.OriginSession(OWNER, "voice", "", ENROLLMENT, time.time() + 9))
        self.assertIsNone(self.registry.lookup("4" * 64))

    def test_R4_registry_outage_fails_closed_without_invalidating(self):
        li.use_local_identity_resolver_for_tests(None)   # force the cross-process path
        self.registry.publish("opened", li.OriginSession(OWNER, "voice", "5" * 64, ENROLLMENT, time.time() + 600))
        req, code = self.create(sid="5" * 64)
        self.assertEqual(code, S.OK)
        down = self.make_store(registry=ap.PostgresOriginSessionRegistry(DownManager(), table=self.reg_table))
        self.assertEqual(down.approve(req.approval_id, OWNER, approver_channel="dashboard",
                                      approver_session_id=SESSION_HASH)[1], S.ORIGIN_INVALID)
        self.assertEqual(self.row(req.approval_id)[0], "PENDING", "an outage is not a revocation")
        self.assertEqual(self.store.approve(req.approval_id, OWNER, approver_channel="dashboard",
                                            approver_session_id=SESSION_HASH)[1], S.OK)


class RouteBase(DBBase):
    def setUp(self):
        super().setUp()
        self.ask_row = _row()
        self._patches = [
            patch.object(ask_session.proactive_store, "get_ask_session",
                         side_effect=lambda h: self.ask_row if h == SESSION_HASH else None),
            patch.object(ap, "get_approval_store", side_effect=lambda *a, **k: (self.store, S.OK)),
            # nothing may execute during approval
            patch("orchestration.executor.execute_plan", side_effect=_boom),
            # every executor adapter entry point (fs / browser / computer) must stay unreached
            patch("orchestration.executor._default_fs", side_effect=_boom),
            patch("orchestration.executor._default_browser", side_effect=_boom),
            patch("orchestration.executor._default_computer", side_effect=_boom),
            patch("subprocess.run", side_effect=_boom), patch("subprocess.Popen", side_effect=_boom),
        ]
        for p in self._patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(self._patches)])
        self.client = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.client.cookies.set(ask_session.COOKIE_NAME, RAW)

    @staticmethod
    def headers(origin=DASH_ORIGIN, csrf=True):
        h = {"Origin": origin}
        if csrf:
            h["X-DOOM-CSRF"] = CSRF
        return h

    def approve(self, aid, client=None, **kw):
        return (client or self.client).post(f"/api/v14/approvals/{aid}/approve", headers=self.headers(**kw))

    def reject(self, aid, **kw):
        return self.client.post(f"/api/v14/approvals/{aid}/reject", headers=self.headers(**kw))


class TestDashboardRoutes(RouteBase):
    def test_D1_list_shows_safe_metadata_only(self):
        req, _ = self.create()
        r = self.client.get("/api/v14/approvals", headers={"Origin": DASH_ORIGIN})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["enabled"])
        item = next(i for i in body["approvals"] if i["approval_id"] == req.approval_id)
        self.assertEqual(set(item), {"approval_id", "action", "risk", "origin_channel", "created_unix_ms",
                                     "expires_unix_ms", "description"})
        self.assertEqual(item["description"]["summary"], "Write 16 bytes to notes/plan.txt")
        raw = r.text
        for leaked in ("SECRET-FILE-BODY", ENROLLMENT, self.voice_sid, SESSION_HASH, CSRF, RAW,
                       req.subject_hash, "authorization"):
            self.assertNotIn(leaked, raw)

    def test_D2_unauthenticated_foreign_origin_and_csrf_rejected(self):
        req, _ = self.create()
        anon = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.assertEqual(anon.get("/api/v14/approvals", headers={"Origin": DASH_ORIGIN}).status_code, 401)
        self.assertEqual(anon.post(f"/api/v14/approvals/{req.approval_id}/approve",
                                   headers=self.headers()).status_code, 401)
        self.assertEqual(self.approve(req.approval_id, origin="http://evil.example").status_code, 403)
        self.assertEqual(self.approve(req.approval_id, csrf=False).status_code, 403)
        self.assertEqual(self.reject(req.approval_id, csrf=False).status_code, 403)
        self.assertEqual(self.client.get("/api/v14/approvals", headers={"Origin": "http://evil.example"}).status_code, 403)
        self.assertEqual(self.row(req.approval_id)[0], "PENDING")

    def test_D3_case1_voice_origin_dashboard_approval_allowed(self):
        req, _ = self.create()
        r = self.approve(req.approval_id)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"ok": True, "approval_id": req.approval_id, "status": "APPROVED", "executed": False})
        state, origin_sid, approver_sid, approver_channel, auth_hash = self.row(req.approval_id)
        self.assertEqual((state, origin_sid, approver_sid, approver_channel),
                         ("APPROVED", self.voice_sid, SESSION_HASH, "dashboard"))
        self.assertEqual(len(auth_hash), 64)
        self.assertNotIn(auth_hash, r.text)

    def test_D4_case2_wrong_owner_cannot_list_or_approve(self):
        req, _ = self.create(owner="someone_else", channel="dashboard", subject=fs_subject())
        listed = self.client.get("/api/v14/approvals", headers={"Origin": DASH_ORIGIN}).json()["approvals"]
        self.assertNotIn(req.approval_id, [i["approval_id"] for i in listed])
        r = self.approve(req.approval_id)
        self.assertEqual((r.status_code, r.json()["error"]), (404, "APPROVAL_NOT_FOUND"))
        self.assertEqual(self.row(req.approval_id)[0], "PENDING")

    def test_D5_body_owner_or_hash_is_never_authority(self):
        req, _ = self.create(owner="someone_else", channel="dashboard")
        r = self.client.post(f"/api/v14/approvals/{req.approval_id}/approve", headers=self.headers(),
                             json={"owner_id": "someone_else", "subject_hash": req.subject_hash,
                                   "approver_channel": "dashboard", "subject": fs_subject()})
        self.assertEqual(r.status_code, 404)

    def test_D6_case3_revoked_enrollment_invalidates(self):
        req, _ = self.create()
        def gone():
            raise li.IdentityRefused("LOCAL_IDENTITY_NOT_ENROLLED")
        self.store = ap.PostgresApprovalStore(self.db, table=self.req_table, origin_validator=ap.production_origin_validator(
            self.registry, enrollment_loader=gone))
        r = self.approve(req.approval_id)
        self.assertEqual((r.status_code, r.json()["error"]), (409, "APPROVAL_INVALIDATED"))
        self.assertEqual(self.row(req.approval_id)[0], "INVALIDATED")

    def test_D7_case4_reenrollment_invalidates_old_request(self):
        req, _ = self.create()
        self.enrollment = mem_enrollment("1" * 32)          # owner re-enrolled
        r = self.approve(req.approval_id)
        self.assertEqual(r.json()["error"], "APPROVAL_INVALIDATED")
        self.assertEqual(self.row(req.approval_id)[0], "INVALIDATED")

    def test_D8_session_revocation_invalidates(self):
        req, _ = self.create()
        self.resolver.revoke_all()
        self.assertEqual(self.approve(req.approval_id).json()["error"], "APPROVAL_INVALIDATED")

    def test_D9_case5_expired_rejected(self):
        clock = [time.time()]
        self.store = ap.PostgresApprovalStore(self.db, table=self.req_table, clock=lambda: clock[0],
                                              origin_validator=ap.production_origin_validator(
                                                  self.registry, enrollment_loader=lambda: self.enrollment))
        req, _ = self.create()
        clock[0] += ap.APPROVAL_TTL_SECONDS + 1
        r = self.approve(req.approval_id)
        self.assertEqual((r.status_code, r.json()["error"]), (409, "APPROVAL_EXPIRED"))

    def test_D10_case6_tampered_subject_or_hash_rejected(self):
        req, _ = self.create()
        _exec(self.db, self.req_table, "UPDATE {t} SET subject = %s WHERE approval_id = %s",
              (json.dumps(fs_subject(content="plan B")), req.approval_id))
        self.assertEqual(self.approve(req.approval_id).json()["error"], "APPROVAL_INVALIDATED")
        req2, _ = self.create()
        _exec(self.db, self.req_table, "UPDATE {t} SET subject_hash = %s WHERE approval_id = %s",
              ("0" * 64, req2.approval_id))
        self.assertEqual(self.approve(req2.approval_id).json()["error"], "APPROVAL_INVALIDATED")

    def test_D11_case9_console_origin_dashboard_approval(self):
        req, code = self.create(channel="console", action="filesystem.COPY_FILE",
                                subject=fs_subject("COPY_FILE", dest="notes/copy.txt"))
        self.assertEqual(code, S.OK)
        self.assertEqual(self.approve(req.approval_id).status_code, 200)

    def test_D12_case10_11_voice_and_console_can_never_approve(self):
        req, _ = self.create()
        for channel in ("voice", "console"):
            self.assertEqual(self.store.approve(req.approval_id, OWNER, approver_channel=channel,
                                                approver_session_id=self.voice_sid)[1], S.CHANNEL_NOT_ALLOWED)
            self.assertEqual(self.store.reject(req.approval_id, OWNER, approver_channel=channel,
                                               approver_session_id=self.voice_sid), S.CHANNEL_NOT_ALLOWED)
        self.assertEqual(self.row(req.approval_id)[0], "PENDING")

    def test_D13_case12_13_browser_and_computer_from_voice_denied(self):
        for action in ("browser.NAVIGATE", "browser.CLICK", "computer.CLICK", "computer.TYPE",
                       "filesystem.MOVE_FILE", "filesystem.DELETE_FILE"):
            cap, act = action.split(".")
            with self.subTest(action=action):
                subject = {"capability": cap, "action": act, "parameters": {"name": "Save"}}
                self.assertEqual(self.create(action=action, subject=subject)[1], S.ACTION_NOT_APPROVABLE)
                aid = self.insert_raw(action=action, subject=subject)   # an old / tampered row
                r = self.approve(aid)
                self.assertEqual(r.json()["error"], "APPROVAL_INVALIDATED")
                self.assertEqual(self.row(aid)[0], "INVALIDATED")

    def test_D14_browser_stays_off_and_cannot_be_approved_from_any_channel(self):
        from proactive.computer.policy import browser_allowed
        self.assertFalse(browser_allowed())
        self.assertNotIn("PROACTIVE_COMPUTER_BROWSER_ENABLED", {k for k, v in os.environ.items() if v})
        subject = {"capability": "browser", "action": "NAVIGATE", "parameters": {"url": "https://example.com"}}
        self.assertEqual(self.create(channel="dashboard", action="browser.NAVIGATE", subject=subject)[1],
                         S.ACTION_NOT_APPROVABLE)
        aid = self.insert_raw(action="browser.NAVIGATE", subject=subject, channel="dashboard", sid=SESSION_HASH)
        self.assertEqual(self.approve(aid).json()["error"], "APPROVAL_INVALIDATED")
        self.assertFalse(browser_allowed())

    def test_D15_reject_and_repeat_decisions(self):
        req, _ = self.create()
        r = self.reject(req.approval_id)
        self.assertEqual(r.json(), {"ok": True, "approval_id": req.approval_id, "status": "REJECTED", "executed": False})
        self.assertEqual(self.reject(req.approval_id).json()["error"], "APPROVAL_REJECTED")
        self.assertEqual(self.approve(req.approval_id).json()["error"], "APPROVAL_REJECTED")
        req2, _ = self.create()
        self.assertEqual(self.approve(req2.approval_id).status_code, 200)
        self.assertEqual(self.approve(req2.approval_id).json()["error"], "APPROVAL_INVALID_STATE")
        self.assertEqual(self.reject(req2.approval_id).json()["error"], "APPROVAL_INVALID_STATE")

    def test_D16_double_approval_race_one_winner(self):
        for _ in range(3):
            req, _ = self.create()
            barrier = threading.Barrier(2)
            codes = []

            def go():
                c = TestClient(dash.app, base_url=DASH_ORIGIN)
                c.cookies.set(ask_session.COOKIE_NAME, RAW)
                barrier.wait()
                codes.append(self.approve(req.approval_id, client=c).status_code)

            ts = [threading.Thread(target=go) for _ in range(2)]
            [t.start() for t in ts]
            [t.join(60) for t in ts]
            self.assertEqual(sorted(codes), [200, 409])

    def test_D17_audit_has_no_secrets(self):
        security_audit.clear_for_tests()
        req, _ = self.create()
        self.approve(req.approval_id)
        trail = json.dumps(security_audit.recent())
        self.assertIn("APPROVAL", trail)
        for leaked in ("SECRET-FILE-BODY", SESSION_HASH, CSRF, RAW, ENROLLMENT, self.voice_sid):
            self.assertNotIn(leaked, trail)

    def test_D18_unknown_or_malformed_id(self):
        for aid in ("f" * 32, "not-an-id!", "x" * 80):
            with self.subTest(aid=aid[:8]):
                self.assertIn(self.approve(aid).status_code, (404,))


class TestCrossProcess(DBBase):
    """A separate OS process plays the voice side: it opens a V14.2 voice session, publishes it
    to the origin registry and creates the request. This process (the dashboard) approves."""

    def test_X1_voice_process_to_dashboard_approval(self):
        li.use_local_identity_resolver_for_tests(None)  # the dashboard knows nothing in-process
        child = f"""
import sys, getpass; sys.path.insert(0, '.')
from core.v14 import local_identity as li, approvals as ap
from proactive.config import OWNER_ID
from database.postgres_db import postgres_manager as m
enr = {{"v": 1, "owner_id": OWNER_ID, "os_user": getpass.getuser(), "enrollment_id": "{ENROLLMENT}"}}
li.use_local_identity_resolver_for_tests(li.LocalIdentityResolver(enrollment_loader=lambda: enr))
reg = ap.PostgresOriginSessionRegistry(m, table="{self.reg_table}")
li.add_session_observer(reg.observer())
ident, code = li.identity_for_local_request("voice")
store = ap.PostgresApprovalStore(m, table="{self.req_table}",
    origin_validator=ap.production_origin_validator(reg, enrollment_loader=lambda: enr))
req, st = store.create(owner_id=ident.owner_id, origin_channel="voice", origin_session_id=ident.session_id,
    origin_enrollment_id="{ENROLLMENT}", subject_kind="v8_plan", action="filesystem.CREATE_DIRECTORY",
    risk="MEDIUM", subject={{"capability": "filesystem", "action": "CREATE_DIRECTORY", "parameters": {{"path": "notes/new"}}}})
print("RESULT", code, st.value, req.approval_id, ident.session_id)
mode = sys.argv[1]
if mode == "revoke":
    li.reset_local_identity()  # clean shutdown publishes "revoked"
"""
        for mode, expected in (("live", "APPROVED"), ("revoke", "INVALIDATED")):
            with self.subTest(mode=mode):
                out = subprocess.run([sys.executable, "-c", child, mode], capture_output=True, text=True,
                                     cwd=str(ROOT), timeout=240, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
                line = [ln for ln in out.stdout.splitlines() if ln.startswith("RESULT")]
                self.assertTrue(line, out.stderr[-400:])
                _tag, code, status, aid, sid = line[-1].split()
                self.assertEqual((code, status), ("OK", "OK"))
                grant, st = self.store.approve(aid, OWNER, approver_channel="dashboard",
                                               approver_session_id=SESSION_HASH)
                self.assertEqual(self.row(aid)[0], expected, st)
                self.assertEqual(self.row(aid)[1], sid, "origin is the voice process session")


class TestFlagOff(unittest.TestCase):
    def setUp(self):
        self.env = {k: v for k, v in os.environ.items() if k != ap.APPROVALS_FLAG}
        ap.reset_approval_store_for_tests()

    def test_F1_disabled_store_routes_and_no_db(self):
        with patch.dict(os.environ, self.env, clear=True), \
                patch("database.postgres_db.PostgresManager.get_connection", side_effect=AssertionError("no DB")), \
                patch.object(ask_session.proactive_store, "get_ask_session",
                             side_effect=lambda h: _row() if h == SESSION_HASH else None):
            self.assertEqual(ap.get_approval_store(), (None, S.DISABLED))
            self.assertEqual(ap.get_origin_session_registry(), (None, S.DISABLED))
            client = TestClient(dash.app, base_url=DASH_ORIGIN)
            client.cookies.set(ask_session.COOKIE_NAME, RAW)
            r = client.get("/api/v14/approvals", headers={"Origin": DASH_ORIGIN})
            self.assertEqual(r.json(), {"ok": True, "enabled": False, "approvals": [], "status": "APPROVALS_DISABLED"})
            r = client.post("/api/v14/approvals/" + "a" * 32 + "/approve",
                            headers={"Origin": DASH_ORIGIN, "X-DOOM-CSRF": CSRF})
            self.assertEqual((r.status_code, r.json()["error"]), (503, "APPROVALS_DISABLED"))

    @unittest.skipUnless(MANAGER is not None, "PostgreSQL not available")
    def test_F2_no_canonical_tables_created(self):
        rows = _exec(DirectManager(MANAGER), "x", "SELECT to_regclass('doom_v14_approval_requests'), "
                                                 "to_regclass('doom_v14_origin_sessions')")
        self.assertEqual(rows[0], (None, None))

    def test_F3_no_capability_flags_touched(self):
        for path in ("core/v14/approvals.py", "core/v14/local_identity.py", "dashboard/static/js/doom-approvals.js"):
            src = (ROOT / path).read_text(encoding="utf-8")
            for flag in ("PROACTIVE_COMPUTER_FILESYSTEM_ENABLED", "PROACTIVE_COMPUTER_FS_ALLOWED_ROOTS",
                         "PROACTIVE_COMPUTER_BROWSER_ENABLED", "os.environ[", "putenv"):
                self.assertNotIn(flag, src, path)
        self.assertEqual((ROOT / ".env").read_text(encoding="utf-8", errors="ignore").count("DOOM_V14_APPROVALS"), 0)


# =============================================================================================
# 3. Dashboard UI (Node, minimal fake DOM — no browser automation)
# =============================================================================================

NODE_HARNESS = r"""
const P = require(process.argv[2]);
class El {
  constructor(tag){ this.tagName = tag; this.children = []; this.attrs = {}; this.listeners = {};
    this.hidden = false; this.disabled = false; this._text = ""; this.className = ""; }
  get firstChild(){ return this.children[0] || null; }
  removeChild(c){ this.children = this.children.filter(x => x !== c); }
  appendChild(c){ this.children.push(c); return c; }
  set textContent(v){ this._text = String(v); this.children = []; }
  get textContent(){ return this._text + this.children.map(c => c.textContent).join(""); }
  setAttribute(k, v){ this.attrs[k] = String(v); }
  getAttribute(k){ return this.attrs[k]; }
  addEventListener(t, f){ this.listeners[t] = f; }
  click(){ if (!this.disabled && this.listeners.click) return this.listeners.click(); }
  querySelectorAll(tag){ const out = []; const walk = e => { e.children.forEach(c => {
    if (c.tagName === tag) out.push(c); walk(c); }); }; walk(this); return out; }
}
const doc = { createElement: t => new El(t) };
const now = Date.now();
function item(id, expiresIn){ return { approval_id: id, action: "filesystem.WRITE_FILE", risk: "MEDIUM",
  origin_channel: "voice", created_unix_ms: now - 1000, expires_unix_ms: now + expiresIn,
  description: { summary: "Write 5 bytes to notes/a.txt" } }; }
function resp(status, body){ return Promise.resolve({ status, ok: status < 300, json: () => Promise.resolve(body) }); }
async function main(){
  const results = {};
  let listBody = { ok: true, enabled: true, approvals: [item("a1", 60000), item("a2", -1000)] };
  const calls = [];
  let postReply = () => resp(200, { ok: true, status: "APPROVED", executed: false });
  const fetchFn = (u, o) => { calls.push([o.method, u]);
    if (o.method === "GET") return resp(200, listBody); return postReply(); };
  const panel = new El("section"), list = new El("ul"), status = new El("div"), count = new El("span");
  panel.hidden = true;
  const p = P.createPanel({ doc, panel, list, status, count, fetchFn, clock: () => now });
  await p.refresh();
  const items = list.children;
  results.rendered = items.length === 2 && !panel.hidden && count.textContent === "2";
  results.summary = items[0].textContent.includes("Write 5 bytes to notes/a.txt") && items[0].textContent.includes("from voice");
  const [ap1, rj1] = items[0].querySelectorAll("button");
  const [ap2] = items[1].querySelectorAll("button");
  results.buttons = ap1.textContent === "Approve" && rj1.textContent === "Reject";
  results.expired_disabled = ap2.disabled === true && items[1].textContent.includes("EXPIRED");
  calls.length = 0;
  await ap1.click();
  results.approve_post = calls[0][0] === "POST" && calls[0][1] === "/api/v14/approvals/a1/approve";
  results.refetch_after_approve = calls.length === 2 && calls[1][0] === "GET";
  results.approve_message = status.textContent.startsWith("Approved.");
  calls.length = 0;
  await list.children[0].querySelectorAll("button")[1].click();
  results.reject_post = calls[0][1] === "/api/v14/approvals/a1/reject" && status.textContent.startsWith("Rejected.");
  postReply = () => resp(409, { ok: false, error: "APPROVAL_INVALID_STATE" });
  await list.children[0].querySelectorAll("button")[0].click();
  results.race_message = status.textContent.includes("another tab");
  postReply = () => resp(409, { ok: false, error: "APPROVAL_EXPIRED" });
  await list.children[0].querySelectorAll("button")[0].click();
  results.expired_message = status.textContent.includes("expired");
  postReply = () => Promise.reject(new Error("offline"));
  calls.length = 0;
  const out = await p.decide("a1", "approve", list.children[0]);
  results.network_failure = out.error === "NETWORK" && status.textContent.startsWith("Network error") && calls.some(c => c[0] === "GET");
  listBody = { ok: true, enabled: false, approvals: [] };
  await p.refresh();
  results.disabled_hidden = panel.hidden === true && list.children.length === 0;
  const lockedFetch = () => resp(401, { ok: false, error: "IDENTITY_REQUIRED" });
  const p2 = P.createPanel({ doc, panel, list, status, count, fetchFn: lockedFetch, clock: () => now });
  panel.hidden = false; await p2.refresh();
  results.locked_hidden = panel.hidden === true;
  console.log(JSON.stringify(results));
}
main().catch(e => { console.log(JSON.stringify({ crashed: String(e) })); });
"""


class TestUI(unittest.TestCase):
    JS = ROOT / "dashboard" / "static" / "js" / "doom-approvals.js"

    def test_U1_panel_behaviour_in_node(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        tmp = tempfile.mkdtemp(prefix="doom_v1432_ui_")
        self.addCleanup(shutil.rmtree, tmp, True)
        harness = os.path.join(tmp, "harness.js")
        with open(harness, "w", encoding="utf-8") as fh:
            fh.write(NODE_HARNESS)
        out = subprocess.run([node, harness, str(self.JS)], capture_output=True, text=True, timeout=60)
        results = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertNotIn("crashed", results, results)
        for name, ok in results.items():
            with self.subTest(check=name):
                self.assertTrue(ok, name)
        self.assertEqual(len(results), 13)

    def test_U2_static_safety(self):
        src = self.JS.read_text(encoding="utf-8")
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "localStorage", "sessionStorage",
                          "document.cookie", "eval(", "new Function", "authorization"):
            self.assertNotIn(forbidden, src)
        html = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="v143-approvals" hidden', html)
        order = [html.index(s) for s in ("/js/csrf_fetch.js", "/js/app.js", "/js/doom-ui.js", "/js/doom-approvals.js")]
        self.assertEqual(order, sorted(order), "csrf_fetch.js must still load first")


if __name__ == "__main__":
    unittest.main(verbosity=2)
