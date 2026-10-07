"""V13.1 Production Cognitive OS — controlled rollout of the unified DoomOS.

Modes (DOOM_COGNITIVE_OS):
    off  (default)  -> V8 core (doom_core.process_request), unchanged behaviour
    on              -> unified V12 DoomOS

Rollout guarantees:
- Lazy, single-instance initialization (thread-safe). Initialization latency is measured.
- Initialization failure -> DEGRADED state and safe fallback to the V8 core for that
  request (nothing ran in DoomOS yet, so falling back cannot duplicate anything).
  Re-initialization is attempted at most once per backoff window (no init storms).
- A failure *during* a DoomOS request never falls back to V8: the request may already
  have acted, and re-running it elsewhere could execute twice. The user gets a truthful
  error instead.
- Exactly one response is produced per input; the caller speaks it once (DoomOS itself
  is constructed without a speak callable).
- DoomOS's proactive runtime/monitor is NOT started here; production keeps its existing
  monitors (no duplicate monitor).
- Clean shutdown (registered once with atexit) and explicit restart.
"""

from __future__ import annotations

import atexit
import os
import threading
from collections import deque
import time
from dataclasses import dataclass
from enum import Enum
from typing import Deque, Any, Callable, Dict, Optional, Tuple

INIT_RETRY_BACKOFF_S = 60.0
SAFE_FAILURE_TEXT = "I couldn't complete that safely, and I haven't retried it. Please try again."


class RolloutMode(str, Enum):
    OFF = "off"
    ON = "on"


class OSState(str, Enum):
    DISABLED = "DISABLED"
    NOT_INITIALIZED = "NOT_INITIALIZED"
    READY = "READY"
    DEGRADED = "DEGRADED"
    SHUT_DOWN = "SHUT_DOWN"


LATENCY_WINDOW = 256        # V14.7.2: per-route rolling window of request latencies (ms), bounded
SLOW_REQUEST_MS = 60_000      # V14.7.4: above the 50 s local-model timeout plus pipeline overhead = anomalous


@dataclass(frozen=True)
class RoutedResponse:
    text: str
    route: str          # "v8" | "cognitive" | "v8_fallback" | "cognitive_error"
    detail: str = ""


def rollout_mode() -> RolloutMode:
    raw = os.getenv("DOOM_COGNITIVE_OS", "").strip().lower()
    return RolloutMode.ON if raw in ("1", "true", "yes", "on") else RolloutMode.OFF


def _evidence() -> Any:
    from core.v14 import os_evidence
    return os_evidence


def _rss_mb() -> Optional[float]:
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / 1048576, 1)
    except Exception:
        return None


