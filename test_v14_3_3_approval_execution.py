"""V14.3.3 — approval execution + voice/console request creation.

Real PostgreSQL in isolated, randomly named tables (dropped afterwards; skipped without a database)
and a real temporary workspace directory. Capability flags are set ONLY inside patch.dict for the
test; nothing is ever enabled globally. Every dangerous primitive that must stay unreachable
(re-planning, the V8 executor, subprocess) is booby-trapped.
"""

import getpass
import hashlib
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
from core.v14 import approved_actions as aa  # noqa: E402
from core.v14 import local_identity as li  # noqa: E402
from core.v14 import security_audit  # noqa: E402
from core.v14.approvals import ApprovalStatus as S  # noqa: E402
from proactive.config import OWNER_ID  # noqa: E402

OWNER = str(OWNER_ID)
DASH_ORIGIN = "http://localhost:8000"
RAW = "v1433-raw-session-token"
CSRF = "v1433-csrf-token-value"
SESSION_HASH = ask_session.hash_session_token(RAW)
ENROLLMENT = "c" * 32


_REAL_RUN, _REAL_POPEN = subprocess.run, subprocess.Popen   # captured before any trap is installed


def _boom(*_a, **_k):
    raise AssertionError("forbidden primitive reached")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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


def _sql(db, table, query, params=()):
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
# 1. Grammar and subject building (no database)
# =============================================================================================

