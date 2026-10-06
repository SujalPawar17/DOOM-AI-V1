"""V14.3.1 canonical approval contract and shared PostgreSQL store.

Runs against the local PostgreSQL in an isolated, randomly named table that is created
for this run and dropped afterwards (the canonical table is never touched). Skips when
PostgreSQL is unavailable, like test_v87_task_ledger.py. No secrets are printed.
"""

import json
import os
import secrets
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

from core.v14 import approvals as ap
from core.v14 import security_audit
from core.v14.approvals import ApprovalGrant, ApprovalStatus as S, PostgresApprovalStore

OWNER = "owner_v1431"
VOICE_SESSION = "a" * 64
DASH_SESSION = "b" * 64
ENROLLMENT = "enr-v1431-A"


def _pg_manager():
    try:
        from database.postgres_db import postgres_manager
    except Exception:
        return None
    return postgres_manager if getattr(postgres_manager, "_connected", False) else None


class DirectManager:
    """Fresh connection per call (thread-safe; the shared pool is not)."""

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


class Clock:
    def __init__(self, start=1_800_000_000.0):
        self.now = start

    def __call__(self):
        return self.now


def write_subject(content="hello", path="notes/a.txt"):
    return {"capability": "filesystem", "action": "WRITE_FILE",
            "parameters": {"path": path, "content": content}}


MANAGER = _pg_manager()


@unittest.skipUnless(MANAGER is not None, "PostgreSQL not available")
class Base(unittest.TestCase):
    table = ""

    @classmethod
    def setUpClass(cls):
        cls.table = f"t143_{secrets.token_hex(6)}"
        cls.db = DirectManager(MANAGER)
        assert PostgresApprovalStore(cls.db, table=cls.table).ensure_schema()

    @classmethod
    def tearDownClass(cls):
        from psycopg2 import sql
        conn = cls.db.get_connection()
        try:
            cur = conn.cursor()
            cur.execute(sql.SQL("DROP TABLE IF EXISTS {t}").format(t=sql.Identifier(cls.table)))
            conn.commit()
        finally:
            cls.db.release_connection(conn)

    def setUp(self):
        self.clock = Clock()
        self.live_enrollments = {ENROLLMENT}
        self.store = self.make_store()

    def make_store(self, **kw):
        kw.setdefault("clock", self.clock)
        kw.setdefault("origin_validator", lambda req: req.origin_enrollment_id in self.live_enrollments)
        return PostgresApprovalStore(self.db, table=self.table, **kw)

    def create(self, store=None, **kw):
        args = dict(owner_id=OWNER, origin_channel="voice", origin_session_id=VOICE_SESSION,
                    origin_enrollment_id=ENROLLMENT, subject_kind="v8_plan",
                    action="filesystem.WRITE_FILE", risk="MEDIUM", subject=write_subject())
        args.update(kw)
        req, code = (store or self.store).create(**args)
        return req, code

    def approve(self, req, store=None, channel="dashboard"):
        return (store or self.store).approve(req.approval_id, OWNER, approver_channel=channel,
                                             approver_session_id=DASH_SESSION)

    def raw_row(self, approval_id):
        from psycopg2 import sql
        conn = self.db.get_connection()
        try:
            cur = conn.cursor()
            cur.execute(sql.SQL("SELECT * FROM {t} WHERE approval_id = %s").format(t=sql.Identifier(self.table)),
                        (approval_id,))
            cols = [d[0] for d in cur.description]
            row = cur.fetchone()
            return dict(zip(cols, row)) if row else None
        finally:
            self.db.release_connection(conn)

    def raw_exec(self, query, params=()):
        from psycopg2 import sql
        conn = self.db.get_connection()
        try:
            cur = conn.cursor()
            cur.execute(sql.SQL(query).format(t=sql.Identifier(self.table)), params)
            conn.commit()
        finally:
            self.db.release_connection(conn)


