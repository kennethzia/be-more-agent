"""Smooth face animation for Be More Agent.

Builds extra in-between frames from the keyframes in faces/<state>/*.png when the robot starts,
so the face moves instead of snapping between a few pictures:

  * speaking  - the mouth follows how loud the voice actually is, stepping through a
                closed -> half -> wide ladder (your speaking frames, sorted by how open the mouth
                is) with generated in-betweens, instead of jumping to a random frame every 50 ms.
  * thinking / listening / music - keyframes play in order with generated in-betweens:
                parts that just move (e.g. pupils looking left/right) glide; parts that change
                shape cross-fade.
  * blinking  - states whose eyes are open blink every few seconds (eyes are found automatically).
  * idle      - a slow, gentle "breathing" bob.
  * warmup    - the dots after "Loading" appear one by one.

Works for any custom faces, as long as they are drawn on a flat background colour (like the
default mint). Pure Pillow - no numpy needed. Preview the result without the robot:
    python tools/preview_faces.py      ->  faces_preview/<state>.gif
"""
import math
import random
from collections import deque

from PIL import Image, ImageChops, ImageFilter

FPS_MS = 40                      # 25 fps while something is moving
TWEENS = 4                       # generated frames between two keyframes
BG_TOL = 40                      # colour distance that counts as "not background"
BLINK_SCALES = [1.0, 0.55, 0.22, 0.06]
BLINK_SEQ = [1, 2, 3, 3, 2, 1, 0]
BLINK_STATES = {"listening", "thinking", "speaking", "music"}   # idle eyes are closed arcs
HOLD_MS = {                      # how long each keyframe rests (min, max)
    "idle": (4000, 8000), "listening": (1400, 2600), "thinking": (450, 800),
    "music": (0, 0), "error": (10 ** 9, 10 ** 9), "capturing": (10 ** 9, 10 ** 9),
}


# ---------------------------------------------------------------- image helpers
def bg_color(img):
    small = img.convert("RGB").resize((80, 48), Image.NEAREST)
    return max(small.getcolors(80 * 48), key=lambda c: c[0])[1]


def nonbg_mask(img, bg):
    diff = ImageChops.difference(img, Image.new("RGB", img.size, bg))
    r, g, b = diff.split()
    return ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v > BG_TOL else 0)