class WorkspaceCase(unittest.TestCase):
    """A real temp workspace + capability flags enabled for THIS test only."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="doom_v1433_")).resolve()
        self.ws = self.tmp / "workspace"
        self.ws.mkdir()
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        self.env = patch.dict(os.environ, {
            "DOOM_V14_APPROVALS_ENABLED": "1",
            "PROACTIVE_COMPUTER_ENABLED": "true",
            "PROACTIVE_COMPUTER_FILESYSTEM_ENABLED": "true",
            "PROACTIVE_COMPUTER_FS_ALLOWED_ROOTS": str(self.ws),
            "PROACTIVE_COMPUTER_FS_DENIED_ROOTS": "",
        })
        self.env.start()
        self.estop = patch("proactive.computer.fs.kernel._emergency_stop", return_value=False)
        self.estop.start()
        self.addCleanup(self.estop.stop)
        self.addCleanup(self.env.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)


class TestGrammarAndSubjects(WorkspaceCase):
    def test_G1_supported_commands_parse(self):
        p = aa.parse_file_intent
        self.assertEqual(p("create folder notes"), aa.FileIntent("CREATE_DIRECTORY", "notes"))
        self.assertEqual(p("Please make a new directory called 'my notes'."), aa.FileIntent("CREATE_DIRECTORY", "my notes"))
        self.assertEqual(p('write file a.txt with hello world'), aa.FileIntent("WRITE_FILE", "a.txt", content="hello world"))
        self.assertEqual(p('create file "b c.txt" containing the text "x y z"'),
                         aa.FileIntent("WRITE_FILE", "b c.txt", content="x y z"))
        self.assertEqual(p("copy file a.txt to b.txt."), aa.FileIntent("COPY_FILE", "a.txt", dest_path="b.txt"))
        self.assertEqual(p("copy 'a b.txt' to c.txt"), aa.FileIntent("COPY_FILE", "a b.txt", dest_path="c.txt"))

    def test_G2_everything_else_is_not_a_file_intent(self):
        for text in ("hello there", "what is the weather", "move file a.txt to b.txt", "delete file a.txt",
                     "remove folder notes", "rename a.txt to b.txt", "run notepad", "open the browser",
                     "click the save button", "type hello", "write file", "create folder",
                     "execute dir", "", "   ", None, 42):
            with self.subTest(text=text):
                self.assertIsNone(aa.parse_file_intent(text))

    def test_G3_subjects_are_exact_and_canonical(self):
        w = aa.build_subject(aa.parse_file_intent("write file notes.txt with héllo"))
        self.assertEqual(w, {"capability": "filesystem", "action": "WRITE_FILE",
                             "parameters": {"path": str(self.ws / "notes.txt"), "content": "héllo"}})
        d = aa.build_subject(aa.parse_file_intent("create folder sub"))
        self.assertEqual(d["parameters"], {"path": str(self.ws / "sub")})
        (self.ws / "src.txt").write_text("copy me", encoding="utf-8")
        c = aa.build_subject(aa.parse_file_intent("copy src.txt to dst.txt"))
        self.assertEqual(c["parameters"], {"path": str(self.ws / "src.txt"), "dest_path": str(self.ws / "dst.txt"),
                                           "source_sha256": sha(b"copy me")})
        self.assertEqual(ap.subject_hash("workspace_action", w), ap.subject_hash("workspace_action", dict(w)))
        self.assertEqual(aa.validate_subject(w)[0], "WRITE_FILE")

    def test_G4_boundaries_refuse_with_fixed_codes(self):
        cases = {
            "create folder ..\\..\\evil": "PATH_NOT_ALLOWED",
            "create folder ../evil": "PATH_NOT_ALLOWED",
            "create folder C:\\Windows\\evil": "PATH_NOT_ALLOWED",
            "create folder \\\\server\\share\\x": "PATH_INVALID",
            "create folder /etc/evil": "PATH_INVALID",
            "create folder D:evil": "PATH_INVALID",
            f"create folder {self.outside}": "PATH_NOT_ALLOWED",
            "write file .env with SECRET=1": "SENSITIVE_FILE_BLOCKED",
            "write file key.pem with x": "SENSITIVE_FILE_BLOCKED",
            "write file id_rsa with x": "SENSITIVE_FILE_BLOCKED",
            "copy missing.txt to b.txt": "SOURCE_NOT_FOUND",
        }
        for text, code in cases.items():
            with self.subTest(text=text):
                with self.assertRaises(aa.SubjectRejected) as ctx:
                    aa.build_subject(aa.parse_file_intent(text))
                self.assertEqual(str(ctx.exception), code)

    def test_G5_content_limits_and_existing_destination(self):
        limit = aa._max_write()
        with self.assertRaises(aa.SubjectRejected) as ctx:
            aa.build_subject(aa.FileIntent("WRITE_FILE", "big.txt", content="x" * (limit + 1)))
        self.assertEqual(str(ctx.exception), "FILE_TOO_LARGE")
        aa.build_subject(aa.FileIntent("WRITE_FILE", "ok.txt", content="x" * limit))
        with self.assertRaises(aa.SubjectRejected):
            aa.build_subject(aa.FileIntent("WRITE_FILE", "c.txt", content="a\x00b"))
        (self.ws / "a.txt").write_text("a")
        (self.ws / "b.txt").write_text("b")
        with self.assertRaises(aa.SubjectRejected) as ctx:
            aa.build_subject(aa.parse_file_intent("copy a.txt to b.txt"))
        self.assertEqual(str(ctx.exception), "DEST_EXISTS")
        (self.ws / "huge.txt").write_bytes(b"x" * (limit + 1))
        with self.assertRaises(aa.SubjectRejected) as ctx:
            aa.build_subject(aa.parse_file_intent("copy huge.txt to h2.txt"))
        self.assertEqual(str(ctx.exception), "FILE_TOO_LARGE")

    def test_G6_no_roots_means_refuse(self):
        with patch.dict(os.environ, {"PROACTIVE_COMPUTER_FS_ALLOWED_ROOTS": ""}):
            self.assertEqual(aa.execution_ready(), (False, "FS_ROOTS_NOT_CONFIGURED"))
            with self.assertRaises(aa.SubjectRejected) as ctx:
                aa.build_subject(aa.parse_file_intent("create folder x"))
            self.assertEqual(str(ctx.exception), "FS_ROOTS_NOT_CONFIGURED")

    def test_G7_symlink_or_junction_escape_is_refused(self):
        link = self.ws / "link"
        try:
            os.symlink(str(self.outside), str(link), target_is_directory=True)
        except (OSError, NotImplementedError):
            out = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.outside)],
                                 capture_output=True, text=True)
            if out.returncode != 0:
                self.skipTest("cannot create a symlink or junction here")
        self.addCleanup(lambda: os.path.lexists(str(link)) and (os.rmdir(str(link)) if os.path.isdir(str(link)) else None))
        with self.assertRaises(aa.SubjectRejected) as ctx:
            aa.build_subject(aa.parse_file_intent("write file link/escaped.txt with pwned"))
        self.assertIn(str(ctx.exception), ("PATH_NOT_ALLOWED", "PATH_ESCAPE_BLOCKED"))
        self.assertFalse((self.outside / "escaped.txt").exists())

    def test_G8_stored_subject_must_be_exact_and_canonical(self):
        good = aa.build_subject(aa.parse_file_intent("create folder okdir"))
        aa.validate_subject(good)
        bad = {
            "extra key": {**good, "extra": 1},
            "wrong capability": {**good, "capability": "shell"},
            "move": {"capability": "filesystem", "action": "MOVE_FILE", "parameters": {"path": "x"}},
            "delete": {"capability": "filesystem", "action": "DELETE_FILE", "parameters": {"path": "x"}},
            "relative path": {**good, "parameters": {"path": "okdir"}},
            "traversal": {**good, "parameters": {"path": str(self.ws / ".." / "outside" / "x")}},
            "outside root": {**good, "parameters": {"path": str(self.outside / "x")}},
            "param type": {**good, "parameters": {"path": 5}},
            "extra param": {**good, "parameters": {"path": str(self.ws / "a"), "mode": "777"}},
            "not a dict": ["filesystem"],
        }
        for name, subject in bad.items():
            with self.subTest(case=name):
                with self.assertRaises(aa.SubjectRejected):
                    aa.validate_subject(subject)


class TestFlagOff(unittest.TestCase):
    def test_F1_off_by_default_nothing_happens(self):
        env = {k: v for k, v in os.environ.items() if k != ap.APPROVALS_FLAG}
        with patch.dict(os.environ, env, clear=True), \
                patch("database.postgres_db.PostgresManager.get_connection", side_effect=AssertionError("no DB")):
            self.assertIsNone(aa.queue_workspace_request("create folder x", "voice", object()))
            self.assertEqual(aa.execution_ready(), (False, "APPROVALS_DISABLED"))
            import core.commands as cc
            self.assertIsNone(cc._queue_workspace_request("create folder x", "voice", object()))

    def test_F2_module_never_sets_flags_or_runs_commands(self):
        src = (ROOT / "core" / "v14" / "approved_actions.py").read_text(encoding="utf-8")
        for forbidden in ("os.environ[", "putenv", "subprocess", "os.system", "shell=True", "eval(", "exec(",
                          "plan_goal", "process_goal", "execute_plan", "PROACTIVE_COMPUTER_FILESYSTEM_ENABLED",
                          "PROACTIVE_COMPUTER_BROWSER_ENABLED", "webbrowser", "pyautogui"):
            self.assertNotIn(forbidden, src)


# =============================================================================================
# 2. Voice -> approval -> dashboard -> redemption -> execution -> verification (real PostgreSQL)
# =============================================================================================

@unittest.skipUnless(MANAGER is not None, "PostgreSQL not available")
class FlowCase(WorkspaceCase):
    @classmethod
    def setUpClass(cls):
        tag = secrets.token_hex(5)
        cls.req_table, cls.reg_table = f"t1433r_{tag}", f"t1433s_{tag}"
        cls.db = DirectManager(MANAGER)
        assert ap.PostgresApprovalStore(cls.db, table=cls.req_table).ensure_schema()
        assert ap.PostgresOriginSessionRegistry(cls.db, table=cls.reg_table).ensure_schema()

    @classmethod
    def tearDownClass(cls):
        from psycopg2 import sql
        conn = cls.db.get_connection()
        try:
            cur = conn.cursor()
            for t in (cls.req_table, cls.reg_table):
                cur.execute(sql.SQL("DROP TABLE IF EXISTS {t}").format(t=sql.Identifier(t)))
            conn.commit()
        finally:
            cls.db.release_connection(conn)

    def setUp(self):
        super().setUp()
        self.enrollment = {"v": 1, "owner_id": OWNER, "os_user": getpass.getuser(), "enrollment_id": ENROLLMENT}
        self.resolver = li.LocalIdentityResolver(enrollment_loader=lambda: self.enrollment)
        li.use_local_identity_resolver_for_tests(self.resolver)
        self.addCleanup(li.use_local_identity_resolver_for_tests, None)
        self.registry = ap.PostgresOriginSessionRegistry(self.db, table=self.reg_table)
        _sql(self.db, self.req_table, "DELETE FROM {t}")        # isolated per-class test table only
        _sql(self.db, self.reg_table, "DELETE FROM {t}")
        self.store = self.make_store()
        self.voice, _ = li.identity_for_local_request("voice")
        self.console, _ = li.identity_for_local_request("text")
        self.assertIsNotNone(self.voice)
        # nothing may re-plan, call the V8 executor, or spawn processes during approval/execution
        for target in ("orchestration.executor.execute_plan", "orchestration.goal.planner.plan_goal",
                       "orchestration.goal.kernel.process_goal", "orchestration.production.prepare_v8_request",
                       "subprocess.run", "subprocess.Popen"):
            p = patch(target, side_effect=_boom)
            p.start()
            self.addCleanup(p.stop)

    def make_store(self, clock=None, validator=None):
        v = validator or ap.production_origin_validator(self.registry, enrollment_loader=lambda: self.enrollment)
        kw = {"clock": clock} if clock else {}
        return ap.PostgresApprovalStore(self.db, table=self.req_table, origin_validator=v, **kw)

    def queue(self, text, source="voice", identity=None, store=None):
        reply = aa.queue_workspace_request(text, source, identity or (self.voice if source == "voice" else self.console),
                                           store=store or self.store, registry=self.registry)
        return reply

    def pending(self, owner=OWNER):
        rows, _ = self.store.list_pending(owner, 50)
        return rows

    def row(self, approval_id):
        r = _sql(self.db, self.req_table, "SELECT state, subject, origin_channel, origin_session_id, "
                                          "approver_channel, approver_session_id FROM {t} WHERE approval_id = %s", (approval_id,))
        return r[0] if r else None

    def approve(self, request, store=None, owner=OWNER, session=SESSION_HASH):
        return aa.approve_and_execute(store or self.store, request.approval_id, owner, session)

    def latest(self):
        rows = self.pending()
        self.assertTrue(rows)
        return rows[0]


class TestVoiceToExecution(FlowCase):
    def test_V1_voice_creates_a_canonical_request_and_runs_nothing(self):
        reply = self.queue("create folder reports")
        self.assertTrue(reply.startswith("[V14.3.3] Queued for your approval"), reply)
        req = self.latest()
        self.assertEqual((req.origin_channel, req.origin_session_id, req.origin_enrollment_id, req.subject_kind,
                          req.action, req.risk, req.state),
                         ("voice", self.voice.session_id, ENROLLMENT, "workspace_action",
                          "filesystem.CREATE_DIRECTORY", "MEDIUM", "PENDING"))
        self.assertEqual(req.owner_id, OWNER)
        self.assertGreater(req.expires_unix_ms, req.created_unix_ms)
        self.assertFalse((self.ws / "reports").exists(), "queueing must not execute")
        self.assertEqual(json.loads(self.row(req.approval_id)[1]),
                         {"capability": "filesystem", "action": "CREATE_DIRECTORY",
                          "parameters": {"path": str(self.ws / "reports")}})
        self.assertNotIn(self.voice.session_id, reply)

    def test_V2_dashboard_approval_executes_exactly_the_stored_subject_and_verifies(self):
        self.queue("write file hello.txt with hello from voice")
        req = self.latest()
        done = self.approve(req)
        self.assertEqual((done.status, done.approved, done.executed, done.verified, done.outcome),
                         (S.OK, True, True, True, "OK"))
        self.assertEqual((self.ws / "hello.txt").read_text(encoding="utf-8"), "hello from voice")
        state, _subj, origin_ch, origin_sid, approver_ch, approver_sid = self.row(req.approval_id)
        self.assertEqual((state, origin_ch, origin_sid, approver_ch, approver_sid),
                         ("CONSUMED", "voice", self.voice.session_id, "dashboard", SESSION_HASH))

    def test_V3_create_directory_and_copy_file(self):
        self.queue("create folder made")
        d = self.approve(self.latest())
        self.assertEqual((d.executed, d.verified), (True, True))
        self.assertTrue((self.ws / "made").is_dir())
        (self.ws / "orig.txt").write_text("original bytes", encoding="utf-8")
        self.queue("copy orig.txt to dup.txt")
        c = self.approve(self.latest())
        self.assertEqual((c.executed, c.verified, c.outcome), (True, True, "OK"))
        self.assertEqual((self.ws / "dup.txt").read_bytes(), b"original bytes")

    def test_V4_console_origin_works_the_same_way(self):
        self.queue("create folder fromconsole", source="text")
        req = self.latest()
        self.assertEqual(req.origin_channel, "console")
        self.assertEqual(self.approve(req).verified, True)
        self.assertTrue((self.ws / "fromconsole").is_dir())

    def test_V5_reject_executes_nothing(self):
        self.queue("create folder nope")
        req = self.latest()
        self.assertEqual(self.store.reject(req.approval_id, OWNER, approver_channel="dashboard",
                                           approver_session_id=SESSION_HASH), S.OK)
        self.assertFalse((self.ws / "nope").exists())
        again = self.approve(req)
        self.assertEqual((again.approved, again.executed), (False, False))
        self.assertEqual(again.status, S.REJECTED)
        self.assertFalse((self.ws / "nope").exists())

    def test_V6_other_text_and_unsupported_actions_create_nothing(self):
        for text in ("what time is it", "move file a.txt to b.txt", "delete file a.txt", "open the browser"):
            self.assertIsNone(self.queue(text), text)
        self.assertEqual(self.pending(), [])

    def test_V7_refusals_are_spoken_text_and_create_nothing(self):
        for text, fragment in (("create folder ..\\..\\evil", "outside the workspace"),
                               ("write file .env with x", "secret"),
                               ("copy nothing.txt to z.txt", "source file")):
            reply = self.queue(text)
            self.assertIn(fragment, reply, text)
        self.assertEqual(self.pending(), [])

    def test_V8_disabled_capability_queues_nothing(self):
        with patch.dict(os.environ, {"PROACTIVE_COMPUTER_FILESYSTEM_ENABLED": "false"}):
            self.assertIn("not enabled", self.queue("create folder x"))
        with patch.dict(os.environ, {"PROACTIVE_COMPUTER_FS_ALLOWED_ROOTS": ""}):
            self.assertIn("No workspace folder", self.queue("create folder x"))
        self.assertEqual(self.pending(), [])

    def test_V9_origin_must_be_a_live_local_session(self):
        class Stranger:
            owner_id, session_id, computer_session_id = OWNER, "9" * 64, ""
        reply = aa.queue_workspace_request("create folder x", "voice", Stranger(), store=self.store, registry=self.registry)
        self.assertIn("[V14.3.3]", reply)
        self.assertEqual(self.pending(), [])
        self.assertIsNone(self.row("0" * 32))

    def test_V10_unsupported_origin_channel_refused(self):
        reply = aa.queue_workspace_request("create folder x", "http", self.voice, store=self.store, registry=self.registry)
        self.assertIn("[V14.3.3]", reply)
        self.assertEqual(self.pending(), [])

    def test_V11_submit_user_input_hook_flag_gated(self):
        import core.commands as cc
        spoken = []
        with patch.object(cc, "speak", lambda text, lang=None, **k: spoken.append(text)), \
                patch.object(cc, "stop_speaking", lambda: None), \
                patch.object(ap, "get_approval_store", return_value=(self.store, S.OK)), \
                patch.object(ap, "get_origin_session_registry", return_value=(self.registry, S.OK)), \
                patch.object(cc.doom_core, "process_request", side_effect=_boom):
            reply = cc.submit_user_input("create folder viaentry", "en", source="voice")
        self.assertTrue(reply.startswith("[V14.3.3] Queued"), reply)
        self.assertEqual(spoken, [reply])
        self.assertFalse((self.ws / "viaentry").exists())
        self.assertEqual(len(self.pending()), 1)


class TestExecutionSafety(FlowCase):
    def test_S1_replay_the_same_request_twice(self):
        self.queue("create folder once")
        req = self.latest()
        first = self.approve(req)
        self.assertTrue(first.verified)
        shutil.rmtree(self.ws / "once")
        second = self.approve(req)
        self.assertEqual((second.approved, second.executed), (False, False))
        self.assertEqual(second.status, S.CONSUMED)
        self.assertFalse((self.ws / "once").exists(), "a replay must never run the action again")

    def test_S2_the_grant_is_single_use_and_required(self):
        self.queue("write file once.txt with data")
        req = self.latest()
        grant, st = self.store.approve(req.approval_id, OWNER, approver_channel="dashboard", approver_session_id=SESSION_HASH)
        self.assertEqual(st, S.OK)
        red1, st1 = self.store.redeem(grant, OWNER, req.subject_hash)
        red2, st2 = self.store.redeem(grant, OWNER, req.subject_hash)
        self.assertEqual((st1, st2), (S.OK, S.CONSUMED))
        self.assertEqual(aa.execute_redeemed(red1, OWNER), (True, True, "OK"))
        # nothing but a RedeemedApproval is executable: subjects, plans, hashes and dicts are refused
        for bogus in (red1.subject, {"subject": red1.subject}, req.subject_hash, None, red1.request):
            self.assertEqual(aa.execute_redeemed(bogus, OWNER), (False, False, "NOT_REDEEMED"))
        forged = ap.RedeemedApproval(req, red1.subject)  # request.state is PENDING, not CONSUMED
        self.assertEqual(aa.execute_redeemed(forged, OWNER), (False, False, "NOT_REDEEMED"))

    def test_S3_concurrent_approvals_run_exactly_once(self):
        for round_no in range(4):
            self.queue(f"write file race{round_no}.txt with payload")
            req = self.latest()
            barrier = threading.Barrier(2)
            results = []

            def go():
                store = self.make_store()
                barrier.wait()
                results.append(self.approve(req, store=store))

            threads = [threading.Thread(target=go) for _ in range(2)]
            [t.start() for t in threads]
            [t.join(60) for t in threads]
            winners = [r for r in results if r.executed]
            self.assertEqual(len(winners), 1, results)
            losers = [r for r in results if not r.executed]
            self.assertEqual(len(losers), 1)
            self.assertFalse(losers[0].approved)
            self.assertIn(losers[0].status, (S.INVALID_STATE, S.CONSUMED))
            self.assertEqual((self.ws / f"race{round_no}.txt").read_text(), "payload")

    def test_S4_tampered_subject_or_hash_never_executes(self):
        self.queue("write file legit.txt with good")
        req = self.latest()
        _sql(self.db, self.req_table, "UPDATE {t} SET subject = %s WHERE approval_id = %s",
             (json.dumps({"capability": "filesystem", "action": "WRITE_FILE",
                          "parameters": {"path": str(self.ws / "evil.txt"), "content": "evil"}}), req.approval_id))
        done = self.approve(req)
        self.assertEqual((done.approved, done.executed, done.status), (False, False, S.INVALIDATED))
        self.assertFalse((self.ws / "evil.txt").exists())
        self.assertFalse((self.ws / "legit.txt").exists())
        self.queue("write file legit2.txt with good")
        req2 = self.latest()
        _sql(self.db, self.req_table, "UPDATE {t} SET subject_hash = %s WHERE approval_id = %s", ("0" * 64, req2.approval_id))
        self.assertEqual(self.approve(req2).status, S.INVALIDATED)
        self.assertFalse((self.ws / "legit2.txt").exists())

    def test_S5_subject_that_no_longer_satisfies_policy_is_invalidated(self):
        for action in ("MOVE_FILE", "DELETE_FILE"):
            canonical = aa.ap.canonical_subject({"capability": "filesystem", "action": action,
                                                 "parameters": {"path": str(self.ws / "x")}})
            now = int(time.time() * 1000)
            aid = secrets.token_hex(16)
            _sql(self.db, self.req_table,
                 "INSERT INTO {t} (approval_id, owner_id, origin_channel, origin_session_id, origin_enrollment_id, "
                 "subject_kind, action, risk, subject, subject_hash, state, created_unix_ms, expires_unix_ms) "
                 "VALUES (%s,%s,'voice',%s,%s,'workspace_action',%s,'MEDIUM',%s,%s,'PENDING',%s,%s)",
                 (aid, OWNER, self.voice.session_id, ENROLLMENT, f"filesystem.{action}", canonical,
                  ap._hash_text("workspace_action", canonical), now, now + 120_000))
            (self.ws / "x").write_text("keep me")
            done = aa.approve_and_execute(self.store, aid, OWNER, SESSION_HASH)
            self.assertEqual((done.approved, done.executed), (False, False))
            self.assertEqual((self.ws / "x").read_text(), "keep me")

    def test_S6_wrong_owner_cannot_approve_or_execute(self):
        self.queue("create folder private")
        req = self.latest()
        done = self.approve(req, owner="intruder")
        self.assertEqual((done.status, done.approved, done.executed), (S.NOT_FOUND, False, False))
        self.assertFalse((self.ws / "private").exists())
        self.assertEqual(self.row(req.approval_id)[0], "PENDING")

    def test_S7_revoked_enrollment_session_or_reenrollment_refuses(self):
        self.queue("create folder a1")
        req = self.latest()
        self.enrollment = {**self.enrollment, "enrollment_id": "f" * 32}       # owner re-enrolled
        self.assertEqual(self.approve(req).status, S.INVALIDATED)
        self.enrollment = {**self.enrollment, "enrollment_id": ENROLLMENT}
        self.queue("create folder a2", source="text")
        req2 = self.latest()
        self.resolver.revoke_all()                                              # sessions revoked / shut down
        self.assertEqual(self.approve(req2).status, S.INVALIDATED)
        for name in ("a1", "a2"):
            self.assertFalse((self.ws / name).exists())

    def test_S8_expired_request_refuses(self):
        clock = [time.time()]
        store = self.make_store(clock=lambda: clock[0])
        self.queue("create folder late", store=store)
        req = store.list_pending(OWNER, 5)[0][0]
        clock[0] += ap.APPROVAL_TTL_SECONDS + 1
        done = self.approve(req, store=store)
        self.assertEqual((done.status, done.executed), (S.EXPIRED, False))
        self.assertFalse((self.ws / "late").exists())

    def test_S9_disabled_capability_at_approval_does_not_burn_the_request(self):
        self.queue("create folder gated")
        req = self.latest()
        with patch.dict(os.environ, {"PROACTIVE_COMPUTER_FILESYSTEM_ENABLED": "false"}):
            done = self.approve(req)
        self.assertEqual((done.approved, done.blocked), (False, "FILESYSTEM_DISABLED"))
        self.assertEqual(self.row(req.approval_id)[0], "PENDING")
        self.assertEqual(self.approve(req).verified, True)       # enabled again: still approvable

    def test_S10_roots_changed_after_request_fails_closed_without_retry(self):
        self.queue("write file moved.txt with x")
        req = self.latest()
        other = self.tmp / "other_root"
        other.mkdir()
        with patch.dict(os.environ, {"PROACTIVE_COMPUTER_FS_ALLOWED_ROOTS": str(other)}):
            done = self.approve(req)
        self.assertEqual((done.approved, done.executed, done.verified), (True, False, False))
        self.assertIn(done.outcome, ("PATH_NOT_ALLOWED", "PATH_ESCAPE_BLOCKED"))
        self.assertFalse((self.ws / "moved.txt").exists())
        self.assertEqual(self.row(req.approval_id)[0], "CONSUMED")           # no automatic retry possible

    def test_S11_verification_failure_is_reported_never_retried(self):
        self.queue("write file vf.txt with expected")
        req = self.latest()
        from proactive.computer.fs import kernel
        calls = []
        real = kernel.execute_fs_action
        with patch.object(aa, "_verify", return_value=False), \
                patch("proactive.computer.fs.kernel.execute_fs_action", side_effect=lambda r: (calls.append(r), real(r))[1]):
            done = self.approve(req)
        self.assertEqual((done.executed, done.verified, done.outcome), (True, False, "VERIFICATION_FAILED"))
        self.assertEqual(len(calls), 1, "no automatic retry")

    def test_S12_kernel_is_called_once_with_approved_state_and_exact_bytes(self):
        self.queue("write file exact.txt with exact bytes")
        req = self.latest()
        from proactive.computer.actions.types import ApprovalState
        from proactive.computer.fs import kernel
        seen = []
        real = kernel.execute_fs_action
        with patch("proactive.computer.fs.kernel.execute_fs_action", side_effect=lambda r: (seen.append(r), real(r))[1]):
            self.approve(req)
        self.assertEqual(len(seen), 1)
        r = seen[0]
        self.assertEqual((r.action_type.value, r.path, r.content, r.approval_state, r.owner_id),
                         ("WRITE_FILE", str(self.ws / "exact.txt"), b"exact bytes", ApprovalState.APPROVED, OWNER))

    def test_S13_copy_source_changed_after_approval_is_refused(self):
        (self.ws / "s.txt").write_text("approved content")
        self.queue("copy s.txt to d.txt")
        req = self.latest()
        (self.ws / "s.txt").write_text("swapped content")
        done = self.approve(req)
        self.assertEqual((done.executed, done.outcome), (False, "SOURCE_CHANGED"))
        self.assertFalse((self.ws / "d.txt").exists())

    def test_S14_existing_targets_are_not_clobbered_unexpectedly(self):
        (self.ws / "dir_exists").mkdir()
        self.queue("create folder fresh")
        (self.ws / "fresh").mkdir()                       # appears between request and approval
        done = self.approve(self.latest())
        self.assertEqual((done.executed, done.verified), (False, False))
        self.assertEqual(done.outcome, "PRECONDITION_FAILED")

    def test_S15_audit_trail_has_no_content_or_secrets(self):
        security_audit.clear_for_tests()
        self.queue("write file audit.txt with TOP-SECRET-CONTENT")
        req = self.latest()
        self.approve(req)
        trail = json.dumps(security_audit.recent())
        self.assertIn("APPROVAL_EXEC", trail)
        for leaked in ("TOP-SECRET-CONTENT", self.voice.session_id, SESSION_HASH, ENROLLMENT, req.subject_hash):
            self.assertNotIn(leaked, trail)

    def test_S17_verification_is_independent_of_the_kernels_own_success(self):
        self.queue("write file wrongbytes.txt with the approved bytes")
        req = self.latest()
        from proactive.computer.fs import kernel
        real = kernel.execute_fs_action

        def lying_kernel(request):          # reports success, but writes different bytes
            result = real(request)
            Path(request.path).write_bytes(b"NOT what was approved")
            return result

        with patch("proactive.computer.fs.kernel.execute_fs_action", side_effect=lying_kernel):
            done = self.approve(req)
        self.assertEqual((done.executed, done.verified, done.outcome), (True, False, "VERIFICATION_FAILED"))

    def test_S16_nothing_outside_the_workspace_was_ever_touched(self):
        before = sorted(p.name for p in self.outside.iterdir())
        self.queue("create folder inside")
        self.approve(self.latest())
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), before)


class TestCrossProcess(FlowCase):
    """A separate OS process is the voice side: it opens a V14.2 session, publishes it and queues the
    request. This process (the dashboard) approves; the voice process is gone or already shut down."""

    CHILD = r"""
