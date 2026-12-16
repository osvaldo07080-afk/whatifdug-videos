#!/usr/bin/env python3
"""What If Dug video renderer.

Usage:  python3 render.py script.json out.mp4
Renders a 1080x1920, 30 fps vertical video with a Kokoro voiceover,
word-by-word captions, background music and illustrated scenes.
The script format is documented in generator/README.md.
"""
import json, math, os, random, re, subprocess, sys, tempfile

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS = 1080, 1920, 30
SR = 24000
HERE = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = os.path.join(HERE, "fonts")
MODEL_DIR = os.path.join(HERE, "models")
GROUND = 0.66          # horizon line as a fraction of height
CAPTION_Y = 0.735      # caption centre line
YELLOW = (255, 214, 10)
WHITE = (255, 255, 255)

# ----------------------------------------------------------------- utilities
_fonts = {}


def font(name, size, var=None):
    key = (name, size, var)
    if key not in _fonts:
        f = ImageFont.truetype(os.path.join(FONT_DIR, name), size)
        if var:
            f.set_variation_by_name(var)
        _fonts[key] = f
    return _fonts[key]


def cap_font(size):
    return font("Montserrat.ttf", size, "Black")


def hexc(c, a=None):
    if isinstance(c, (tuple, list)):
        return tuple(c) if a is None else tuple(c[:3]) + (a,)
    c = c.lstrip("#")
    t = tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    return t if a is None else t + (a,)


def lerp(a, b, t):
    return a + (b - a) * t


