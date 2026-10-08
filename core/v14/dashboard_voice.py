"""V14.8 dashboard voice: spoken output for dashboard responses goes through the frozen V9 voice engine.

Root cause this replaces: the dashboard used to fetch /api/tts, which synthesises with Edge-TTS (a Microsoft cloud service).
Cost Guard (HARD $0) correctly blocks Edge-TTS, so the endpoint answered 503 JSON, the browser's audio element errored
and the failure was swallowed: the response appeared in the chat box and DOOM stayed silent.

Now: POST /api/voice/speak -> DashboardVoice.speak() -> core.cinematic_voice.speak() (V9 VoiceEngine: personality,
prosody, local TTS backend, local audio output). Nothing is generated in the browser, nothing leaves the machine.

Output voice (this module) and microphone listening (browser speech recognition) are independent states. Muting output:
  * is the owner's choice (the dashboard toggle); DOOM never un-mutes by itself;
  * silences ALL speech in this process, including voice commands handled by the dashboard's own voice loop, through the
    V9 engine's own switch (config.headless_mode) - no V9 code is changed;
  * is mirrored on the server so a muted dashboard cannot be made to speak by a stray request.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable, Dict, Optional

MAX_REQUEST_CHARS = 2000
MAX_SPOKEN_CHARS = 600
DUPLICATE_WINDOW_S = 6.0

_FENCE = re.compile(r"```.*?```", re.S)
_MARKUP = re.compile(r"[*#_`~>|]+")
_INTERNAL = re.compile(r"^\s*\[(?:V8|V14\.\d|DOOM|ERROR)[^\]]*\]\s*", re.I)
_SPACES = re.compile(r"\s+")


def spoken_text(text: Any) -> str:
    """What is actually said: no markdown, code blocks replaced by a short phrase, internal tags dropped, bounded."""
    raw = str(text or "")
    raw = _FENCE.sub(" Code is shown on screen. ", raw)
    raw = _INTERNAL.sub("", raw)
    raw = _MARKUP.sub(" ", raw)
    raw = _SPACES.sub(" ", raw).strip()
    if len(raw) > MAX_SPOKEN_CHARS:
        cut = raw[:MAX_SPOKEN_CHARS]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        raw = cut[:end + 1] if end > 200 else cut.rsplit(" ", 1)[0]
    return raw


class DashboardVoice:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._muted = False
        self._saved_headless: Optional[bool] = None
        self._last_text = ""
        self._last_at = -1e9
        self._busy_until = -1e9           # DOOM's own voice may still be audible until then (clap-sensor gate)

    # -- engine access (all lazy so importing this module costs nothing) -------------------------------------------
    @staticmethod
    def _voice() -> Any:
        from core.cinematic_voice import get_voice_instance
        return get_voice_instance()

    def _engine(self) -> Any:
        return getattr(self._voice(), "_voice_engine", None)

    def _apply_mute_to_engine(self, muted: bool) -> None:
        engine = self._engine()
        if engine is None or not hasattr(engine, "config"):
            return
        if muted:
            if self._saved_headless is None:
                self._saved_headless = bool(getattr(engine.config, "headless_mode", False))
            engine.config.headless_mode = True
            try:
                engine.stop()
            except Exception:
                pass
        elif self._saved_headless is not None:
            engine.config.headless_mode = self._saved_headless
            self._saved_headless = None

    def is_busy(self) -> bool:
        """True while DOOM is speaking or has only just stopped: its own voice must not be mistaken for a clap or a command."""
        try:
            engine = self._engine()
            if engine is not None and engine.is_speaking():
                with self._lock:
                    self._busy_until = max(self._busy_until, self._clock() + 1.5)
                return True
        except Exception:
            pass
        with self._lock:
            return self._clock() < self._busy_until

    # -- state -----------------------------------------------------------------------------------------------------
    def is_muted(self) -> bool:
        with self._lock:
            return self._muted

    def set_muted(self, muted: bool) -> Dict[str, Any]:
        with self._lock:
            changed = self._muted != bool(muted)
            self._muted = bool(muted)
        if changed or muted:
            try:
                self._apply_mute_to_engine(bool(muted))
            except Exception:
                pass
        return self.state()

    def state(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {"muted": self.is_muted(), "speaking": False, "backend": "", "available": False,
                                "audio_status": ""}
        try:
            engine = self._engine()
            if engine is not None:
                info["speaking"] = bool(engine.is_speaking())
                if info["speaking"]:
                    with self._lock:
                        self._busy_until = max(self._busy_until, self._clock() + 1.5)
                try:
                    status = engine.get_status()
                    info["audio_status"] = str(getattr(status, "value", status) or "")
                except Exception:
                    pass
                current = engine.get_current_backend() or ""
                info["backend"] = current
                backend = getattr(engine, "_backends", {}).get(current)
                info["available"] = bool(backend is not None and backend.is_available() and backend.is_allowed("en"))
        except Exception:
            pass
        return info

    def stop(self) -> Dict[str, Any]:
        """Cut whatever is being spoken right now (a newer request has the floor). Mute state is untouched."""
        with self._lock:
            self._last_text, self._last_at = "", -1e9          # the same text may be spoken again right after a stop
        try:
            engine = self._engine()
            if engine is not None:
                engine.stop()
        except Exception:
            pass
        return self.state()

    # -- speaking --------------------------------------------------------------------------------------------------
    def speak(self, text: Any, lang: Optional[str] = None) -> Dict[str, Any]:
        """Queue a response on the V9 engine. Returns a status the UI shows (never silent):
        QUEUED | MUTED | EMPTY | DUPLICATE | UNAVAILABLE | ERROR."""
        if self.is_muted():
            return {"status": "MUTED"}
        said = spoken_text(text)
        if not said:
            return {"status": "EMPTY"}
        now = self._clock()
        with self._lock:
            if said == self._last_text and now - self._last_at < DUPLICATE_WINDOW_S:
                return {"status": "DUPLICATE"}
            self._last_text, self._last_at = said, now
            self._busy_until = max(self._busy_until, now + 2.5)   # covers the gap until the engine reports speaking
        info = self.state()
        if not info["available"]:
            return {"status": "UNAVAILABLE", "reason": "NO_LOCAL_TTS_BACKEND", "backend": info["backend"]}
        try:
            from core.cinematic_voice import speak as v9_speak
            v9_speak(said, lang=lang)
        except Exception as exc:
            return {"status": "ERROR", "reason": type(exc).__name__}
        return {"status": "QUEUED", "backend": info["backend"], "chars": len(said)}


_VOICE: Optional[DashboardVoice] = None
_VOICE_LOCK = threading.Lock()


def get_dashboard_voice() -> DashboardVoice:
    global _VOICE
    with _VOICE_LOCK:
        if _VOICE is None:
            _VOICE = DashboardVoice()
        return _VOICE
