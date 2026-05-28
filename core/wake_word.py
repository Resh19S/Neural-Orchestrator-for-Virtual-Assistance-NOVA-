"""
Wake Detection Module
Supports two activation modes:
  - "clap"    : Two hand claps within a time window (Jarvis-style)
  - "keyword" : Voice wake word via Vosk (e.g. "nova")
"""

import time
import logging
import pyaudio
import json
import numpy as np
from pathlib import Path
import os

logger = logging.getLogger(__name__)


class WakeWordDetector:
    """
    Listens for the configured wake trigger (double-clap or voice keyword)
    and returns True when detected.

    The public interface is identical for both modes — the rest of the app
    just calls start_listening() and waits for True.
    """

    CHUNK_SIZE = 1024          # 64ms at 16kHz — fine enough to catch clap onset
    FORMAT     = pyaudio.paInt16
    CHANNELS   = 1
    RATE       = 16000

    def __init__(
        self,
        mode: str = "clap",
        wake_word: str = "nova",
        model_path: str = None,
        clap_threshold: int = 3000,
        min_clap_gap: float = 0.15,
        max_clap_gap: float = 1.2,
    ):
        """
        Args:
            mode:           "clap" or "keyword"
            wake_word:      Wake word string (keyword mode only)
            model_path:     Path to Vosk model (keyword mode only)
            clap_threshold: RMS amplitude above which audio counts as a clap
            min_clap_gap:   Minimum seconds between two claps (filters echo)
            max_clap_gap:   Maximum seconds between two claps to count as a pair
        """
        self.mode           = mode
        self.wake_word      = wake_word.lower()
        self.clap_threshold = clap_threshold
        self.min_clap_gap   = min_clap_gap
        self.max_clap_gap   = max_clap_gap
        self.is_listening   = False

        self.audio = pyaudio.PyAudio()

        if self.mode == "keyword":
            self._init_keyword(model_path)
        else:
            logger.info("Wake detector ready — waiting for double clap")

    # ── Initializers ─────────────────────────────────────────────────────────

    def _init_keyword(self, model_path):
        """Load Vosk model for voice wake word detection."""
        from vosk import Model, KaldiRecognizer

        if model_path is None:
            model_path = str(
                Path(__file__).parent.parent
                / "data" / "models" / "vosk-model-small-en-us-0.15"
            )

        if not os.path.exists(model_path):
            logger.error(f"Vosk model not found at {model_path}")
            raise FileNotFoundError(f"Vosk model not found: {model_path}")

        logger.info(f"Loading Vosk model from {model_path}...")
        model = Model(model_path)
        self._recognizer = KaldiRecognizer(model, self.RATE)
        self._recognizer.SetWords(True)
        logger.info(f"Wake word detector initialized. Listening for: '{self.wake_word}'")

    # ── Public interface ──────────────────────────────────────────────────────

    def start_listening(self) -> bool:
        """
        Block until the wake trigger fires.

        Returns:
            True when activated, False on error (never on normal flow).

        Raises:
            KeyboardInterrupt: Propagated so Ctrl+C reaches main.py.
        """
        self.is_listening = True

        if self.mode == "clap":
            return self._listen_for_clap()
        else:
            return self._listen_for_keyword()

    def stop_listening(self):
        """Signal the listening loop to exit cleanly."""
        self.is_listening = False

    def cleanup(self):
        """Release audio resources."""
        self.audio.terminate()
        print("🧹 Wake word detector cleaned up")

    # ── Clap detection ────────────────────────────────────────────────────────

    def _get_rms(self, data: bytes) -> float:
        """Return RMS amplitude of a raw PCM chunk."""
        audio = np.frombuffer(data, dtype=np.int16).astype(np.float32)
        return float(np.sqrt(np.mean(audio ** 2)))

    def _listen_for_clap(self) -> bool:
        """
        Detect two claps within [min_clap_gap, max_clap_gap] seconds.

        Algorithm — onset detection:
          Track when the audio level crosses UP through clap_threshold
          (low → high transition). Record each crossing timestamp.
          When the gap between two crossings is within the window → activate.
        """
        try:
            stream = self.audio.open(
                format=self.FORMAT,
                channels=self.CHANNELS,
                rate=self.RATE,
                input=True,
                frames_per_buffer=self.CHUNK_SIZE,
            )

            logger.debug("Listening for double clap...")

            prev_above    = False   # was previous chunk above threshold?
            last_clap_time = None   # timestamp of the last detected clap onset

            while self.is_listening:
                data         = stream.read(self.CHUNK_SIZE, exception_on_overflow=False)
                rms          = self._get_rms(data)
                curr_above   = rms > self.clap_threshold

                # Rising edge = onset of a potential clap
                if curr_above and not prev_above:
                    now = time.time()

                    if last_clap_time is not None:
                        gap = now - last_clap_time
                        if self.min_clap_gap <= gap <= self.max_clap_gap:
                            logger.debug(f"Double clap detected (gap: {gap:.2f}s)")
                            stream.stop_stream()
                            stream.close()
                            return True
                        elif gap < self.min_clap_gap:
                            # Too close — same clap echo, ignore, keep existing timestamp
                            prev_above = curr_above
                            continue

                    # First clap (or gap was too long — treat as new first clap)
                    last_clap_time = now

                prev_above = curr_above

            stream.stop_stream()
            stream.close()
            return False

        except KeyboardInterrupt:
            stream.stop_stream()
            stream.close()
            raise
        except Exception as e:
            logger.error(f"Clap detection error: {e}")
            return False

    # ── Keyword detection (Vosk) ──────────────────────────────────────────────

    def _listen_for_keyword(self) -> bool:
        """Detect the configured wake word via Vosk speech recognition."""
        try:
            stream = self.audio.open(
                format=self.FORMAT,
                channels=self.CHANNELS,
                rate=self.RATE,
                input=True,
                frames_per_buffer=self.CHUNK_SIZE,
            )

            logger.debug(f"Listening for wake word '{self.wake_word}'")

            while self.is_listening:
                data = stream.read(self.CHUNK_SIZE, exception_on_overflow=False)

                if self._recognizer.AcceptWaveform(data):
                    result = json.loads(self._recognizer.Result())
                    text = result.get("text", "").lower()

                    if text:
                        if self.wake_word in text:
                            logger.debug(f"Wake word detected: '{self.wake_word}'")
                            stream.stop_stream()
                            stream.close()
                            return True

            stream.stop_stream()
            stream.close()
            return False

        except KeyboardInterrupt:
            stream.stop_stream()
            stream.close()
            raise
        except Exception as e:
            logger.error(f"Keyword detection error: {e}")
            return False


# ── Standalone test ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    mode = sys.argv[1] if len(sys.argv) > 1 else "clap"
    detector = WakeWordDetector(mode=mode)

    print(f"Running in {mode} mode. Ctrl+C to exit.\n")
    try:
        while True:
            detected = detector.start_listening()
            if detected:
                print("🎉 Activation detected! Waiting 2s before listening again...\n")
                time.sleep(2)
    except KeyboardInterrupt:
        print("\n👋 Shutting down...")
    finally:
        detector.cleanup()