class TestContract(Base):
    def test_A1_create_valid_request(self):
        req, code = self.create()
        self.assertEqual(code, S.OK)
        self.assertEqual(req.state, "PENDING")
        self.assertRegex(req.approval_id, r"^[0-9a-f]{32}$")
        self.assertEqual(req.expires_unix_ms - req.created_unix_ms, ap.APPROVAL_TTL_SECONDS * 1000)
        self.assertEqual((req.origin_channel, req.origin_session_id, req.origin_enrollment_id),
                         ("voice", VOICE_SESSION, ENROLLMENT))
        self.assertEqual(req.subject_hash, ap.subject_hash("v8_plan", write_subject()))
        row = self.raw_row(req.approval_id)
        self.assertEqual(json.loads(row["subject"]), write_subject())

    def test_A2_subject_hash_deterministic(self):
        a = {"x": 1, "y": {"b": 2, "a": [1, 2]}}
        b = {"y": {"a": [1, 2], "b": 2}, "x": 1}
        self.assertEqual(ap.subject_hash("v8_plan", a), ap.subject_hash("v8_plan", b))
        self.assertNotEqual(ap.subject_hash("v8_plan", a), ap.subject_hash("connector", a))
        self.assertNotEqual(ap.subject_hash("v8_plan", write_subject("x")), ap.subject_hash("v8_plan", write_subject("y")))

    def test_A3_subject_hash_mismatch_rejected(self):
        req, _ = self.create()
        grant, code = self.approve(req)
        self.assertEqual(code, S.OK)
        other = ap.subject_hash("v8_plan", write_subject("different content"))
        self.assertEqual(self.store.redeem(grant, OWNER, other)[1], S.SUBJECT_MISMATCH)
        self.assertEqual(self.raw_row(req.approval_id)["state"], "APPROVED", "a mismatch must not consume")
        # tampering with the stored subject is detected and invalidates the request
        req2, _ = self.create()
        self.raw_exec("UPDATE {t} SET subject = %s WHERE approval_id = %s",
                      (json.dumps(write_subject("tampered")), req2.approval_id))
        self.assertEqual(self.approve(req2)[1], S.INVALIDATED)
        self.assertEqual(self.raw_row(req2.approval_id)["state"], "INVALIDATED")

    def test_A4_required_fields_enforced(self):
        bad = [
            dict(owner_id=""), dict(owner_id=" x"), dict(owner_id=None), dict(origin_session_id=""),
            dict(origin_channel="http"), dict(origin_channel=""), dict(subject_kind="shell"),
            dict(action=""), dict(action="rm -rf /"), dict(origin_enrollment_id=""),
            dict(ttl_seconds=0), dict(ttl_seconds=ap.MAX_TTL_SECONDS + 1),
        ]
        for override in bad:
            with self.subTest(override=override):
                req, code = self.create(**override)
                self.assertIsNone(req)
                self.assertEqual(code, S.INVALID_REQUEST)
        for subject in ({}, [], "x", {"f": float("nan")}, {"o": object()}, {"big": "x" * (ap.MAX_SUBJECT_BYTES + 1)}):
            with self.subTest(subject=type(subject).__name__):
                self.assertEqual(self.create(subject=subject)[1], S.INVALID_SUBJECT)
        for risk in ("HIGH", "CRITICAL", "", "medium"):
            with self.subTest(risk=risk):
                self.assertEqual(self.create(origin_channel="dashboard", risk=risk)[1], S.ACTION_NOT_APPROVABLE)

    def test_A5_invalid_state_transitions_rejected(self):
        self.assertTrue(ap.transition_allowed("PENDING", "APPROVED"))
        self.assertTrue(ap.transition_allowed("APPROVED", "CONSUMED"))
        for cur, nxt in (("PENDING", "CONSUMED"), ("CONSUMED", "APPROVED"), ("EXPIRED", "PENDING"),
                         ("REJECTED", "APPROVED"), ("REVOKED", "CONSUMED"), ("INVALIDATED", "APPROVED"),
                         ("APPROVED", "REJECTED"), ("APPROVED", "PENDING")):
            with self.subTest(cur=cur, nxt=nxt):
                self.assertFalse(ap.transition_allowed(cur, nxt))
        req, _ = self.create()
        grant, _ = self.approve(req)
        self.assertEqual(self.approve(req)[1], S.INVALID_STATE, "cannot approve twice")
        self.assertEqual(self.store.reject(req.approval_id, OWNER, approver_channel="dashboard",
                                           approver_session_id=DASH_SESSION), S.INVALID_STATE)
        self.store.redeem(grant, OWNER, req.subject_hash)
        self.assertEqual(self.store.revoke(req.approval_id, OWNER), S.CONSUMED)
        self.assertEqual(self.store.invalidate(req.approval_id, OWNER), S.CONSUMED)

    def test_A6_voice_actions_limited_to_owner_policy(self):
        for action in ("filesystem.CREATE_DIRECTORY", "filesystem.WRITE_FILE", "filesystem.COPY_FILE"):
            with self.subTest(action=action):
                subject = {"capability": "filesystem", "action": action.split(".", 1)[1],
                           "parameters": {"path": "notes/a.txt"}}
                self.assertEqual(self.create(action=action, subject=subject)[1], S.OK)
        # V14.3.2: the declared subject must match the action (no "approve X, store Y")
        self.assertEqual(self.create(action="filesystem.COPY_FILE")[1], S.ACTION_NOT_APPROVABLE)
        for action in ("filesystem.MOVE_FILE", "filesystem.DELETE_FILE", "computer.CLICK", "computer.TYPE",
                       "browser.NAVIGATE", "browser.CLICK", "terminal.RUN", "shell.EXEC", "network.FETCH",
                       "system.LOCK", "world_act.CALENDAR_HOLD"):
            with self.subTest(action=action):
                self.assertEqual(self.create(action=action)[1], S.ACTION_NOT_APPROVABLE)
        self.assertEqual(self.create(risk="LOW")[1], S.ACTION_NOT_APPROVABLE, "voice approvals are MEDIUM only")


