"""Host-speed and local-model latency probe for the Cognitive OS latency characterization (V14.7.4).

Read-only: no database access, no DOOM state, no identity. It measures
  * host speed  - a fixed pure-Python loop, so a throttled host (battery, thermal) is visible in any report;
  * model latency - the SAME provider, Cost Guard check and timeout the V8 responder uses (local Ollama only),
    with a tiny prompt, so cold start and warm latency are separable.
Combine with `python doom_performance_audit.py --cycles 1000` (pipeline overhead with the model stubbed):
  end-to-end latency ~= pipeline overhead + model latency.

Usage:  python tools/os_latency_report.py [--runs 5] [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from typing import Any, Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

LOOP_ITERATIONS = 2_000_000
# Reference for an unthrottled mid-range laptop CPU; informational only (used for the throttle ratio).
REFERENCE_LOOP_MS = 150.0
PROBE_PROMPT = "Reply with the single word OK."


def host_speed_ms(iterations: int = LOOP_ITERATIONS) -> float:
    t0 = time.perf_counter()
    total = 0
    for i in range(iterations):
        total += i * i
    return (time.perf_counter() - t0) * 1000


def percentile(values: List[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return float("nan")
    return ordered[min(len(ordered) - 1, max(0, int(-(-q * len(ordered) // 1)) - 1))]


def summarize(values: List[float]) -> Dict[str, Any]:
    if not values:
        return {"n": 0}
    return {"n": len(values), "min_ms": round(min(values), 1), "p50_ms": round(statistics.median(values), 1),
            "p95_ms": round(percentile(values, 0.95), 1), "max_ms": round(max(values), 1)}


def model_latency(runs: int, timeout_s: int = 50) -> Dict[str, Any]:
    """Time `runs` tiny generations. The first run is reported separately (cold start)."""
    from core.cost_guard.invoke import authorize_llm_provider
    from models.ollama_provider import OllamaProvider
    provider = OllamaProvider()
    if not authorize_llm_provider(provider, capability="v8_respond").is_allow:
        return {"available": False, "reason": "COST_GUARD_BLOCKED"}
    samples: List[float] = []
    errors = 0
    for _ in range(max(1, runs)):
        t0 = time.perf_counter()
        try:
            provider.generate(PROBE_PROMPT, system_prompt="", tools=None, temperature=0.0, timeout=timeout_s,
                              num_predict=8, capability="v8_respond")
            samples.append((time.perf_counter() - t0) * 1000)
        except Exception:
            errors += 1
    if not samples:
        return {"available": False, "reason": "NO_RESPONSE", "errors": errors}
    return {"available": True, "errors": errors, "timeout_s": timeout_s, "first_ms": round(samples[0], 1),
            "warm": summarize(samples[1:]) if len(samples) > 1 else {"n": 0}}


def build_report(runs: int) -> Dict[str, Any]:
    loop_ms = host_speed_ms()
    return {"host": {"loop_ms": round(loop_ms, 1), "reference_ms": REFERENCE_LOOP_MS,
                     "slowdown_vs_reference": round(loop_ms / REFERENCE_LOOP_MS, 2),
                     "throttled": loop_ms > 3 * REFERENCE_LOOP_MS},
            "model": model_latency(runs)}


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--json", default="")
    args = parser.parse_args(argv)
    report = build_report(max(1, min(args.runs, 20)))
    text = json.dumps(report, indent=2)
    print(text)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            fh.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
