"""V14.5 state and lifecycle: bounded V8 pending plans, canonical-store maintenance, lifecycle inventory."""
import ast
import sys
import threading
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from test_v11_8_end_to_end_integration import make_plan, make_step, COMPUTER_SESSION, OWNER, SESSION  # noqa: E402
from core.v14 import approvals as ap  # noqa: E402
from orchestration import authorization as auth  # noqa: E402
from orchestration.executor import ExecutionIdentity  # noqa: E402


def verified():
    return patch("orchestration.authorization.verified_computer_session_id", side_effect=lambda o, cs: (cs, "OK"))


def plan_n(n):
    return make_plan([make_step("s1", "computer", "CLICK", [("name", f"b{n}")], risk="MEDIUM", approval=True)],
                     goal_id=f"ag_v145_{n}", plan_risk="MEDIUM", approval=True, computer_session_id=COMPUTER_SESSION)


def ident():
    return ExecutionIdentity(owner_id=OWNER, session_id=SESSION, computer_session_id=COMPUTER_SESSION)


class TestV8PendingPlansAreBounded(unittest.TestCase):

    def setUp(self):
        auth.reset_authorization_store_for_tests()

    def tearDown(self):
        auth.reset_authorization_store_for_tests()

    def stash(self, n):
        pid, code = auth.stash_pending_plan(plan_n(n), ident())
        self.assertEqual(code, "OK")
        return pid

    def test_P1_the_store_never_exceeds_its_hard_bound(self):
        with verified():
            for n in range(auth.MAX_PENDING_PLANS + 80):
                self.stash(n)
        self.assertLessEqual(len(auth._PENDING), auth.MAX_PENDING_PLANS)

    def test_P2_oldest_evicted_first_and_an_evicted_request_is_denied(self):
        with verified():
            first = self.stash(0)
            for n in range(1, auth.MAX_PENDING_PLANS + 5):
                self.stash(n)
            claim, code = auth.claim_authorization(first, ident())
        self.assertIsNone(claim)
        self.assertEqual(code, "PLAN_NOT_FOUND")

    def test_P3_recent_live_requests_survive_pruning_and_still_work(self):
        with verified():
            for n in range(auth.MAX_PENDING_PLANS + 5):
                last = self.stash(n)
            claim, code = auth.claim_authorization(last, ident())
        self.assertEqual(code, "OK")
        self.assertIsNotNone(claim)

    def test_P4_expired_records_are_dropped_after_retention_but_answer_expired_inside_it(self):
        with verified():
            pid = self.stash(1)
            base = auth._PENDING[pid].expires_at
            with patch.object(auth.time, "time", return_value=base + 5):
                self.assertEqual(auth.claim_authorization(pid, ident())[1], "AUTHORIZATION_EXPIRED")
            with patch.object(auth.time, "time", return_value=base + auth.PENDING_RETENTION_SECONDS + 5):
                self.stash(2)
        self.assertNotIn(pid, auth._PENDING)

    def test_P5_consumed_replay_is_still_reported_inside_retention(self):
        with verified():
            pid = self.stash(1)
            self.assertIsNotNone(auth.claim_authorization(pid, ident())[0])
            self.stash(2)
            self.assertEqual(auth.claim_authorization(pid, ident())[1], "AUTHORIZATION_CONSUMED")

    def test_P6_concurrent_stashes_stay_bounded(self):
        errors = []

        def worker(base):
            try:
                with verified():
                    for n in range(120):
                        auth.stash_pending_plan(plan_n(base * 1000 + n), ident())
            except Exception as exc:  # pragma: no cover
                errors.append(exc)
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertLessEqual(len(auth._PENDING), auth.MAX_PENDING_PLANS)

    def test_P7_memory_does_not_grow_with_request_count(self):
        with verified():
            for n in range(auth.MAX_PENDING_PLANS):
                self.stash(n)
            tracemalloc.start()
            before = tracemalloc.take_snapshot()
            for n in range(2000):
                self.stash(10_000 + n)
            after = tracemalloc.take_snapshot()
            tracemalloc.stop()
        grown = sum(s.size_diff for s in after.compare_to(before, "filename") if "authorization" in str(s.traceback))
        self.assertLess(grown, 4 * 1024 * 1024)
        self.assertLessEqual(len(auth._PENDING), auth.MAX_PENDING_PLANS)