class TestStates(Base):
    def test_B1_pending_to_approved(self):
        req, _ = self.create()
        grant, code = self.approve(req)
        self.assertEqual(code, S.OK)
        row = self.raw_row(req.approval_id)
        self.assertEqual((row["state"], row["approver_channel"], row["approver_session_id"]),
                         ("APPROVED", "dashboard", DASH_SESSION))
        self.assertEqual(row["origin_session_id"], VOICE_SESSION, "approver never replaces the origin")

    def test_B2_pending_to_rejected(self):
        req, _ = self.create()
        self.assertEqual(self.store.reject(req.approval_id, OWNER, approver_channel="dashboard",
                                           approver_session_id=DASH_SESSION), S.OK)
        self.assertEqual(self.raw_row(req.approval_id)["state"], "REJECTED")
        self.assertEqual(self.approve(req)[1], S.REJECTED)

    def test_B3_pending_to_revoked(self):
        req, _ = self.create()
        self.assertEqual(self.store.revoke(req.approval_id, OWNER), S.OK)
        self.assertEqual(self.raw_row(req.approval_id)["state"], "REVOKED")

    def test_B4_pending_to_expired(self):
        req, _ = self.create()
        self.clock.now += ap.APPROVAL_TTL_SECONDS
        fetched, code = self.store.fetch(req.approval_id, OWNER)
        self.assertEqual((code, fetched.state), (S.OK, "EXPIRED"))
        self.assertEqual(self.raw_row(req.approval_id)["state"], "EXPIRED")

    def test_B5_approved_to_consumed(self):
        req, _ = self.create()
        grant, _ = self.approve(req)
        redeemed, code = self.store.redeem(grant, OWNER, req.subject_hash)
        self.assertEqual(code, S.OK)
        self.assertEqual(redeemed.request.state, "CONSUMED")
        self.assertEqual(redeemed.subject, write_subject(), "redeem returns the STORED subject")
        row = self.raw_row(req.approval_id)
        self.assertEqual(row["state"], "CONSUMED")
        self.assertGreater(row["consumed_unix_ms"], 0)


class TestTTL(Base):
    def test_C1_valid_before_expiry(self):
        req, _ = self.create()
        self.clock.now += ap.APPROVAL_TTL_SECONDS - 1
        grant, code = self.approve(req)
        self.assertEqual(code, S.OK)
        self.assertEqual(self.store.redeem(grant, OWNER, req.subject_hash)[1], S.OK)

    def test_C2_expired_cannot_be_approved(self):
        req, _ = self.create()
        self.clock.now += ap.APPROVAL_TTL_SECONDS
        self.assertEqual(self.approve(req)[1], S.EXPIRED)
        self.assertEqual(self.raw_row(req.approval_id)["state"], "EXPIRED")
        self.assertEqual(self.approve(req)[1], S.EXPIRED)

    def test_C3_expired_cannot_be_redeemed(self):
        req, _ = self.create()
        grant, _ = self.approve(req)
        self.clock.now += ap.APPROVAL_TTL_SECONDS
        self.assertEqual(self.store.redeem(grant, OWNER, req.subject_hash)[1], S.EXPIRED)
        self.assertEqual(self.raw_row(req.approval_id)["state"], "EXPIRED")

    def test_C4_list_excludes_expired_and_other_owners(self):
        old, _ = self.create()
        self.clock.now += 100
        fresh, _ = self.create()
        self.create(owner_id="someone_else", origin_channel="dashboard", origin_enrollment_id="")
        self.clock.now += 30
        listed, code = self.store.list_pending(OWNER)
        self.assertEqual(code, S.OK)
        ids = {r.approval_id for r in listed}
        self.assertIn(fresh.approval_id, ids)
        self.assertNotIn(old.approval_id, ids)
        self.assertTrue(all(r.owner_id == OWNER for r in listed))

    def test_C5_expire_due_marks_open_requests(self):
        req, _ = self.create()
        self.clock.now += ap.APPROVAL_TTL_SECONDS + 1
        count, code = self.store.expire_due()
        self.assertEqual(code, S.OK)
        self.assertGreaterEqual(count, 1)
        self.assertEqual(self.raw_row(req.approval_id)["state"], "EXPIRED")


