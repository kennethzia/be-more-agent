"""Record your own voice samples for wake-word training.

Usage (from the project folder):
    .\\venv\\Scripts\\python.exe wakeword_training\\record_samples.py

Saves 16 kHz mono WAVs into wakeword_training/my_voice/{positive,negative}/.
Safe to re-run: new files are numbered after the existing ones.
"""
import os, sys, time, wave
import numpy as np
import sounddevice as sd

SR = 16000
SECONDS = 3.0  # roomy: training trims the silence around the phrase
HERE = os.path.dirname(os.path.abspath(__file__))

WORD = os.environ.get("WAKE_WORD", "hi_claudette")      # $env:WAKE_WORD = "hey_claudette"
SUFFIX = "" if WORD == "hi_claudette" else "_" + WORD
PHRASE = WORD.replace("_", ", ", 1).replace("_", " ").title()   # hey_claudette -> "Hey, Claudette"
SESSIONS = [
    ("positive", 30, f'Say  "{PHRASE}"  (vary it: normal, quiet, loud, fast, slow, from further away)'),
    ("negative", 20, 'Say something that is NOT the wake word, e.g. "Hi Claude", "Hi there", '
                     '"Colette", "Hey, what\'s up", a random sentence, or just stay quiet / cough'),
]

def beep(freq=880, dur=0.12):
    t = np.linspace(0, dur, int(SR * dur), False)
    sd.play((0.25 * np.sin(2 * np.pi * freq * t)).astype(np.float32), SR)
    sd.wait()

def next_index(folder):
    nums = [int(f[:-4]) for f in os.listdir(folder) if f[:-4].isdigit()]
    return max(nums, default=-1) + 1

def save(path, audio):
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(audio.tobytes())

def main():
    try:
        sd.check_input_settings(samplerate=SR, channels=1, dtype="int16")
    except Exception as e:
        sys.exit(f"Microphone can't record at {SR} Hz: {e}")
    print(f"Mic: {sd.query_devices(kind='input')['name']}\n")

    for label, count, instructions in SESSIONS:
        folder = os.path.join(HERE, "my_voice" + SUFFIX, label)
        os.makedirs(folder, exist_ok=True)
        print("=" * 70)
        print(f"{label.upper()} SAMPLES ({count})\n{instructions}")
        print("Press Enter to start each take (or type q + Enter to skip this section).")
        print("=" * 70)
        i = 0
        while i < count:
            if input(f"\n[{label} {i + 1}/{count}] ready? ").strip().lower() == "q":
                break
            beep()
            audio = sd.rec(int(SR * SECONDS), samplerate=SR, channels=1, dtype="int16")
            sd.wait()
            audio = audio.flatten()
            peak = int(np.max(np.abs(audio)))
            if label == "positive" and peak < 800:
                print(f"   too quiet (peak {peak}) - please try again a bit louder/closer")
                continue
            path = os.path.join(folder, f"{next_index(folder):03d}.wav")
            save(path, audio)
            print(f"   saved {os.path.relpath(path, HERE)}  (peak {peak})")
            i += 1
    print("\nAll done - thank you! You can close this window.")

if __name__ == "__main__":
    main()
