"""
Text-to-Speech Engine
Uses pyttsx3 for offline, free TTS on Windows.

IMPORTANT: Initialize in the main thread only — pyttsx3 uses Windows COM.
Only called when NOVA needs to speak a response (info queries, confirmations).
Not used for action confirmations that are visible on the terminal.
"""

import logging
import pyttsx3
from config.settings import TTSConfig

logger = logging.getLogger(__name__)


class TTSEngine:
    """pyttsx3-based TTS engine. Blocking — waits until speech is complete."""

    def __init__(self, config: TTSConfig):
        """
        Initialize pyttsx3 engine with settings from config.

        Args:
            config: TTSConfig with rate, volume, voice_index.
        """
        logger.debug("Initializing TTS engine...")
        self._config = config
        self.engine = pyttsx3.init()
        self.set_voice_properties(config.rate, config.volume, config.voice_index)
        logger.info("TTS engine initialized")

    def set_voice_properties(self, rate: int, volume: float, voice_index: int = 0) -> None:
        """Configure speech rate, volume, and voice on self.engine."""
        self.set_voice_properties_on(self.engine, rate, volume, voice_index)

    def set_voice_properties_on(self, engine, rate: int, volume: float, voice_index: int = 0) -> None:
        """
        Configure speech rate, volume, and voice on an arbitrary engine instance.

        Args:
            engine: pyttsx3 engine instance.
            rate: Words per minute (default 180).
            volume: Volume level 0.0 to 1.0.
            voice_index: Index of Windows voice to use (0 = first available).
        """
        engine.setProperty("rate", rate)
        engine.setProperty("volume", volume)

        voices = engine.getProperty("voices")
        if voices and voice_index < len(voices):
            engine.setProperty("voice", voices[voice_index].id)
            logger.debug(f"Voice set to: {voices[voice_index].name}")
        elif voices:
            engine.setProperty("voice", voices[0].id)

    def speak(self, text: str) -> None:
        """
        Speak text aloud. Blocks until speech is complete.

        Only call this when NOVA needs to deliver a verbal answer.
        Do not call while any PyAudio stream is open.

        Args:
            text: The text to speak.
        """
        if not text or not text.strip():
            return

        # Reinitialize engine on every call — pyttsx3's Windows COM event loop
        # stalls permanently after the first runAndWait() completes. A fresh
        # engine instance is the only reliable workaround.
        try:
            engine = pyttsx3.init()
            self.set_voice_properties_on(engine, self._config.rate, self._config.volume, self._config.voice_index)
            logger.debug(f"Speaking: {text[:50]}...")
            engine.say(text)
            engine.runAndWait()
            engine.stop()
        except Exception as e:
            logger.error(f"TTS error: {e}")

    def cleanup(self) -> None:
        """Stop the TTS engine."""
        try:
            self.engine.stop()
            logger.debug("TTS engine stopped")
        except Exception:
            pass