def components(mask, scale=4):
    """Connected blobs of a 0/255 mask -> list of (x0, y0, x1, y1) boxes in full-size coords.
    Labelled at 1/scale size (blobs closer than ~scale px merge), then refined at full size."""
    w, h = mask.size
    sw, sh = max(1, w // scale), max(1, h // scale)
    small = mask.resize((sw, sh), Image.BOX)
    px = small.load()
    seen = bytearray(sw * sh)
    boxes = []
    for y in range(sh):
        for x in range(sw):
            if px[x, y] == 0 or seen[y * sw + x]:
                continue
            q = deque([(x, y)]); seen[y * sw + x] = 1
            x0 = x1 = x; y0 = y1 = y
            while q:
                cx, cy = q.popleft()
                x0, x1, y0, y1 = min(x0, cx), max(x1, cx), min(y0, cy), max(y1, cy)
                for nx in (cx - 1, cx, cx + 1):
                    for ny in (cy - 1, cy, cy + 1):
                        if 0 <= nx < sw and 0 <= ny < sh and not seen[ny * sw + nx] and px[nx, ny]:
                            seen[ny * sw + nx] = 1; q.append((nx, ny))
            box = (max(0, x0 * scale - scale), max(0, y0 * scale - scale),
                   min(w, (x1 + 2) * scale), min(h, (y1 + 2) * scale))
            bb = mask.crop(box).getbbox()
            if bb:
                boxes.append((box[0] + bb[0], box[1] + bb[1], box[0] + bb[2], box[1] + bb[3]))
    return boxes


def _inter(a, b):
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _grow(box, n, size):
    return (max(0, box[0] - n), max(0, box[1] - n), min(size[0], box[2] + n), min(size[1], box[3] + n))


def _ink_count(mask, box):
    return mask.crop(box).histogram()[255]


# ---------------------------------------------------------------- frame generation
class Keyframe:
    def __init__(self, img, bg, cheeks=False):
        self.img = img.convert("RGB")
        self.mask = nonbg_mask(self.img, bg)
        self.comps = components(self.mask)
        self._eyes = None
        if cheeks:
            self.eyes()                       # find the eyes on the plain face first
            self.img = add_cheeks(self.img)   # (cheeks would look like a second pair of eyes)

    def eyes(self):
        """Two filled blobs side by side in the upper half = open eyes (else no blink)."""
        if self._eyes is None:
            w, h = self.img.size
            cands = []
            for b in self.comps:
                bw, bh = b[2] - b[0], b[3] - b[1]
                cy = (b[1] + b[3]) / 2
                if cy < 0.58 * h and bh >= 0.05 * h and bw >= 0.03 * w and bw < 0.4 * w:
                    fill = _ink_count(self.mask, b) / float(bw * bh)
                    if fill > 0.42:
                        cands.append(b)
            pair = []
            for i, a in enumerate(cands):
                for b in cands[i + 1:]:
                    same_row = abs((a[1] + a[3]) - (b[1] + b[3])) / 2 < 0.06 * h
                    apart = abs((a[0] + a[2]) - (b[0] + b[2])) / 2 > 0.15 * w
                    if same_row and apart:
                        pair.append((a, b))
            self._eyes = list(max(pair, key=lambda p: (p[0][3] - p[0][1]) * (p[0][2] - p[0][0]))) if pair else []
        return self._eyes


def blink(kf, bg, scale):
    """Squash each eye vertically around its centre (scale 1 = open)."""
    out = kf.img.copy()
    if scale >= 0.999:
        return out
    for b in kf.eyes():
        crop, cmask = kf.img.crop(b), kf.mask.crop(b)
        out.paste(bg, b, cmask.filter(ImageFilter.MaxFilter(5)))
        bw, bh = b[2] - b[0], b[3] - b[1]
        nh = max(4, int(round(bh * scale)))
        top = b[1] + (bh - nh) // 2
        out.paste(crop.resize((bw, nh), Image.LANCZOS), (b[0], top), cmask.resize((bw, nh), Image.LANCZOS))
    return out


def tween(A, B, t, bg):
    """In-between of keyframes A and B at t (0..1). Blobs that simply moved glide; everything
    else cross-fades."""
    out = Image.blend(A.img, B.img, t)
    size = A.img.size
    diff = ImageChops.difference(A.img, B.img)
    r, g, b = diff.split()
    dmask = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v > BG_TOL else 0)
    for g_box in components(dmask, scale=8):
        ga = [c for c in A.comps if _inter(c, g_box)]
        gb = [c for c in B.comps if _inter(c, g_box)]
        if not ga or not gb:
            continue
        ba, bb = _union(ga), _union(gb)
        wa, ha, wb, hb = ba[2] - ba[0], ba[3] - ba[1], bb[2] - bb[0], bb[3] - bb[1]
        if abs(wa - wb) > max(3, 0.06 * wa) or abs(ha - hb) > max(3, 0.06 * ha):
            continue
        dx, dy = bb[0] - ba[0], bb[1] - ba[1]
        if abs(dx) + abs(dy) < 3:
            continue
        # same shape after shifting?
        sa = A.mask.crop(ba)
        sb = B.mask.crop((bb[0], bb[1], bb[0] + wa, bb[1] + ha))
        mism = ImageChops.difference(sa, sb).histogram()[255]
        if mism > 0.2 * max(1, sa.histogram()[255]):
            continue
        # glide: clear both positions, then draw A's blob part-way along the move
        region = _grow(_union([ba, bb]), 3, size)
        clear = Image.new("L", size, 0)
        clear.paste(A.mask.crop(ba), ba[:2]); clear.paste(B.mask.crop(bb), bb[:2])
        clear = clear.filter(ImageFilter.MaxFilter(5))
        out.paste(bg, region, clear.crop(region))
        ox, oy = ba[0] + int(round(dx * t)), ba[1] + int(round(dy * t))
        out.paste(A.img.crop(ba), (ox, oy), A.mask.crop(ba).filter(ImageFilter.MaxFilter(3)))
    return out


