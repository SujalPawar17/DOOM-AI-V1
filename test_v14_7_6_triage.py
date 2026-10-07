"""V14.7.6 — triage of the historical failures: static (importlib-free) lazy exports in the V8 packages, and the
known-failures registry / serial runner comparison."""
import ast
import importlib
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tools import serial_regression as runner  # noqa: E402

LAZY_PACKAGES = {
    "orchestration": "_LAZY_EXPORTS",
    "orchestration.plan": "_LAZY_EXPORTS",
    "orchestration.plan.continuity": "_LAZY_EXPORTS",
    "orchestration.experience": "_LAZY",
    "orchestration.user_model": "_LAZY",
}
FORBIDDEN_IMPORTS = {"subprocess", "importlib", "ctypes", "pyautogui", "playwright", "selenium", "pickle"}


class TestLazyExportsAreStatic(unittest.TestCase):

    def test_L1_every_lazy_export_resolves_to_the_same_object_importlib_would_give(self):
        for pkg_name, table in LAZY_PACKAGES.items():
            pkg = importlib.import_module(pkg_name)
            exports = getattr(pkg, table)
            self.assertGreater(len(exports), 5, pkg_name)
            for name, (module, attr) in exports.items():
                with self.subTest(f"{pkg_name}.{name}"):
                    self.assertIs(getattr(pkg, name), getattr(importlib.import_module(module), attr))

    def test_L2_unknown_names_still_raise_attribute_error(self):
        for pkg_name in LAZY_PACKAGES:
            pkg = importlib.import_module(pkg_name)
            with self.assertRaises(AttributeError):
                getattr(pkg, "definitely_not_an_export_xyz")

    def test_L3_resolved_exports_are_cached_on_the_package(self):
        pkg = importlib.import_module("orchestration")
        value = pkg.execute_plan
        self.assertIs(pkg.__dict__["execute_plan"], value)

    def test_L4_the_package_stays_lazy(self):
        code = ("import sys, orchestration; "
                "print('executor' in ' '.join(sys.modules) and 'orchestration.executor' in sys.modules)")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT), timeout=120)
        self.assertEqual(out.stdout.strip().splitlines()[-1], "False", "importing the package must not load the executor")

    def test_L5_no_dynamic_import_machinery_anywhere_in_the_v8_packages(self):
        for path in (ROOT / "orchestration").rglob("*.py"):
            if "__pycache__" in str(path):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split(".")[0], FORBIDDEN_IMPORTS, str(path))
                if isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(node.module.split(".")[0], FORBIDDEN_IMPORTS, str(path))
                if isinstance(node, ast.Name):
                    self.assertNotIn(node.id, {"__import__", "eval", "exec"}, f"{path}:{node.lineno}")

    def test_L6_the_helpers_use_sys_modules_not_getattr_for_the_module(self):
        for pkg_name in LAZY_PACKAGES:
            rel = pkg_name.replace(".", "/") + "/__init__.py"
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("return sys.modules[qualified]", src, rel)
            self.assertNotIn("importlib", src.replace("importlib / __import__", ""), rel)


class TestKnownFailuresRegistry(unittest.TestCase):

    def setUp(self):
        self.registry = runner.load_registry()

    def test_K1_registry_is_well_formed_and_explains_every_entry(self):
        self.assertEqual(self.registry["version"], 1)
        base = self.registry["baseline"]
        self.assertEqual((base["passed"], base["failed"], base["skipped"], base["error"]), (1967, 14, 8, 0))
        entries = self.registry["entries"]
        self.assertEqual(len(entries), base["failed"])
        ids = [e["id"] for e in entries]
        self.assertEqual(len(ids), len(set(ids)))
        for e in entries:
            self.assertIn(e["category"], {"STALE_TEST", "BEHAVIOR_DRIFT", "OWNER_WIP", "FLAKY_MODEL"})
            self.assertGreater(len(e["cause"]), 40, e["id"])
            self.assertEqual(e["flaky"], e["category"] == "FLAKY_MODEL")

    def test_K2_every_registered_test_still_exists(self):
        for e in self.registry["entries"]:
            suite, _cls, name = e["id"].split("::")
            self.assertIn(f"def {name}", (ROOT / suite).read_text(encoding="utf-8"), e["id"])

    def test_K3_the_two_importlib_failures_are_recorded_as_fixed_and_absent_from_entries(self):
        fixed = set(self.registry["fixed_in_v14_7_6"])
        self.assertEqual(len(fixed), 2)
        self.assertFalse(fixed & {e["id"] for e in self.registry["entries"]})

    def test_K4_registry_carries_no_secrets_or_personal_paths(self):
        raw = (ROOT / "tools" / "known_failures.json").read_text(encoding="utf-8")
        for needle in ("password", "token=", "C:\\\\Users", "sk-", "ASK_UNLOCK"):
            self.assertNotIn(needle, raw)


class TestRunnerComparison(unittest.TestCase):

    REG = {"entries": [{"id": "a.py::C::t1", "flaky": False}, {"id": "b.py::C::t2", "flaky": True},
                       {"id": "c.py::C::t3", "flaky": False}]}

    def result(self, suite, failed, passed=5):
        return {"suite": suite, "failed_tests": failed, "passed": passed, "failed": len(failed), "skipped": 0, "error": 0}

    def test_C1_known_failures_are_not_new(self):
        out = runner.compare_to_registry([self.result("a.py", ["a.py::C::t1"])], self.REG)
        self.assertEqual(out["new_failures"], [])

    def test_C2_an_unlisted_failure_is_reported_as_new(self):
        out = runner.compare_to_registry([self.result("a.py", ["a.py::C::t1", "a.py::C::BRAND_NEW"])], self.REG)
        self.assertEqual(out["new_failures"], ["a.py::C::BRAND_NEW"])

    def test_C3_a_listed_test_that_now_passes_is_reported_fixed_only_if_its_suite_ran(self):
        out = runner.compare_to_registry([self.result("a.py", [])], self.REG)
        self.assertEqual(out["fixed"], ["a.py::C::t1"])
        out = runner.compare_to_registry([self.result("z.py", [])], self.REG)
        self.assertEqual(out["fixed"], [])

    def test_C4_flaky_entries_never_count_as_fixed(self):
        out = runner.compare_to_registry([self.result("b.py", [])], self.REG)
        self.assertEqual(out["fixed"], [])

    def test_C5_totals_are_summed(self):
        out = runner.compare_to_registry([self.result("a.py", ["a.py::C::t1"], 4), self.result("b.py", [], 6)], self.REG)
        self.assertEqual((out["totals"]["passed"], out["totals"]["failed"], out["suites"]), (10, 1, 2))

    def test_C6_a_missing_or_corrupt_registry_means_every_failure_is_new(self):
        self.assertEqual(runner.load_registry("no/such/file.json"), {})
        out = runner.compare_to_registry([self.result("a.py", ["a.py::C::t1"])], {})
        self.assertEqual(out["new_failures"], ["a.py::C::t1"])

    def test_C7_suite_selection_is_unchanged_and_tracked_only(self):
        suites = runner.select_suites(False)
        self.assertGreater(len(suites), 90)
        names = {Path(s).name for s in suites}
        self.assertIn("test_v810_security_audit.py", names)
        self.assertNotIn("test_v14_7_6_triage.py", names, "V14 suites are run separately with the venv interpreter")


if __name__ == "__main__":
    unittest.main()
