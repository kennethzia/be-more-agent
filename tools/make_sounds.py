"""Re-records Claudette's short sound clips (start-up greetings, "got it", "let me think"...)
in her own Piper voice, so they match how she talks and don't crackle.

    python tools/make_sounds.py                 # uses voice_model from config.json
    python tools/make_sounds.py --voice voices/en_GB-cori-medium.onnx

Each clip is trimmed (no long silence at the start/end), faded in/out (no clicks) and set to a
comfortable level (peak 70%, so it never distorts). Old clips are kept in sounds/_old/.
"""
import argparse, json, os, shutil, subprocess, sys, tempfile, wave
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CLIPS = {
    "greeting_sounds": {
        "hello_ready": "Hello! I'm ready to play.",
        "online":      "Claudette is online!",
        "systems_go":  "All systems go!",
        "lets_play":   "Hi there! Who wants to play a game?",
        "ai_friend":   "Hi, I'm Claudette, your A-I friend! What do you want to do now? "
                       "If nothing, just wake me up when you're ready, by saying: Hi Claudette!",
    },
    "ack_sounds": {
        "got_it": "Got it!",
        "okay":   "Okay!",
        "on_it":  "On it!",
    },
    "thinking_sounds": {
        "checking_banks": "Checking my memory banks.",
        "computing":      "Computing.",
        "let_me_think":   "Let me think about that.",
        "one_second":     "One second.",
        "processing":     "Processing.",
    },
}
REMOVED = ["greeting_sounds/videogames.wav"]   # old clips that no longer fit


def synth(text, model):
    """-> (float32 samples, sample_rate). Uses the piper-tts Python package, else the piper binary."""
    rate = json.load(open(model + ".json", encoding="utf-8"))["audio"]["sample_rate"]
    try:
        from piper import PiperVoice
        voice = PiperVoice.load(model)
        parts = []
        if hasattr(voice, "synthesize"):
            for chunk in voice.synthesize(text):              # piper-tts >= 1.3
                parts.append(chunk.audio_float_array)
            return np.concatenate(parts).astype(np.float32), rate
    except ImportError:
        pass
    exe = None
    for cand in ("piper/piper.exe", "piper-linux/piper", "piper/piper"):
        if os.path.exists(os.path.join(ROOT, cand)):
            exe = os.path.join(ROOT, cand)
            break
    exe = exe or shutil.which("piper")
    if not exe:
        sys.exit("No Piper found (pip install piper-tts, or put the piper binary in piper/).")
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "x.wav")
        subprocess.run([exe, "--model", model, "--output_file", out], input=text.encode(),
                       capture_output=True, check=True)
        with wave.open(out) as w:
            rate = w.getframerate()
            x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    return x, rate


def tidy(x, sr):
    frame = int(sr * 0.01)
    n = len(x) // frame
    rms = np.sqrt((x[:n * frame].reshape(n, frame) ** 2).mean(1))
    loud = np.where(rms > rms.max() * 0.03)[0]
    if len(loud):
        start = max(0, (loud[0] - 5) * frame)            # keep 50 ms before speech
        end = min(len(x), (loud[-1] + 12) * frame)       # and 120 ms after
        x = x[start:end]
    x = x - x.mean()
    x = x * (0.7 / (np.abs(x).max() or 1))              # peak 70%: loud enough, never distorts
    f = int(sr * 0.012)
    x[:f] *= np.linspace(0, 1, f)
    x[-f:] *= np.linspace(1, 0, f)
    return x


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", help="Piper .onnx voice (default: voice_model in config.json)")
    a = ap.parse_args()
    model = a.voice
    if not model:
        cfg = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
        model = cfg.get("voice_model") or "piper/en_GB-semaine-medium.onnx"
    model = model if os.path.isabs(model) else os.path.join(ROOT, model)
    if not os.path.exists(model) or not os.path.exists(model + ".json"):
        sys.exit(f"Voice not found: {model} (download it with tools/get_voice.sh or tools/get_voice.ps1)")
    print(f"Voice: {os.path.relpath(model, ROOT)}")

    sounds = os.path.join(ROOT, "sounds")
    backup = os.path.join(sounds, "_old")
    for folder, clips in CLIPS.items():
        os.makedirs(os.path.join(sounds, folder), exist_ok=True)
        for name, text in clips.items():
            dest = os.path.join(sounds, folder, name + ".wav")
            if os.path.exists(dest) and not os.path.exists(os.path.join(backup, folder, name + ".wav")):
                os.makedirs(os.path.join(backup, folder), exist_ok=True)
                shutil.copy2(dest, os.path.join(backup, folder, name + ".wav"))
            x, sr = synth(text, model)
            x = tidy(x, sr)
            with wave.open(dest, "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
                w.writeframes((x * 32767).astype(np.int16).tobytes())
            print(f"  {folder}/{name}.wav  {len(x) / sr:.1f}s  \"{text}\"")
    for rel in REMOVED:
        p = os.path.join(sounds, rel)
        if os.path.exists(p):
            os.makedirs(os.path.dirname(os.path.join(backup, rel)), exist_ok=True)
            shutil.move(p, os.path.join(backup, rel))
            print(f"  moved {rel} to sounds/_old/")
    print("Done. The old clips are in sounds/_old/ if you want them back.")


if __name__ == "__main__":
    main()
