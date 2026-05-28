"""
Speech Recognition Module
Converts speech to text using faster-whisper (large-v3, GPU/CPU)
"""

import logging
import pyaudio
import wave
import tempfile
import os
import numpy as np
from datetime import datetime
from faster_whisper import WhisperModel

logger = logging.getLogger(__name__)


class SpeechRecognizer:
    def __init__(self, model_size="large-v3", language="en", device=None,
                 silence_threshold=500, silence_duration=2.0,
                 initial_prompt=None):
        """
        Initialize faster-whisper speech recognizer

        Args:
            model_size: Whisper model size (tiny/base/small/medium/large-v3)
            language: Language code (default: "en")
            device: "cuda" for GPU, "cpu" for CPU (auto-detects if None)
            silence_threshold: RMS amplitude below which audio is considered silent
            silence_duration: Seconds of silence before stopping recording
            initial_prompt: Short example phrases to prime Whisper's decoder vocabulary
        """
        # Audio settings
        self.CHUNK_SIZE = 1024
        self.FORMAT = pyaudio.paInt16
        self.CHANNELS = 1
        self.RATE = 16000
        self.SILENCE_THRESHOLD = silence_threshold
        self.SILENCE_DURATION = silence_duration
        self.initial_prompt = initial_prompt

        # Whisper settings
        self.language = language

        # Auto-detect device
        if device is None:
            try:
                import torch
                self.device = "cuda" if torch.cuda.is_available() else "cpu"
            except ImportError:
                self.device = "cpu"
        else:
            self.device = device

        # compute_type: float16 on GPU (fast + accurate), int8 on CPU (fast + small)
        compute_type = "float16" if self.device == "cuda" else "int8"

        print(f"  loading Whisper model '{model_size}' on {self.device.upper()}...")
        self.model = WhisperModel(model_size, device=self.device, compute_type=compute_type)
        print(f"  Whisper model loaded")

        # Initialize audio
        self.audio = pyaudio.PyAudio()
        self.is_recording = False

    def _is_silent(self, data):
        """Check if audio data is silent"""
        audio_data = np.frombuffer(data, dtype=np.int16)
        return np.abs(audio_data).mean() < self.SILENCE_THRESHOLD

    def record_audio(self, max_duration=30):
        """
        Record audio until silence is detected or max duration reached

        Args:
            max_duration: Maximum recording duration in seconds

        Returns:
            Path to temporary audio file, or None if no speech detected
        """
        self.is_recording = True
        frames = []
        silent_chunks = 0
        max_silent_chunks = int(self.SILENCE_DURATION * self.RATE / self.CHUNK_SIZE)

        try:
            stream = self.audio.open(
                format=self.FORMAT,
                channels=self.CHANNELS,
                rate=self.RATE,
                input=True,
                frames_per_buffer=self.CHUNK_SIZE
            )

            print("\n  recording...")
            start_time = datetime.now()
            speech_started = False

            while self.is_recording:
                data = stream.read(self.CHUNK_SIZE, exception_on_overflow=False)
                frames.append(data)

                if self._is_silent(data):
                    # Only count silence toward stopping once speech has begun
                    if speech_started:
                        silent_chunks += 1
                else:
                    speech_started = True
                    silent_chunks = 0

                if silent_chunks > max_silent_chunks:
                    break

                elapsed = (datetime.now() - start_time).total_seconds()
                if elapsed > max_duration:
                    break

            stream.stop_stream()
            stream.close()

            elapsed = (datetime.now() - start_time).total_seconds()

            # Pre-filter: require at least 0.4s of active (non-silent) audio.
            # Recordings made entirely of ambient noise produce exactly
            # silence_duration seconds of audio and fool Whisper into
            # hallucinating common phrases.
            active_chunks = sum(1 for f in frames if not self._is_silent(f))
            min_active = int(0.4 * self.RATE / self.CHUNK_SIZE)
            if active_chunks < min_active:
                return None

            # Save to temporary file
            temp_file = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
            with wave.open(temp_file.name, 'wb') as wf:
                wf.setnchannels(self.CHANNELS)
                wf.setsampwidth(self.audio.get_sample_size(self.FORMAT))
                wf.setframerate(self.RATE)
                wf.writeframes(b''.join(frames))

            return temp_file.name

        except Exception as e:
            logger.error(f"Recording error: {e}")
            return None

    def transcribe(self, audio_file):
        """
        Transcribe audio file to text

        Args:
            audio_file: Path to audio file

        Returns:
            Transcribed text
        """
        try:
            logger.debug("Transcribing audio...")

            segments_gen, info = self.model.transcribe(
                audio_file,
                language=self.language,
                beam_size=5,
                vad_filter=True,                               # Silero VAD — removes silence before decode
                vad_parameters={"min_silence_duration_ms": 500},
                temperature=0,
                condition_on_previous_text=False,
                initial_prompt=self.initial_prompt,
            )
            segments = list(segments_gen)

            # Discard hallucinations: if Whisper itself thinks there was no speech,
            # no_speech_prob will be high (near 1.0). Threshold at 0.6.
            if segments:
                avg_no_speech = sum(s.no_speech_prob for s in segments) / len(segments)
                if avg_no_speech > 0.6:
                    logger.debug("No speech detected (noise filtered)")
                    return ""

            text = "".join(s.text for s in segments).strip()

            if text:
                logger.debug(f"Transcription: '{text}'")
            else:
                logger.debug("No speech detected")

            return text

        except Exception as e:
            logger.error(f"Transcription error: {e}")
            return ""
        finally:
            # Clean up temp file
            if os.path.exists(audio_file):
                os.remove(audio_file)

    def listen(self, max_duration=30):
        """
        Record and transcribe speech in one call

        Args:
            max_duration: Maximum recording duration in seconds

        Returns:
            Transcribed text
        """
        audio_file = self.record_audio(max_duration)

        if audio_file:
            return self.transcribe(audio_file)
        return ""

    def stop_recording(self):
        """Stop current recording"""
        self.is_recording = False

    def cleanup(self):
        """Clean up audio resources"""
        self.audio.terminate()
        print("🧹 Speech recognizer cleaned up")


def test_speech_recognition():
    """Test the speech recognizer"""
    recognizer = SpeechRecognizer(model_size="large-v3")

    print("\n" + "="*50)
    print("SPEECH RECOGNITION TEST")
    print("="*50)
    print("💡 Speak after you see 'Recording...'")
    print("🔇 Stop speaking for 2 seconds to finish")
    print("⌨️  Press Ctrl+C to exit\n")

    try:
        while True:
            text = recognizer.listen()

            if text:
                print(f"\n📝 You said: '{text}'\n")
            else:
                print("\n  no speech detected, try again\n")

            input("Press Enter to record again (or Ctrl+C to exit)...\n")

    except KeyboardInterrupt:
        print("\n👋 Shutting down...")
    finally:
        recognizer.cleanup()


if __name__ == "__main__":
    test_speech_recognition()