def ease(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def ease_out_back(t):
    t = max(0.0, min(1.0, t))
    c1 = 1.70158
    c3 = c1 + 1
    return 1 + c3 * (t - 1) ** 3 + c1 * (t - 1) ** 2


def vgrad(c1, c2, h=H, w=W, y0=0.0, y1=1.0):
    a = np.array(hexc(c1), np.float32)
    b = np.array(hexc(c2), np.float32)
    ys = np.clip((np.linspace(0, 1, h) - y0) / max(1e-6, y1 - y0), 0, 1)[:, None]
    col = a + (b - a) * ys
    arr = np.repeat(col[:, None, :], w, axis=1)
    return Image.fromarray(arr.astype(np.uint8).reshape(h, w, 3), "RGB")


def value_noise(w, h, cell, seed, octaves=3):
    rng = np.random.default_rng(seed)
    out = np.zeros((h, w), np.float32)
    amp, tot = 1.0, 0.0
    for o in range(octaves):
        gw, gh = max(2, w // cell + 2), max(2, h // cell + 2)
        g = (rng.random((gh, gw)) * 255).astype(np.uint8)
        im = Image.fromarray(g, "L").resize((w, h), Image.BICUBIC)
        out += np.asarray(im, np.float32) / 255 * amp
        tot += amp
        amp *= 0.5
        cell = max(2, cell // 2)
    return out / tot


def text_size(draw, text, f, stroke=0):
    b = draw.textbbox((0, 0), text, font=f, stroke_width=stroke)
    return b[2] - b[0], b[3] - b[1], b


def rounded(draw, box, r, fill=None, outline=None, width=1):
    draw.rounded_rectangle(box, r, fill=fill, outline=outline, width=width)


def fit_font(draw, text, name, var, size, maxw, stroke=0, minsize=28):
    while size > minsize:
        f = font(name, size, var)
        if text_size(draw, text, f, stroke)[0] <= maxw:
            return f
        size -= 4
    return font(name, minsize, var)


def wrap(draw, text, f, maxw):
    words, lines, cur = text.split(), [], ""
    for w_ in words:
        t = (cur + " " + w_).strip()
        if text_size(draw, t, f)[0] <= maxw or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w_
    if cur:
        lines.append(cur)
    return lines


# ------------------------------------------------------------------ backgrounds
def stars(img, seed, n=260, top=0.0, bottom=1.0):
    rng = random.Random(seed)
    d = ImageDraw.Draw(img)
    for _ in range(n):
        x, y = rng.random() * W, lerp(top, bottom, rng.random()) * H
        r = rng.choice([1, 1, 1, 2, 2, 3])
        a = rng.randint(90, 255)
        d.ellipse((x - r, y - r, x + r, y + r), fill=(a, a, min(255, a + 20)))
    return img


def ground(img, c1, c2, y=GROUND):
    g = vgrad(c1, c2, h=H - int(y * H))
    img.paste(g, (0, int(y * H)))
    return img


def glow_band(img, color, y, height, alpha=150):
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    d.ellipse((-200, y * H - height, W + 200, y * H + height), fill=hexc(color, alpha))
    lay = lay.filter(ImageFilter.GaussianBlur(height * 0.6))
    img.paste(lay, (0, 0), lay)
    return img


def clouds_layer(seed, color=(255, 255, 255), alpha=200, count=5, top=0.08, bottom=0.45):
    rng = random.Random(seed)
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    for _ in range(count):
        cx, cy = rng.random() * W, lerp(top, bottom, rng.random()) * H
        s = rng.uniform(60, 120)
        for k in range(5):
            ox, oy = rng.uniform(-1.6, 1.6) * s, rng.uniform(-0.35, 0.35) * s
            rr = s * rng.uniform(0.6, 1.0)
            d.ellipse((cx + ox - rr, cy + oy - rr * 0.7, cx + ox + rr, cy + oy + rr * 0.7), fill=hexc(color, alpha))
    return lay.filter(ImageFilter.GaussianBlur(3))


def skyline(img, seed, color="#141127", y=GROUND, lit=True):
    rng = random.Random(seed)
    d = ImageDraw.Draw(img)
    x = -20
    while x < W:
        bw = rng.randint(70, 150)
        bh = rng.randint(140, 520)
        top = y * H - bh
        d.rectangle((x, top, x + bw, y * H + 2), fill=hexc(color))
        if lit:
            for wy in range(int(top) + 20, int(y * H) - 20, 34):
                for wx in range(x + 14, x + bw - 18, 28):
                    if rng.random() < 0.35:
                        d.rectangle((wx, wy, wx + 12, wy + 16), fill=(255, 210, 120))
        x += bw + rng.randint(4, 16)
    return img


def mountains(img, seed, color, y=GROUND, height=0.18, peaks=4):
    rng = random.Random(seed)
    d = ImageDraw.Draw(img)
    pts = [(0, y * H)]
    for i in range(peaks * 2 + 1):
        px = i * W / (peaks * 2)
        py = y * H - (rng.uniform(0.5, 1.0) * height * H if i % 2 else rng.uniform(0.0, 0.3) * height * H)
        pts.append((px, py))
    pts.append((W, y * H))
    d.polygon(pts, fill=hexc(color))
    return img


def make_background(kind, seed=1):
    k = kind or "space"
    if k == "space":
        img = vgrad("#07071c", "#241a5c")
        return stars(img, seed)
    if k == "night":
        img = vgrad("#050816", "#1b2550")
        stars(img, seed, 180, 0, GROUND)
        mountains(img, seed, "#10162e", height=0.08, peaks=5)
        return ground(img, "#0e1424", "#05070d")
    if k == "sky":
        img = vgrad("#4aa3ff", "#bfe6ff", y1=GROUND)
        img.paste(clouds_layer(seed), (0, 0), clouds_layer(seed))
        mountains(img, seed, "#6fae73", height=0.06, peaks=5)
        return ground(img, "#4f9b4c", "#2f6b33")
    if k == "city":
        img = vgrad("#2a1b4f", "#f28b5b", y1=GROUND)
        skyline(img, seed)
        return ground(img, "#26213a", "#100d1a")
    if k == "fire":
        img = vgrad("#2a0b08", "#c0501f", y1=GROUND)
        glow_band(img, "#ff7b1c", GROUND, 140, 170)
        return ground(img, "#3a2518", "#1a100a")
    if k == "dust":
        img = vgrad("#5a4a3c", "#9b8468", y1=GROUND)
        glow_band(img, "#c9a77e", 0.25, 220, 90)
        return ground(img, "#5d4b39", "#3a2e22")
    if k == "desert":
        img = vgrad("#ff9a3d", "#ffd27a", y1=GROUND)
        glow_band(img, "#fff1a8", 0.3, 160, 140)
        mountains(img, seed, "#d98d4a", height=0.07, peaks=3)
        return ground(img, "#e8b66b", "#b9823f")
    if k == "ice":
        img = vgrad("#7fc4ef", "#e7f6ff", y1=GROUND)
        mountains(img, seed, "#cfe9f7", height=0.12, peaks=4)
        return ground(img, "#f4fbff", "#bcdcef")
    if k == "ocean":
        img = vgrad("#3fb6e8", "#062a5c")
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        rng = random.Random(seed)
        for _ in range(9):
            x = rng.random() * W
            d.polygon([(x - 30, 0), (x + 30, 0), (x + 220, H * 0.7), (x + 60, H * 0.7)], fill=(255, 255, 255, 22))
        lay = lay.filter(ImageFilter.GaussianBlur(14))
        img.paste(lay, (0, 0), lay)
        return img
    if k == "deep":
        img = vgrad("#041834", "#000208")
        rng = random.Random(seed)
        d = ImageDraw.Draw(img)
        for _ in range(60):
            x, y, r = rng.random() * W, rng.random() * H, rng.choice([1, 2])
            d.ellipse((x - r, y - r, x + r, y + r), fill=(90, 170, 220))
        return img
    if k == "jungle":
        img = vgrad("#2f7d4f", "#a8d98b", y1=GROUND)
        rng = random.Random(seed)
        d = ImageDraw.Draw(img)
        for _ in range(14):
            x = rng.random() * W
            h_ = rng.uniform(0.15, 0.35) * H
            d.rectangle((x - 12, GROUND * H - h_, x + 12, GROUND * H), fill=(70, 45, 25))
            for _ in range(4):
                ox, oy = rng.uniform(-90, 90), rng.uniform(-60, 40)
                r = rng.uniform(60, 110)
                d.ellipse((x + ox - r, GROUND * H - h_ + oy - r, x + ox + r, GROUND * H - h_ + oy + r), fill=(30, rng.randint(100, 150), 55))
        return ground(img, "#3d6b2c", "#1f3d16")
    if k == "volcano":
        img = vgrad("#150606", "#6b1a0c", y1=GROUND)
        d = ImageDraw.Draw(img)
        d.polygon([(W * 0.05, GROUND * H), (W * 0.42, H * 0.36), (W * 0.58, H * 0.36), (W * 0.95, GROUND * H)], fill=(45, 30, 28))
        d.polygon([(W * 0.42, H * 0.36), (W * 0.58, H * 0.36), (W * 0.54, H * 0.42), (W * 0.47, H * 0.43)], fill=(255, 110, 20))
        glow_band(img, "#ff5a14", 0.36, 120, 140)
        return ground(img, "#2b1b18", "#120a08")
    if k == "underground":
        img = Image.new("RGB", (W, H), (60, 40, 28))
        d = ImageDraw.Draw(img)
        cols = ["#7a5236", "#6a4630", "#5a3a28", "#4a2f21", "#3b251a", "#2c1b13"]
        for i, c in enumerate(cols):
            d.rectangle((0, i * H / len(cols), W, (i + 1) * H / len(cols)), fill=hexc(c))
        rng = random.Random(seed)
        for _ in range(120):
            x, y, r = rng.random() * W, rng.random() * H, rng.uniform(4, 14)
            d.ellipse((x - r, y - r * 0.7, x + r, y + r * 0.7), fill=(110, 90, 75))
        return img
    if k == "studio":
        img = vgrad("#12112b", "#2b1f5e")
        d = ImageDraw.Draw(img)
        for x in range(0, W, 90):
            d.line((x, 0, x, H), fill=(255, 255, 255, 10) if False else (32, 30, 70), width=1)
        for y in range(0, H, 90):
            d.line((0, y, W, y), fill=(32, 30, 70), width=1)
        glow_band(img, "#5b3cff", 0.45, 380, 70)
        return img
    if k == "body":
        img = vgrad("#3b0a1a", "#8c1d3a")
        rng = random.Random(seed)
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        for _ in range(26):
            x, y, r = rng.random() * W, rng.random() * H, rng.uniform(30, 70)
            d.ellipse((x - r, y - r * 0.55, x + r, y + r * 0.55), fill=(220, 50, 60, 120))
        lay = lay.filter(ImageFilter.GaussianBlur(4))
        img.paste(lay, (0, 0), lay)
        return img
    if k == "sunset":
        img = vgrad("#2b1950", "#ff8a4c", y1=GROUND)
        glow_band(img, "#ffcf6b", GROUND, 120, 160)
        mountains(img, seed, "#3b2346", height=0.08, peaks=4)
        return ground(img, "#2a1a30", "#120a16")
    return make_background("space", seed)


# ---------------------------------------------------------------------- props
_cache = {}
PLANETS = {
    "earth": None, "mars": [("#7a2a12", 0), ("#c1502a", .45), ("#e08a52", 1)],
    "moon": [("#6d6d72", 0), ("#a9a9ad", .5), ("#d6d6d8", 1)],
    "venus": [("#b98a3c", 0), ("#e8c77d", .5), ("#fbe7b0", 1)],
    "mercury": [("#5d5a57", 0), ("#8f8a85", .5), ("#b8b2ab", 1)],
    "neptune": [("#1d3fa8", 0), ("#3b6ee0", .5), ("#7fb0ff", 1)],
    "ice": [("#7fb6d6", 0), ("#c8e9f7", .5), ("#ffffff", 1)],
    "rogue": [("#1a1a22", 0), ("#34343f", .5), ("#4f4f5c", 1)],
    "lava": [("#2a0c06", 0), ("#7a1a08", .55), ("#ff6a10", 1)],
    "phobos": [("#4f4238", 0), ("#7d6b5b", .5), ("#a58f7a", 1)],
}


def _palette(stops, v):
    out = np.zeros(v.shape + (3,), np.float32)
    for i in range(len(stops) - 1):
        c0, p0 = stops[i]
        c1, p1 = stops[i + 1]
        m = (v >= p0) & (v <= p1)
        t = ((v - p0) / max(1e-6, p1 - p0))[..., None]
        out = np.where(m[..., None], np.array(hexc(c0)) + (np.array(hexc(c1)) - np.array(hexc(c0))) * t, out)
    return out


def planet_img(kind, r):
    key = ("planet", kind, int(r))
    if key in _cache:
        return _cache[key]
    r = int(r)
    pad = int(r * 0.5)
    size = 2 * (r + pad)
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    cx = cy = size / 2
    dx, dy = (xx - cx) / r, (yy - cy) / r
    d2 = dx * dx + dy * dy
    inside = d2 <= 1.0
    nz = np.sqrt(np.clip(1 - d2, 0, 1))
    light = np.clip(-0.55 * dx - 0.45 * dy + 0.7 * nz, 0, 1) * 0.85 + 0.15
    seed = sum(map(ord, kind))
    noise = value_noise(size, size, max(8, r // 3), seed, 4)
    if kind == "earth":
        land = noise > 0.52
        col = np.where(land[..., None], np.array([70, 150, 70.]), np.array([35, 105, 200.]))
        col = col + (noise[..., None] - 0.5) * 60
        cap = np.abs(dy) > 0.82
        col = np.where(cap[..., None], np.array([240, 245, 250.]), col)
    elif kind in ("jupiter", "saturn"):
        bands = np.sin(dy * 9 + noise * 3) * 0.5 + 0.5
        col = _palette([("#8a5a36", 0), ("#d9a066", .5), ("#f2dcb3", 1)], bands)
    elif kind == "sun":
        col = _palette([("#ff8a00", 0), ("#ffc21a", .6), ("#fff3a0", 1)], np.clip(nz * 0.7 + noise * 0.4, 0, 1))
        light = np.ones_like(light)
    elif kind == "blackhole":
        col = np.zeros((size, size, 3), np.float32)
        light = np.ones_like(light)
    else:
        stops = PLANETS.get(kind) or PLANETS["moon"]
        col = _palette(stops, np.clip(noise * 1.2 - 0.1, 0, 1))
        if kind in ("moon", "mercury", "phobos"):
            rng = np.random.default_rng(seed)
            for _ in range(14):
                ccx, ccy, cr = rng.uniform(-0.8, 0.8), rng.uniform(-0.8, 0.8), rng.uniform(0.06, 0.18)
                m = ((dx - ccx) ** 2 + (dy - ccy) ** 2) < cr * cr
                col = np.where(m[..., None], col * 0.78, col)
    rgb = np.clip(col * light[..., None], 0, 255)
    alpha = np.clip((1.0 - np.sqrt(d2)) * r * 1.5, 0, 1) * 255
    arr = np.dstack([rgb, alpha]).astype(np.uint8)
    img = Image.fromarray(arr, "RGBA")
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gcol = {"sun": (255, 190, 40, 200), "earth": (120, 180, 255, 120), "blackhole": (255, 140, 40, 160),
            "lava": (255, 90, 20, 150), "venus": (255, 220, 150, 110)}.get(kind, (200, 200, 255, 50))
    gr = r * (1.25 if kind == "sun" else 1.08)
    gd.ellipse((cx - gr, cy - gr, cx + gr, cy + gr), fill=gcol)
    glow = glow.filter(ImageFilter.GaussianBlur(r * 0.12 + 4))
    out = Image.alpha_composite(glow, img)
    if kind in ("saturn", "blackhole"):
        ring = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        rd = ImageDraw.Draw(ring)
        rc = (255, 160, 60, 235) if kind == "blackhole" else (230, 200, 150, 200)
        for k in range(6):
            w_ = r * (1.45 - k * 0.05)
            rd.ellipse((cx - w_, cy - w_ * 0.28, cx + w_, cy + w_ * 0.28), outline=rc, width=max(2, r // 30))
        ring = ring.filter(ImageFilter.GaussianBlur(1.5))
        if kind == "blackhole":
            out = Image.alpha_composite(ring, out)
            front = ring.crop((0, int(cy), size, size))
            out.paste(front, (0, int(cy)), front)
        else:
            out = Image.alpha_composite(out, ring)
    _cache[key] = out
    return out


DUG = [
    "....YYYY....",
    "..YYYYYYYY..",
    ".YYYYYYYYYY.",
    "..SSSSSSSS..",
    "..SKSSSSKS..",
    "..SSSSSSSS..",
    "..SSSMMSSS..",
    "...SSSSSS...",
    "..RRRRRRRR..",
    ".RRWRRRRWRR.",
    ".RRWRRRRWRR.",
    ".SRRRRRRRRS.",
    ".SRRRRRRRRS.",
    "..BBBBBBBB..",
    "..BBB..BBB..",
    "..BBB..BBB..",
    "..DDD..DDD..",
]
DUG_COL = {"Y": (255, 205, 20), "S": (240, 190, 150), "K": (30, 30, 40), "M": (170, 70, 60),
           "R": (220, 50, 45), "W": (255, 230, 90), "B": (40, 60, 120), "D": (35, 30, 30)}


def dug_img(px):
    key = ("dug", px)
    if key in _cache:
        return _cache[key]
    img = Image.new("RGBA", (len(DUG[0]), len(DUG)), (0, 0, 0, 0))
    for y, row in enumerate(DUG):
        for x, ch in enumerate(row):
            if ch in DUG_COL:
                img.putpixel((x, y), DUG_COL[ch] + (255,))
    img = img.resize((img.width * px, img.height * px), Image.NEAREST)
    out = Image.new("RGBA", (img.width + 8, img.height + 8), (0, 0, 0, 0))
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    sh.paste((0, 0, 0, 140), (0, 0), img)
    out.paste(sh, (6, 6), sh)
    out.paste(img, (0, 0), img)
    _cache[key] = out
    return out


def draw_flames(base, t, y=GROUND, count=7, scale=1.0, x0=0.05, x1=0.95):
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    for i in range(count):
        cx = lerp(x0, x1, (i + 0.5) / count) * W
        f = 1 + 0.18 * math.sin(t * 9 + i * 1.7) + 0.08 * math.sin(t * 17 + i)
        for col, s in (((230, 60, 20), 1.0), ((255, 140, 20), 0.72), ((255, 225, 90), 0.42)):
            hh = 170 * scale * s * f
            ww = 62 * scale * s
            by = y * H
            d.polygon([(cx - ww, by), (cx - ww * 0.8, by - hh * 0.45), (cx, by - hh),
                       (cx + ww * 0.8, by - hh * 0.45), (cx + ww, by)], fill=col + (255,))
            d.ellipse((cx - ww, by - ww * 0.9, cx + ww, by + ww * 0.6), fill=col + (255,))
    glow = lay.filter(ImageFilter.GaussianBlur(26))
    base.alpha_composite(glow)
    base.alpha_composite(lay)


def particles(base, kind, t, seed, n=80):
    rng = random.Random(seed)
    d = ImageDraw.Draw(base)
    for i in range(n):
        x0, y0, sp = rng.random() * W, rng.random() * H, rng.uniform(0.5, 1.5)
        if kind == "snow":
            y = (y0 + t * 160 * sp) % H
            x = x0 + math.sin(t * 2 + i) * 20
            r = 3 + 3 * sp
            d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, 220))
        elif kind == "rain":
            y = (y0 + t * 1400 * sp) % H
            d.line((x0, y, x0 - 8, y + 40), fill=(180, 210, 255, 170), width=3)
        elif kind == "bubbles":
            y = (y0 - t * 160 * sp) % H
            x = x0 + math.sin(t * 3 + i) * 12
            r = 4 + 6 * sp
            d.ellipse((x - r, y - r, x + r, y + r), outline=(200, 240, 255, 180), width=3)
        elif kind == "embers":
            y = (y0 - t * 220 * sp) % H
            x = x0 + math.sin(t * 2.5 + i) * 30
            r = 2 + 2 * sp
            d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 170, 60, 230))
        elif kind == "dust":
            x = (x0 + t * 90 * sp) % W
            r = 2 + 3 * sp
            d.ellipse((x - r, y0 - r, x + r, y0 + r), fill=(230, 210, 170, 120))
        elif kind == "stars":
            a = int(140 + 110 * math.sin(t * 3 + i))
            r = 2
            d.ellipse((x0 - r, y0 - r, x0 + r, y0 + r), fill=(255, 255, 255, a))


def draw_creature(base, x, y, size, color, kind, t):
    """Very simple friendly silhouettes: fish, shark, whale, bird, dino, blob, tree."""
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    c = hexc(color, 255)
    s = size
    bob = math.sin(t * 2.5) * s * 0.05
    y = y + bob
    if kind in ("fish", "shark", "whale"):
        bl = s * (1.0 if kind == "fish" else 1.6 if kind == "shark" else 2.2)
        bh = s * (0.55 if kind == "fish" else 0.45 if kind == "shark" else 0.8)
        d.ellipse((x - bl / 2, y - bh / 2, x + bl / 2, y + bh / 2), fill=c)
        wag = math.sin(t * 6) * bh * 0.2
        d.polygon([(x + bl * 0.42, y), (x + bl * 0.75, y - bh * 0.55 + wag), (x + bl * 0.75, y + bh * 0.55 + wag)], fill=c)
        if kind == "shark":
            d.polygon([(x - bl * 0.05, y - bh * 0.4), (x + bl * 0.12, y - bh * 1.1), (x + bl * 0.22, y - bh * 0.4)], fill=c)
        d.ellipse((x - bl * 0.36, y - bh * 0.15, x - bl * 0.36 + s * 0.08, y - bh * 0.15 + s * 0.08), fill=(255, 255, 255, 255))
    elif kind == "bird":
        flap = math.sin(t * 8) * s * 0.35
        d.ellipse((x - s * 0.35, y - s * 0.18, x + s * 0.35, y + s * 0.18), fill=c)
        d.polygon([(x - s * 0.1, y), (x - s * 0.6, y - flap), (x + s * 0.1, y - s * 0.05)], fill=c)
        d.polygon([(x - s * 0.1, y), (x + s * 0.5, y - flap), (x + s * 0.1, y - s * 0.05)], fill=c)
        d.polygon([(x - s * 0.35, y - s * 0.05), (x - s * 0.55, y + s * 0.02), (x - s * 0.35, y + s * 0.07)], fill=(255, 190, 40, 255))
    elif kind == "dino":
        d.ellipse((x - s * 0.6, y - s * 0.35, x + s * 0.5, y + s * 0.3), fill=c)
        d.polygon([(x + s * 0.3, y - s * 0.2), (x + s * 0.75, y - s * 0.95), (x + s * 0.9, y - s * 0.85), (x + s * 0.5, y + s * 0.05)], fill=c)
        d.ellipse((x + s * 0.68, y - s * 1.05, x + s * 0.98, y - s * 0.85), fill=c)
        d.polygon([(x - s * 0.5, y - s * 0.1), (x - s * 1.3, y + s * 0.15), (x - s * 0.5, y + s * 0.15)], fill=c)
        for lx in (-0.35, -0.15, 0.1, 0.3):
            d.rectangle((x + s * lx - s * 0.06, y + s * 0.15, x + s * lx + s * 0.06, y + s * 0.7), fill=c)
    elif kind == "tree":
        d.rectangle((x - s * 0.08, y - s * 0.2, x + s * 0.08, y + s * 0.6), fill=(90, 60, 35, 255))
        for ox, oy, r in ((0, -0.55, 0.42), (-0.3, -0.3, 0.32), (0.3, -0.3, 0.32)):
            d.ellipse((x + s * ox - s * r, y + s * oy - s * r, x + s * ox + s * r, y + s * oy + s * r), fill=c)
    else:  # blob / germ / cell
        pts = []
        for k in range(24):
            a = k / 24 * math.tau
            rr = s * 0.5 * (1 + 0.12 * math.sin(a * 5 + t * 3))
            pts.append((x + math.cos(a) * rr, y + math.sin(a) * rr))
        d.polygon(pts, fill=c)
        d.ellipse((x - s * 0.15, y - s * 0.12, x - s * 0.05, y - s * 0.02), fill=(255, 255, 255, 255))
        d.ellipse((x + s * 0.05, y - s * 0.12, x + s * 0.15, y - s * 0.02), fill=(255, 255, 255, 255))
    base.alpha_composite(lay)


def draw_prop(base, p, t, dur, seed):
    typ = p.get("type")
    prog = t / max(dur, 1e-3)
    x, y = p.get("x", 0.5) * W, p.get("y", 0.42) * H
    if typ == "planet":
        r = p.get("r", 0.22) * W
        grow = p.get("grow", 0)
        r = r * (1 + grow * ease(prog))
        img = planet_img(p.get("kind", "earth"), max(8, int(r)))
        fy = math.sin(t * 1.2) * 6
        dx = p.get("dx", 0) * W * ease(prog)
        dy = p.get("dy", 0) * H * ease(prog)
        base.alpha_composite(img, (int(x + dx - img.width / 2), int(y + dy + fy - img.height / 2)))
    elif typ == "asteroid":
        x0, y0 = p.get("from", [0.9, 0.05])
        x1, y1 = p.get("to", [0.5, 0.4])
        k = ease(min(1.0, prog / p.get("arrive", 0.8)))
        cx, cy = lerp(x0, x1, k) * W, lerp(y0, y1, k) * H
        r = p.get("r", 0.035) * W
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        ang = math.atan2((y1 - y0) * H, (x1 - x0) * W)
        for i in range(10):
            tt = i / 10
            tx, ty = cx - math.cos(ang) * r * 6 * tt, cy - math.sin(ang) * r * 6 * tt
            rr = r * (1 - tt) * 1.1
            d.ellipse((tx - rr, ty - rr, tx + rr, ty + rr), fill=(255, int(150 + 80 * tt), 60, int(180 * (1 - tt))))
        lay = lay.filter(ImageFilter.GaussianBlur(6))
        base.alpha_composite(lay)
        img = planet_img("moon", max(6, int(r)))
        base.alpha_composite(img, (int(cx - img.width / 2), int(cy - img.height / 2)))
    elif typ == "shockwave":
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        start = p.get("start", 0.2)
        if prog > start:
            k = (prog - start) / (1 - start)
            for i in range(4):
                rr = (k * 1.4 - i * 0.12) * p.get("r", 0.35) * W
                if rr > 0:
                    a = int(230 * max(0, 1 - k))
                    d.ellipse((x - rr, y - rr * 0.6, x + rr, y + rr * 0.6), outline=(255, 210, 130, a), width=10)
        base.alpha_composite(lay.filter(ImageFilter.GaussianBlur(2)))
    elif typ == "flames":
        draw_flames(base, t, p.get("y", GROUND), p.get("count", 7), p.get("scale", 1.0))
    elif typ == "particles":
        particles(base, p.get("kind", "snow"), t, seed, p.get("n", 80))
    elif typ == "dug":
        img = dug_img(int(p.get("px", 12)))
        walk = p.get("walk", 0)
        xx = x + walk * W * (prog - 0.5)
        hop = abs(math.sin(t * 5)) * 10 if p.get("hop") else math.sin(t * 2) * 4
        if p.get("shiver"):
            xx += math.sin(t * 60) * 4
        img2 = img.transpose(Image.FLIP_LEFT_RIGHT) if p.get("flip") else img
        base.alpha_composite(img2, (int(xx - img.width / 2), int(y - img.height - hop)))
    elif typ in ("fish", "shark", "whale", "bird", "dino", "tree", "blob"):
        mx = p.get("dx", 0) * W * (prog - 0.5)
        draw_creature(base, x + mx, y, p.get("size", 0.2) * W, p.get("color", "#ffffff"), typ, t)
    elif typ == "flash":
        st = p.get("start", 0.0)
        a = int(255 * max(0, 1 - (prog - st) * 3)) if prog >= st else 0
        if a > 0:
            base.alpha_composite(Image.new("RGBA", (W, H), hexc(p.get("color", "#ffffff"), a)))
    elif typ == "tint":
        a = int(p.get("alpha", 120) * ease(prog * 2))
        base.alpha_composite(Image.new("RGBA", (W, H), hexc(p.get("color", "#000000"), a)))
    elif typ == "beam":
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        wv = p.get("width", 0.18) * W * (0.9 + 0.1 * math.sin(t * 10))
        d.rectangle((x - wv / 2, 0, x + wv / 2, y), fill=hexc(p.get("color", "#9ef3ff"), 170))
        base.alpha_composite(lay.filter(ImageFilter.GaussianBlur(18)))


# ------------------------------------------------------------ overlays (UI)
def draw_badge(base, b, t):
    k = ease_out_back(t / 0.35)
    if k <= 0:
        return
    d = ImageDraw.Draw(base)
    label = (b.get("label") or "").upper()
    text = (b.get("text") or "").upper()
    color = hexc(b.get("color", YELLOW))
    f = fit_font(d, text, "Anton.ttf", None, 104, W - 220)
    lf = font("Poppins-Bold.ttf", 30)
    tw, th, tb = text_size(d, text, f)
    lw = text_size(d, label, lf)[0] if label else 0
    bw = max(tw, lw) + 70
    bh = th + (64 if label else 40)
    cx, top = W / 2, b.get("y", 0.115) * H
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ld = ImageDraw.Draw(lay)
    rounded(ld, (cx - bw / 2, top, cx + bw / 2, top + bh), 26, fill=(14, 12, 30, 225), outline=(255, 255, 255, 90), width=3)
    if label:
        ld.text((cx - lw / 2, top + 12), label, font=lf, fill=(220, 220, 235))
    ld.text((cx - tw / 2 - tb[0], top + (46 if label else 18) - tb[1] + 4), text, font=f, fill=color)
    if k < 0.999:
        s = max(0.05, k)
        sc = lay.resize((int(W * s), int(H * s)))
        tmp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        tmp.paste(sc, (int(cx - cx * s), int(top + bh / 2 - (top + bh / 2) * s)))
        lay = tmp
    base.alpha_composite(lay)


def draw_pill(base, pl, t, y=None):
    if t < 0.15:
        return
    d = ImageDraw.Draw(base)
    text = pl.get("text", "").upper() if isinstance(pl, dict) else str(pl).upper()
    color = hexc(pl.get("color", "#e8452c") if isinstance(pl, dict) else "#e8452c")
    f = font("Poppins-ExtraBold.ttf", 40)
    tw, th, tb = text_size(d, text, f)
    yy = (pl.get("y", 0.17) if isinstance(pl, dict) else 0.17) * H if y is None else y
    a = int(255 * ease((t - 0.15) / 0.25))
    rounded(d, (W / 2 - tw / 2 - 30, yy, W / 2 + tw / 2 + 30, yy + th + 34), 40,
            fill=color + (a,), outline=(255, 255, 255, a), width=4)
    d.text((W / 2 - tw / 2 - tb[0], yy + 17 - tb[1]), text, font=f, fill=(255, 255, 255, a))


def draw_bars(base, rows, t, y=0.2):
    d = ImageDraw.Draw(base)
    f = font("Poppins-ExtraBold.ttf", 34)
    vf = font("Montserrat.ttf", 42, "Black")
    x0, x1 = 130, W - 130
    top = y * H
    hh = 40 + len(rows) * 120
    a = int(235 * ease(t / 0.3))
    rounded(d, (x0 - 30, top, x1 + 30, top + hh), 30, fill=(12, 12, 24, a))
    for i, row in enumerate(rows):
        label, pct = row[0], float(row[1])
        val = row[2] if len(row) > 2 else f"{int(pct)}%"
        col = hexc(row[3]) if len(row) > 3 else ((70, 200, 100) if i % 2 == 0 else (230, 60, 50))
        yy = top + 30 + i * 120
        d.text((x0, yy), str(label).upper(), font=f, fill=(255, 255, 255, a))
        k = ease((t - 0.2 - i * 0.25) / 0.8)
        bw = (x1 - x0) * max(0.08, pct / 100) * k
        rounded(d, (x0, yy + 50, x0 + max(bw, 20), yy + 104), 12, fill=col + (a,))
        if k > 0.6:
            vw = text_size(d, val, vf, 4)[0]
            d.text((x0 + max(bw, vw + 30) - vw - 14, yy + 52), val, font=vf, fill=WHITE, stroke_width=4, stroke_fill=(0, 0, 0))


def draw_counter(base, c, t, dur):
    d = ImageDraw.Draw(base)
    k = ease(t / max(0.5, dur * 0.7))
    v = lerp(float(c.get("from", 0)), float(c.get("to", 100)), k)
    dec = int(c.get("decimals", 0))
    s = f"{v:,.{dec}f}"
    txt = f"{c.get('prefix', '')}{s}{c.get('suffix', '')}"
    f = fit_font(d, txt, "Anton.ttf", None, 210, W - 120)
    tw, th, tb = text_size(d, txt, f, 8)
    y = c.get("y", 0.36) * H
    d.text((W / 2 - tw / 2 - tb[0], y - tb[1]), txt, font=f, fill=hexc(c.get("color", YELLOW)), stroke_width=8, stroke_fill=(10, 10, 20))
    if c.get("label"):
        lf = font("Poppins-ExtraBold.ttf", 44)
        lw = text_size(d, c["label"].upper(), lf)[0]
        d.text((W / 2 - lw / 2, y + th + 30), c["label"].upper(), font=lf, fill=WHITE, stroke_width=4, stroke_fill=(0, 0, 0))


def card(d, box, fill=(16, 14, 34, 235), outline=(255, 255, 255, 70)):
    rounded(d, box, 34, fill=fill, outline=outline, width=4)


def draw_layout(base, lay, t, dur):
    kind = lay.get("kind")
    d = ImageDraw.Draw(base)
    prog = t / max(dur, 1e-3)
    if kind == "title":
        k = ease_out_back(t / 0.45)
        text = lay.get("text", "").upper()
        f = font("Anton.ttf", 150)
        lines = wrap(d, text, f, W - 140)
        if any(text_size(d, l_, f)[0] > W - 140 for l_ in lines):
            f = font("Anton.ttf", 110)
            lines = wrap(d, text, f, W - 140)
        y = H * 0.24
        for i, l_ in enumerate(lines):
            tw, th, tb = text_size(d, l_, f, 10)
            col = hexc(lay.get("color", YELLOW)) if i == len(lines) - 1 else WHITE
            yy = y + (1 - k) * 80
            d.text((W / 2 - tw / 2 - tb[0], yy - tb[1]), l_, font=f, fill=col, stroke_width=10, stroke_fill=(10, 8, 24))
            y += th + 30
        if lay.get("sub"):
            draw_pill(base, {"text": lay["sub"], "color": lay.get("subcolor", "#5b3cff")}, t, y + 30)
    elif kind == "quiz":
        q = lay.get("q", "")
        opts = lay.get("options", [])
        ans = int(lay.get("answer", 0))
        reveal = lay.get("reveal", 0.72)
        top = H * 0.1
        qf = font("Montserrat.ttf", 58, "Black")
        lines = wrap(d, q.upper(), qf, W - 220)
        qh = 70 + len(lines) * 72
        card(d, (70, top, W - 70, top + qh))
        if lay.get("num"):
            nf = font("Poppins-ExtraBold.ttf", 34)
            lbl = f"QUESTION {lay['num']}"
            lw = text_size(d, lbl, nf)[0]
            rounded(d, (W / 2 - lw / 2 - 26, top - 30, W / 2 + lw / 2 + 26, top + 26), 28, fill=(91, 60, 255))
            d.text((W / 2 - lw / 2, top - 24), lbl, font=nf, fill=WHITE)
        for i, l_ in enumerate(lines):
            lw = text_size(d, l_, qf)[0]
            d.text((W / 2 - lw / 2, top + 40 + i * 72), l_, font=qf, fill=WHITE)
        of = font("Montserrat.ttf", 52, "Black")
        oy = top + qh + 50
        for i, o in enumerate(opts):
            k = ease((t - 0.3 - i * 0.2) / 0.3)
            if k <= 0:
                continue
            box = (110 + (1 - k) * 60, oy + i * 150, W - 110, oy + i * 150 + 120)
            fill = (255, 255, 255, 235)
            tc = (20, 20, 40)
            if prog > reveal:
                if i == ans:
                    fill, tc = (52, 199, 89, 255), WHITE
                else:
                    fill, tc = (90, 90, 110, 200), (200, 200, 210)
            rounded(d, box, 30, fill=fill)
            letter = "ABCD"[i] + "  "
            d.text((box[0] + 40, box[1] + 30), letter + str(o).upper(), font=fit_font(d, letter + str(o).upper(), "Montserrat.ttf", "Black", 52, box[2] - box[0] - 80), fill=tc)
        if prog < reveal:
            bw = (W - 220) * (1 - prog / reveal)
            by = oy + len(opts) * 150 + 20
            rounded(d, (110, by, W - 110, by + 22), 11, fill=(255, 255, 255, 60))
            rounded(d, (110, by, 110 + max(22, bw), by + 22), 11, fill=YELLOW)
    elif kind == "wyr":
        reveal = lay.get("reveal", 0.65)
        pa = float(lay.get("pa", 50))
        halves = [(lay.get("a", ""), (225, 55, 60), 0.06, pa), (lay.get("b", ""), (40, 110, 240), 0.36, 100 - pa)]
        f = font("Montserrat.ttf", 64, "Black")
        for i, (txt, col, y0, pct) in enumerate(halves):
            k = ease((t - i * 0.25) / 0.35)
            box = (60, y0 * H + (1 - k) * 80, W - 60, (y0 + 0.27) * H + (1 - k) * 80)
            rounded(d, box, 40, fill=col + (int(240 * k),))
            lines = wrap(d, txt.upper(), f, W - 220)
            yy = (box[1] + box[3]) / 2 - len(lines) * 40
            for l_ in lines:
                lw = text_size(d, l_, f)[0]
                d.text((W / 2 - lw / 2, yy), l_, font=f, fill=WHITE, stroke_width=4, stroke_fill=(0, 0, 0))
                yy += 80
            if prog > reveal and "pa" in lay:
                pf = font("Anton.ttf", 90)
                ptxt = f"{int(round(pct))}%"
                pw = text_size(d, ptxt, pf)[0]
                d.text((box[2] - pw - 40, box[3] - 120), ptxt, font=pf, fill=WHITE, stroke_width=5, stroke_fill=(0, 0, 0))
        cy = 0.345 * H
        d.ellipse((W / 2 - 80, cy - 80, W / 2 + 80, cy + 80), fill=(15, 15, 30), outline=WHITE, width=6)
        of = font("Anton.ttf", 70)
        ow = text_size(d, "OR", of)[0]
        d.text((W / 2 - ow / 2, cy - 52), "OR", font=of, fill=YELLOW)
    elif kind == "vs":
        reveal = lay.get("reveal", 0.75)
        sides = [lay.get("left", {}), lay.get("right", {})]
        win = lay.get("winner")
        for i, s in enumerate(sides):
            y0 = 0.06 + i * 0.31
            k = ease((t - i * 0.25) / 0.35)
            col = hexc(s.get("color", "#e8452c" if i == 0 else "#2f7df0"))
            box = (60 + (1 - k) * (-200 if i == 0 else 200), y0 * H, W - 60 + (1 - k) * (-200 if i == 0 else 200), (y0 + 0.27) * H)
            outline = (255, 255, 255, 80)
            if prog > reveal and win in ("left", "right"):
                outline = (255, 214, 10, 255) if (win == "left") == (i == 0) else (80, 80, 80, 255)
            rounded(d, box, 40, fill=col + (235,), outline=outline, width=10 if prog > reveal else 4)
            nf = fit_font(d, s.get("name", "").upper(), "Anton.ttf", None, 110, W - 200)
            nw = text_size(d, s.get("name", "").upper(), nf)[0]
            d.text((W / 2 - nw / 2, box[1] + 36), s.get("name", "").upper(), font=nf, fill=WHITE, stroke_width=5, stroke_fill=(0, 0, 0))
            sf = font("Poppins-ExtraBold.ttf", 38)
            for j, st in enumerate(s.get("stats", [])[:3]):
                line = f"{st[0].upper()}: {st[1]}"
                lw = text_size(d, line, sf)[0]
                d.text((W / 2 - lw / 2, box[1] + 190 + j * 62), line, font=sf, fill=WHITE)
            if prog > reveal and win and ((win == "left") == (i == 0)):
                wf = font("Anton.ttf", 70)
                d.text((box[2] - 260, box[1] + 20), "WINNER", font=wf, fill=YELLOW, stroke_width=5, stroke_fill=(0, 0, 0))
        cy = 0.345 * H
        d.ellipse((W / 2 - 90, cy - 90, W / 2 + 90, cy + 90), fill=(15, 15, 30), outline=YELLOW, width=8)
        vf = font("Anton.ttf", 84)
        vw = text_size(d, "VS", vf)[0]
        d.text((W / 2 - vw / 2, cy - 62), "VS", font=vf, fill=WHITE)
    elif kind == "myth":
        reveal = lay.get("reveal", 0.55)
        claim = lay.get("claim", "")
        f = font("Montserrat.ttf", 62, "Black")
        lines = wrap(d, '"' + claim.upper() + '"', f, W - 240)
        hh = 140 + len(lines) * 80
        top = H * 0.16
        card(d, (70, top, W - 70, top + hh))
        lf = font("Poppins-ExtraBold.ttf", 36)
        d.text((120, top + 34), "MYTH OR FACT?", font=lf, fill=YELLOW)
        for i, l_ in enumerate(lines):
            lw = text_size(d, l_, f)[0]
            d.text((W / 2 - lw / 2, top + 100 + i * 80), l_, font=f, fill=WHITE)
        if prog > reveal:
            v = lay.get("verdict", "MYTH").upper()
            k = ease_out_back((prog - reveal) * dur / 0.35)
            col = (230, 50, 50) if v == "MYTH" else (52, 199, 89)
            sf = font("Anton.ttf", int(180 * max(0.2, k)))
            st = Image.new("RGBA", (700, 320), (0, 0, 0, 0))
            sd = ImageDraw.Draw(st)
            sw, sh_, sb = text_size(sd, v, sf)
            rounded(sd, (350 - sw / 2 - 40, 160 - sh_ / 2 - 40, 350 + sw / 2 + 40, 160 + sh_ / 2 + 40), 24, outline=col + (255,), width=14)
            sd.text((350 - sw / 2 - sb[0], 160 - sh_ / 2 - sb[1]), v, font=sf, fill=col + (255,))
            st = st.rotate(-10, resample=Image.BICUBIC)
            base.alpha_composite(st, (int(W / 2 - 350), int(top + hh + 40)))
    elif kind == "rank":
        k = ease_out_back(t / 0.4)
        num = str(lay.get("rank", 1))
        nf = font("Anton.ttf", int(300 * max(0.2, k)))
        nw, nh, nb = text_size(d, "#" + num, nf, 10)
        d.text((W / 2 - nw / 2 - nb[0], H * 0.1 - nb[1]), "#" + num, font=nf, fill=YELLOW, stroke_width=10, stroke_fill=(10, 8, 24))
        tf = fit_font(d, lay.get("title", "").upper(), "Anton.ttf", None, 120, W - 140, 8)
        tw, th, tb = text_size(d, lay.get("title", "").upper(), tf, 8)
        d.text((W / 2 - tw / 2 - tb[0], H * 0.1 + 330 - tb[1]), lay.get("title", "").upper(), font=tf, fill=WHITE, stroke_width=8, stroke_fill=(10, 8, 24))
        if lay.get("sub"):
            draw_pill(base, {"text": lay["sub"], "color": lay.get("subcolor", "#5b3cff")}, t, H * 0.1 + 360 + th)
    elif kind == "fact":
        num = lay.get("num")
        txt = lay.get("text", "").upper()
        f = font("Montserrat.ttf", 60, "Black")
        lines = wrap(d, txt, f, W - 240)
        top = H * 0.14
        hh = 120 + len(lines) * 78
        k = ease(t / 0.3)
        card(d, (70, top + (1 - k) * 60, W - 70, top + hh + (1 - k) * 60))
        if num:
            nf = font("Anton.ttf", 70)
            d.text((115, top + 20), f"FACT #{num}", font=nf, fill=YELLOW)
        for i, l_ in enumerate(lines):
            lw = text_size(d, l_, f)[0]
            d.text((W / 2 - lw / 2, top + 110 + i * 78 + (1 - k) * 60), l_, font=f, fill=WHITE)


# --------------------------------------------------------------- captions
STOP = set("a an the of to in on and or is it its i you your we he she they that this for with as at by be was were are if what would".split())


def chunk_words(words, times):
    chunks, cur = [], []
    for w_, tm in zip(words, times):
        cur.append((w_, tm))
        end = re.search(r"[.,!?;:]$", w_) is not None
        if len(cur) >= 3 or end:
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    return chunks


def word_times(text, start, dur):
    words = text.split()
    weights = []
    for w_ in words:
        wt = len(re.sub(r"[^A-Za-z0-9]", "", w_)) + 2.2
        if re.search(r"[.!?]$", w_):
            wt += 4
        elif re.search(r"[,;:]$", w_):
            wt += 2.5
        weights.append(wt)
    tot = sum(weights) or 1
    out, tcur = [], start
    for wt in weights:
        dd = dur * wt / tot
        out.append((tcur, tcur + dd))
        tcur += dd
    return words, out


def render_caption(base, chunk, t, big=None):
    d = ImageDraw.Draw(base)
    words = [w_ for w_, _ in chunk]
    raw = " ".join(words).upper()
    start = chunk[0][1][0]
    k = ease_out_back((t - start) / 0.12)
    clean = [re.sub(r"[^A-Za-z0-9%'-]", "", w_).lower() for w_ in words]
    cand = [i for i, c in enumerate(clean) if c not in STOP]
    hl = max(cand, key=lambda i: len(clean[i])) if cand else None
    is_big = big and any(re.sub(r"[^A-Za-z0-9]", "", big).lower() == c for c in clean)
    if is_big:
        f = fit_font(d, raw, "Anton.ttf", None, int(170 * max(0.3, k)), W - 120, 10, 60)
        tw, th, tb = text_size(d, raw, f, 10)
        d.text((W / 2 - tw / 2 - tb[0], CAPTION_Y * H - th / 2 - tb[1]), raw, font=f, fill=(235, 40, 40),
               stroke_width=10, stroke_fill=(20, 5, 5))
        return
    size = int(82 * (0.85 + 0.15 * max(0, min(1, k))))
    f = fit_font(d, raw, "Montserrat.ttf", "Black", size, W - 120, 8, 40)
    space = text_size(d, " ", f)[0] + 6
    parts = [w_.upper() for w_ in words]
    widths = [text_size(d, p_, f, 8)[0] for p_ in parts]
    total = sum(widths) + space * (len(parts) - 1)
    x = W / 2 - total / 2
    _, th, tb = text_size(d, raw, f, 8)
    y = CAPTION_Y * H - th / 2 - tb[1]
    for i, p_ in enumerate(parts):
        col = YELLOW if i == hl else WHITE
        d.text((x + 6, y + 8), p_, font=f, fill=(0, 0, 0, 120), stroke_width=8, stroke_fill=(0, 0, 0, 120))
        d.text((x, y), p_, font=f, fill=col, stroke_width=8, stroke_fill=(10, 10, 20))
        x += widths[i] + space


# -------------------------------------------------------------------- audio
_kokoro = None


def tts(text, voice, speed):
    global _kokoro
    if _kokoro is None:
        from kokoro_onnx import Kokoro
        _kokoro = Kokoro(os.path.join(MODEL_DIR, "kokoro-v1.0.onnx"), os.path.join(MODEL_DIR, "voices-v1.0.bin"))
    a, sr = _kokoro.create(text, voice=voice, speed=speed, lang="en-us")
    a = np.asarray(a, np.float32)
    assert sr == SR
    # trim leading/trailing silence
    nz = np.where(np.abs(a) > 0.01)[0]
    if len(nz):
        a = a[max(0, nz[0] - 600): nz[-1] + 1200]
    return a


def music(total, seed, mood="mystery"):
    n = int(total * SR)
    t = np.arange(n) / SR
    rng = np.random.default_rng(seed)
    progs = {
        "mystery": [[57, 60, 64], [53, 57, 60], [55, 59, 62], [52, 55, 59]],
        "upbeat": [[60, 64, 67], [57, 60, 64], [53, 57, 60], [55, 59, 62]],
        "epic": [[50, 57, 62], [46, 53, 58], [48, 55, 60], [45, 52, 57]],
    }
    prog = progs.get(mood, progs["mystery"])
    out = np.zeros(n, np.float32)
    bar = 4.0
    for i in range(int(total / bar) + 1):
        chord = prog[i % len(prog)]
        s0, s1 = int(i * bar * SR), min(n, int((i + 1) * bar * SR + 0.5 * SR))
        if s0 >= n:
            break
        tt = t[s0:s1] - i * bar
        env = np.minimum(1, tt / 0.6) * np.exp(-np.maximum(0, tt - bar) * 6)
        for note in chord:
            f = 440 * 2 ** ((note - 69) / 12)
            out[s0:s1] += (np.sin(2 * np.pi * f * tt) + 0.3 * np.sin(2 * np.pi * f * 2 * tt + 0.5)) * env * 0.05
        bf = 440 * 2 ** ((chord[0] - 12 - 69) / 12)
        out[s0:s1] += np.sin(2 * np.pi * bf * tt) * env * 0.08
        # soft pulse on each beat
        for b in range(4):
            p0 = s0 + int(b * SR)
            if p0 >= n:
                break
            pl = min(n - p0, int(0.25 * SR))
            pt = np.arange(pl) / SR
            out[p0:p0 + pl] += np.sin(2 * np.pi * 55 * pt) * np.exp(-pt * 18) * (0.18 if mood != "mystery" else 0.1)
    noise = rng.standard_normal(n).astype(np.float32) * 0.004
    return out + noise


def whoosh(length=0.45):
    n = int(length * SR)
    rng = np.random.default_rng(3)
    x = rng.standard_normal(n).astype(np.float32)
    k = np.ones(40) / 40
    x = np.convolve(x, k, mode="same")
    env = np.sin(np.linspace(0, np.pi, n)) ** 2
    return x * env * 0.35


# ------------------------------------------------------------------- render
def render(script_path, out_path):
    spec = json.load(open(script_path))
    voice = spec.get("voice", "am_michael")
    speed = float(spec.get("speed", 1.12))
    seed = int(spec.get("seed", spec.get("day", 1)))
    gap = 0.18
    scenes = spec["scenes"]
    # 1. voice per scene
    clips, timeline, t0 = [], [], 0.35
    for i, sc in enumerate(scenes):
        say = sc.get("say", "").strip()
        a = tts(say, voice, speed) if say else np.zeros(int(SR * float(sc.get("hold", 1.5))), np.float32)
        dur = len(a) / SR + float(sc.get("pad", 0))
        clips.append((t0, a))
        words, times = word_times(say, t0, len(a) / SR) if say else ([], [])
        timeline.append({"start": t0 - (0.35 if i == 0 else gap), "end": t0 + dur, "words": words, "times": times})
        t0 += dur + gap
    total = t0 + 0.6
    for i in range(len(timeline) - 1):
        timeline[i]["end"] = timeline[i + 1]["start"]
    timeline[-1]["end"] = total
    # 2. audio mix
    n = int(total * SR) + SR
    voice_tr = np.zeros(n, np.float32)
    for st, a in clips:
        s = int(st * SR)
        voice_tr[s:s + len(a)] += a
    pk = np.max(np.abs(voice_tr)) or 1
    voice_tr = voice_tr / pk * 0.89
    mix = voice_tr + music(n / SR, seed, spec.get("music", "mystery")) * 0.55
    wh = whoosh()
    for tl in timeline[1:]:
        s = int(max(0, tl["start"] - 0.2) * SR)
        mix[s:s + len(wh)] += wh[: max(0, min(len(wh), n - s))]
    mix = np.clip(mix, -1, 1)
    tmp = tempfile.mkdtemp()
    wav = os.path.join(tmp, "mix.wav")
    import soundfile as sf
    sf.write(wav, mix[: int(total * SR)], SR)
    # 3. video
    bgs = [make_background(sc.get("bg", "space"), seed + i) for i, sc in enumerate(scenes)]
    chunks = []
    for tl in timeline:
        chunks.append(chunk_words(tl["words"], tl["times"]) if tl["words"] else [])
    vid = os.path.join(tmp, "v.mp4")
    ff = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                           "-pix_fmt", "yuv420p", vid], stdin=subprocess.PIPE)
    nframes = int(total * FPS)
    prev_last = None
    si = 0
    xfade = 6
    scene_frame = 0
    for fi in range(nframes):
        t = fi / FPS
        while si < len(scenes) - 1 and t >= timeline[si]["end"]:
            si += 1
            scene_frame = 0
        sc, tl = scenes[si], timeline[si]
        lt = t - tl["start"]
        dur = tl["end"] - tl["start"]
        frame = bgs[si].convert("RGBA")
        z = 1 + 0.035 * (lt / max(dur, 0.1))
        if sc.get("zoom", True):
            cw, ch = W / z, H / z
            frame = frame.crop((int((W - cw) / 2), int((H - ch) / 2), int((W + cw) / 2), int((H + ch) / 2))).resize((W, H), Image.BILINEAR)
        for j, p in enumerate(sc.get("props", [])):
            draw_prop(frame, p, lt, dur, seed * 31 + si * 7 + j)
        if sc.get("layout"):
            draw_layout(frame, sc["layout"], lt, dur)
        if sc.get("bars"):
            draw_bars(frame, sc["bars"], lt, sc.get("bars_y", 0.2))
        if sc.get("counter"):
            draw_counter(frame, sc["counter"], lt, dur)
        if sc.get("badge"):
            draw_badge(frame, sc["badge"], lt)
        if sc.get("pill"):
            draw_pill(frame, sc["pill"], lt)
        cur = None
        for chk in chunks[si]:
            if chk[0][1][0] - 0.03 <= t:
                cur = chk
        if cur is not None and not sc.get("no_captions"):
            render_caption(frame, cur, t, sc.get("big"))
        rgb = frame.convert("RGB")
        if prev_last is not None and scene_frame < xfade and si > 0:
            rgb = Image.blend(prev_last, rgb, (scene_frame + 1) / (xfade + 1))
        ff.stdin.write(rgb.tobytes())
        scene_frame += 1
        nxt = si + 1 < len(scenes) and (fi + 1) / FPS >= timeline[si]["end"]
        if nxt:
            prev_last = rgb
    ff.stdin.close()
    ff.wait()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", vid, "-i", wav, "-c:v", "copy",
                    "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "44100", "-c:a", "aac", "-b:a", "192k",
                    "-shortest", "-movflags", "+faststart", out_path], check=True)
    return total


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    d = render(sys.argv[1], sys.argv[2])
    print(f"rendered {sys.argv[2]} ({d:.1f}s)")