import getpass, os, sys
sys.path.insert(0, '.')
from core.v14 import local_identity as li, approvals as ap, approved_actions as aa
from proactive.config import OWNER_ID
from database.postgres_db import postgres_manager as m
enr = {"v": 1, "owner_id": OWNER_ID, "os_user": getpass.getuser(), "enrollment_id": os.environ["T_ENR"]}
li.use_local_identity_resolver_for_tests(li.LocalIdentityResolver(enrollment_loader=lambda: enr))
reg = ap.PostgresOriginSessionRegistry(m, table=os.environ["T_REG"])
li.add_session_observer(reg.observer())
ident, code = li.identity_for_local_request("voice")
store = ap.PostgresApprovalStore(m, table=os.environ["T_REQ"], origin_validator=ap.production_origin_validator(
    reg, enrollment_loader=lambda: enr))
reply = aa.queue_workspace_request(os.environ["T_TEXT"], "voice", ident, store=store, registry=reg)
print("CHILD", code, "Queued" in str(reply), ident.session_id)
if sys.argv[1] == "shutdown":
    li.reset_local_identity()
"""

    def run_child(self, mode, text):
        env = {**os.environ, "T_ENR": ENROLLMENT, "T_REG": self.reg_table, "T_REQ": self.req_table,
               "T_TEXT": text, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
        with patch("subprocess.Popen", _REAL_POPEN), patch("subprocess.run", _REAL_RUN):   # only to spawn the child
            out = subprocess.run([sys.executable, "-c", self.CHILD, mode], capture_output=True, text=True,
                                 timeout=240, cwd=str(ROOT), env=env)
        line = [ln for ln in out.stdout.splitlines() if ln.startswith("CHILD")]
        self.assertTrue(line, out.stderr[-500:])
        _tag, code, queued, sid = line[-1].split()
        self.assertEqual((code, queued), ("OK", "True"))
        return sid

    def test_X1_voice_process_queues_dashboard_process_approves_and_executes(self):
        li.use_local_identity_resolver_for_tests(None)          # the dashboard does not know the session
        sid = self.run_child("live", "create folder from_voice_process")
        req = self.latest()
        self.assertEqual((req.origin_channel, req.origin_session_id), ("voice", sid))
        self.assertFalse((self.ws / "from_voice_process").exists())
        done = self.approve(req)
        self.assertEqual((done.executed, done.verified), (True, True))
        self.assertTrue((self.ws / "from_voice_process").is_dir())

    def test_X2_voice_process_shutdown_before_approval_refuses(self):
        li.use_local_identity_resolver_for_tests(None)
        self.run_child("shutdown", "create folder orphaned")
        done = self.approve(self.latest())
        self.assertEqual((done.status, done.executed), (S.INVALIDATED, False))
        self.assertFalse((self.ws / "orphaned").exists())


# =============================================================================================
# 3. Dashboard routes (real V14.1 boundary)
# =============================================================================================

class RouteCase(FlowCase):
    def setUp(self):
        super().setUp()
        self.ask_row = {"owner_id": OWNER, "session_id_hash": SESSION_HASH, "csrf_token": CSRF,
                        "expires_at": time.time() + 3600, "revoked_at": None}
        for p in (patch.object(ask_session.proactive_store, "get_ask_session",
                               side_effect=lambda h: self.ask_row if h == SESSION_HASH else None),
                  patch.object(ap, "get_approval_store", side_effect=lambda *a, **k: (self.store, S.OK))):
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.client.cookies.set(ask_session.COOKIE_NAME, RAW)

    def post(self, aid, kind="approve", csrf=True, origin=DASH_ORIGIN, **kw):
        h = {"Origin": origin}
        if csrf:
            h["X-DOOM-CSRF"] = CSRF
        return self.client.post(f"/api/v14/approvals/{aid}/{kind}", headers=h, **kw)


class TestRoutes(RouteCase):
    def test_R1_approve_route_runs_and_reports_verification_only(self):
        self.queue("write file viaroute.txt with route content")
        req = self.latest()
        r = self.post(req.approval_id)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"ok": True, "approval_id": req.approval_id, "status": "APPROVED",
                                    "executed": True, "verified": True, "outcome": "OK"})
        self.assertEqual((self.ws / "viaroute.txt").read_text(), "route content")
        for leaked in ("route content", str(self.ws), SESSION_HASH, CSRF, req.subject_hash, "authorization"):
            self.assertNotIn(leaked, r.text)

    def test_R2_body_cannot_inject_grant_hash_subject_owner_or_path(self):
        self.queue("create folder realdir")
        req = self.latest()
        evil = {"authorization_id": "x" * 43, "subject_hash": "0" * 64, "plan_hash": "1" * 64, "owner_id": "intruder",
                "session_id": "z", "channel": "dashboard", "approver_channel": "voice",
                "subject": {"capability": "filesystem", "action": "CREATE_DIRECTORY",
                            "parameters": {"path": str(self.ws / "injected")}}}
        r = self.post(req.approval_id, json=evil)
        self.assertEqual(r.status_code, 200)
        self.assertTrue((self.ws / "realdir").is_dir())
        self.assertFalse((self.ws / "injected").exists())

    def test_R3_security_boundary_still_applies(self):
        self.queue("create folder guarded")
        req = self.latest()
        anon = TestClient(dash.app, base_url=DASH_ORIGIN)
        self.assertEqual(anon.post(f"/api/v14/approvals/{req.approval_id}/approve",
                                   headers={"Origin": DASH_ORIGIN, "X-DOOM-CSRF": CSRF}).status_code, 401)
        self.assertEqual(self.post(req.approval_id, csrf=False).status_code, 403)
        self.assertEqual(self.post(req.approval_id, origin="http://evil.example").status_code, 403)
        self.assertFalse((self.ws / "guarded").exists())
        self.assertEqual(self.row(req.approval_id)[0], "PENDING")

    def test_R4_capability_disabled_returns_409_and_keeps_request(self):
        self.queue("create folder offline")
        req = self.latest()
        with patch.dict(os.environ, {"PROACTIVE_COMPUTER_FILESYSTEM_ENABLED": "false"}):
            r = self.post(req.approval_id)
        self.assertEqual((r.status_code, r.json()["error"], r.json()["reason"]), (409, "EXECUTION_DISABLED", "FILESYSTEM_DISABLED"))
        self.assertEqual(self.row(req.approval_id)[0], "PENDING")

    def test_R5_replay_and_race_through_http(self):
        self.queue("create folder httponce")
        req = self.latest()
        first, second = self.post(req.approval_id), self.post(req.approval_id)
        self.assertEqual((first.status_code, second.status_code), (200, 409))
        self.assertEqual(second.json()["error"], "APPROVAL_CONSUMED")

    def test_R6_legacy_subject_kinds_keep_v1432_behaviour(self):
        subject = {"capability": "filesystem", "action": "WRITE_FILE",
                   "parameters": {"path": str(self.ws / "legacy.txt"), "content": "x"}}
        req, st = self.store.create(owner_id=OWNER, origin_channel="voice", origin_session_id=self.voice.session_id,
                                    origin_enrollment_id=ENROLLMENT, subject_kind="v8_plan",
                                    action="filesystem.WRITE_FILE", risk="MEDIUM", subject=subject)
        self.assertEqual(st, S.OK)
        r = self.post(req.approval_id)
        self.assertEqual(r.json(), {"ok": True, "approval_id": req.approval_id, "status": "APPROVED", "executed": False})
        self.assertFalse((self.ws / "legacy.txt").exists(), "only workspace_action subjects execute")


# =============================================================================================
# 4. D1 — the V8 executor no longer treats a plan hash as authorization
# =============================================================================================

class TestD1(unittest.TestCase):
    def setUp(self):
        from orchestration import executor as ex
        from test_v11_8_end_to_end_integration import COMPUTER_SESSION, SESSION, make_plan, make_step
        self.ex = ex
        self.env = patch.dict(os.environ, {"PROACTIVE_V8_ENABLED": "true"})
        self.env.start()
        self.addCleanup(self.env.stop)
        ex.reset_execution_claims_for_tests()
        ex.reset_execution_ledger_for_tests()
        self.addCleanup(ex.reset_execution_claims_for_tests)
        self.plan = make_plan([make_step("s1", "computer", "CLICK", [("name", "Save")], risk="MEDIUM", approval=True)],
                              goal_id="d1_goal", plan_risk="MEDIUM", approval=True, computer_session_id=COMPUTER_SESSION)
        self.identity = ex.ExecutionIdentity(owner_id=self.plan.owner_id, session_id=SESSION, computer_session_id=COMPUTER_SESSION)
        self.calls = []
        spy = lambda step, plan: (self.calls.append(step.action), "SUCCESS")[1]  # noqa: E731
        p = patch.dict(ex._DEFAULTS, {"computer": spy, "verification": lambda s, p: "SUCCESS"})
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: ex.reset_execution_ledger_for_tests())

    def run_plan(self, hash_value=None, identity=None):
        ex = self.ex
        ex.reset_execution_ledger_for_tests()
        return ex.execute_plan(self.plan, identity=identity or self.identity,
                               authorized_plan_hash=self.plan.plan_hash if hash_value is None else hash_value)

    def test_D1_plan_hash_alone_does_not_authorize(self):
        result = self.run_plan()
        self.assertEqual(result.status, self.ex.ExecutionStatus.APPROVAL_REQUIRED)
        self.assertEqual(self.calls, [], "no adapter may run on a bare hash")
        self.assertFalse(result.approval_granted)

    def test_D2_a_registered_claim_is_redeemed_exactly_once(self):
        self.ex.register_execution_claim(self.plan, self.identity)
        first = self.run_plan()
        self.assertNotEqual(first.status, self.ex.ExecutionStatus.APPROVAL_REQUIRED, first.status)
        self.assertEqual(self.calls, ["CLICK"])
        again = self.run_plan()
        self.assertEqual(again.status, self.ex.ExecutionStatus.APPROVAL_REQUIRED)
        self.assertEqual(self.calls, ["CLICK"], "the claim is single use")

    def test_D3_claim_is_bound_to_plan_owner_and_session(self):
        ex = self.ex
        ex.register_execution_claim(self.plan, self.identity)
        other_session = ex.ExecutionIdentity(self.identity.owner_id, "someone-elses-session", self.identity.computer_session_id)
        self.assertEqual(self.run_plan(identity=other_session).status, ex.ExecutionStatus.SESSION_UNAVAILABLE)
        self.assertEqual(self.calls, [])
        # a claim for a different plan hash does not authorize this one
        from test_v11_8_end_to_end_integration import COMPUTER_SESSION, make_plan, make_step
        other = make_plan([make_step("s1", "computer", "CLICK", [("name", "Delete")], risk="MEDIUM", approval=True)],
                          goal_id="d1_other", plan_risk="MEDIUM", approval=True, computer_session_id=COMPUTER_SESSION)
        ex.reset_execution_claims_for_tests()
        ex.register_execution_claim(other, self.identity)
        self.assertEqual(self.run_plan().status, ex.ExecutionStatus.APPROVAL_REQUIRED)
        self.assertEqual(self.calls, [])

    def test_D4_claims_expire(self):
        self.ex.register_execution_claim(self.plan, self.identity)
        real = time.time
        with patch.object(self.ex.time, "time", lambda: real() + self.ex._CLAIM_TTL_SECONDS + 1):
            self.assertEqual(self.run_plan().status, self.ex.ExecutionStatus.APPROVAL_REQUIRED)
        self.assertEqual(self.calls, [])

    def test_D5_a_wrong_hash_never_authorizes_even_with_a_claim(self):
        self.ex.register_execution_claim(self.plan, self.identity)
        self.assertEqual(self.run_plan(hash_value="0" * 64).status, self.ex.ExecutionStatus.APPROVAL_REQUIRED)
        self.assertEqual(self.calls, [])

    def test_D6_claim_authorization_registers_the_claim_and_bare_hash_stays_useless(self):
        from orchestration import authorization as auth
        auth.reset_authorization_store_for_tests()
        with patch("orchestration.authorization.verified_computer_session_id", side_effect=lambda o, cs: (cs, "OK")):
            pid, code = auth.stash_pending_plan(self.plan, self.identity)
            self.assertEqual(code, "OK")
            self.assertEqual(self.run_plan().status, self.ex.ExecutionStatus.APPROVAL_REQUIRED)   # stashed != approved
            claim, code = auth.claim_authorization(pid, self.identity)
            self.assertEqual(code, "OK")
            ran = self.ex.execute_plan(claim.plan, identity=claim.identity, authorized_plan_hash=claim.authorized_plan_hash)
            self.assertNotEqual(ran.status, self.ex.ExecutionStatus.APPROVAL_REQUIRED)
            self.assertEqual(self.calls, ["CLICK"])
            replay = self.ex.execute_plan(claim.plan, identity=claim.identity, authorized_plan_hash=claim.authorized_plan_hash)
            self.assertEqual(replay.status, self.ex.ExecutionStatus.APPROVAL_REQUIRED)

    def test_D7_claim_registry_is_bounded(self):
        ex = self.ex
        from test_v11_8_end_to_end_integration import COMPUTER_SESSION, make_plan, make_step
        for i in range(ex._MAX_CLAIMS + 40):
            plan = make_plan([make_step("s1", "computer", "CLICK", [("name", f"b{i}")], risk="MEDIUM", approval=True)],
                             goal_id=f"bound_{i}", plan_risk="MEDIUM", approval=True, computer_session_id=COMPUTER_SESSION)
            ex.register_execution_claim(plan, self.identity)
        self.assertLessEqual(len(ex._CLAIMS), ex._MAX_CLAIMS)

    def test_D8_test_hook_context_is_the_only_legacy_path(self):
        ex = self.ex
        spy = lambda step, plan: (self.calls.append(step.action), "SUCCESS")[1]  # noqa: E731
        with ex.use_test_execution_hooks(adapters={"computer": spy, "verification": lambda s, p: "SUCCESS"}):
            ran = self.run_plan()
        self.assertNotEqual(ran.status, ex.ExecutionStatus.APPROVAL_REQUIRED)
        self.assertEqual(self.run_plan().status, ex.ExecutionStatus.APPROVAL_REQUIRED, "outside the hook context it is refused")


# =============================================================================================
# 5. UI messages (Node, fake DOM)
# =============================================================================================

UI_HARNESS = r"""
const P = require(process.argv[2]);
class El { constructor(t){ this.tagName=t; this.children=[]; this.attrs={}; this.listeners={}; this.hidden=false;
  this.disabled=false; this._text=""; this.className=""; }
  get firstChild(){ return this.children[0]||null; } removeChild(c){ this.children=this.children.filter(x=>x!==c); }
  appendChild(c){ this.children.push(c); return c; } set textContent(v){ this._text=String(v); this.children=[]; }
  get textContent(){ return this._text+this.children.map(c=>c.textContent).join(""); }
  setAttribute(k,v){ this.attrs[k]=String(v); } getAttribute(k){ return this.attrs[k]; }
  addEventListener(t,f){ this.listeners[t]=f; } click(){ return this.listeners.click&&this.listeners.click(); }
  querySelectorAll(tag){ const o=[]; const w=e=>e.children.forEach(c=>{ if(c.tagName===tag) o.push(c); w(c); }); w(this); return o; } }