class TestClaimRedeem(Base):
    def test_D1_grant_is_unpredictable(self):
        tokens = set()
        for _ in range(20):
            req, _ = self.create()
            grant, code = self.approve(req)
            self.assertEqual(code, S.OK)
            self.assertGreaterEqual(len(grant.authorization_id), 43)  # 256-bit urlsafe
            tokens.add(grant.authorization_id)
        self.assertEqual(len(tokens), 20)

    def test_D2_valid_redeem_and_single_use(self):
        req, _ = self.create()
        grant, _ = self.approve(req)
        self.assertEqual(self.store.redeem(grant, OWNER, req.subject_hash)[1], S.OK)
        self.assertEqual(self.store.redeem(grant, OWNER, req.subject_hash)[1], S.CONSUMED)

    def test_D3_wrong_approval_owner_or_grant_fails(self):
        a, _ = self.create()
        b, _ = self.create()
        grant_a, _ = self.approve(a)
        self.approve(b)
        swapped = ApprovalGrant(b.approval_id, grant_a.authorization_id)
        self.assertEqual(self.store.redeem(swapped, OWNER, b.subject_hash)[1], S.AUTHORIZATION_INVALID)
        self.assertEqual(self.store.redeem(grant_a, "intruder", a.subject_hash)[1], S.NOT_FOUND)
        self.assertEqual(self.store.redeem(ApprovalGrant("f" * 32, grant_a.authorization_id), OWNER,
                                           a.subject_hash)[1], S.NOT_FOUND)
        forged = ApprovalGrant(a.approval_id, secrets.token_urlsafe(32))
        self.assertEqual(self.store.redeem(forged, OWNER, a.subject_hash)[1], S.AUTHORIZATION_INVALID)
        self.assertEqual(self.raw_row(a.approval_id)["state"], "APPROVED", "a failed guess must not consume")
        self.assertEqual(self.store.redeem(grant_a, OWNER, a.subject_hash)[1], S.OK)

    def test_D4_wrong_subject_fails(self):
        req, _ = self.create()
        grant, _ = self.approve(req)
        for wrong in ("", "0" * 64, ap.subject_hash("v8_plan", write_subject("plan B"))):
            with self.subTest(wrong=wrong[:8]):
                self.assertEqual(self.store.redeem(grant, OWNER, wrong)[1], S.SUBJECT_MISMATCH)

    def test_D5_bearer_subject_hash_never_authorizes(self):
        req, _ = self.create()
        self.approve(req)
        for bearer in (req.subject_hash, req.approval_id, ""):
            with self.subTest(bearer=bearer[:8]):
                self.assertEqual(self.store.redeem(ApprovalGrant(req.approval_id, bearer), OWNER,
                                                   req.subject_hash)[1], S.AUTHORIZATION_INVALID)
        self.assertEqual(self.store.redeem(req.subject_hash, OWNER, req.subject_hash)[1],
                         S.AUTHORIZATION_INVALID, "a bare hash is not a grant")

    def test_D6_redeem_before_approval_fails(self):
        req, _ = self.create()
        guess = ApprovalGrant(req.approval_id, secrets.token_urlsafe(32))
        self.assertEqual(self.store.redeem(guess, OWNER, req.subject_hash)[1], S.NOT_APPROVED)

    def test_D7_voice_and_console_can_never_approve(self):
        req, _ = self.create()
        for channel in ("voice", "console", "http", ""):
            with self.subTest(channel=channel):
                self.assertEqual(self.approve(req, channel=channel)[1], S.CHANNEL_NOT_ALLOWED)
                self.assertEqual(self.store.reject(req.approval_id, OWNER, approver_channel=channel,
                                                   approver_session_id=DASH_SESSION), S.CHANNEL_NOT_ALLOWED)
        self.assertEqual(self.raw_row(req.approval_id)["state"], "PENDING")

    def test_D8_authorization_never_stored_in_clear(self):
        req, _ = self.create()
        grant, _ = self.approve(req)
        row = self.raw_row(req.approval_id)
        flat = json.dumps({k: str(v) for k, v in row.items()})
        self.assertNotIn(grant.authorization_id, flat)
        self.assertEqual(len(row["authorization_hash"]), 64)
        self.assertNotIn(grant.authorization_id, repr(grant))


