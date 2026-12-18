"""Renders what the smooth face animation will look like, without starting the robot.

    python tools/preview_faces.py            -> faces_preview/<state>.gif (6 seconds each)

Speaking is driven by a fake voice so you can see the mouth follow loudness.
"""
import math, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
from PIL import Image
from face_animator import FaceAnimator, FPS_MS

STATES = ["idle", "listening", "thinking", "speaking", "error", "capturing", "warmup", "music"]
SIZE = (800, 480)
keys = {}
for s in STATES:
    folder = os.path.join("faces", s)
    if os.path.isdir(folder):
        keys[s] = [Image.open(os.path.join(folder, f)).convert("RGB").resize(SIZE)
                   for f in sorted(os.listdir(folder)) if f.lower().endswith(".png")]
ov_path = os.path.join("faces", "overlays", "headphones.png")
overlay = Image.open(ov_path).convert("RGBA").resize(SIZE) if os.path.exists(ov_path) else None
anim = FaceAnimator(keys, overlay=overlay)
os.makedirs("faces_preview", exist_ok=True)
for s in list(anim.clips) + (["music"] if anim.music else []):
    frames, t = [], 0
    while t < 6000:
        # fake speech: syllables ~5/s with pauses between "words"
        vol = 0 if (t % 1400) > 1100 else 16000 * abs(math.sin(t / 1000 * 2 * math.pi * 2.6))
        frames.append(anim.render(anim.frame_key(s, t, vol)).resize((400, 240), Image.LANCZOS))
        t += FPS_MS
    frames[0].save(os.path.join("faces_preview", f"{s}.gif"), save_all=True, append_images=frames[1:],
                   duration=FPS_MS, loop=0, optimize=True)
    print(f"faces_preview/{s}.gif")
