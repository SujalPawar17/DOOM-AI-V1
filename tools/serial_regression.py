"""Serial V8-V14 regression runner: one pytest process per suite, never concurrent.

Usage: python tools/serial_regression.py <out.json> [scratch]
Authoritative baseline: 1965 passed / 16 failed / 8 skipped / 0 errors (98 suites). Dashboard-dependent V14 suites
(V14.1, V14.3.x) run with .venv/Scripts/python.exe. See DOOM_MASTER_AUTONOMOUS_DEVELOPMENT_SPEC.md.
"""
import glob, json, os, re, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[1]
pat = sorted(glob.glob(os.path.join(ROOT, "test_v8*.py"))) + sorted(glob.glob(os.path.join(ROOT, "test_v9*.py"))) \
    + sorted(glob.glob(os.path.join(ROOT, "test_v10_*.py"))) + sorted(glob.glob(os.path.join(ROOT, "test_v11_*.py"))) \
    + [os.path.join(ROOT, "core", "v11", n) for n in ("test_v11_1_execution_layer.py", "test_v11_2_experience_integration.py",
                                                    "test_v11_cognitive_orchestrator.py")] \
    + sorted(glob.glob(os.path.join(ROOT, "test_v12_*.py"))) + sorted(glob.glob(os.path.join(ROOT, "test_v13_*.py"))) \
    + sorted(glob.glob(os.path.join(ROOT, "test_doom_*.py")))
def tracked(path):
    rel = os.path.relpath(path, ROOT)
    if os.path.basename(rel).startswith("test_v13_"):
        return True
    return subprocess.run(["git", "ls-files", "--error-unmatch", rel], cwd=ROOT, capture_output=True).returncode == 0
if len(sys.argv) > 2 and sys.argv[2] == "scratch":
    pat = [p for p in pat if not tracked(p)] + sorted(glob.glob(os.path.join(ROOT, "test_advanced_memory*.py")))
else:
    pat = [p for p in pat if tracked(p)]
results = []
for path in pat:
    rel = os.path.relpath(path, ROOT)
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
    results.append({"suite": rel, "exit": code, "secs": round(time.time() - t0, 1), **counts, "failed_tests": failed})
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=1)
    print(f"{rel}: {counts} exit={code}", flush=True)
print("ALL_DONE", flush=True)