class TestConcurrency(Base):
    def _race(self, fn, n=2):
        barrier = threading.Barrier(n)
        results = [None] * n

        def run(i):
            store = self.make_store()  # independent store + connection per thread
            barrier.wait()
            results[i] = fn(store)

        threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        return results

    def test_E1_concurrent_redeem_exactly_one_wins(self):
        for _ in range(5):
            req, _ = self.create()
            grant, _ = self.approve(req)
            codes = [r[1] for r in self._race(lambda s: s.redeem(grant, OWNER, req.subject_hash))]
            self.assertEqual(sorted(c.value for c in codes), sorted([S.OK.value, S.CONSUMED.value]))

    def test_E2_concurrent_approve_exactly_one_grant(self):
        for _ in range(5):
            req, _ = self.create()
            results = self._race(lambda s: self.approve(req, store=s), n=3)
            grants = [g for g, c in results if c is S.OK]
            self.assertEqual(len(grants), 1)
            self.assertTrue(all(c is S.INVALID_STATE for g, c in results if c is not S.OK))

    def test_E3_concurrent_revoke_and_redeem(self):
        for _ in range(5):
            # one revoke + one redeem, in parallel: exactly one effect wins, state is terminal
            req2, _ = self.create()
            grant2, _ = self.approve(req2)
            barrier = threading.Barrier(2)
            out = {}

            def redeem():
                s = self.make_store()
                barrier.wait()
                out["redeem"] = s.redeem(grant2, OWNER, req2.subject_hash)[1]

            def revoke():
                s = self.make_store()
                barrier.wait()
                out["revoke"] = s.revoke(req2.approval_id, OWNER)

            ts = [threading.Thread(target=redeem), threading.Thread(target=revoke)]
            [t.start() for t in ts]
            [t.join(30) for t in ts]
            final = self.raw_row(req2.approval_id)["state"]
            if out["redeem"] is S.OK:
                self.assertEqual((final, out["revoke"]), ("CONSUMED", S.CONSUMED))
            else:
                self.assertEqual((final, out["revoke"], out["redeem"]), ("REVOKED", S.OK, S.REVOKED))