def _summarize(window: "Deque[float]") -> Dict[str, Any]:
    values = sorted(window)
    n = len(values)
    if not n:
        return {"n": 0, "p50": None, "p95": None, "max": None}
    pick = lambda q: round(values[min(n - 1, max(0, int(-(-q * n // 1)) - 1))], 1)  # noqa: E731  (ceil(q*n)-1)
    return {"n": n, "p50": pick(0.50), "p95": pick(0.95), "max": round(values[-1], 1)}


class CognitiveOSRollout:

    def __init__(self, factory: Optional[Callable[[], Any]] = None,
                 clock: Callable[[], float] = time.monotonic,
                 backoff_s: float = INIT_RETRY_BACKOFF_S):
        self._factory = factory or _default_factory
        self._clock = clock
        self._backoff_s = backoff_s
        self._lock = threading.Lock()
        self._os: Any = None
        self._state = OSState.NOT_INITIALIZED
        self._last_error = ""
        self._last_attempt = -1e18
        self._init_ms: Optional[float] = None
        self._init_count = 0
        self._atexit_registered = False
        self.stats: Dict[str, int] = {"cognitive": 0, "v8": 0, "v8_fallback": 0, "cognitive_error": 0}
        self._latency: Dict[str, Deque[float]] = {k: deque(maxlen=LATENCY_WINDOW) for k in self.stats}
        self._last_issue = ""
        self._slow_requests = 0
        self._requests_seen = 0
        self._snapshot_seen = 0
        self._evidence_run = "%08x" % (id(self) & 0xFFFFFFFF) + "%08x" % (int(time.time()) & 0xFFFFFFFF)

    # -- lifecycle ---------------------------------------------------------------------

    def _ensure_os(self) -> Tuple[Any, str]:
        with self._lock:
            if self._os is not None:
                return self._os, ""
            now = self._clock()
            if self._state is OSState.DEGRADED and now - self._last_attempt < self._backoff_s:
                return None, self._last_error
            self._last_attempt = now
            t0 = time.perf_counter()
            try:
                self._os = self._factory()
            except Exception as exc:  # init failure -> degraded, safe fallback
                self._state = OSState.DEGRADED
                self._last_error = type(exc).__name__
                return None, self._last_error
            self._init_ms = (time.perf_counter() - t0) * 1000
            self._init_count += 1
            self._state = OSState.READY
            self._last_error = ""
            if not self._atexit_registered:
                atexit.register(self.shutdown)
                self._atexit_registered = True
            return self._os, ""

    def os_if_ready(self) -> Any:
        """The running Cognitive OS, or None. Never constructs or initializes anything (V14.7.1: the
        dashboard approving channel must not be able to start the OS)."""
        with self._lock:
            return self._os if self._state is OSState.READY else None

    def shutdown(self) -> None:
        if self._requests_seen:
            self._write_snapshot(final=True)
        with self._lock:
            doom_os, self._os = self._os, None
            if self._state is not OSState.DISABLED:
                self._state = OSState.SHUT_DOWN
        if doom_os is not None:
            try:
                doom_os.shutdown()
            except Exception:
                pass
            if self._factory is _default_factory:
                _default_reset()

    def restart(self) -> None:
        self.shutdown()
        with self._lock:
            self._state = OSState.NOT_INITIALIZED
            self._last_attempt = -1e18

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {"mode": rollout_mode().value, "state": self._state.value, "last_error": self._last_error,
                    "init_ms": round(self._init_ms, 1) if self._init_ms is not None else None,
                    "init_count": self._init_count, "routes": dict(self.stats),
                    "latency_ms": {k: _summarize(v) for k, v in self._latency.items()},
                    "last_issue": self._last_issue, "slow_requests": self._slow_requests,
                    "slow_threshold_ms": SLOW_REQUEST_MS}

    # -- routing --------------------------------------------------------------------------

    def _count(self, route: str) -> None:
        with self._lock:
            self.stats[route] += 1

    def route(self, text: str, lang: Optional[str], source: str,
              v8_handler: Callable[[str, Optional[str], str], str], identity: Any = None) -> RoutedResponse:
        """Route one request (see _route_inner) and record its latency and any fallback/error code."""
        t0 = time.perf_counter()
        response = self._route_inner(text, lang, source, v8_handler, identity)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        with self._lock:
            window = self._latency.get(response.route)
            if window is not None:
                window.append(elapsed_ms)
            if response.route in ("v8_fallback", "cognitive_error"):
                self._last_issue = str(response.detail or "")[:48]
            if elapsed_ms > SLOW_REQUEST_MS:
                self._slow_requests += 1
            self._requests_seen += 1
            snapshot_due = self._requests_seen % _evidence().SNAPSHOT_EVERY == 0
        if snapshot_due:
            self._write_snapshot()
        return response

    def _write_snapshot(self, final: bool = False) -> None:
        """V14.7.5: opt-in evidence (DOOM_OS_EVIDENCE_FILE): numbers and fixed codes only; never raises.

        V14.7.5.1: at most one snapshot per request count (a second shutdown or a shutdown right after a cadence
        snapshot writes nothing), and the final snapshot omits RSS (taken during interpreter exit it is meaningless)."""
        try:
            evidence = _evidence()
            path = os.environ.get(evidence.EVIDENCE_ENV, "").strip()
            if not path:
                return
            with self._lock:
                if self._requests_seen == self._snapshot_seen:
                    return
                self._snapshot_seen = self._requests_seen
            evidence.append_snapshot(path, self.status(), self._evidence_run, rss_mb=None if final else _rss_mb())
        except Exception:
            pass

    def _route_inner(self, text: str, lang: Optional[str], source: str,
                     v8_handler: Callable[[str, Optional[str], str], str], identity: Any = None) -> RoutedResponse:
        """V14.2: ``identity`` (trusted local ExecutionIdentity) scopes the DoomOS request to
        its owner and session instead of DoomOS's environment defaults."""
        if rollout_mode() is RolloutMode.OFF:
            self._count("v8")
            return RoutedResponse(v8_handler(text, lang, source), "v8")
        # V14.4 supervised capability gate: any violated invariant (or a missing trusted
        # identity) keeps this request on the V8 core, where nothing has run yet.
        from core.v14.supervision import enforce
        report = enforce(identity)
        if not report.ok:
            self._count("v8_fallback")
            return RoutedResponse(v8_handler(text, lang, source), "v8_fallback", "SUPERVISION:" + report.first)
        doom_os, error = self._ensure_os()
        if doom_os is None:
            # Nothing ran in DoomOS: falling back cannot duplicate an action.
            self._count("v8_fallback")
            return RoutedResponse(v8_handler(text, lang, source), "v8_fallback", error)
        try:
            if identity is not None:
                reply = doom_os.handle_text(text, lang, source=source, owner_id=identity.owner_id,
                                            session_id=identity.session_id)
            else:
                reply = doom_os.handle_text(text, lang, source=source)
        except Exception as exc:
            # The request may already have acted; never re-run it on another pipeline.
            self._count("cognitive_error")
            return RoutedResponse(SAFE_FAILURE_TEXT, "cognitive_error", type(exc).__name__)
        self._count("cognitive")
        return RoutedResponse(reply.text or SAFE_FAILURE_TEXT, "cognitive")


def _default_factory() -> Any:
    # The process-wide V12 singleton, constructed without a speak callable:
    # the caller speaks exactly once.
    from core.v12.doom_os import get_doom_os
    return get_doom_os()


def _default_reset() -> None:
    from core.v12.doom_os import reset_doom_os
    reset_doom_os()


_ROLLOUT_LOCK = threading.Lock()
_ROLLOUT: Optional[CognitiveOSRollout] = None


def get_rollout() -> CognitiveOSRollout:
    global _ROLLOUT
    with _ROLLOUT_LOCK:
        if _ROLLOUT is None:
            _ROLLOUT = CognitiveOSRollout()
        return _ROLLOUT
