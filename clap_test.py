"""Quick diagnostic: prints RMS values so you can see what your claps produce."""
import pyaudio
import numpy as np
import sys
sys.path.insert(0, ".")

CHUNK = 1024
RATE = 16000

audio = pyaudio.PyAudio()
stream = audio.open(format=pyaudio.paInt16, channels=1, rate=RATE,
                    input=True, frames_per_buffer=CHUNK)

print("Clap near your mic — watching RMS values for 10 seconds (Ctrl+C to stop early)")
print("Format: RMS value  [bar]\n")

import time
end = time.time() + 10
peak = 0
while time.time() < end:
    data = stream.read(CHUNK, exception_on_overflow=False)
    arr = np.frombuffer(data, dtype=np.int16).astype(np.float32)
    rms = float(np.sqrt(np.mean(arr ** 2)))
    if rms > peak:
        peak = rms
    if rms > 200:  # only print when there's some sound
        bar = "#" * min(int(rms / 200), 40)
        print(f"  RMS: {rms:7.0f}  [{bar}]")

stream.stop_stream()
stream.close()
audio.terminate()
print(f"\nPeak RMS seen: {peak:.0f}")
print("Set clap_threshold to about 50-70% of your peak clap RMS")
