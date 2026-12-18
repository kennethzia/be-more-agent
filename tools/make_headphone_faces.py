"""Generates the headphone artwork used while the radio plays.

  faces/overlays/headphones.png  - transparent overlay, composited onto EVERY face state
  faces/music/music 01-04.png    - idle-while-listening-to-music animation (bobbing + notes)

Re-run after changing colours:  .\\venv\\Scripts\\python.exe tools\\make_headphone_faces.py
"""
import os
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W, H, SS = 800, 480, 3                     # supersample for smooth edges
BG = (188, 255, 199)                       # face background (sampled from idle 01.png)
INK = (0, 0, 0)
CUP = (255, 107, 138)                      # coral ear cups
CUP_DARK = (214, 72, 104)
BAND = (60, 60, 70)
OUT = 8                                    # outline width matching the face strokes

def s(v):                                  # scale to supersampled coords
    return int(round(v * SS))

def headphones_layer():
    img = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # headband: big arc over the top of the screen
    box = [s(28), s(-150), s(W - 28), s(470)]
    d.arc(box, start=180, end=360, fill=INK, width=s(34))
    inset = [box[0] + s(OUT), box[1] + s(OUT), box[2] - s(OUT), box[3] - s(OUT)]
    d.arc(inset, start=180, end=360, fill=BAND, width=s(34 - 2 * OUT))
    # ear cups (left / right), partly off the screen edge like they wrap the head
    for x0 in (-46, W - 104):
        x1 = x0 + 150
        d.rounded_rectangle([s(x0), s(120), s(x1), s(350)], radius=s(52), fill=INK)
        d.rounded_rectangle([s(x0 + OUT), s(120 + OUT), s(x1 - OUT), s(350 - OUT)], radius=s(46), fill=CUP)
        # cushion stripe on the inner side
        inner = (x1 - 40, x1 - OUT) if x0 < 0 else (x0 + OUT, x0 + 40)
        d.rounded_rectangle([s(inner[0]), s(150), s(inner[1]), s(320)], radius=s(14), fill=CUP_DARK)
        # little highlight
        hx = x0 + 52 if x0 < 0 else x1 - 66
        d.rounded_rectangle([s(hx), s(150), s(hx + 14), s(210)], radius=s(7), fill=(255, 175, 192))
    return img.resize((W, H), Image.LANCZOS)

def note(d, x, y, size, double=False):
    """Draws a ♪ (or ♫) note with its head at (x, y)."""
    r = size * 0.32
    stem_h = size * 1.15
    heads = [(x, y)] + ([(x + size * 0.9, y - size * 0.25)] if double else [])
    for hx, hy in heads:
        d.ellipse([s(hx - r * 1.25), s(hy - r), s(hx + r * 1.25), s(hy + r)], fill=INK)
        d.line([s(hx + r * 1.1), s(hy), s(hx + r * 1.1), s(hy - stem_h)], fill=INK, width=s(6))
    if double:
        (ax, ay), (bx, by) = heads
        d.polygon([(s(ax + r * 1.1), s(ay - stem_h)), (s(bx + r * 1.1), s(by - stem_h)),
                   (s(bx + r * 1.1), s(by - stem_h + 14)), (s(ax + r * 1.1), s(ay - stem_h + 14))], fill=INK)
    else:
        sx = x + r * 1.1
        d.line([s(sx), s(y - stem_h), s(sx + size * 0.45), s(y - stem_h + size * 0.4)], fill=INK, width=s(7))

def music_frame(bob, notes):
    img = Image.new("RGBA", (W * SS, H * SS), BG + (255,))
    d = ImageDraw.Draw(img)
    # happy closed eyes (∩) - same positions as the original face, bobbing with the beat
    for cx in (218, 582):
        cy = 200 + bob
        d.arc([s(cx - 22), s(cy - 14), s(cx + 22), s(cy + 30)], start=200, end=340, fill=INK, width=s(OUT))
    # content smile
    d.arc([s(345), s(215 + bob), s(455), s(300 + bob)], start=20, end=160, fill=INK, width=s(OUT))
    for (x, y, size, dbl) in notes:
        note(d, x, y, size, dbl)
    img = img.resize((W, H), Image.LANCZOS)
    img.alpha_composite(headphones_layer().transform((W, H), Image.AFFINE, (1, 0, 0, 0, 1, -bob)))
    return img.convert("RGB")

def main():
    os.makedirs(os.path.join(ROOT, "faces", "overlays"), exist_ok=True)
    os.makedirs(os.path.join(ROOT, "faces", "music"), exist_ok=True)
    headphones_layer().save(os.path.join(ROOT, "faces", "overlays", "headphones.png"))
    frames = [
        (0,  [(300, 120, 34, False), (520, 95, 30, True)]),
        (-6, [(305, 100, 34, False), (515, 78, 30, True), (650, 420, 28, False)]),
        (0,  [(310, 80, 34, False), (160, 430, 30, True), (645, 398, 28, False)]),
        (6,  [(170, 408, 30, True), (640, 376, 28, False), (470, 120, 32, False)]),
    ]
    for i, (bob, notes) in enumerate(frames, 1):
        music_frame(bob, notes).save(os.path.join(ROOT, "faces", "music", f"music {i:02d}.png"))
    print("wrote faces/overlays/headphones.png and faces/music/music 01-04.png")

if __name__ == "__main__":
    main()
