"""Live wake-word tester: shows the model's score while you talk.

Usage:  .\\venv\\Scripts\\python.exe wakeword_training\\live_test.py [model.onnx] [threshold] [seconds]
Uses the same 16 kHz / 1280-sample streaming as agent.py.  Ctrl-C to stop.
"""
import os, sys, time, math
import numpy as np
import sounddevice as sd
from scipy.signal import resample_poly
from openwakeword.model import Model

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORD = os.environ.get("WAKE_WORD", "hi_claudette")
MODEL = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, WORD + ".onnx")
THR = float(sys.argv[2]) if len(sys.argv) > 2 else 0.5
DURATION = float(sys.argv[3]) if len(sys.argv) > 3 else 120

m = Model(wakeword_models=[MODEL], inference_framework="onnx")
try:
    sd.check_input_settings(samplerate=16000, channels=1, dtype="int16"); rate = 16000
except Exception:
    rate = int(sd.query_devices(kind="input")["default_samplerate"])
g = math.gcd(16000, rate); up, down = 16000 // g, rate // g
block = 1280 * rate // 16000

print(f"Model: {os.path.basename(MODEL)} | threshold {THR} | mic {rate} Hz | {DURATION:.0f}s")
print(f"Say '{WORD.replace('_', ' ').title()}' a few times, then some other speech. Ctrl-C to stop.\n", flush=True)
detections, last_hit, peak_score = 0, 0.0, 0.0
pending = np.zeros(0, np.int16)
start = time.time()
with sd.InputStream(samplerate=rate, channels=1, dtype="int16", blocksize=block) as s:
    try:
        while time.time() - start < DURATION:
            data, _ = s.read(block)
            a = data.flatten()
            if up != down:
                a = np.clip(resample_poly(a.astype(np.float32), up, down), -32768, 32767).astype(np.int16)
            pending = np.concatenate([pending, a])
            while len(pending) >= 1280:
                frame, pending = pending[:1280], pending[1280:]
                score = list(m.predict(frame).values())[0]
                peak_score = max(peak_score, score)
                now = time.time() - start
                if score > THR and now - last_hit > 1.5:
                    detections += 1; last_hit = now
                    print(f"\n*** DETECTED #{detections} at {now:5.1f}s  (score {score:.2f}) ***", flush=True)
                elif score > 0.05:
                    print(f"[{now:5.1f}s] score {score:.2f} " + "#" * int(score * 40), flush=True)
    except KeyboardInterrupt:
        pass
print(f"\nDone. Detections: {detections} | highest score seen: {peak_score:.2f}")
