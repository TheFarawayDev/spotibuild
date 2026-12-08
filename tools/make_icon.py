"""Draws the MusicDriveSync logo and writes:
  assets/icon.png, assets/icon.ico     (used for the Windows .exe, macOS app and Linux .desktop)
  musicdrivesync_icon.py               (base64 PNGs the window loads at runtime)

The logo: a blue disc of layered, flowing waves rising to the right.
Run from the repo root:  python tools/make_icon.py   (needs Pillow)
"""

import base64
import io
import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
S = 1024  # draw large, scale down for crisp edges

TOP_LEFT = (92, 196, 255)       # sky blue
BOTTOM_RIGHT = (52, 64, 214)    # indigo blue
MID = (62, 120, 255)            # bright blue in between
SHADE = (18, 24, 60)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def squircle_mask(size: int, inset: int, n: float = 5.0) -> Image.Image:
    """A superellipse (iOS / macOS style rounded square) as an L mask."""
    k = 4
    big = size * k
    mask = Image.new("L", (big, big), 0)
    r = (big - 2 * inset * k) / 2
    c = big / 2
    pts = []
    for i in range(720):
        t = 2 * math.pi * i / 720
        ct, st = math.cos(t), math.sin(t)
        x = c + r * math.copysign(abs(ct) ** (2 / n), ct)
        y = c + r * math.copysign(abs(st) ** (2 / n), st)
        pts.append((x, y))
    ImageDraw.Draw(mask).polygon(pts, fill=255)
    return mask.resize((size, size), Image.LANCZOS)


def gradient(size: int) -> Image.Image:
    """Diagonal sky-blue -> bright blue -> indigo."""
    v = Image.linear_gradient("L").resize((size, size))          # top -> bottom
    g = Image.blend(v, v.transpose(Image.Transpose.TRANSPOSE), 0.5)  # top-left -> bottom-right

    def color(i: int):
        t = i / 255
        return lerp(TOP_LEFT, MID, t / 0.5) if t < 0.5 else lerp(MID, BOTTOM_RIGHT, (t - 0.5) / 0.5)

    lut = [color(i) for i in range(256)]
    return Image.merge("RGB", tuple(g.point([c[ch] for c in lut]) for ch in range(3)))


def symbol(size: int) -> Image.Image:
    """The glyph: one music note whose flag curls round into a sync arrow (white L mask)."""
    k = 4
    big = size * k
    m = Image.new("L", (big, big), 0)
    u = big / 1024  # design units
    w = 64 * u      # stroke width shared by the stem and the curl

    # note head: a tilted oval
    hx, hy, rx, ry = 384 * u, 706 * u, 132 * u, 96 * u
    head = Image.new("L", (big, big), 0)
    ImageDraw.Draw(head).ellipse((hx - rx, hy - ry, hx + rx, hy + ry), fill=255)
    m = ImageChops.lighter(m, head.rotate(24, center=(hx, hy), resample=Image.BICUBIC))
    d = ImageDraw.Draw(m)

    # stem, rising from the right side of the head
    sx = hx + rx * 0.86
    top = 300 * u
    d.rectangle((sx - w, top, sx, hy - 20 * u), fill=255)

    # the curl: an arc that starts at the top of the stem and sweeps clockwise
    r = 156 * u
    cx, cy = sx - w / 2 + r * 0.98, top + r * 0.18     # circle centre, right of the stem top
    start = 194                                       # Pillow degrees, clockwise from 3 o'clock
    sweep = 178
    d.arc((cx - r - w / 2, cy - r - w / 2, cx + r + w / 2, cy + r + w / 2), start, start + sweep,
          fill=255, width=int(w))
    # round the outside corner where the stem meets the curl
    a0 = math.radians(start)
    d.ellipse((cx + r * math.cos(a0) - w / 2, cy + r * math.sin(a0) - w / 2,
               cx + r * math.cos(a0) + w / 2, cy + r * math.sin(a0) + w / 2), fill=255)
    # arrowhead following the curve
    a1 = math.radians(start + sweep)
    px_, py_ = cx + r * math.cos(a1), cy + r * math.sin(a1)
    dx, dy = -math.sin(a1), math.cos(a1)        # direction of travel
    nx, ny = math.cos(a1), math.sin(a1)         # outward
    L, H = 124 * u, 100 * u
    bx, by = px_ - dx * 22 * u, py_ - dy * 22 * u
    d.polygon([(bx + dx * L, by + dy * L), (bx + nx * H, by + ny * H), (bx - nx * H, by - ny * H)], fill=255)

    # centre the whole glyph optically (a touch above the middle)
    x0, y0, x1, y1 = m.getbbox()
    ox = big / 2 - (x0 + x1) / 2
    oy = big / 2 - (y0 + y1) / 2 - 8 * u
    m = ImageChops.offset(m, int(ox), int(oy))
    return m.resize((size, size), Image.LANCZOS)