const doc = { createElement: t => new El(t) };
const now = Date.now();
const list = new El("ul"), panel = new El("section"), status = new El("div"), count = new El("span");
const item = { approval_id: "a1", action: "filesystem.WRITE_FILE", risk: "MEDIUM", origin_channel: "voice",
  created_unix_ms: now-1000, expires_unix_ms: now+60000, description: { summary: "Write 5 bytes to a.txt" } };
let reply;
const resp = (s, b) => Promise.resolve({ status: s, ok: s < 300, json: () => Promise.resolve(b) });
const fetchFn = (u, o) => o.method === "GET" ? resp(200, { ok: true, enabled: true, approvals: [item] }) : reply();
(async () => {
  const p = P.createPanel({ doc, panel, list, status, count, fetchFn, clock: () => now });
  await p.refresh();
  const out = {};
  const run = async (r) => { reply = r; await p.decide("a1", "approve", list.children[0]); return status.textContent; };
  out.verified = (await run(() => resp(200, { ok: true, status: "APPROVED", executed: true, verified: true, outcome: "OK" })));
  out.unverified = (await run(() => resp(200, { ok: true, status: "APPROVED", executed: true, verified: false, outcome: "VERIFICATION_FAILED" })));
  out.notrun = (await run(() => resp(200, { ok: true, status: "APPROVED", executed: false, verified: false, outcome: "PATH_NOT_ALLOWED" })));
  out.disabled = (await run(() => resp(409, { ok: false, error: "EXECUTION_DISABLED", reason: "FILESYSTEM_DISABLED" })));
  out.legacy = (await run(() => resp(200, { ok: true, status: "APPROVED", executed: false })));
  out.tone = status.getAttribute("data-tone");
  console.log(JSON.stringify(out));
})().catch(e => console.log(JSON.stringify({ crashed: String(e) })));
"""


class TestUI(unittest.TestCase):
    JS = ROOT / "dashboard" / "static" / "js" / "doom-approvals.js"

    def test_U1_messages_never_claim_success_without_verification(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        tmp = tempfile.mkdtemp(prefix="doom_v1433_ui_")
        self.addCleanup(shutil.rmtree, tmp, True)
        harness = os.path.join(tmp, "h.js")
        Path(harness).write_text(UI_HARNESS, encoding="utf-8")
        out = subprocess.run([node, harness, str(self.JS)], capture_output=True, text=True, timeout=60)
        res = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertNotIn("crashed", res, res)
        self.assertEqual(res["verified"], "Approved and completed. The result was verified.")
        self.assertIn("could not be verified", res["unverified"])
        self.assertNotIn("completed", res["unverified"])
        self.assertIn("did not run", res["notrun"])
        self.assertIn("PATH_NOT_ALLOWED", res["notrun"])
        self.assertIn("nothing was approved", res["disabled"])
        self.assertTrue(res["legacy"].startswith("Approved."))
        self.assertNotIn("completed", res["legacy"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
