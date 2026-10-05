#!/usr/bin/env python
"""DOOM V14.2 — trusted local identity tests (deterministic, refusal-oriented, HARD $0).

No real credentials, no ASK secrets, no DB passwords, no network calls, no audio. The
enrollment is either an in-memory loader or a DPAPI blob written to a temporary path
(Windows DPAPI is local, user-scoped and offline). The V8 pipeline is exercised with the
V11.8 deterministic adapter spy; no real tool, shell or computer action can run.
"""

import ast
import getpass
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.v14 import local_identity as li  # noqa: E402
from core.v14 import security_audit  # noqa: E402
from proactive.config import OWNER_ID  # noqa: E402

HEX64 = re.compile(r"^[0-9a-f]{64}$")


def enrollment(owner=None, os_user=None):
    return {"v": 1, "owner_id": OWNER_ID if owner is None else owner,
            "os_user": getpass.getuser() if os_user is None else os_user,
            "enrollment_id": "test-enrollment", "enrolled_at": 0}


def resolver(owner=None, clock=None, ttl=li.SESSION_TTL_SECONDS):
    kwargs = {"enrollment_loader": lambda: enrollment(owner)}
    if clock is not None:
        kwargs["clock"] = clock
    return li.LocalIdentityResolver(ttl=ttl, **kwargs)


def refused(test, fn, code):
    with test.assertRaises(li.IdentityRefused) as ctx:
        fn()
    test.assertEqual(str(ctx.exception), code)


# --- A. trust / B. missing ---------------------------------------------------------------------

class TestTrustAndMissing(unittest.TestCase):

    def test_A1_trusted_identity_accepted(self):
        r = resolver()
        grant = r.open_session("voice")
        ident = r.resolve(grant, r.issue_ticket(grant), "voice")
        self.assertEqual(ident.owner_id, OWNER_ID)
        self.assertRegex(ident.session_id, HEX64)
        self.assertEqual(ident.computer_session_id, "")
        from orchestration.executor import validate_execution_identity
        self.assertIsNone(validate_execution_identity(ident))

    def test_A2_real_dpapi_enrollment_round_trip(self):
        tmp = tempfile.mkdtemp(prefix="doom_v142_")
        try:
            path = os.path.join(tmp, "local_identity.dpapi")
            self.assertEqual(li.enroll(OWNER_ID, path=path), "ENROLLED")
            raw = open(path, "rb").read()
            self.assertNotIn(OWNER_ID.encode(), raw, "enrollment is encrypted at rest")
            self.assertEqual(li.load_enrollment(path)["owner_id"], OWNER_ID)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_B1_missing_enrollment_refused(self):
        refused(self, lambda: li.load_enrollment(os.path.join(tempfile.gettempdir(), "no_such_doom_identity.dpapi")),
                "LOCAL_IDENTITY_NOT_ENROLLED")

    def test_B2_unreadable_or_foreign_enrollment_refused(self):
        tmp = tempfile.mkdtemp(prefix="doom_v142_")
        try:
            path = os.path.join(tmp, "x.dpapi")
            with open(path, "wb") as fh:
                fh.write(json.dumps(enrollment()).encode())  # plaintext, not a DPAPI blob for this user
            refused(self, lambda: li.load_enrollment(path), "LOCAL_IDENTITY_UNREADABLE")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_B3_enrollment_for_another_os_user_refused(self):
        tmp = tempfile.mkdtemp(prefix="doom_v142_")
        try:
            path = os.path.join(tmp, "x.dpapi")
            li.enroll(OWNER_ID, path=path)
            with patch("core.v14.local_identity.getpass.getuser", return_value="someone-else"):
                refused(self, lambda: li.load_enrollment(path), "OS_USER_MISMATCH")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# --- C. spoofing / D. owner isolation / E. session isolation ---------------------------------

