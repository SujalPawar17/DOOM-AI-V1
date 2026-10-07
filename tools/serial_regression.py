"""Serial V8-V14 regression runner: one pytest process per suite, never concurrent.

Usage: python tools/serial_regression.py <out.json> [scratch]
Baseline and the explained historical failures are recorded in tools/known_failures.json; the run ends with a
comparison (NEW FAILURES = regressions to investigate; FIXED = known entries that now pass).
Dashboard-dependent V14 suites (V14.1, V14.3.x, V14.7.x) run with .venv/Scripts/python.exe.
See DOOM_MASTER_AUTONOMOUS_DEVELOPMENT_SPEC.md.
"""
import glob
import json
import os
import re
import subprocess
import sys
import time
from typing import Any, Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGISTRY = os.path.join(ROOT, "tools", "known_failures.json")


def load_registry(path: str = REGISTRY) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def compare_to_registry(results: List[Dict[str, Any]], registry: Dict[str, Any]) -> Dict[str, Any]:
    """New failures (not in the registry), fixed entries (in the registry but passing) and totals.

    Entries marked flaky are expected to fail only sometimes: they are never reported as new or fixed."""
    entries = {e["id"]: e for e in registry.get("entries", []) if isinstance(e, dict) and e.get("id")}
    failed = {t for r in results for t in r.get("failed_tests", [])}
    ran = {r["suite"] for r in results}
    new = sorted(t for t in failed if t not in entries)
    fixed = sorted(i for i, e in entries.items()
                   if i not in failed and not e.get("flaky") and i.split("::", 1)[0] in ran)
    totals = {k: sum(int(r.get(k, 0)) for r in results) for k in ("passed", "failed", "skipped", "error")}
    return {"new_failures": new, "fixed": fixed, "totals": totals, "suites": len(results)}


def select_suites(scratch: bool) -> List[str]:
    pat = sorted(glob.glob(os.path.join(ROOT, "test_v8*.py"))) + sorted(glob.glob(os.path.join(ROOT, "test_v9*.py"))) \
        + sorted(glob.glob(os.path.join(ROOT, "test_v10_*.py"))) + sorted(glob.glob(os.path.join(ROOT, "test_v11_*.py"))) \
        + [os.path.join(ROOT, "core", "v11", n) for n in ("test_v11_1_execution_layer.py",
                                                        "test_v11_2_experience_integration.py",
                                                        "test_v11_cognitive_orchestrator.py")] \
        + sorted(glob.glob(os.path.join(ROOT, "test_v12_*.py"))) + sorted(glob.glob(os.path.join(ROOT, "test_v13_*.py"))) \
        + sorted(glob.glob(os.path.join(ROOT, "test_doom_*.py")))

    def tracked(path: str) -> bool:
        rel = os.path.relpath(path, ROOT)
        if os.path.basename(rel).startswith("test_v13_"):
            return True
        return subprocess.run(["git", "ls-files", "--error-unmatch", rel], cwd=ROOT, capture_output=True).returncode == 0

    if scratch:
        return [p for p in pat if not tracked(p)] + sorted(glob.glob(os.path.join(ROOT, "test_advanced_memory*.py")))
    return [p for p in pat if tracked(p)]


def run_suite(rel: str) -> Dict[str, Any]:
    t0 = time.time()
    try:
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rfE", rel], cwd=ROOT,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1500)
        out, code = p.stdout + p.stderr, p.returncode
    except subprocess.TimeoutExpired:
        out, code = "TIMEOUT", -1
    counts = {k: 0 for k in ("passed", "failed", "skipped", "error", "xfailed", "deselected")}
    tail = [l for l in out.splitlines() if re.search(r"(passed|failed|error|skipped|no tests ran)", l)]
    summary = tail[-1] if tail else out[-200:]
    for n, k in re.findall(r"(\d+) (passed|failed|skipped|errors?|xfailed|deselected)", summary):
        counts["error" if k.startswith("error") else k] += int(n)
    failed = [l.split(" - ")[0].replace("FAILED ", "").replace("ERROR ", "")
              for l in out.splitlines() if l.startswith(("FAILED ", "ERROR "))]
    return {"suite": rel, "exit": code, "secs": round(time.time() - t0, 1), **counts, "failed_tests": failed}


def main(argv: List[str]) -> int:
    out_path = argv[0]
    results: List[Dict[str, Any]] = []
    for path in select_suites(len(argv) > 1 and argv[1] == "scratch"):
        rel = os.path.relpath(path, ROOT)
        res = run_suite(rel)
        results.append(res)
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(results, fh, indent=1)
        print(f"{rel}: { {k: res[k] for k in ('passed', 'failed', 'skipped', 'error', 'xfailed', 'deselected')} } "
              f"exit={res['exit']}", flush=True)
    registry = load_registry()
    cmp = compare_to_registry(results, registry)
    base = registry.get("baseline", {})
    print(f"TOTALS: {cmp['totals']} across {cmp['suites']} suites (baseline: {base})", flush=True)
    print(f"NEW FAILURES ({len(cmp['new_failures'])}): {cmp['new_failures']}", flush=True)
    print(f"FIXED KNOWN ({len(cmp['fixed'])}): {cmp['fixed']}", flush=True)
    print("ALL_DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
