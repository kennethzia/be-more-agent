"""Photo extras for Claudette's gallery: thumbnails, and a copy of each photo with Claudette's
face "photobombing" it - a little robot-screen sticker peeking in from a bottom corner.

    make_thumb("photos/x.jpg", "photos/thumbs/x.jpg")
    add_claudette("photos/x.jpg", "photos/fun/x.jpg")
"""
import glob
import math
import os
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FACE_GREEN = (188, 255, 200)
# happy faces only (no thinking / error faces in a photo)
FACE_FILES = ["listening/listen 02.png", "speaking/speaking 03.png", "speaking/speaking 02.png",
              "capturing/capturing 01.png", "music/music 01.png", "listening/listen 01.png"]
CAPTIONS = ["Cheese!", "Hi!", "Me too!", "Say cheese!", "Photo bomb!", "Hee hee!", "Smile!", "Wheee!"]


def make_thumb(src, dst, size=(360, 240)):
    img = Image.open(src)
    img.draft("RGB", (size[0] * 2, size[1] * 2))       # fast JPEG decode at a smaller size
    img = img.convert("RGB")
    img.thumbnail(size, Image.LANCZOS)
    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
    img.save(dst, quality=82)
    return dst


def _face_sticker(faces_dir, width, rng):
    """Claudette's screen face as a sticker: rounded green screen, dark bezel, white sticker edge."""
    files = [os.path.join(faces_dir, f) for f in FACE_FILES if os.path.exists(os.path.join(faces_dir, f))]
    if not files:
        files = glob.glob(os.path.join(faces_dir, "*", "*.png"))
    face = Image.open(rng.choice(files)).convert("RGB")
    # the features sit in the middle of an 800x480 face: crop most of the empty green away
    w, h = face.size
    face = face.crop((int(w * 0.12), int(h * 0.05), int(w * 0.88), int(h * 0.85)))
    fw = int(width * 0.84)
    fh = int(fw * face.height / face.width)
    face = face.resize((fw, fh), Image.LANCZOS)

    border, bezel = max(4, width // 28), max(5, width // 22)
    sw, sh = fw + 2 * (border + bezel), fh + 2 * (border + bezel)
    r_out = max(10, sw // 7)
    sticker = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    d = ImageDraw.Draw(sticker)
    d.rounded_rectangle((0, 0, sw - 1, sh - 1), r_out, fill=(255, 255, 255, 255))                # sticker edge
    d.rounded_rectangle((border, border, sw - border - 1, sh - border - 1), r_out - border,
                        fill=(40, 48, 66, 255))                                                     # bezel
    mask = Image.new("L", (fw, fh), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, fw - 1, fh - 1), max(6, r_out - border - bezel), fill=255)
    sticker.paste(face, (border + bezel, border + bezel), mask)
    # a little antenna on top, so she looks like a robot and not just a green box
    ant = Image.new("RGBA", (sw, sh + sw // 6), (0, 0, 0, 0))
    da = ImageDraw.Draw(ant)
    cx, top = sw // 2, sw // 6
    da.line((cx, top, cx, 6 + sw // 40), fill=(255, 255, 255, 255), width=max(6, sw // 22))
    da.line((cx, top, cx, 6 + sw // 40), fill=(40, 48, 66, 255), width=max(3, sw // 45))
    rb = max(7, sw // 18)
    da.ellipse((cx - rb, 2, cx + rb, 2 + 2 * rb), fill=(255, 201, 60, 255), outline=(255, 255, 255, 255),
               width=max(2, rb // 3))
    ant.alpha_composite(sticker, (0, top))
    return ant


def _bubble(text, height, rng, tail_right=False):
    """A white speech bubble with a short caption; the tail points down-left (or down-right)."""
    font = None
    for name in ("DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Bold.ttf", "LiberationSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(name, height)
            break
        except Exception:
            pass
    font = font or ImageFont.load_default()
    pad = height // 2
    box = ImageDraw.Draw(Image.new("RGB", (1, 1))).textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    bw, bh = tw + 2 * pad, th + 2 * pad
    tail = height
    b = Image.new("RGBA", (bw + 6, bh + tail + 6), (0, 0, 0, 0))
    d = ImageDraw.Draw(b)
    d.rounded_rectangle((3, 3, bw + 2, bh + 2), bh // 2, fill=(255, 255, 255, 255), outline=(40, 48, 66, 255),
                        width=max(2, height // 10))
    tx = bw // 4
    d.polygon([(tx, bh), (tx + tail, bh), (tx - tail // 2, bh + tail)], fill=(255, 255, 255, 255),
              outline=(40, 48, 66, 255))
    d.line((tx + 2, bh, tx + tail - 2, bh), fill=(255, 255, 255, 255), width=max(3, height // 8))
    if tail_right:                                    # mirror the bubble, then put the words back
        b = b.transpose(Image.FLIP_LEFT_RIGHT)
        d = ImageDraw.Draw(b)
    d.text((3 + pad - box[0], 3 + pad - box[1]), text, font=font, fill=(40, 48, 66, 255))
    return b


def add_claudette(src, dst, faces_dir="faces", seed=None):
    """Saves a copy of the photo with Claudette peeking in from a bottom corner."""
    rng = random.Random(seed if seed is not None else os.path.basename(src))
    photo = Image.open(src).convert("RGBA")
    W, H = photo.size
    width = int(min(W, H * 1.6) * rng.uniform(0.26, 0.32))
    sticker = _face_sticker(faces_dir, width, rng)
    angle = rng.uniform(8, 16)
    left = rng.random() < 0.5
    sticker = sticker.rotate(-angle if left else angle, resample=Image.BICUBIC, expand=True)

    # peek in: part of her is off the bottom edge (and a bit off the side)
    x = int(-sticker.width * 0.12) if left else int(W - sticker.width * 0.88)
    y = int(H - sticker.height * 0.80)

    shadow = Image.new("RGBA", sticker.size, (0, 0, 0, 0))
    shadow.putalpha(sticker.getchannel("A").point(lambda a: int(a * 0.45)))
    shadow = shadow.filter(ImageFilter.GaussianBlur(max(3, width // 40)))
    layer = Image.new("RGBA", photo.size, (0, 0, 0, 0))
    off = max(4, width // 45)
    _paste(layer, shadow, x + off, y + off)
    _paste(layer, sticker, x, y)

    if rng.random() < 0.6:                       # sometimes she says something
        bub = _bubble(rng.choice(CAPTIONS), max(16, width // 9), rng, tail_right=not left)
        # just above her, on the side facing into the photo, the tail pointing at her
        bx = x + int(sticker.width * 0.75) if left else x + int(sticker.width * 0.25) - bub.width
        by = y + int(sticker.height * 0.12) - bub.height
        bx = min(max(4, bx), W - bub.width - 4)
        _paste(layer, bub, bx, max(4, by))

    out = Image.alpha_composite(photo, layer).convert("RGB")
    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
    out.save(dst, quality=88)
    return dst


def _paste(layer, img, x, y):
    """alpha_composite that allows the image to hang off the edges."""
    W, H = layer.size
    cx0, cy0 = max(0, -x), max(0, -y)
    cx1, cy1 = min(img.width, W - x), min(img.height, H - y)
    if cx1 <= cx0 or cy1 <= cy0:
        return
    layer.alpha_composite(img.crop((cx0, cy0, cx1, cy1)), (x + cx0, y + cy0))