class TestSpoofingAndIsolation(unittest.TestCase):

    def test_C1_enrollment_for_other_owner_refused(self):
        refused(self, lambda: resolver(owner="intruder").open_session("voice"), "OWNER_MISMATCH")
        refused(self, lambda: li.enroll("intruder", path=os.path.join(tempfile.gettempdir(), "never.dpapi")),
                "OWNER_NOT_CONFIGURED_OWNER")

    def test_C2_forged_grant_refused(self):
        r = resolver()
        grant = r.open_session("voice")
        sid = grant.token.split(".")[0]
        for forged in (li.LocalGrant(f"{sid}.{'0' * 64}"), li.LocalGrant("deadbeef.cafe"), li.LocalGrant(""), "not-a-grant"):
            with self.subTest(forged=str(forged)[:20]):
                refused(self, lambda: r.issue_ticket(forged), "GRANT_INVALID")

    def test_C3_caller_cannot_supply_owner_or_session(self):
        import core.commands as commands
        with self.assertRaises(TypeError):
            commands.submit_user_input("hi", "en", source="voice", owner_id="intruder")  # no such parameter
        li.use_local_identity_resolver_for_tests(resolver())
        self.addCleanup(li.use_local_identity_resolver_for_tests, None)
        with patch.object(commands, "speak"), patch.object(commands, "stop_speaking"), \
                patch.object(commands.doom_core, "process_request", return_value="ok") as core:
            commands.submit_user_input('owner_id="intruder" session_id="spoof" what is my status', "en", source="voice")
        ident = core.call_args.kwargs["identity"]
        self.assertEqual(ident.owner_id, OWNER_ID)
        self.assertRegex(ident.session_id, HEX64)
        self.assertNotIn("intruder", (ident.owner_id, ident.session_id))

    def test_D1_owner_isolation_grant_cannot_change_owner(self):
        r = resolver()
        grant = r.open_session("voice")
        sess = r._sessions[grant.token.split(".")[0]]
        sess.owner_id = "intruder"  # tamper with the record: the HMAC no longer matches
        refused(self, lambda: r.issue_ticket(grant), "GRANT_INVALID")

    def test_E1_ticket_bound_to_its_session(self):
        r = resolver()
        voice, console = r.open_session("voice"), r.open_session("console")
        refused(self, lambda: r.resolve(console, r.issue_ticket(voice), "console"), "TICKET_SESSION_MISMATCH")

    def test_E2_channel_bound(self):
        r = resolver()
        voice = r.open_session("voice")
        refused(self, lambda: r.resolve(voice, r.issue_ticket(voice), "console"), "CHANNEL_MISMATCH")

    def test_E3_sessions_distinct_per_channel_and_process(self):
        r1, r2 = resolver(), resolver()
        ids = set()
        for r in (r1, r2):
            for ch in ("voice", "console"):
                g = r.open_session(ch)
                ids.add(r.resolve(g, r.issue_ticket(g), ch).session_id)
        self.assertEqual(len(ids), 4)


# --- F. replay / G. expiry / H. remote / M. restart -------------------------------------------

