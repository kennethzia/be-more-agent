"""Train a custom openWakeWord model ("Hi Claudette") locally on CPU.

Pipeline
  1. Load clips: synthetic (gen_clips.py) + your recordings (record_samples.py)
  2. Augment (noise, babble, reverb, gain, EQ, timing) into 2.0 s windows @16 kHz
  3. Turn windows into openWakeWord embedding features (16 x 96) with its own ONNX front-end
  4. Train a small DNN against: synthetic negatives + ~1M windows of general audio (ACAV100M)
  5. Mine hard negatives, fine-tune, measure recall + false-alarms/hour, export ONNX

Usage:  .\\venv\\Scripts\\python.exe wakeword_training\\train_wakeword.py [--rebuild-features]
Output: wakeword_training/out/hi_claudette.onnx  (+ report printed at the end)
"""
import argparse, glob, os, random, sys, time, wave
import numpy as np
from scipy.signal import resample_poly, fftconvolve, butter, sosfilt

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
OUT = os.path.join(HERE, "out")
NAME = os.environ.get("WAKE_WORD", "hi_claudette")      # e.g. $env:WAKE_WORD = "hey_claudette"
SUFFIX = "" if NAME == "hi_claudette" else "_" + NAME   # clips_<word>/, my_voice_<word>/, cache_<word>/
CACHE = os.path.join(HERE, "cache" + SUFFIX)
SR, WIN = 16000, 32000          # 2.0 s window -> exactly 16 embedding frames
rng = np.random.default_rng(7)
random.seed(7)