TUNNEL = [  # nested rings, back to front: (radius as a share of the disc, shift up-right, light, deep)
    (0.86, 0.10, (78, 120, 250), (44, 70, 214)),
    (0.70, 0.20, (92, 146, 255), (52, 96, 238)),
    (0.54, 0.30, (112, 170, 255), (62, 120, 248)),
    (0.38, 0.38, (140, 196, 255), (82, 148, 255)),
    (0.22, 0.44, (196, 230, 255), (128, 192, 255)),
]
WAVES = [  # front waves: bezier heights (fractions of the size) at x = 0, 1/3, 2/3, 1; colours
    ((0.70, 0.80, 0.72, 0.12), (124, 182, 255), (70, 132, 250)),
    ((0.84, 0.92, 0.86, 0.36), (176, 220, 255), (112, 178, 255)),
    ((0.96, 1.02, 0.98, 0.62), (232, 246, 255), (170, 218, 255)),
]


def disc(size: int, cx: float, cy: float, r: float) -> Image.Image:
    k = 4
    m = Image.new("L", (size * k, size * k), 0)
    ImageDraw.Draw(m).ellipse(((cx - r) * k, (cy - r) * k, (cx + r) * k, (cy + r) * k), fill=255)
    return m.resize((size, size), Image.LANCZOS)


def shaded(size: int, light, deep, angle: float) -> Image.Image:
    """A fill that runs from `light` to `deep` along `angle` (degrees)."""
    v = Image.linear_gradient("L").resize((size, size)).rotate(angle, resample=Image.BICUBIC, fillcolor=255)
    lut = [lerp(light, deep, i / 255) for i in range(256)]
    return Image.merge("RGB", tuple(v.point([c[ch] for c in lut]) for ch in range(3))).convert("RGBA")


def wave_mask(size: int, heights) -> Image.Image:
    """Everything below a smooth wave (cubic bezier across the full width)."""
    k = 4
    W = size * k
    y0, y1, y2, y3 = (h * W for h in heights)
    pts = []
    for i in range(201):
        t = i / 200
        x = W * t
        y = (1 - t) ** 3 * y0 + 3 * (1 - t) ** 2 * t * y1 + 3 * (1 - t) * t ** 2 * y2 + t ** 3 * y3
        pts.append((x, y))
    pts += [(W, W * 2), (0, W * 2)]
    m = Image.new("L", (W, W), 0)
    ImageDraw.Draw(m).polygon(pts, fill=255)
    return m.resize((size, size), Image.LANCZOS)


def draw() -> Image.Image:
    """A blue disc of layered, flowing waves rising to the right, like sound
    rolling through it; each wave casts a soft shadow on the one behind."""
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    c, R = S / 2, S * 0.46
    outer = disc(S, c, c, R)

    sh = outer.filter(ImageFilter.GaussianBlur(18)).point(lambda v: int(v * 0.35))
    shadow = Image.new("RGBA", (S, S), SHADE + (0,))
    shadow.putalpha(sh)
    out.alpha_composite(shadow, (0, 12))

    body = shaded(S, (52, 80, 222), (28, 40, 160), -40)   # deep indigo behind everything
    body.putalpha(outer)

    def layer(mask, light, deep, angle, cast=(0, 0.012)):
        glow = mask.filter(ImageFilter.GaussianBlur(S * 0.022)).point(lambda v: int(v * 0.5))
        dark = Image.new("RGBA", (S, S), (12, 18, 84, 0))
        dark.putalpha(ImageChops.multiply(glow, outer))
        body.alpha_composite(dark, (int(S * cast[0]), int(S * cast[1])))
        fill = shaded(S, light, deep, angle)
        fill.putalpha(mask)
        body.alpha_composite(fill)

    # a tunnel of rings drifting up and to the right, like a wave curling over
    for share, shift, light, deep in TUNNEL:
        r = R * share
        cx = c + (R - r) * shift * 1.9
        cy = c - (R - r) * shift * 1.2
        layer(ImageChops.multiply(disc(S, cx, cy, r), outer), light, deep, -45, cast=(-0.01, 0.012))
    # bright waves rolling in at the front
    for heights, light, deep in WAVES:
        layer(ImageChops.multiply(wave_mask(S, heights), outer), light, deep, -30, cast=(0, -0.014))

    sheen = Image.new("L", (S, S), 0)
    ImageDraw.Draw(sheen).ellipse((c - R * 0.95, c - R * 1.3, c + R * 0.95, c - R * 0.05), fill=34)
    sheen = ImageChops.multiply(sheen.filter(ImageFilter.GaussianBlur(S * 0.05)), outer)
    white = Image.new("RGBA", (S, S), (255, 255, 255, 0))
    white.putalpha(sheen)
    body.alpha_composite(white)
    out.alpha_composite(body)
    return out


def main() -> None:
    big = draw()
    assets = ROOT / "assets"
    assets.mkdir(exist_ok=True)
    big.resize((512, 512), Image.LANCZOS).save(assets / "icon.png")
    big.save(assets / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

    def b64(size: int) -> str:
        buf = io.BytesIO()
        big.resize((size, size), Image.LANCZOS).save(buf, format="PNG", optimize=True)
        return base64.b64encode(buf.getvalue()).decode()

    (ROOT / "musicdrivesync_icon.py").write_text(
        '"""MusicDriveSync logo as base64 PNGs (generated by tools/make_icon.py)."""\n\n'
        f'ICON_64 = "{b64(64)}"\n\nICON_28 = "{b64(28)}"\n\nICON_160 = "{b64(160)}"\n',
        encoding="utf-8")
    print("Wrote assets/icon.png, assets/icon.ico and musicdrivesync_icon.py")


if __name__ == "__main__":
    main()