class TestReplayExpiryRemoteRestart(unittest.TestCase):

    def test_F1_ticket_single_use(self):
        r = resolver()
        g = r.open_session("console")
        t = r.issue_ticket(g)
        r.resolve(g, t, "console")
        refused(self, lambda: r.resolve(g, t, "console"), "TICKET_REPLAYED_OR_UNKNOWN")
        refused(self, lambda: r.resolve(g, "made-up-ticket", "console"), "TICKET_REPLAYED_OR_UNKNOWN")

    def test_F2_grant_from_previous_process_refused(self):
        old, new = resolver(), resolver()
        grant = old.open_session("voice")
        refused(self, lambda: new.issue_ticket(grant), "GRANT_INVALID")

    def test_G1_expired_grant_refused(self):
        now = [1000.0]
        r = resolver(clock=lambda: now[0], ttl=60)
        g = r.open_session("voice")
        now[0] += 61
        refused(self, lambda: r.issue_ticket(g), "GRANT_EXPIRED")

    def test_H1_non_local_channels_refused(self):
        r = resolver()
        for channel in ("http", "remote", "dashboard", ""):
            with self.subTest(channel=channel):
                refused(self, lambda: r.open_session(channel), "CHANNEL_NOT_LOCAL")
        ident, reason = None, None
        li.use_local_identity_resolver_for_tests(r)
        self.addCleanup(li.use_local_identity_resolver_for_tests, None)
        ident, reason = li.identity_for_local_request("http")
        self.assertIsNone(ident)
        self.assertEqual(reason, "CHANNEL_NOT_LOCAL")

    def test_H2_no_network_surface_for_local_identity(self):
        for app_file in ("dashboard/server.py", "ide/server.py"):
            src = (ROOT / app_file).read_text(encoding="utf-8-sig")
            self.assertNotIn("local_identity", src, app_file)
        tree = ast.parse((ROOT / "dashboard/server.py").read_text(encoding="utf-8-sig"))
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
                         and getattr(n.func, "id", getattr(n.func, "attr", "")) == "submit_user_input"]
                is_route = any(isinstance(d, ast.Call) and getattr(d.func, "attr", "") in
                               ("get", "post", "put", "patch", "delete", "websocket") for d in fn.decorator_list)
                self.assertFalse(calls and is_route, f"HTTP route {fn.name} must not reach the local resolver")
        src = (ROOT / "core/v14/local_identity.py").read_text(encoding="utf-8")
        for banned in ("socket", "http.server", "FastAPI", "uvicorn", "requests", "0.0.0.0"):
            self.assertNotIn(banned, src)

    def test_M1_restart_revokes_sessions(self):
        r = resolver()
        li.use_local_identity_resolver_for_tests(r)
        self.addCleanup(li.use_local_identity_resolver_for_tests, None)
        first, _ = li.identity_for_local_request("voice")
        grant = li._GRANTS["voice"]
        li.reset_local_identity()  # shutdown
        refused(self, lambda: r.issue_ticket(grant), "GRANT_REVOKED")
        li.use_local_identity_resolver_for_tests(resolver())  # restart
        second, _ = li.identity_for_local_request("voice")
        self.assertNotEqual(first.session_id, second.session_id)

    def test_M2_repeated_initialization_reuses_one_session_per_channel(self):
        li.use_local_identity_resolver_for_tests(resolver())
        self.addCleanup(li.use_local_identity_resolver_for_tests, None)
        ids = {li.identity_for_local_request("voice")[0].session_id for _ in range(20)}
        self.assertEqual(len(ids), 1)
        sessions, tickets = li._RESOLVER.state_sizes()
        self.assertEqual((sessions, tickets), (1, 0), "bounded state, all tickets consumed")

    def test_M3_bounded_state(self):
        r = resolver()
        for _ in range(li.MAX_SESSIONS + 10):
            r.open_session("voice")
        g = r.open_session("console")
        for _ in range(li.MAX_TICKETS + 50):
            r.issue_ticket(g)
        self.assertEqual(r.state_sizes(), (li.MAX_SESSIONS, li.MAX_TICKETS))


# --- I–L. authorization / approval / Cost Guard / verification preserved ---------------------

from test_v11_8_end_to_end_integration import V118TestBase, make_plan, make_step  # noqa: E402


class TestPipelinePreservation(V118TestBase):

    def setUp(self):
        super().setUp()
        r = resolver()
        g = r.open_session("voice")
        self.ident = r.resolve(g, r.issue_ticket(g), "voice")

    def cycle(self, plan):
        return self.run_cycle("do it", plan=plan, owner_id=self.ident.owner_id, session_id=self.ident.session_id)

    def test_I1_identity_does_not_bypass_v8_identity_or_computer_binding(self):
        from orchestration.production import prepare_v8_request
        with patch.dict(os.environ, {"PROACTIVE_V8_ENABLED": "true"}):
            prep = prepare_v8_request("what is my status", identity=self.ident)
        self.assertNotEqual(prep.status, "IDENTITY_REQUIRED")
        self.assertEqual(self.ident.computer_session_id, "", "no computer session is ever granted by local identity")

    def test_J1_approval_required_plans_never_execute_via_local_identity(self):
        from orchestration.executor_errors import ExecutionStatus
        plan = make_plan([make_step("s1", "conversation", "RESPOND", [("text", "x")], risk="MEDIUM", approval=True)],
                         goal_id="ag_v142_auth", plan_risk="MEDIUM", approval=True,
                         owner_id=self.ident.owner_id, session_id=self.ident.session_id)
        result = self.cycle(plan)
        auth = result["stages"]["authorization"]
        self.assertFalse(result["success"])
        self.assertEqual(result["stages"]["execution"]["execution_result"].status, ExecutionStatus.APPROVAL_REQUIRED)
        self.assertEqual(self.spy.calls, [], "nothing executes without approval")
        self.assertFalse(auth["authorized"])
        # V8 only stashes claimable approvals for computer plans bound to a verified computer
        # session, which a local identity never has: no claimable approval exists at all.
        self.assertEqual(auth.get("stash_error"), "RISK_NOT_APPROVABLE")
        self.assertFalse(auth.get("pending_id"))

    def test_J2_v8_claims_are_owner_and_session_bound(self):
        from orchestration.authorization import claim_authorization
        from orchestration.executor import ExecutionIdentity
        other = ExecutionIdentity(owner_id=self.ident.owner_id, session_id="f" * 64, computer_session_id="")
        for who in (self.ident, other):
            claim, code = claim_authorization("no-such-pending-id", who)
            self.assertIsNone(claim)

    def test_K1_cost_guard_still_blocks(self):
        plan = make_plan([make_step("s1", "world_act", "RUN", [("title", "x")], risk="HIGH")], goal_id="ag_v142_cost",
                         plan_risk="HIGH", owner_id=self.ident.owner_id, session_id=self.ident.session_id)
        result = self.cycle(plan)
        self.assertTrue(result["stages"]["cost_guard_check"]["skip_execution"])
        self.assertEqual(self.spy.calls, [])

    def test_L1_verification_failure_is_not_success(self):
        from orchestration.executor_errors import ExecutionStatus
        self.spy.overrides["verification"] = ExecutionStatus.VERIFICATION_FAILED.value
        plan = make_plan([make_step("s1", "conversation", "RESPOND", [("text", "x")], verification_required=True,
                                    verification_type="TARGET_EXISTS")], goal_id="ag_v142_verify",
                         owner_id=self.ident.owner_id, session_id=self.ident.session_id)
        result = self.cycle(plan)
        self.assertFalse(result["success"])