# ---------------------------------------------------------------- audio utils
def load_wav(path):
    with wave.open(path) as w:
        sr, n, ch = w.getframerate(), w.getnframes(), w.getnchannels()
        a = np.frombuffer(w.readframes(n), np.int16).astype(np.float32) / 32768
    if ch > 1:
        a = a.reshape(-1, ch).mean(1)
    if sr != SR:
        g = np.gcd(SR, sr); a = resample_poly(a, SR // g, sr // g)
    return trim(a)

def trim(a, thresh=0.01, pad=1600):
    idx = np.where(np.abs(a) > thresh)[0]
    if len(idx) == 0:
        return a
    return a[max(0, idx[0] - pad): idx[-1] + pad]

def colored_noise(n, kind):
    white = rng.standard_normal(n).astype(np.float32)
    if kind == "white":
        return white
    f = np.fft.rfft(white); freqs = np.arange(len(f)) + 1
    f /= np.sqrt(freqs) if kind == "pink" else freqs
    x = np.fft.irfft(f, n).astype(np.float32)
    return x / (np.std(x) + 1e-9)

def synth_rir():
    t60 = rng.uniform(0.15, 0.7); n = int(SR * t60)
    t = np.arange(n) / SR
    rir = rng.standard_normal(n) * np.exp(-6.9 * t / t60)
    rir[0] = 1.0 / rng.uniform(0.3, 1.0)
    return (rir / np.max(np.abs(rir))).astype(np.float32)

def augment(x, babble_pool):
    if rng.random() < 0.5:                                   # room reverb
        x = fftconvolve(x, synth_rir())[: len(x)]
    if rng.random() < 0.5:                                   # mic / speaker colouring
        lo, hi = rng.uniform(60, 300), rng.uniform(3500, 7900)
        x = sosfilt(butter(2, [lo, hi], btype="band", fs=SR, output="sos"), x)
    x = x / (np.max(np.abs(x)) + 1e-9) * rng.uniform(0.05, 0.9)  # level
    return x.astype(np.float32)

def add_background(win, babble_pool, snr_db=None):
    sig_rms = np.sqrt(np.mean(win ** 2)) + 1e-6
    r = rng.random()
    if r < 0.6:
        noise = colored_noise(len(win), rng.choice(["white", "pink", "brown"]))
    elif r < 0.9 and babble_pool:
        noise = np.zeros(len(win), np.float32)
        for _ in range(rng.integers(1, 4)):
            b = random.choice(babble_pool)
            s = rng.integers(0, max(1, len(win) - len(b)))
            seg = b[: len(win) - s]; noise[s: s + len(seg)] += seg
    else:
        return win
    snr = snr_db if snr_db is not None else rng.uniform(3, 30)
    noise *= sig_rms / (np.sqrt(np.mean(noise ** 2)) + 1e-9) / (10 ** (snr / 20))
    return win + noise

def place(clip, end_aligned):
    """Put a clip into a 2 s window. Positives end 0-300 ms before the window end."""
    win = np.zeros(WIN, np.float32)
    clip = clip[-WIN:]
    if end_aligned:
        end = WIN - int(rng.uniform(0, 0.3) * SR)
        start = max(0, end - len(clip))
        seg = clip[len(clip) - (end - start):]
        win[start:end] = seg
    else:
        start = rng.integers(0, max(1, WIN - len(clip) + 1)) if len(clip) < WIN else 0
        win[start: start + len(clip)] = clip[: WIN - start]
    return win

def to_int16(batch):
    return (np.clip(np.stack(batch), -1, 1) * 32767).astype(np.int16)

# ---------------------------------------------------------------- features
def build_features():
    from openwakeword.utils import AudioFeatures
    feat = AudioFeatures(inference_framework="onnx", ncpu=max(1, (os.cpu_count() or 4) // 2))

    def embed(windows):
        out = []
        for i in range(0, len(windows), 512):
            out.append(feat.embed_clips(to_int16(windows[i:i + 512]), batch_size=128).astype(np.float16))
        return np.concatenate(out) if out else np.zeros((0, 16, 96), np.float16)

    files = lambda p: sorted(glob.glob(os.path.join(HERE, p, "*.wav")))
    syn_pos, syn_neg = files(f"clips{SUFFIX}/positive"), files(f"clips{SUFFIX}/negative")
    my_pos, my_neg = files(f"my_voice{SUFFIX}/positive"), files(f"my_voice{SUFFIX}/negative")
    print(f"clips: synthetic +{len(syn_pos)} -{len(syn_neg)} | your voice +{len(my_pos)} -{len(my_neg)}", flush=True)

    t = time.time()
    syn_pos_a = [load_wav(f) for f in syn_pos]
    syn_neg_a = [load_wav(f) for f in syn_neg]
    my_pos_a = [load_wav(f) for f in my_pos]
    my_neg_a = [load_wav(f) for f in my_neg]
    babble = syn_neg_a[:1500]

    # hold out some synthetic speakers + a few of your takes for honest evaluation
    n_hold = max(1, len(syn_pos_a) // 10)
    hold_pos = syn_pos_a[:n_hold]; syn_pos_a = syn_pos_a[n_hold:]
    my_hold = my_pos_a[: len(my_pos_a) // 5] if len(my_pos_a) >= 5 else []
    my_train = my_pos_a[len(my_hold):]

    def make(clips, reps, positive, noisy_p=0.8):
        out = []
        for c in clips:
            for _ in range(reps):
                w = place(augment(c, babble), end_aligned=positive)
                if rng.random() < noisy_p:
                    w = add_background(w, babble)
                out.append(w)
        return out

    pos = make(syn_pos_a, 2, True) + make(my_train, 25, True)
    neg = make(syn_neg_a, 2, False) + make(my_neg_a, 12, False)
    # partial wake word ("Hi Clau...") and pure noise / silence as extra negatives
    for c in random.sample(syn_pos_a, min(800, len(syn_pos_a))):
        cut = c[: int(len(c) * rng.uniform(0.3, 0.6))]
        neg.append(add_background(place(augment(cut, babble), True), babble))
    for _ in range(1000):
        neg.append(add_background(np.zeros(WIN, np.float32) + 1e-4 * rng.standard_normal(WIN), babble, rng.uniform(-10, 10)))
    val_pos_syn = make(hold_pos, 1, True, noisy_p=0.5)
    val_pos_me = make(my_hold, 6, True, noisy_p=0.5)
    print(f"augmented windows: +{len(pos)} -{len(neg)} (built in {time.time()-t:.0f}s); embedding...", flush=True)

    t = time.time()
    np.save(os.path.join(CACHE, "pos.npy"), embed(pos))
    np.save(os.path.join(CACHE, "neg.npy"), embed(neg))
    np.save(os.path.join(CACHE, "val_pos_syn.npy"), embed(val_pos_syn))
    np.save(os.path.join(CACHE, "val_pos_me.npy"), embed(val_pos_me))
    print(f"features done in {time.time()-t:.0f}s", flush=True)

def load_acav():
    """Memory-map the partial ACAV100M feature download (N x 16 x 96, float16)."""
    path = os.path.join(DATA, "acav_part.npy.raw")
    header = 128
    n = (os.path.getsize(path) - header) // (16 * 96 * 2)
    return np.memmap(path, dtype=np.float16, mode="r", offset=header, shape=(n, 16, 96))

# ---------------------------------------------------------------- model
def build_model():
    import torch.nn as nn
    class WakeNet(nn.Module):
        def __init__(self, dim=128):
            super().__init__()
            self.net = nn.Sequential(
                nn.Flatten(), nn.Linear(16 * 96, dim), nn.LayerNorm(dim), nn.ReLU(),
                nn.Linear(dim, dim), nn.LayerNorm(dim), nn.ReLU(),
                nn.Linear(dim, 1), nn.Sigmoid())
        def forward(self, x):
            return self.net(x)
    return WakeNet()

def scores(model, X, bs=8192):
    import torch
    model.eval(); out = []
    with torch.no_grad():
        for i in range(0, len(X), bs):
            out.append(model(torch.from_numpy(np.asarray(X[i:i + bs], np.float32))).numpy().ravel())
    model.train()
    return np.concatenate(out) if out else np.zeros(0)

def false_alarms_per_hour(model, val_frames, thr):
    # slide 16-frame windows over 10.7 h of continuous real-world audio features
    idx = np.arange(16)[None, :] + np.arange(0, len(val_frames) - 16)[:, None]
    s = np.concatenate([scores(model, val_frames[idx[i:i + 50000]]) for i in range(0, len(idx), 50000)])
    hits = np.where(s > thr)[0]
    events = 0 if len(hits) == 0 else 1 + int(np.sum(np.diff(hits) > 12))   # >1 s apart = new event
    hours = len(val_frames) * 0.08 / 3600
    return events / hours, s

def train(model, pos, neg, acav, hard, steps, neg_weight, lr):
    import torch
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-3)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=steps)
    bce = torch.nn.BCELoss(reduction="none")
    for step in range(steps):
        parts = [pos[rng.integers(0, len(pos), 128)], neg[rng.integers(0, len(neg), 96)],
                 acav[np.sort(rng.integers(0, len(acav), 256))]]
        labels = [np.ones(128), np.zeros(96), np.zeros(256)]
        if hard is not None and len(hard):
            parts.append(hard[rng.integers(0, len(hard), 64)]); labels.append(np.zeros(64))
        x = torch.from_numpy(np.concatenate(parts).astype(np.float32))
        y = torch.from_numpy(np.concatenate(labels).astype(np.float32))[:, None]
        if rng.random() < 0.5:                                # small feature-space noise
            x = x + 0.05 * torch.randn_like(x)
        p = model(x).clamp(1e-6, 1 - 1e-6)
        w = torch.where(y > 0.5, torch.ones_like(y), torch.full_like(y, neg_weight))
        loss = (bce(p, y) * w).mean()
        opt.zero_grad(); loss.backward(); opt.step(); sched.step()
        if step % 1000 == 0 or step == steps - 1:
            print(f"  step {step:5d}/{steps}  loss {loss.item():.4f}", flush=True)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild-features", action="store_true")
    ap.add_argument("--steps", type=int, default=12000)
    args = ap.parse_args()
    os.makedirs(OUT, exist_ok=True); os.makedirs(CACHE, exist_ok=True)

    if args.rebuild_features or not os.path.exists(os.path.join(CACHE, "pos.npy")):
        build_features()

    import torch
    torch.manual_seed(7); torch.set_num_threads(os.cpu_count() or 4)
    pos = np.load(os.path.join(CACHE, "pos.npy"))
    neg = np.load(os.path.join(CACHE, "neg.npy"))
    vps = np.load(os.path.join(CACHE, "val_pos_syn.npy"))
    vpm = np.load(os.path.join(CACHE, "val_pos_me.npy"))
    acav = load_acav()
    val = np.load(os.path.join(DATA, "validation_set_features.npy"), mmap_mode="r")
    print(f"train +{len(pos)} -{len(neg)} | ACAV windows {len(acav)} | val {len(val)*0.08/3600:.1f} h", flush=True)

    model = build_model()
    print("Phase 1: base training", flush=True)
    train(model, pos, neg, acav, None, args.steps, neg_weight=1.0, lr=1e-3)

    print("Phase 2: mining hard negatives from ACAV + synthetic negatives", flush=True)
    sample = np.sort(rng.choice(len(acav), size=min(400000, len(acav)), replace=False))
    s = np.concatenate([scores(model, acav[sample[i:i + 50000]]) for i in range(0, len(sample), 50000)])
    hard = np.asarray(acav[sample[np.argsort(s)[-20000:]]])
    sn = scores(model, neg)
    hard = np.concatenate([hard, neg[np.argsort(sn)[-3000:]]])
    print(f"  hard negatives: {len(hard)} (top ACAV score {s.max():.3f})", flush=True)
    train(model, pos, neg, acav, hard, args.steps // 2, neg_weight=3.0, lr=3e-4)

    print("\nEvaluation", flush=True)
    rs, rm = scores(model, vps), scores(model, vpm)
    best = None
    for thr in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
        fa, _ = false_alarms_per_hour(model, val, thr)
        line = (f"  thr {thr:.1f}: recall synthetic {np.mean(rs > thr):6.1%}"
                + (f" | your voice {np.mean(rm > thr):6.1%}" if len(rm) else "")
                + f" | false alarms {fa:5.2f}/hour")
        print(line, flush=True)
        if best is None and fa <= 0.5:
            best = thr
    best = best or 0.9
    print(f"\nSuggested wake_word_threshold: {best}", flush=True)

    path = os.path.join(OUT, f"{NAME}.onnx")
    model.eval()
    torch.onnx.export(model, torch.zeros(1, 16, 96), path, input_names=["x"], output_names=[NAME],
                      opset_version=13, dynamo=False)
    with open(os.path.join(OUT, f"threshold{SUFFIX}.txt"), "w") as f:
        f.write(str(best))
    print(f"Exported {path}", flush=True)

if __name__ == "__main__":
    main()