def shift(img, dy, bg):
    if dy == 0:
        return img
    out = Image.new("RGB", img.size, bg)
    out.paste(img, (0, dy))
    return out


# ---------------------------------------------------------------- fun extras
CHEEK_STATES = {"idle", "listening", "speaking", "thinking", "music"}
CHEEK_RGB = (255, 120, 150)
_cheek_layer = {}


def add_cheeks(img):
    """Soft rosy cheeks just below and outside the eyes (positions from the 800x480 faces)."""
    w, h = img.size
    if img.size not in _cheek_layer:
        from PIL import ImageDraw
        a = Image.new("L", (w, h), 0)
        d = ImageDraw.Draw(a)
        for cx in (163, 637):
            x, y, rx, ry = cx * w / 800.0, 262 * h / 480.0, 38 * w / 800.0, 21 * h / 480.0
            d.ellipse([x - rx, y - ry, x + rx, y + ry], fill=175)
        _cheek_layer[img.size] = a.filter(ImageFilter.GaussianBlur(max(2, w // 160)))
    return Image.composite(Image.new("RGB", img.size, CHEEK_RGB), img, _cheek_layer[img.size])


class Extras:
    """Little animated things drawn on top of a face frame:
         waves    - sound waves beside the face while listening (loops)
         bubbles  - thought bubbles floating up while thinking (loops)
         sparkle  - twinkling stars around the face (a one-off 'trick')
         hearts   - hearts floating up (trick)
         giggle   - a bouncy giggle with a few sparkles (trick)
         wink     - one eye blinks (trick; drawn by FaceAnimator)
    """
    LOOPS = {"waves": 1200, "bubbles": 2400}
    TRICKS = {"sparkle": 1600, "hearts": 2400, "giggle": 1300, "wink": 520}
    SS = 3

    def __init__(self, size):
        self.size = size
        self.sx, self.sy = size[0] / 800.0, size[1] / 480.0
        self.star = self._star(int(46 * self.sx))
        self.small_star = self._star(int(30 * self.sx))
        self.heart = self._heart(int(60 * self.sx))
        self.bubble = [self._bubble(int(r * self.sx)) for r in (12, 18, 26)]
        self.waves = [self._wave(i) for i in range(3)]
        rnd = random.Random(7)
        # sparkle spots around the face (800x480 coordinates), clear of the eyes and mouth
        self.spots = [(90, 90), (700, 80), (320, 60), (480, 410), (110, 400), (690, 390), (560, 50), (250, 420)]
        self.star_phase = [rnd.random() * 0.4 for _ in self.spots]

    def frames(self, name):
        return max(1, int(round((self.LOOPS.get(name) or self.TRICKS.get(name, 1000)) / float(FPS_MS))))

    # ---- sprites (drawn big and shrunk, for smooth edges)
    def _canvas(self, w, h):
        from PIL import ImageDraw
        img = Image.new("RGBA", (w * self.SS, h * self.SS), (0, 0, 0, 0))
        return img, ImageDraw.Draw(img)

    def _done(self, img, w, h):
        return img.resize((max(1, w), max(1, h)), Image.LANCZOS)

    def _star(self, s):
        img, d = self._canvas(s, s)
        S, c = s * self.SS, s * self.SS / 2.0
        pts = []
        for k in range(8):
            ang = math.pi / 4 * k - math.pi / 2
            r = c * (1.0 if k % 2 == 0 else 0.28)
            pts.append((c + r * math.cos(ang), c + r * math.sin(ang)))
        d.polygon(pts, fill=(255, 205, 40, 255))
        d.ellipse([c - S * 0.09, c - S * 0.09, c + S * 0.09, c + S * 0.09], fill=(255, 255, 255, 255))
        return self._done(img, s, s)

    def _heart(self, s):
        img, d = self._canvas(s, s)
        S = s * self.SS
        r = S * 0.27
        col = (255, 92, 138, 255)
        d.ellipse([S * 0.5 - 2 * r, S * 0.18, S * 0.5, S * 0.18 + 2 * r], fill=col)
        d.ellipse([S * 0.5, S * 0.18, S * 0.5 + 2 * r, S * 0.18 + 2 * r], fill=col)
        d.polygon([(S * 0.5 - 2 * r + S * 0.012, S * 0.18 + r * 1.25), (S * 0.5 + 2 * r - S * 0.012, S * 0.18 + r * 1.25),
                   (S * 0.5, S * 0.93)], fill=col)
        d.ellipse([S * 0.5 - r * 1.45, S * 0.18 + r * 0.45, S * 0.5 - r * 0.95, S * 0.18 + r * 0.95],
                  fill=(255, 255, 255, 200))                      # a little shine
        return self._done(img, s, s)

    def _bubble(self, r):
        s = 2 * r + 4
        img, d = self._canvas(s, s)
        k = self.SS
        d.ellipse([2 * k, 2 * k, (s - 2) * k, (s - 2) * k], fill=(255, 255, 255, 235), outline=(0, 0, 0, 255),
                  width=max(2, int(3 * self.sx)) * k)
        return self._done(img, s, s)

    def _wave(self, i):
        """Three arcs ')))' - i = how many are lit (0..2 bright, others faint) - for the right side."""
        w, h = int(70 * self.sx), int(120 * self.sy)
        img, d = self._canvas(w, h)
        k = self.SS
        for j in range(3):
            r = (22 + 20 * j) * self.sx * k
            cx, cy = 0, h * k / 2.0
            alpha = 255 if j == i else 70
            d.arc([cx - r, cy - r * 1.3, cx + r, cy + r * 1.3], start=-50, end=50, fill=(20, 60, 40, alpha),
                  width=max(2, int(6 * self.sx)) * k)
        return self._done(img, w, h)

    # ---- drawing
    def _put(self, img, sprite, x, y, alpha=1.0):
        if alpha <= 0.02:
            return
        if alpha < 0.98:
            sprite = sprite.copy()
            sprite.putalpha(sprite.getchannel("A").point(lambda v, a=alpha: int(v * a)))
        img.paste(sprite, (int(x), int(y)), sprite)

    def draw(self, img, deco, dy=0):
        """deco = ((name, frame index), ...). Draws onto img (which must be a private copy)."""
        sx, sy = self.sx, self.sy
        for name, i in deco:
            t = i / float(self.frames(name))
            if name == "waves":                       # i = which arc is lit
                spr = self.waves[i % 3]
                self._put(img, spr, 690 * sx, 190 * sy + dy - spr.size[1] / 2)
                left = spr.transpose(Image.FLIP_LEFT_RIGHT)
                self._put(img, left, 110 * sx - left.size[0], 190 * sy + dy - left.size[1] / 2)
            elif name == "bubbles":
                for j, b in enumerate(self.bubble):            # small -> big, rising to the upper right
                    life = (t + j * 0.33) % 1.0
                    a = min(1.0, life / 0.2, (1.0 - life) / 0.25)
                    x = (560 + 70 * j + 10 * math.sin(life * 6.28)) * sx - b.size[0] / 2
                    y = (165 - 45 * j - 30 * life) * sy + dy - b.size[1] / 2
                    self._put(img, b, x, y, a)
            elif name in ("sparkle", "giggle"):
                spots = self.spots if name == "sparkle" else self.spots[:4]
                for (px, py), ph in zip(spots, self.star_phase):
                    life = (t - ph) / 0.6
                    if not 0 <= life <= 1:
                        continue
                    k = math.sin(math.pi * life)                  # grow then shrink
                    star = self.star if name == "sparkle" else self.small_star
                    s = max(2, int(star.size[0] * (0.3 + 0.7 * k)))
                    spr = star.resize((s, s), Image.BILINEAR)
                    self._put(img, spr, px * sx - s / 2, py * sy + dy - s / 2, min(1.0, 1.6 * k))
            elif name == "hearts":
                for j, (x0, off) in enumerate(((120, 0.0), (680, 0.18), (400, 0.36))):
                    life = (t - off) / 0.64
                    if not 0 <= life <= 1:
                        continue
                    a = min(1.0, life / 0.15, (1.0 - life) / 0.3)
                    x = (x0 + 14 * math.sin(life * 9)) * sx - self.heart.size[0] / 2
                    y = (430 - 330 * life) * sy - self.heart.size[1] / 2
                    if j == 2:
                        y = (110 - 90 * life) * sy - self.heart.size[1] / 2      # the middle one: above the face
                    self._put(img, self.heart, x, y, a)
        return img

    def giggle_dy(self, i):
        t = i / float(self.frames("giggle"))
        return -int(round(16 * self.sy * abs(math.sin(t * 3 * math.pi)) * (1 - t * 0.5)))


# ---------------------------------------------------------------- per-state clips
class StateClip:
    """Pose list for one state: keyframes with generated in-betweens."""
    def __init__(self, name, keyframes, bg):
        self.name, self.bg = name, bg
        self.keys = keyframes
        self.poses = []          # list of (kind, data): ("key", i) or ("tween", (i, j, t)) or ("dots", n)
        self.key_pos = []
        self.dots = []
        self._cache = {}
        if name == "speaking" and len(keyframes) > 1:
            # sort by mouth openness: ink in the lower part of the face
            h = keyframes[0].img.size[1]
            low = (0, int(0.52 * h), keyframes[0].img.size[0], h)
            self.keys = sorted(keyframes, key=lambda k: _ink_count(k.mask, low))
            self._ladder()
        elif name == "warmup" and len(keyframes) == 1:
            self._find_dots()
        else:
            self._cycle()

    def _ladder(self):
        for i in range(len(self.keys)):
            self.key_pos.append(len(self.poses)); self.poses.append(("key", i))
            if i + 1 < len(self.keys):
                for s in range(1, 3):
                    self.poses.append(("tween", (i, i + 1, s / 3.0)))

    def _cycle(self):
        n = len(self.keys)
        for i in range(n):
            self.key_pos.append(len(self.poses)); self.poses.append(("key", i))
            if n > 1:
                j = (i + 1) % n
                for s in range(1, TWEENS + 1):
                    self.poses.append(("tween", (i, j, s / (TWEENS + 1.0))))

    def _find_dots(self):
        k = self.keys[0]
        w, h = k.img.size
        comps = sorted(k.comps, key=lambda b: b[0])
        tiny = lambda b: (b[2] - b[0]) < 0.05 * w and (b[3] - b[1]) < 0.06 * h
        dots = []
        for b in reversed(comps):
            if tiny(b) and len(dots) < 5:
                dots.insert(0, b)
            else:
                break
        if len(comps) - len(dots) < 2:
            dots = []
        self.dots = dots
        for n in range(len(dots) + 1):
            self.key_pos.append(len(self.poses)); self.poses.append(("dots", n))
        if not dots:
            self.poses, self.key_pos = [("key", 0)], [0]

    def render(self, pose_idx, blink_level=0, dy=0):
        key = (pose_idx, blink_level, dy)
        if key in self._cache:
            return self._cache[key]
        kind, data = self.poses[pose_idx]
        if kind == "key":
            img = blink(self.keys[data], self.bg, BLINK_SCALES[blink_level]) if blink_level else self.keys[data].img
        elif kind == "tween":
            i, j, t = data
            img = tween(self.keys[i], self.keys[j], t, self.bg)
        else:  # dots
            img = self.keys[0].img.copy()
            for b in self.dots[data:]:
                img.paste(self.bg, _grow(b, 2, img.size))
        img = shift(img, dy, self.bg)
        if len(self._cache) > 64:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = img
        return img

    def can_blink(self, pose_idx):
        kind, data = self.poses[pose_idx]
        return kind == "key" and self.name in BLINK_STATES and bool(self.keys[data].eyes())


# ---------------------------------------------------------------- music (radio playing, idle)
class MusicScene:
    """Layered music animation: the headphones stay perfectly still, the face nods on the beat
    underneath them, and notes rise from the ear cups and fade out. Built from layers every
    frame, so nothing is blended between pictures (that was what smeared the headphones)."""
    BEAT_MS = 380                 # one nod
    LOOP_MS = BEAT_MS * 6         # notes take one loop to rise
    SS = 3                        # supersampling for smooth sprites

    def __init__(self, bg, overlay, size, cheeks=False):
        self.bg, self.overlay, self.size = bg, overlay, size
        self.frames = int(round(self.LOOP_MS / float(FPS_MS)))
        self.face = self._face_sprite()
        if cheeks:
            add_cheeks(Image.new("RGB", size, bg))           # (makes the cheek layer for this size)
            pink = Image.new("RGBA", size, CHEEK_RGB + (0,))
            pink.putalpha(_cheek_layer[size])
            self.face = Image.alpha_composite(pink, self.face)
        self.sprites = {False: self._note_sprite(34, False), True: self._note_sprite(30, True)}
        # (start x, start y, rise px, sway px, double note, loop offset) - beside the cups, clear of the eyes
        self.notes = [(112, 420, 290, 6, False, 0.00), (622, 425, 290, 6, True, 0.25),
                      (106, 425, 290, 6, True, 0.50), (636, 420, 290, 6, False, 0.75)]
        self._cache = {}

    def _face_sprite(self):
        from PIL import ImageDraw
        W, H, SS = self.size[0], self.size[1], self.SS
        img = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        sx = W / 800.0; sy = H / 480.0
        q = lambda x, y: (int(x * sx * SS), int(y * sy * SS))
        for cx in (218, 582):                       # happy closed eyes, like the original music face
            d.arc([q(cx - 22, 186), q(cx + 22, 230)], start=200, end=340, fill=(0, 0, 0, 255), width=8 * SS)
        d.arc([q(345, 215), q(455, 300)], start=20, end=160, fill=(0, 0, 0, 255), width=8 * SS)   # smile
        return img.resize((W, H), Image.LANCZOS)

    def _note_sprite(self, size, double):
        from PIL import ImageDraw
        SS = self.SS
        box = int(size * 2.6)
        img = Image.new("RGBA", (box * SS, box * SS), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        s = lambda v: int(round(v * SS))
        r, stem_h = size * 0.32, size * 1.15
        x, y = size * 0.5, box - size * 0.45
        heads = [(x, y)] + ([(x + size * 0.9, y - size * 0.25)] if double else [])
        ink = (0, 0, 0, 255)
        for hx, hy in heads:
            d.ellipse([s(hx - r * 1.25), s(hy - r), s(hx + r * 1.25), s(hy + r)], fill=ink)
            d.line([s(hx + r * 1.1), s(hy), s(hx + r * 1.1), s(hy - stem_h)], fill=ink, width=s(6))
        if double:
            (ax, ay), (bx, by) = heads
            d.polygon([(s(ax + r * 1.1), s(ay - stem_h)), (s(bx + r * 1.1), s(by - stem_h)),
                       (s(bx + r * 1.1), s(by - stem_h + 14)), (s(ax + r * 1.1), s(ay - stem_h + 14))], fill=ink)
        else:
            sx = x + r * 1.1
            d.line([s(sx), s(y - stem_h), s(sx + size * 0.45), s(y - stem_h + size * 0.4)], fill=ink, width=s(7))
        return img.resize((box, box), Image.LANCZOS)

    def phase(self, now_ms):
        return int((now_ms % self.LOOP_MS) // FPS_MS) % self.frames

    def render(self, i):
        if i in self._cache:
            return self._cache[i]
        t = i / float(self.frames)
        beat = (t * self.LOOP_MS / self.BEAT_MS) % 1.0
        dy = int(round(6 * (0.5 - 0.5 * math.cos(2 * math.pi * beat))))   # smooth nod 0..6 px
        img = Image.new("RGBA", self.size, self.bg + (255,))
        img.alpha_composite(self.face, (0, dy))
        for x0, y0, rise, sway, dbl, off in self.notes:
            life = (t + off) % 1.0
            alpha = min(1.0, life / 0.15, (1.0 - life) / 0.35)
            if alpha <= 0:
                continue
            sp = self.sprites[dbl]
            x = int(round(x0 + sway * math.sin(2 * math.pi * life * 2)))
            y = int(round(y0 - rise * life)) - sp.size[1]
            a = sp.getchannel("A").point(lambda v, k=alpha: int(v * k))
            faded = sp.copy(); faded.putalpha(a)
            img.alpha_composite(faded, (max(0, x), max(0, y)))
        if self.overlay is not None:
            img.alpha_composite(self.overlay)              # headphones: never move
        out = img.convert("RGB")
        self._cache[i] = out
        return out


class FaceAnimator:
    """Decides which frame to show each tick. Call frame_key() every FPS_MS, then render(key)."""
    def __init__(self, keyframe_imgs, bob=True, overlay=None, fun=True):
        """fun: rosy cheeks, listening waves, thinking bubbles, winks and the occasional sparkle."""
        first = next((v[0] for v in keyframe_imgs.values() if v), None)
        self.bg = bg_color(first) if first is not None else (0, 0, 0)
        self.bob = bob
        self.fun = bool(fun) and first is not None
        # With a headphones overlay, music is the layered scene; the music/*.png frames are only
        # used by the classic animation.
        self.music = MusicScene(self.bg, overlay.convert("RGBA"), first.size, cheeks=self.fun) \
            if (overlay is not None and first is not None) else None
        self.clips = {s: StateClip(s, [Keyframe(i, self.bg, cheeks=self.fun and s in CHEEK_STATES) for i in imgs],
                                   self.bg)
                      for s, imgs in keyframe_imgs.items() if imgs and not (s == "music" and self.music)}
        self.extras = Extras(first.size) if self.fun else None
        self.trick = None                     # [name, start ms or None (starts on the next tick)]
        self.next_idle_trick = None
        self.state = None
        self._reset(None, 0)

    def play_trick(self, name):
        """A one-off: 'sparkle', 'hearts', 'giggle' or 'wink'. Safe to call from any thread."""
        if self.fun and name in Extras.TRICKS:
            self.trick = [name, None]

    def _decorations(self, state, now_ms, clip_can_wink):
        """-> (deco tuple, extra dy, wink level) for this tick."""
        if not self.fun:
            return (), 0, 0
        deco, extra_dy, wink = [], 0, 0
        if state == "listening":                  # only 3 looks: which arc is lit (so frames get reused)
            deco.append(("waves", int(now_ms // (self.extras.LOOPS["waves"] / 3)) % 3))
        elif state == "thinking":
            deco.append(("bubbles", int(now_ms // FPS_MS) % self.extras.frames("bubbles")))
        if state == "idle" and self.trick is None:
            if self.next_idle_trick is None:
                self.next_idle_trick = now_ms + random.uniform(20000, 45000)
            elif now_ms >= self.next_idle_trick:
                self.trick = [random.choice(["sparkle", "hearts", "giggle", "sparkle"]), now_ms]
                self.next_idle_trick = now_ms + random.uniform(30000, 75000)
        trick = self.trick
        if trick:
            if trick[1] is None:
                trick[1] = now_ms
            i = int((now_ms - trick[1]) // FPS_MS)
            if i >= self.extras.frames(trick[0]) or state in ("warmup", "error"):
                self.trick = None
            elif trick[0] == "wink":
                if clip_can_wink:
                    wink = BLINK_SEQ[min(len(BLINK_SEQ) - 1, i * len(BLINK_SEQ) // self.extras.frames("wink"))]
            else:
                deco.append((trick[0], i))
                if trick[0] == "giggle":
                    extra_dy = self.extras.giggle_dy(i)
        return tuple(deco), extra_dy, wink

    def _reset(self, state, now):
        self.state = state
        self.pose = 0
        self.key_i = 0
        self.until = now + self._hold(state)
        self.queue = []                       # pending pose indices (a glide in progress)
        self.blink_q = []
        self.next_blink = now + random.uniform(1500, 4000)
        self.env, self.peak, self.mouth = 0.0, 0.05, 0

    def _hold(self, state):
        lo, hi = HOLD_MS.get(state, (450, 800))
        return random.uniform(lo, hi)

    def has(self, state):
        return state in self.clips or (state == "music" and self.music is not None)

    def frame_key(self, state, now_ms, volume=0):
        if state == "music" and self.music is not None:
            self.state = state
            deco, _, _ = self._decorations(state, now_ms, False)
            return ("music", self.music.phase(now_ms), 0, 0, False, deco, 0)
        if state not in self.clips:
            return None
        if state != self.state:
            self._reset(state, now_ms)
        clip = self.clips[state]
        dy = 0

        if state == "speaking" and len(clip.key_pos) > 1:
            v = min(1.0, float(volume) / 32768.0)
            self.env = max(v, self.env * 0.78)
            self.peak = max(self.env, self.peak * 0.996, 0.05)
            level = 0.0 if v < 0.012 and self.env < 0.03 else min(1.0, self.env / (self.peak * 0.85))
            target = int(round(level * (len(clip.poses) - 1)))
            step = max(-2, min(2, target - self.mouth))
            self.mouth += step
            self.pose = self.mouth
        elif state == "warmup":
            if now_ms >= self.until:
                self.pose = (self.pose + 1) % len(clip.poses)
                self.until = now_ms + 420
        else:
            if self.queue:
                self.pose = self.queue.pop(0)
                if not self.queue:
                    self.until = now_ms + self._hold(state)
            elif len(clip.key_pos) > 1 and now_ms >= self.until:
                start = clip.key_pos[self.key_i]
                self.key_i = (self.key_i + 1) % len(clip.key_pos)
                end = clip.key_pos[self.key_i] if self.key_i else len(clip.poses)
                self.queue = list(range(start + 1, end)) + [clip.key_pos[self.key_i]]
                self.pose = self.queue.pop(0)
            if state == "idle" and self.bob:
                dy = int(round(3 * math.sin(now_ms / 4000.0 * 2 * math.pi)))

        # blinks (only while resting on a keyframe; any time while speaking - the eyes don't move)
        b = 0
        blink_pose = clip.key_pos[0] if state == "speaking" else self.pose
        if self.blink_q:
            b = self.blink_q.pop(0)
        elif now_ms >= self.next_blink and not self.queue and clip.can_blink(blink_pose):
            self.next_blink = now_ms + random.uniform(2500, 6500)
            if self.fun and self.trick is None and random.random() < 0.12:
                self.trick = ["wink", now_ms]     # now and then a wink instead of a blink
            else:
                self.blink_q = list(BLINK_SEQ)
                b = self.blink_q.pop(0)
                if random.random() < 0.15:        # sometimes a double blink
                    self.blink_q += list(BLINK_SEQ)
        can_wink = clip.can_blink(blink_pose) and not self.queue
        deco, extra_dy, wink = self._decorations(state, now_ms, can_wink)
        dy += extra_dy
        if b:
            wink = 0
        if (b or wink) and state == "speaking":
            return (state, self.pose, b or wink, dy, True, deco, 1 if wink else 0)
        if wink and clip.can_blink(self.pose):
            return (state, self.pose, wink, dy, False, deco, 1)
        return (state, self.pose, b if clip.can_blink(self.pose) else 0, dy, False, deco, 0)

    def render(self, key):
        """key from frame_key(): (state, pose, blink, dy, speaking blink, decorations, wink)."""
        state, pose, b, dy, speak_blink = key[:5]
        deco = key[5] if len(key) > 5 else ()
        wink = key[6] if len(key) > 6 else 0
        if state == "music" and self.music is not None:
            img = self.music.render(pose)
            return self.extras.draw(img.copy(), deco) if deco else img
        clip = self.clips[state]
        own = speak_blink or wink          # base is our own copy (clip.render's images are cached: never draw on them)
        if own:
            # mouth from this pose + eyes from a blinked key (just the right eye for a wink)
            base = clip.render(pose, 0, dy).copy()
            eye_key = clip.key_pos[0] if speak_blink else pose
            eyes_img = clip.render(eye_key, b, dy)
            eyes = clip.keys[clip.poses[eye_key][1]].eyes()
            for e in (eyes[1:] if wink else eyes):
                box = _grow((e[0], e[1] + dy, e[2], e[3] + dy), 4, base.size)
                base.paste(eyes_img.crop(box), box[:2])
        else:
            base = clip.render(pose, b, dy)
        if deco:
            base = self.extras.draw(base if own else base.copy(), deco, dy)
        return base

    def is_moving(self):
        return (bool(self.queue or self.blink_q or self.trick) or self.state in ("speaking", "idle", "warmup")
                or (self.fun and self.state in ("listening", "thinking")))
