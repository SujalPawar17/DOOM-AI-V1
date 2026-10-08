"""pyttsx3 TTS backend implementation — offline, local, always allowed."""

from __future__ import annotations

import threading
from typing import Optional
from core.voice.backends.base import TTSBackend, BackendStatus
from core.cost_guard import ResourceRequest, ResourceType, cost_guard

PYTTSX3_AVAILABLE = False
try:
    import pyttsx3
    PYTTSX3_AVAILABLE = True
except ImportError:
    pyttsx3 = None  # type: ignore


class Pyttsx3Backend:
    """pyttsx3 backend — offline TTS, always available when installed."""

    name = "pyttsx3"

    def __init__(self):
        # SAPI5 (COM) engines are thread-affine: an engine created on one thread hangs in runAndWait() when called from
        # another (the VoiceEngine queue worker). Each speaking thread therefore owns its own engine.
        self._local = threading.local()
        self._lock = threading.Lock()
        self._active_engine = None          # engine currently inside runAndWait
        self._interrupt = threading.Event() # set by stop(); honoured on the speaking thread at the next word boundary
        self._init_engine()
        self._ready = self.engine is not None   # process-wide: set by the construction-time probe, not per thread

    @property
    def engine(self):
        """The pyttsx3 engine owned by the calling thread (None until that thread initialises one)."""
        return getattr(self._local, "engine", None)

    @engine.setter
    def engine(self, value) -> None:
        self._local.engine = value

    def _init_engine(self) -> None:
        """Initialize pyttsx3 engine with JARVIS-like voice settings."""
        if not PYTTSX3_AVAILABLE:
            return
        with self._lock:
            if self.engine is not None:
                return
            try:
                import pyttsx3
                try:
                    from pyttsx3.engine import Engine
                    self.engine = Engine(None, False)       # not pyttsx3.init(): that caches one engine across threads
                except ImportError:
                    self.engine = pyttsx3.init()
                self._setup_voice()
            except Exception as e:
                print(f"[VOICE] pyttsx3 init failed: {e}")
                self.engine = None

    def _speak_interruptible(self, engine, text: str) -> bool:
        """Speak asynchronously on the SAPI voice and poll for stop(), purging on this (the speaking) thread - the only
        place SAPI lets a speech be cut instantly. pyttsx3's own runAndWait() blocks inside a synchronous Speak() and
        cannot be interrupted. Returns False when the driver internals are not what we expect (caller falls back)."""
        tts = getattr(getattr(getattr(engine, "proxy", None), "_driver", None), "_tts", None)
        if tts is None or not hasattr(tts, "WaitUntilDone"):
            return False
        tts.Speak(text, 1)                          # SVSFlagsAsync
        while not tts.WaitUntilDone(40):            # 40 ms slices
            if self._interrupt.is_set():
                tts.Speak("", 3)                    # SVSFlagsAsync | SVSFPurgeBeforeSpeak: drop what is queued/playing
                break
        return True

    def _setup_voice(self) -> None:
        """Configure JARVIS-like voice settings (rate, volume, male voice preference)."""
        if not self.engine:
            return
        try:
            self.engine.setProperty('rate', 180)
            self.engine.setProperty('volume', 0.9)
            voices = self.engine.getProperty('voices')
            if voices:
                male_voice_found = False
                for voice in voices:
                    voice_name_lower = voice.name.lower()
                    if any(male_name in voice_name_lower for male_name in ['david', 'mark', 'george', 'ryan', 'male', 'zira']):
                        self.engine.setProperty('voice', voice.id)
                        male_voice_found = True
                        break
                if not male_voice_found:
                    for voice in voices:
                        if 'desktop' in voice.name.lower() and 'english' in voice.name.lower():
                            self.engine.setProperty('voice', voice.id)
                            break
        except Exception:
            pass

    def is_available(self) -> bool:
        # Process-wide, NOT per thread: callers (dashboard request threads, the V9 worker) ask from threads that own no engine.
        return PYTTSX3_AVAILABLE and (self._ready or self.engine is not None)

    def is_allowed(self, lang: Optional[str] = None) -> bool:
        """Check Cost Guard authorization for pyttsx3."""
        decision = cost_guard.authorize(ResourceRequest(
            resource_type=ResourceType.TTS,
            provider="pyttsx3",
            capability="tts",
        ))
        return decision.is_allow

    def synthesize(self, text: str, lang: Optional[str] = None) -> BackendStatus:
        """Synthesize and play text using pyttsx3."""
        if not text:
            return BackendStatus.UNAVAILABLE

        if not self.is_allowed(lang):
            return BackendStatus.BLOCKED

        if not self.engine:
            self._init_engine()
        if not self.engine:
            return BackendStatus.FAILED

        try:
            with self._lock:
                engine = self.engine
                self._active_engine = engine
                self._interrupt.clear()
                try:
                    if not self._speak_interruptible(engine, text):
                        engine.say(text)
                        engine.runAndWait()
                finally:
                    self._active_engine = None
            return BackendStatus.AVAILABLE
        except Exception as e:
            print(f"[VOICE] pyttsx3 synthesis failed: {e}")
            return BackendStatus.FAILED

    def stop(self) -> None:
        """Interrupt the utterance in progress (within ~40 ms, on the speaking thread). A no-op while idle (a stale
        engine.stop() makes the next runAndWait() return silently); never blocks the caller."""
        if self._active_engine is not None:
            self._interrupt.set()

    def get_voice_for_language(self, lang: str) -> Optional[str]:
        """pyttsx3 has limited multilingual support."""
        return None