class TestCanonicalStoreMaintenance(unittest.TestCase):

    def setUp(self):
        self.store, self.registry = MagicMock(), MagicMock()
        self.patches = [
            patch.object(ap, "approvals_enabled", return_value=True),
            patch.object(ap, "_STORE", self.store),
            patch.object(ap, "_REGISTRY", self.registry),
            patch.object(ap, "_MAINT_LAST", 0.0),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def test_M1_runs_expiry_and_retention_on_both_stores(self):
        self.assertTrue(ap.maintain_approvals(force=True))
        self.store.expire_due.assert_called_once()
        self.store.purge.assert_called_once()
        self.registry.purge.assert_called_once()

    def test_M2_is_throttled(self):
        clock = [1000.0]
        self.assertTrue(ap.maintain_approvals(clock=lambda: clock[0]))
        clock[0] += ap.MAINTENANCE_INTERVAL_S - 1
        self.assertFalse(ap.maintain_approvals(clock=lambda: clock[0]))
        clock[0] += 2
        self.assertTrue(ap.maintain_approvals(clock=lambda: clock[0]))
        self.assertEqual(self.store.expire_due.call_count, 2)

    def test_M3_disabled_flag_is_a_noop(self):
        with patch.object(ap, "approvals_enabled", return_value=False):
            self.assertFalse(ap.maintain_approvals(force=True))
        self.store.expire_due.assert_not_called()

    def test_M4_never_raises(self):
        self.store.expire_due.side_effect = RuntimeError("db down")
        self.assertFalse(ap.maintain_approvals(force=True))

    def test_M5_uses_the_contract_retention_never_zero(self):
        ap.maintain_approvals(force=True)
        self.assertEqual(self.store.purge.call_args, ((), {}))
        self.assertGreaterEqual(ap.PURGE_RETENTION_SECONDS, ap.MAX_TTL_SECONDS)

    def test_M6_no_raw_sql_in_the_maintenance_function(self):
        src = (ROOT / "core" / "v14" / "approvals.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "maintain_approvals")
        seg = ast.get_source_segment(src, fn)
        for banned in ("execute(", "DELETE", "DROP", "TRUNCATE"):
            self.assertNotIn(banned, seg)

    def test_M7_accessor_triggers_maintenance_after_a_good_store(self):
        fake_store = MagicMock()
        with patch.object(ap, "maintain_approvals") as maint, patch.object(ap, "_STORE", fake_store):
            store, status = ap.get_approval_store(origin_validator=lambda r: True)
        self.assertEqual(status, ap.ApprovalStatus.OK)
        self.assertIs(store, fake_store)
        maint.assert_called_once()


class TestLifecycleInventory(unittest.TestCase):
    """Static facts the lifecycle model relies on (guards against silent regressions)."""

    def test_I1_every_in_memory_authorization_store_is_bounded(self):
        from orchestration import executor
        from core.v14 import local_identity, security_audit
        self.assertTrue(hasattr(auth, "MAX_PENDING_PLANS"))
        self.assertLessEqual(len(executor._CLAIMS), 256)
        self.assertGreater(local_identity.MAX_SESSIONS, 0)
        self.assertGreater(local_identity.MAX_TICKETS, 0)
        self.assertEqual(security_audit._EVENTS.maxlen, security_audit.MAX_EVENTS)

    def test_I2_v14_modules_have_no_import_time_calls(self):
        for name in ("approvals", "approved_actions", "local_identity", "supervision", "security_audit",
                     "tool_quarantine", "workspace", "http_boundary"):
            src = (ROOT / "core" / "v14" / f"{name}.py").read_text(encoding="utf-8")
            for node in ast.parse(src).body:
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                    self.fail(f"{name}: module-level call {ast.get_source_segment(src, node)[:60]}")

    def test_I3_importing_v14_modules_starts_no_threads(self):
        import importlib
        before = threading.active_count()
        for name in ("approvals", "supervision", "approved_actions", "security_audit"):
            importlib.import_module(f"core.v14.{name}")
        self.assertEqual(threading.active_count(), before)


if __name__ == "__main__":
    unittest.main()