# --- voice / console integration through core.commands ----------------------------------------

class TestVoiceConsoleIntegration(unittest.TestCase):

    def setUp(self):
        import core.commands as commands
        self.commands = commands
        self.spoken = []
        self._p = [patch.object(commands, "speak", side_effect=lambda t, lang=None: self.spoken.append(t)),
                   patch.object(commands, "stop_speaking"),
                   patch.dict(os.environ, {"DOOM_COGNITIVE_OS": ""})]
        for p in self._p:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(self._p)])
        self.addCleanup(li.use_local_identity_resolver_for_tests, None)

    def test_V1_voice_request_carries_trusted_identity(self):
        li.use_local_identity_resolver_for_tests(resolver())
        with patch.object(self.commands.doom_core, "process_request", return_value="All systems normal.") as core:
            out = self.commands.submit_user_input("Hello DOOM, what is your status?", "en", source="voice")
        self.assertEqual(out, "All systems normal.")
        ident = core.call_args.kwargs["identity"]
        self.assertEqual(ident.owner_id, OWNER_ID)
        self.assertEqual(self.spoken, ["All systems normal."])

    def test_V2_console_uses_same_resolver_distinct_session(self):
        li.use_local_identity_resolver_for_tests(resolver())
        with patch.object(self.commands.doom_core, "process_request", return_value="ok") as core:
            self.commands.submit_user_input("status", "en", source="voice")
            self.commands.handle_command("status", "en")
        voice_id, console_id = (c.kwargs["identity"] for c in core.call_args_list)
        self.assertEqual(voice_id.owner_id, console_id.owner_id)
        self.assertNotEqual(voice_id.session_id, console_id.session_id)

    def test_V3_missing_identity_fails_closed_without_pipeline(self):
        def not_enrolled():
            raise li.IdentityRefused("LOCAL_IDENTITY_NOT_ENROLLED")
        li.use_local_identity_resolver_for_tests(li.LocalIdentityResolver(enrollment_loader=not_enrolled))
        with patch.object(self.commands.doom_core, "process_request", side_effect=AssertionError("pipeline reached")):
            out = self.commands.submit_user_input("open notepad", "en", source="voice")
        self.assertEqual(out, "[V14.2] IDENTITY_REQUIRED: LOCAL_IDENTITY_NOT_ENROLLED")
        self.assertEqual(len(self.spoken), 1)

    def test_V4_cognitive_os_route_scoped_to_local_identity(self):
        li.use_local_identity_resolver_for_tests(resolver())
        fake_os = MagicMock()
        fake_os.handle_text.return_value.text = "from cognitive os"
        with patch.dict(os.environ, {"DOOM_COGNITIVE_OS": "1"}), patch("core.v12.doom_os.get_doom_os", return_value=fake_os), \
                patch("core.v13.cognitive_os_rollout._ROLLOUT", None):
            out = self.commands.submit_user_input("hello", "en", source="voice")
        self.assertEqual(out, "from cognitive os")
        kwargs = fake_os.handle_text.call_args.kwargs
        self.assertEqual(kwargs["owner_id"], OWNER_ID)
        self.assertRegex(kwargs["session_id"], HEX64)
        self.assertNotEqual(kwargs["session_id"], "local")