class TestRevocationInvalidation(Base):
    def test_F1_revoked_cannot_approve_or_redeem(self):
        req, _ = self.create()
        self.store.revoke(req.approval_id, OWNER)
        self.assertEqual(self.approve(req)[1], S.REVOKED)
        req2, _ = self.create()
        grant, _ = self.approve(req2)
        self.assertEqual(self.store.revoke(req2.approval_id, OWNER), S.OK)
        self.assertEqual(self.store.redeem(grant, OWNER, req2.subject_hash)[1], S.REVOKED)

    def test_G1_invalidated_cannot_approve_or_redeem(self):
        req, _ = self.create()
        self.assertEqual(self.store.invalidate(req.approval_id, OWNER, "test"), S.OK)
        self.assertEqual(self.approve(req)[1], S.INVALIDATED)
        req2, _ = self.create()
        grant, _ = self.approve(req2)
        self.store.invalidate(req2.approval_id, OWNER)
        self.assertEqual(self.store.redeem(grant, OWNER, req2.subject_hash)[1], S.INVALIDATED)

    def test_G2_invalid_origin_enrollment_fails_closed(self):
        req, _ = self.create()
        grant, _ = self.approve(req)
        self.live_enrollments.clear()  # owner revoked / re-enrolled after approval
        self.assertEqual(self.store.redeem(grant, OWNER, req.subject_hash)[1], S.INVALIDATED)
        self.assertEqual(self.raw_row(req.approval_id)["state"], "INVALIDATED")
        req2, _ = self.create()
        self.assertEqual(self.approve(req2)[1], S.INVALIDATED, "revoked origin cannot be approved")

    def test_G3_local_origin_without_validator_fails_closed(self):
        store = self.make_store(origin_validator=None)
        req, _ = self.create(store=store)
        self.assertEqual(self.approve(req, store=store)[1], S.ORIGIN_INVALID)
        self.assertEqual(self.raw_row(req.approval_id)["state"], "PENDING")

    def test_G4_validator_error_fails_closed(self):
        def boom(_req):
            raise RuntimeError("identity backend down")
        store = self.make_store(origin_validator=boom)
        req, _ = self.create(store=store)
        self.assertEqual(self.approve(req, store=store)[1], S.ORIGIN_INVALID)

    def test_G5_invalidate_origin_by_enrollment_and_session(self):
        a, _ = self.create()
        b, _ = self.create()
        grant_b, _ = self.approve(b)
        other, _ = self.create(origin_enrollment_id="enr-other", origin_session_id="c" * 64)
        self.live_enrollments.add("enr-other")
        count, code = self.store.invalidate_origin(OWNER, origin_enrollment_id=ENROLLMENT)
        self.assertEqual(code, S.OK)
        self.assertGreaterEqual(count, 2)
        self.assertEqual(self.raw_row(a.approval_id)["state"], "INVALIDATED")
        self.assertEqual(self.store.redeem(grant_b, OWNER, b.subject_hash)[1], S.INVALIDATED)
        self.assertEqual(self.raw_row(other.approval_id)["state"], "PENDING")
        self.assertEqual(self.store.invalidate_origin(OWNER, origin_session_id="c" * 64)[0], 1)
        self.assertEqual(self.store.invalidate_origin(OWNER)[1], S.INVALID_REQUEST)


class TestPersistencePurge(Base):
    def test_H1_request_survives_process_boundary(self):
        store = self.make_store(clock=__import__("time").time)
        req, _ = self.create(store=store, origin_channel="dashboard", origin_enrollment_id="")
        code = (
            "import sys; sys.path.insert(0, '.');"
            "from core.v14.approvals import PostgresApprovalStore;"
            "from database.postgres_db import postgres_manager as m;"
            f"r, st = PostgresApprovalStore(m, table='{self.table}').fetch('{req.approval_id}', '{OWNER}');"
            "print('RESULT', st.value, r.state if r else None, r.subject_hash if r else None)"
        )
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=240,
                             cwd=os.path.dirname(os.path.abspath(__file__)),
                             env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        line = [ln for ln in out.stdout.splitlines() if ln.startswith("RESULT")]
        self.assertTrue(line, "child process produced no result")
        self.assertEqual(line[-1].split()[1:], ["OK", "PENDING", req.subject_hash])

    def test_H2_another_connection_sees_state(self):
        req, _ = self.create()
        other = self.make_store()
        grant, _ = self.approve(req)
        fetched, _ = other.fetch(req.approval_id, OWNER)
        self.assertEqual(fetched.state, "APPROVED")
        self.assertEqual(other.redeem(grant, OWNER, req.subject_hash)[1], S.OK)

    def test_I1_purge_removes_expired_keeps_active(self):
        old, _ = self.create()
        self.clock.now += ap.APPROVAL_TTL_SECONDS + ap.PURGE_RETENTION_SECONDS + 5
        active, _ = self.create()
        count, code = self.store.purge()
        self.assertEqual(code, S.OK)
        self.assertGreaterEqual(count, 1)
        self.assertIsNone(self.raw_row(old.approval_id))
        self.assertIsNotNone(self.raw_row(active.approval_id))
        self.assertEqual(self.store.fetch(active.approval_id, OWNER)[0].state, "PENDING")


