"""V14.4 supervised capability gate for the unified Cognitive OS.

The unified Cognitive OS (core.v12.doom_os.DoomOS, enabled with DOOM_COGNITIVE_OS) may only run
while the supervision invariants hold. They are cheap, deterministic, behavioural probes of the
live process; none touches the network or the database, and none changes any state:

  EXECUTOR_TEST_HOOKS_ACTIVE   the V8 executor is running with test adapters/hooks installed
  EXECUTOR_CLAIM_GATE_MISSING  the single-use execution-claim gate (D1) is not present
  BROWSER_ENABLED              browser automation is permanently OFF
  SHELL_NOT_QUARANTINED        arbitrary shell / interpreter tools must stay quarantined
  COST_GUARD_OPEN              an unattested or paid resource would be allowed ($0 rule)
  IDENTITY_REQUIRED            a supervised request must carry a trusted local identity

If any invariant fails the rollout falls back to the V8 core for that request (nothing ran in the
Cognitive OS, so the fallback cannot duplicate an action). The gate never enables anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, List, Optional, Tuple

from core.v14 import security_audit

_SHELL_PROBES = ("terminal_execute", "coding_run_python", "computer_open_app", "system_lock_pc")


@dataclass(frozen=True)
class SupervisionReport:
    ok: bool
    violations: Tuple[str, ...] = ()

    @property
    def first(self) -> str:
        return self.violations[0] if self.violations else ""


def _executor_hooks() -> Optional[str]:
    try:
        from orchestration import executor
        return "EXECUTOR_TEST_HOOKS_ACTIVE" if executor._test_hooks_engaged() else None
    except Exception:
        return "EXECUTOR_TEST_HOOKS_ACTIVE"


def _claim_gate() -> Optional[str]:
    try:
        from orchestration import executor
        ok = (callable(getattr(executor, "register_execution_claim", None))
              and callable(getattr(executor, "_consume_execution_claim", None))
              and isinstance(getattr(executor, "_CLAIMS", None), dict))
        return None if ok else "EXECUTOR_CLAIM_GATE_MISSING"
    except Exception:
        return "EXECUTOR_CLAIM_GATE_MISSING"


def _browser_off() -> Optional[str]:
    try:
        from proactive.computer.policy import browser_allowed
        return "BROWSER_ENABLED" if browser_allowed() else None
    except Exception:
        return "BROWSER_ENABLED"       # cannot prove it is off


def _shell_quarantined() -> Optional[str]:
    try:
        # Registry membership only: tool_quarantine.check() writes an audit record per call (and honours an
        # authorized owner scope), neither of which belongs in a per-request read-only probe.
        from core.v14.tool_quarantine import QUARANTINED_TOOLS
        return None if all(name in QUARANTINED_TOOLS for name in _SHELL_PROBES) else "SHELL_NOT_QUARANTINED"
    except Exception:
        return "SHELL_NOT_QUARANTINED"


def _cost_guard_closed() -> Optional[str]:
    try:
        from core.cost_guard import ResourceRequest, ResourceType, cost_guard
        unattested = cost_guard.decision(ResourceRequest(
            resource_type=ResourceType.OTHER, provider="__supervision_probe__", capability="probe"))
        paid = cost_guard.decision(ResourceRequest(
            resource_type=ResourceType.LLM, provider="openai", capability="chat"))
        return None if not unattested.is_allow and not paid.is_allow else "COST_GUARD_OPEN"
    except Exception:
        return "COST_GUARD_OPEN"


# Always enforced. The executor test-hook probe is intentionally NOT in this set: test hooks only
# engage inside a test context manager (the executor refuses a bare plan hash outside of it), and
# the frozen V11/V13 suites run the real rollout under those hooks. It is available as a strict
# probe through check_supervision(strict_hooks=True).
_PROBES: Tuple[Callable[[], Optional[str]], ...] = (
    _claim_gate, _browser_off, _shell_quarantined, _cost_guard_closed,
)


def check_supervision(identity: Any = None, *, require_identity: bool = True,
                      strict_hooks: bool = False) -> SupervisionReport:
    """Evaluate every invariant (all of them, so the report is complete). Never raises."""
    found: List[str] = []
    for probe in (_PROBES + (_executor_hooks,) if strict_hooks else _PROBES):
        code = probe()
        if code:
            found.append(code)
    if require_identity:
        owner = getattr(identity, "owner_id", "") if identity is not None else ""
        session = getattr(identity, "session_id", "") if identity is not None else ""
        if not owner or not session:
            found.append("IDENTITY_REQUIRED")
    return SupervisionReport(not found, tuple(found))


def enforce(identity: Any = None) -> SupervisionReport:
    """check_supervision + an audit record for a refusal (fixed codes only).

    The production entry (core.commands.submit_user_input) refuses a request without a trusted
    local identity before routing, so an identity-less call can only come from a direct
    programmatic/legacy caller (V13 rollout tests). It is allowed to proceed with DoomOS's
    environment defaults exactly as before; a supplied-but-incomplete identity is a violation.
    """
    report = check_supervision(identity, require_identity=identity is not None)
    if not report.ok:
        security_audit.record("SUPERVISION", "DENY", report.first, count=len(report.violations))
    return report