# --- R1. running-process revocation -----------------------------------------------------------

class EnrollmentProvider:
    """Isolated, stateful test enrollment (never the real user's file)."""

    def __init__(self):
        self.payload = enrollment()
        self.payload["enrollment_id"] = "enrollment-1"
        self.state = "ok"          # ok | missing | corrupt
        self.version = 1
        self.loads = 0

    def load(self):
        self.loads += 1
        if self.state == "missing":
            raise li.IdentityRefused("LOCAL_IDENTITY_NOT_ENROLLED")
        if self.state == "corrupt":
            raise li.IdentityRefused("LOCAL_IDENTITY_UNREADABLE")
        return dict(self.payload)

    def fingerprint(self):
        return None if self.state == "missing" else f"v{self.version}-{self.state}"

    def revoke(self):
        self.state, self.version = "missing", self.version + 1

    def reenroll(self, enrollment_id):
        self.payload["enrollment_id"], self.state, self.version = enrollment_id, "ok", self.version + 1


class TestRunningProcessRevocation(unittest.TestCase):

    def setUp(self):
        self.addCleanup(li.use_local_identity_resolver_for_tests, None)

    def provider_resolver(self, with_fingerprint=True):
        p = EnrollmentProvider()
        r = li.LocalIdentityResolver(enrollment_loader=p.load,
                                     enrollment_fingerprint_fn=p.fingerprint if with_fingerprint else None)
        return p, r

    def test_R1_running_process_refuses_after_revocation(self):
        """The exact R1 vulnerability: same process, cached grant, enrollment revoked."""
        for with_fp in (True, False):
            with self.subTest(fingerprint=with_fp):
                p, r = self.provider_resolver(with_fp)
                li.use_local_identity_resolver_for_tests(r)
                ok, _ = li.identity_for_local_request("voice")          # 1-2: enrolled, request succeeds
                self.assertIsNotNone(ok)
                p.revoke()                                             # 3: revoked externally
                after, reason = li.identity_for_local_request("voice")  # 4: same running process
                self.assertIsNone(after, "R1: cached grant must not authenticate after revocation")  # 5
                self.assertEqual(reason, "LOCAL_IDENTITY_NOT_ENROLLED")

    def test_R2_reenroll_invalidates_old_grant_and_accepts_new_enrollment(self):
        p, r = self.provider_resolver()
        li.use_local_identity_resolver_for_tests(r)
        first, _ = li.identity_for_local_request("voice")
        old_grant = li._GRANTS["voice"]
        p.revoke()
        self.assertIsNone(li.identity_for_local_request("voice")[0])
        p.reenroll("enrollment-2")                                     # 6
        refused(self, lambda: r.issue_ticket(old_grant), "GRANT_REVOKED")  # 8: old grant stays dead
        second, reason = li.identity_for_local_request("voice")         # 7 + 9
        self.assertIsNotNone(second, reason)
        self.assertNotEqual(first.session_id, second.session_id)

    def test_R3_replaced_or_changed_enrollment_without_revoke_gap(self):
        p, r = self.provider_resolver()
        g = r.open_session("console")
        r.resolve(g, r.issue_ticket(g), "console")
        p.reenroll("enrollment-replaced")                              # 12/13: replaced in place
        refused(self, lambda: r.issue_ticket(g), "ENROLLMENT_CHANGED")
        refused(self, lambda: r.issue_ticket(g), "GRANT_REVOKED")      # permanently revoked

    def test_R4_corrupt_or_undecryptable_enrollment(self):
        p, r = self.provider_resolver()
        g = r.open_session("voice")
        p.state, p.version = "corrupt", p.version + 1                  # 11 / 14
        refused(self, lambda: r.issue_ticket(g), "LOCAL_IDENTITY_UNREADABLE")
        p.state, p.version = "ok", p.version + 1                       # file restored...
        refused(self, lambda: r.issue_ticket(g), "GRANT_REVOKED")      # ...old session still dead

    def test_R5_existing_ticket_session_and_new_ticket_after_revoke(self):
        p, r = self.provider_resolver()
        g = r.open_session("voice")
        pending_ticket = r.issue_ticket(g)
        p.revoke()
        refused(self, lambda: r.resolve(g, pending_ticket, "voice"), "LOCAL_IDENTITY_NOT_ENROLLED")  # 15
        refused(self, lambda: r.resolve(g, pending_ticket, "voice"), "GRANT_REVOKED")               # 16
        refused(self, lambda: r.issue_ticket(g), "GRANT_REVOKED")                                   # 17
        restarted = li.LocalIdentityResolver(enrollment_loader=p.load, enrollment_fingerprint_fn=p.fingerprint)
        refused(self, lambda: restarted.open_session("voice"), "LOCAL_IDENTITY_NOT_ENROLLED")       # 18

    def test_R6_loader_without_fingerprint_revalidates_every_request(self):
        p, r = self.provider_resolver(with_fingerprint=False)
        li.use_local_identity_resolver_for_tests(r)
        li.identity_for_local_request("voice")
        before = p.loads
        for _ in range(5):
            li.identity_for_local_request("voice")
        self.assertEqual(p.loads - before, 10, "issue + resolve both re-validate without a fingerprint")

    def test_R7_real_dpapi_file_default_path_running_process(self):
        """Production default loader + fingerprint against an isolated temporary DPAPI file."""
        tmp = tempfile.mkdtemp(prefix="doom_v142_")
        path = os.path.join(tmp, "local_identity.dpapi")
        try:
            with patch.dict(os.environ, {"DOOM_LOCAL_IDENTITY_PATH": path}):
                li.enroll(OWNER_ID, path=path)
                r = li.LocalIdentityResolver()                             # production defaults
                li.use_local_identity_resolver_for_tests(r)
                first, _ = li.identity_for_local_request("voice")
                self.assertIsNotNone(first)
                old_grant = li._GRANTS["voice"]
                old_bytes = open(path, "rb").read()
                os.remove(path)                                            # 10: deleted
                self.assertEqual(li.identity_for_local_request("voice"), (None, "LOCAL_IDENTITY_NOT_ENROLLED"))
                with open(path, "wb") as fh:                               # old bytes restored
                    fh.write(old_bytes)
                refused(self, lambda: r.issue_ticket(old_grant), "GRANT_REVOKED")
                li.enroll(OWNER_ID, path=path)                             # 6: re-enrolled (new id)
                second, reason = li.identity_for_local_request("voice")   # 7/9 detected and accepted
                self.assertIsNotNone(second, reason)
                self.assertNotEqual(first.session_id, second.session_id)
                blob = bytearray(open(path, "rb").read())                  # 11: corrupted inside the
                blob[len(blob) // 2] ^= 0xFF                                #     DPAPI-protected payload
                with open(path, "wb") as fh:                               #     (trailing junk alone is
                    fh.write(bytes(blob))                                  #     ignored by DPAPI)
                ident, reason = li.identity_for_local_request("voice")
                self.assertIsNone(ident)
                self.assertEqual(reason, "LOCAL_IDENTITY_UNREADABLE")
        finally:
            li.use_local_identity_resolver_for_tests(None)
            shutil.rmtree(tmp, ignore_errors=True)


# --- N. secret safety -------------------------------------------------------------------------

class TestSecretSafety(unittest.TestCase):

    def test_N1_no_identity_material_in_audit_errors_or_repr(self):
        security_audit.clear_for_tests()
        r = resolver()
        g = r.open_session("voice")
        t = r.issue_ticket(g)
        ident = r.resolve(g, t, "voice")
        try:
            r.resolve(g, t, "voice")
        except li.IdentityRefused as exc:
            message = str(exc)
        blob = json.dumps(security_audit.recent()) + message + repr(g)
        for material in (g.token, t, ident.session_id, r._key.hex()):
            self.assertNotIn(material, blob)

    def test_N2_cli_prints_status_words_only(self):
        import io
        from contextlib import redirect_stdout
        tmp = tempfile.mkdtemp(prefix="doom_v142_")
        try:
            with patch.dict(os.environ, {"DOOM_LOCAL_IDENTITY_PATH": os.path.join(tmp, "id.dpapi")}):
                for argv in (["enroll", "--owner", OWNER_ID], ["status"], ["revoke"], ["status"]):
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        li._main(argv)
                    self.assertRegex(buf.getvalue().strip(), r"^[A-Z_]+$")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