class TestSecurity(Base):
    def test_J1_cross_channel_shape(self):
        req, _ = self.create()
        grant, _ = self.approve(req)
        row = self.raw_row(req.approval_id)
        self.assertEqual((row["origin_channel"], row["approver_channel"]), ("voice", "dashboard"))
        self.assertNotEqual(row["origin_session_id"], row["approver_session_id"])
        self.assertEqual(row["origin_enrollment_id"], ENROLLMENT)

    def test_J2_audit_trail_has_no_secrets_or_content(self):
        security_audit.clear_for_tests()
        req, _ = self.create(subject=write_subject("TOP-SECRET-CONTENT"))
        grant, _ = self.approve(req)
        self.store.redeem(grant, OWNER, req.subject_hash)
        trail = json.dumps(security_audit.recent())
        self.assertIn("APPROVAL", trail)
        for leaked in (grant.authorization_id, "TOP-SECRET-CONTENT", req.subject_hash):
            self.assertNotIn(leaked, trail)

    def test_J3_sql_injection_is_data(self):
        evil = "o'; DROP TABLE x; --"
        req, code = self.create(owner_id=evil, origin_channel="dashboard", origin_enrollment_id="")
        self.assertEqual(code, S.OK)
        self.assertEqual(self.store.fetch(req.approval_id, evil)[0].owner_id, evil)
        for bad in ("x; DROP", "A", "doom-table", "1abc", "a" * 41):
            with self.subTest(table=bad):
                with self.assertRaises(ValueError):
                    PostgresApprovalStore(self.db, table=bad)

    def test_J4_repr_redacts(self):
        req, _ = self.create(subject=write_subject("SECRET-BODY"))
        grant, _ = self.approve(req)
        redeemed, _ = self.store.redeem(grant, OWNER, req.subject_hash)
        for obj in (req, grant, redeemed):
            self.assertNotIn("SECRET-BODY", repr(obj))
            self.assertNotIn(grant.authorization_id, repr(obj))


class TestFlagAndScope(unittest.TestCase):
    def test_K1_flag_default_off_touches_nothing(self):
        env = {k: v for k, v in os.environ.items() if k != ap.APPROVALS_FLAG}
        ap.reset_approval_store_for_tests()
        with patch.dict(os.environ, env, clear=True), \
                patch("database.postgres_db.PostgresManager.get_connection", side_effect=AssertionError("no DB")):
            self.assertFalse(ap.approvals_enabled())
            self.assertEqual(ap.get_approval_store(), (None, S.DISABLED))
        for value in ("0", "true", "yes", " 1x"):
            with patch.dict(os.environ, {ap.APPROVALS_FLAG: value}):
                self.assertFalse(ap.approvals_enabled(), value)

    def test_K2_no_runtime_path_uses_the_store_yet(self):
        import re
        import subprocess as sp
        root = os.path.dirname(os.path.abspath(__file__))
        importer = re.compile(r"^\s*(from\s+core\.v14\.approvals\b|import\s+core\.v14\.approvals\b|"
                              r"from\s+core\.v14\s+import\s+.*\bapprovals\b)", re.M)
        tracked = sp.run(["git", "ls-files", "*.py"], capture_output=True, text=True, cwd=root).stdout.split()
        untracked = sp.run(["git", "ls-files", "--others", "--exclude-standard", "*.py"], capture_output=True,
                           text=True, cwd=root).stdout.split()
        users = set()
        for path in tracked + untracked:
            try:
                with open(os.path.join(root, path), encoding="utf-8", errors="ignore") as fh:
                    if importer.search(fh.read()):
                        users.add(path)
            except OSError:
                pass
        users -= {"core/v14/approvals.py", "test_v14_3_1_approvals.py"}
        # V14.3.2 wires ONLY the flag-gated dashboard approval routes (and its own tests).
        users -= {"dashboard/server.py", "test_v14_3_2_dashboard_approval.py"}
        # V14.3.3 adds the approved-action executor, the flag-gated voice/console entry hook, and its tests.
        users -= {"core/v14/approved_actions.py", "core/commands.py", "test_v14_3_3_approval_execution.py"}
        # V14.5 lifecycle tests exercise the store maintenance entry point (tests only; no runtime path).
        users -= {"test_v14_5_lifecycle.py", "test_v14_6_final_audit.py"}
        self.assertEqual(users, set(), "no other runtime path may use the store yet")

    def test_K3_module_does_not_enable_capabilities(self):
        src = open(ap.__file__, encoding="utf-8").read()
        for flag in ("PROACTIVE_COMPUTER_FILESYSTEM_ENABLED", "PROACTIVE_COMPUTER_FS_ALLOWED_ROOTS",
                     "PROACTIVE_COMPUTER_BROWSER_ENABLED", "os.environ["):
            self.assertNotIn(flag, src)
        for forbidden in ("subprocess", "eval(", "exec(", "os.system", "shell=True"):
            self.assertNotIn(forbidden, src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
