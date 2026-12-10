"""
Spotify-style widgets for SpotiBuild, drawn on Tk canvases.

Rounded shapes are rendered with Pillow (anti-aliased) when it's available,
and fall back to plain canvas shapes when it isn't, so the app always works.
Everything here only touches Tk from the Tk thread.
"""

from __future__ import annotations

import math
import os
import sys
import time
import tkinter as tk
from tkinter import font as tkfont
from typing import Callable, Optional, Sequence

try:  # smooth edges
    from PIL import Image, ImageDraw, ImageTk
except Exception:  # pragma: no cover
    Image = None


# --------------------------------------------------------------------------
# Palette (Spotify-like) and fonts
# --------------------------------------------------------------------------

class T:
    """Colours: blue accents on cool greys."""
    root = "#0d0f13"       # window background (gaps between panels, bottom bar)
    bg = "#14171d"         # panels
    sidebar = "#14171d"
    surface = "#1a1e25"    # cards
    surface2 = "#20252e"   # hover
    raised = "#272c36"     # inputs, secondary buttons
    raised_hover = "#303642"
    border = "#2b313c"
    line = "#2a2f39"       # hairlines and dividers
    text = "#eef1f6"
    muted = "#a1a9b8"
    faint = "#687184"
    accent = "#4d8dff"     # blue
    accent_hover = "#6ea3ff"
    accent_text = "#ffffff"
    accent_soft = "#1d2c4a"  # blue-tinted backgrounds (selected rows, tiles)
    ok = "#3ccf91"         # status lights: ready / done
    select = "#232c3b"
    hover = "#1e232b"
    danger = "#f26d78"
    danger_hover = "#ff8a93"
    warn = "#f5a524"
    info = "#5ab8ff"
    menu = "#20252e"
    menu_hover = "#2d3440"
    track = "#3a404c"      # empty part of switches / progress bars


F: dict[str, tkfont.Font] = {}
SCALE = 1.0


def px(n: float) -> int:
    return int(round(n * SCALE))


def init(root: tk.Tk, ui: str, mono: str, base: int, scale: float) -> None:
    """Create the shared fonts (called once by the window)."""
    global SCALE
    SCALE = scale
    F.update({
        "body": tkfont.Font(root, family=ui, size=base),
        "bold": tkfont.Font(root, family=ui, size=base, weight="bold"),
        "small": tkfont.Font(root, family=ui, size=base - 1),
        "small_bold": tkfont.Font(root, family=ui, size=base - 1, weight="bold"),
        "label": tkfont.Font(root, family=ui, size=base - 2, weight="bold"),
        "h2": tkfont.Font(root, family=ui, size=base + 3, weight="bold"),
        "h1": tkfont.Font(root, family=ui, size=base + 16, weight="bold"),
        "mono": tkfont.Font(root, family=mono, size=base - 1),
    })


def _rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


def ImageChops_multiply(a, b):
    from PIL import ImageChops

    return ImageChops.multiply(a, b)


def blend(a: str, b: str, t: float) -> str:
    """Mix colour a toward b by t (0..1)."""
    ra, rb = _rgb(a), _rgb(b)
    return "#%02x%02x%02x" % tuple(int(ra[i] + (rb[i] - ra[i]) * t) for i in range(3))


# --------------------------------------------------------------------------
# Anti-aliased shapes (cached PhotoImages)
# --------------------------------------------------------------------------

_cache: dict[tuple, object] = {}


def _remember(key, photo):
    # Never cleared: a canvas only shows an image while something holds on to it.
    _cache[key] = photo
    return photo


def round_image(w: int, h: int, r: int, fill: str, bg: str, outline: Optional[str] = None,
                width: int = 0, cache: bool = True):
    """A rounded rectangle of size w×h on a solid background, or None without Pillow.
    cache=False for shapes whose size keeps changing (progress, scroll thumbs)."""
    if Image is None or w < 2 or h < 2:
        return None
    key = ("rr", w, h, r, fill, bg, outline, width)
    if cache and key in _cache:
        return _cache[key]
    s = 4
    img = Image.new("RGB", (w * s, h * s), bg)
    d = ImageDraw.Draw(img)
    r = max(0, min(r, w // 2, h // 2))
    if outline and width:
        d.rounded_rectangle((0, 0, w * s - 1, h * s - 1), r * s, fill=outline)
        i = width * s
        d.rounded_rectangle((i, i, w * s - 1 - i, h * s - 1 - i), max(0, (r - width)) * s, fill=fill)
    else:
        d.rounded_rectangle((0, 0, w * s - 1, h * s - 1), r * s, fill=fill)
    photo = ImageTk.PhotoImage(img.resize((w, h), Image.LANCZOS))
    return _remember(key, photo) if cache else photo


# --------------------------------------------------------------------------
# Liquid motion: things drop in, wobble like a droplet settling, fill their
# space, and drain or slide away when they close.
# --------------------------------------------------------------------------

MOTION = {"on": True}  # the app switches this off (Settings, or automated tests)


def motion_on() -> bool:
    return MOTION["on"]


def spring(t: float) -> float:
    """0 → 1 with one soft overshoot and a small slosh back, like liquid settling.
    Reaches full size about a third of the way in, peaks ~8% over, then settles."""
    if t >= 1:
        return 1.0
    return 1 - math.exp(-4.0 * t) * math.cos(5.0 * t) * (1 - t) ** 0.25


def ease_out(t: float) -> float:
    return 1 - (1 - min(1.0, max(0.0, t))) ** 3


def ease_in(t: float) -> float:
    return min(1.0, max(0.0, t)) ** 2.4


def wobble(t: float, amount: float = 0.06, waves: float = 3.0) -> float:
    """A squash-and-stretch wave that dies down: + wider/shorter, − narrower/taller."""
    return math.sin(t * math.pi * waves) * (1 - t) ** 2 * amount


def animate(widget: tk.Misc, ms: int, step: Callable[[float], None],
            done: Optional[Callable[[], None]] = None) -> None:
    """Calls step(t) with t from 0 to 1 over `ms` milliseconds (time based, so slow
    computers skip frames instead of running long), then done()."""
    start = time.perf_counter()

    def tick():
        try:
            t = min(1.0, (time.perf_counter() - start) * 1000 / max(1, ms))
            step(t)
            if t < 1:
                widget.after(14, tick)
            elif done:
                done()
        except tk.TclError:  # the window went away mid-animation
            if done:
                try:
                    done()
                except tk.TclError:
                    pass

    tick()


def blob_image(w: int, h: int, bg: str, color: str, shapes: Sequence[tuple]):
    """One frame of a liquid animation: rounded blobs (cx, cy, bw, bh, radius) in
    `color` on `bg`, anti-aliased. None without Pillow."""
    if Image is None or w < 2 or h < 2:
        return None
    s = 2
    img = Image.new("RGB", (w * s, h * s), bg)
    d = ImageDraw.Draw(img)
    for cx, cy, bw, bh, r in shapes:
        if bw < 1 or bh < 1:
            continue
        box = ((cx - bw / 2) * s, (cy - bh / 2) * s, (cx + bw / 2) * s, (cy + bh / 2) * s)
        d.rounded_rectangle(box, max(0, min(r, bw / 2, bh / 2)) * s, fill=color)
    return ImageTk.PhotoImage(img.resize((w, h), Image.BILINEAR))


IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"


def grab_screen(x: int, y: int, w: int, h: int):
    """A picture of what's on screen in that rectangle, used as the backdrop for
    pre-rendered animations. None where the screen can't be read without asking
    (macOS) or reading it fails (Wayland, ChromeOS): animations then fall back."""
    if Image is None or IS_MAC or w <= 0 or h <= 0:
        return None
    try:
        from PIL import ImageGrab

        if IS_WIN:
            img = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)
        else:
            display = os.environ.get("DISPLAY")
            if not display or not getattr(Image.core, "HAVE_XCB", False):
                return None
            img = ImageGrab.grab(bbox=(x, y, x + w, y + h), xdisplay=display)
        img = img.convert("RGB")
        if img.size != (w, h) or max(hi for _, hi in img.getextrema()) == 0:
            return None  # nothing real came back
        return img
    except Exception:
        return None


def _round_mask(w: int, h: int, r: float, opacity: float = 1.0):
    """Anti-aliased rounded-rectangle mask (drawn at 2× and scaled down)."""
    w, h = max(1, int(w)), max(1, int(h))
    m = Image.new("L", (w * 2, h * 2), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), max(0, min(r, w / 2, h / 2)) * 2,
                                        fill=int(255 * max(0.0, min(1.0, opacity))))
    return m.resize((w, h), Image.BILINEAR)


class Overlay:
    """A borderless, always-on-top window that plays pre-rendered frames over the
    app. The real window underneath is never resized while it plays, so nothing
    re-lays out or flickers: it just appears (or disappears) when the frames end."""

    def __init__(self, master: tk.Misc, x: int, y: int, w: int, h: int, transparent: bool = False):
        self.top = top = tk.Toplevel(master)
        top.withdraw()
        top.overrideredirect(True)
        bg = T.root  # matches the app if a frame is ever slow to paint
        if transparent:  # macOS: real see-through window, frames carry their own alpha
            try:
                top.attributes("-transparent", True)
                bg = "systemTransparent"
            except tk.TclError:
                pass
        top.configure(bg=bg)
        try:
            top.attributes("-topmost", True)
        except tk.TclError:
            pass
        top.geometry(f"{w}x{h}+{x}+{y}")
        self.c = tk.Canvas(top, width=w, height=h, highlightthickness=0, bd=0, bg=bg)
        self.c.pack()
        self.item = self.c.create_image(0, 0, anchor="nw")
        self.frames: list = []

    def show(self, frame) -> None:
        self.c.itemconfigure(self.item, image=frame)
        self.c.image = frame
        self.top.update_idletasks()
        self.top.deiconify()
        self.top.lift()
        self.top.update_idletasks()

    def play(self, frames: list, ms: int, done: Optional[Callable[[], None]] = None) -> None:
        self.frames = frames  # keep them alive while they play
        n = len(frames)

        def step(t: float) -> None:
            f = frames[min(n - 1, int(t * (n - 1) + 0.5))]
            self.c.itemconfigure(self.item, image=f)

        animate(self.top, ms, step, done)

    def lift(self) -> None:
        try:
            self.top.lift()
        except tk.TclError:
            pass

    def fade_away(self, ms: int = 140) -> None:
        """Dissolve where windows can be see-through (Windows, macOS), otherwise just go."""
        if not (IS_WIN or IS_MAC):
            self.close()
            return
        try:
            self.top.attributes("-alpha", 1.0)
            animate(self.top, ms, lambda t: self.top.attributes("-alpha", max(0.0, 1 - t)), self.close)
        except tk.TclError:
            self.close()

    def close(self) -> None:
        try:
            self.top.destroy()
        except tk.TclError:
            pass


def liquid_open_frames(backdrop, box: tuple, fill: str, border: str, n: int = 16) -> list:
    """Frames of a drop falling into `box` (x, y, w, h inside the backdrop), wobbling
    and filling out into the panel's exact rectangle."""
    bx, by, w, h = box
    fill_rgb, border_rgb = _rgb(fill), _rgb(border)
    drop = max(18, int(h * 0.08))
    frames = []
    for i in range(n):
        t = i / (n - 1)
        e = spring(t)
        wob = wobble(t, 0.07)
        cw = max(24, int(w * (0.5 + 0.5 * e + wob)))
        ch = max(24, int(h * (0.5 + 0.5 * e - wob)))
        fall = (1 - ease_out(min(1.0, t * 1.7))) * drop
        r = (min(cw, ch) / 2) * (1 - ease_out(t)) ** 1.6
        cx, cy = bx + w / 2, by + h / 2 - fall
        x0, y0 = int(cx - cw / 2), int(cy - ch / 2)
        frame = backdrop.copy()
        if frame.mode == "RGBA":
            fill_c, border_c = fill_rgb + (255,), border_rgb + (255,)
        else:
            fill_c, border_c = fill_rgb, border_rgb
        frame.paste(Image.new(frame.mode, (cw, ch), border_c), (x0, y0), _round_mask(cw, ch, r))
        if cw > 4 and ch > 4:
            frame.paste(Image.new(frame.mode, (cw - 2, ch - 2), fill_c), (x0 + 1, y0 + 1),
                        _round_mask(cw - 2, ch - 2, max(0.0, r - 1)))
        frames.append(ImageTk.PhotoImage(frame))
    return frames


def liquid_close_frames(backdrop, snap, at: tuple, n: int = 10) -> list:
    """Frames of a window (its picture `snap`, placed at `at` in the backdrop)
    narrowing, rounding off like a drop and draining downwards until it's gone."""
    ax, ay = at
    w, h = snap.size
    slide = max(30, int(h * 0.12))
    frames = []
    for i in range(n):
        t = i / (n - 1)
        e = ease_in(t)
        sw, sh = max(2, int(w * (1 - 0.1 * e))), max(2, int(h * (1 - 0.25 * e)))
        frame = backdrop.copy()
        opacity = 1 - t ** 1.3
        if opacity > 0.01:
            piece = snap if (sw, sh) == (w, h) else snap.resize((sw, sh), Image.BILINEAR)
            r = min(sw, sh) * 0.22 * e
            frame.paste(piece, (ax + (w - sw) // 2, ay + int(e * slide)), _round_mask(sw, sh, r, opacity))
        frames.append(ImageTk.PhotoImage(frame))
    return frames


# Drive tiles: (top colour, bottom colour, glyph colour) for each kind of drive.
DRIVE_STYLES = {
    "usb": ("#4f8dff", "#2353c9", "#ffffff"),
    "player": ("#3fc7d9", "#1f73b8", "#ffffff"),
    "disk": ("#465166", "#2a313e", "#dde4ef"),
    "network": ("#3f5d7a", "#24364a", "#d6e6f5"),
    "folder": ("#343b4a", "#252a35", "#a9c2ea"),
}


def drive_tile(kind: str, size: int, bg: str):
    """A glossy app-icon-style tile with a drive glyph (USB stick, MP3 player, disk,
    network drive or folder), drawn smooth with Pillow. None without Pillow."""
    if Image is None or size < 8:
        return None
    kind = kind if kind in DRIVE_STYLES else "usb"
    key = ("drive", kind, size, bg)
    if key in _cache:
        return _cache[key]
    top, bottom, ink = DRIVE_STYLES[kind]
    s = 4
    n = size * s
    u = n / 100.0  # draw in a 100×100 box

    def box(x0, y0, x1, y1):
        return (x0 * u, y0 * u, x1 * u, y1 * u)

    tile = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    grad = Image.new("RGBA", (1, 2))
    grad.putpixel((0, 0), _rgb(top) + (255,))
    grad.putpixel((0, 1), _rgb(bottom) + (255,))
    grad = grad.resize((n, n), Image.BILINEAR)
    mask = Image.new("L", (n, n), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, n - 1, n - 1), int(23 * u), fill=255)
    tile.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(tile)
    # soft light along the top edge, like glass
    shine = Image.new("L", (n, n), 0)
    ImageDraw.Draw(shine).rounded_rectangle((0, 0, n - 1, int(n * 0.55)), int(23 * u), fill=34)
    tile.paste(Image.new("RGBA", (n, n), (255, 255, 255, 255)), (0, 0),
               ImageChops_multiply(shine, mask))
    dark = _rgb(bottom) + (255,)
    glyph = _rgb(ink) + (255,)
    soft = _rgb(blend(ink, bottom, 0.25)) + (255,)
    if kind == "usb":
        d.rounded_rectangle(box(38, 13, 62, 36), int(3 * u), fill=_rgb(blend(ink, top, 0.18)) + (255,))
        d.rectangle(box(43, 19, 48, 26), fill=dark)
        d.rectangle(box(52, 19, 57, 26), fill=dark)
        d.rounded_rectangle(box(30, 32, 70, 87), int(11 * u), fill=glyph)
        d.rounded_rectangle(box(30, 32, 70, 44), int(4 * u), fill=soft)
        d.ellipse(box(46, 70, 54, 78), fill=_rgb(top) + (255,))
    elif kind == "player":
        d.rounded_rectangle(box(29, 12, 71, 88), int(12 * u), fill=glyph)
        d.rounded_rectangle(box(35, 19, 65, 46), int(4 * u), fill=dark)
        d.line((40 * u, 38 * u, 60 * u, 38 * u), fill=_rgb(top) + (255,), width=max(1, int(3 * u)))
        d.ellipse(box(36, 52, 64, 80), fill=_rgb(blend(ink, bottom, 0.12)) + (255,))
        d.ellipse(box(44, 60, 56, 72), fill=glyph)
        d.ellipse(box(48, 64, 52, 68), fill=dark)
    elif kind in ("disk", "network"):
        d.rounded_rectangle(box(16, 30, 84, 70), int(10 * u), fill=glyph)
        d.rounded_rectangle(box(16, 30, 84, 42), int(5 * u), fill=soft)
        d.ellipse(box(70, 53, 77, 60), fill=(60, 207, 145, 255))
        for x in (24, 31, 38):
            d.line((x * u, 52 * u, x * u, 61 * u), fill=dark, width=max(1, int(3 * u)))
        if kind == "network":
            d.line((50 * u, 70 * u, 50 * u, 80 * u), fill=glyph, width=max(1, int(4 * u)))
            d.line((30 * u, 82 * u, 70 * u, 82 * u), fill=glyph, width=max(1, int(4 * u)))
    else:  # folder
        d.rounded_rectangle(box(15, 24, 48, 40), int(5 * u), fill=_rgb(blend(ink, bottom, 0.35)) + (255,))
        d.rounded_rectangle(box(15, 32, 85, 78), int(8 * u), fill=_rgb(blend(ink, bottom, 0.35)) + (255,))
        d.rounded_rectangle(box(15, 38, 85, 80), int(8 * u), fill=glyph)
        d.line((40 * u, 60 * u, 60 * u, 60 * u), fill=_rgb(blend(ink, bottom, 0.45)) + (255,),
               width=max(1, int(4 * u)))
    base = Image.new("RGBA", (n, n), _rgb(bg) + (255,))
    base.alpha_composite(tile)
    photo = ImageTk.PhotoImage(base.convert("RGB").resize((size, size), Image.LANCZOS))
    return _remember(key, photo)


def circle_image(d: int, fill: str, bg: str, ring: Optional[str] = None, ring_w: int = 0,
                 dot: Optional[str] = None, dot_d: int = 0):
    if Image is None or d < 2:
        return None
    key = ("c", d, fill, bg, ring, ring_w, dot, dot_d)
    if key in _cache:
        return _cache[key]
    s = 4
    img = Image.new("RGB", (d * s, d * s), bg)
    dr = ImageDraw.Draw(img)
    if ring and ring_w:
        dr.ellipse((0, 0, d * s - 1, d * s - 1), fill=ring)
        i = ring_w * s
        dr.ellipse((i, i, d * s - 1 - i, d * s - 1 - i), fill=fill)
    else:
        dr.ellipse((0, 0, d * s - 1, d * s - 1), fill=fill)
    if dot and dot_d:
        o = (d - dot_d) * s // 2
        dr.ellipse((o, o, o + dot_d * s, o + dot_d * s), fill=dot)
    return _remember(key, ImageTk.PhotoImage(img.resize((d, d), Image.LANCZOS)))


def draw_round(c: tk.Canvas, x: int, y: int, w: int, h: int, r: int, fill: str, bg: str,
               outline: Optional[str] = None, width: int = 0, tags: str = "shape") -> None:
    img = round_image(w, h, r, fill, bg, outline, width)
    if img is not None:
        c.create_image(x, y, image=img, anchor="nw", tags=tags)
        return
    r = max(0, min(r, w // 2, h // 2))
    x2, y2 = x + w - 1, y + h - 1
    pts = [x + r, y, x2 - r, y, x2, y, x2, y + r, x2, y2 - r, x2, y2, x2 - r, y2, x + r, y2,
           x, y2, x, y2 - r, x, y + r, x, y]
    c.create_polygon(pts, smooth=True, splinesteps=16, fill=fill, outline=outline or fill,
                     width=width or 1, tags=tags)


def draw_circle(c: tk.Canvas, cx: float, cy: float, d: int, fill: str, bg: str, ring: Optional[str] = None,
                ring_w: int = 0, dot: Optional[str] = None, dot_d: int = 0, tags: str = "shape") -> None:
    img = circle_image(d, fill, bg, ring, ring_w, dot, dot_d)
    if img is not None:
        c.create_image(int(cx - d / 2), int(cy - d / 2), image=img, anchor="nw", tags=tags)
        return
    c.create_oval(cx - d / 2, cy - d / 2, cx + d / 2, cy + d / 2, fill=fill,
                  outline=ring or fill, width=ring_w or 1, tags=tags)
    if dot and dot_d:
        c.create_oval(cx - dot_d / 2, cy - dot_d / 2, cx + dot_d / 2, cy + dot_d / 2, fill=dot,
                      outline=dot, tags=tags)


# --------------------------------------------------------------------------
# Icons (line drawings, scale with the size passed in)
# --------------------------------------------------------------------------

def icon_plus(c, cx, cy, s, color):
    w = max(2, s // 8)
    c.create_line(cx - s / 2, cy, cx + s / 2, cy, fill=color, width=w, capstyle="round")
    c.create_line(cx, cy - s / 2, cx, cy + s / 2, fill=color, width=w, capstyle="round")


def icon_listadd(c, cx, cy, s, color):
    """Three list lines with a plus: make a playlist."""
    w = max(2, s // 8)
    x0, x1 = cx - s / 2, cx + s * 0.15
    for i, y in enumerate((cy - s * 0.36, cy - s * 0.06, cy + s * 0.24)):
        c.create_line(x0, y, x1 if i < 2 else cx - s * 0.12, y, fill=color, width=w, capstyle="round")
    px_, py_ = cx + s * 0.3, cy + s * 0.24
    c.create_line(px_ - s * 0.2, py_, px_ + s * 0.2, py_, fill=color, width=w, capstyle="round")
    c.create_line(px_, py_ - s * 0.2, px_, py_ + s * 0.2, fill=color, width=w, capstyle="round")


def icon_sync(c, cx, cy, s, color):
    """Two clockwise arcs chasing each other, each ending in an arrowhead that
    follows the curve (the usual "sync / refresh" symbol)."""
    import math

    w = max(1.6, s / 8.5)               # stroke
    r = s / 2 - w * 0.9                 # leave room for the arrowheads
    head_len, head_half = w * 2.5, w * 1.55
    sweep = 112
    for start in (12, 192):             # Tk angles: counter-clockwise from 3 o'clock
        c.create_arc(cx - r, cy - r, cx + r, cy + r, start=start, extent=sweep, style="arc",
                     outline=color, width=w)
        # round cap where the arc begins (its counter-clockwise end)
        tail = math.radians(start + sweep)
        tx, ty = cx + r * math.cos(tail), cy - r * math.sin(tail)
        c.create_oval(tx - w / 2, ty - w / 2, tx + w / 2, ty + w / 2, fill=color, outline=color)
        # arrowhead at the clockwise end, pointing along the curve
        a = math.radians(start)
        px_, py_ = cx + r * math.cos(a), cy - r * math.sin(a)
        dx, dy = math.sin(a), math.cos(a)          # clockwise tangent on screen
        nx, ny = math.cos(a), -math.sin(a)         # outward normal
        bx, by = px_ - dx * w * 0.35, py_ - dy * w * 0.35
        c.create_polygon(bx + dx * head_len, by + dy * head_len,
                         bx + nx * head_half, by + ny * head_half,
                         bx - nx * head_half, by - ny * head_half,
                         fill=color, outline=color)


def icon_play(c, cx, cy, s, color):
    c.create_polygon(cx - s * 0.32, cy - s * 0.42, cx + s * 0.45, cy, cx - s * 0.32, cy + s * 0.42,
                     fill=color, outline=color)


def icon_stop(c, cx, cy, s, color):
    h = s * 0.34
    c.create_rectangle(cx - h, cy - h, cx + h, cy + h, fill=color, outline=color)


def icon_chevron(c, cx, cy, s, color):
    w = max(2, s // 7)
    c.create_line(cx - s * 0.35, cy - s * 0.15, cx, cy + s * 0.2, cx + s * 0.35, cy - s * 0.15,
                  fill=color, width=w, capstyle="round", joinstyle="round")


def icon_dots(c, cx, cy, s, color):
    d = max(3, s // 5)
    for dx in (-s * 0.36, 0, s * 0.36):
        c.create_oval(cx + dx - d / 2, cy - d / 2, cx + dx + d / 2, cy + d / 2, fill=color, outline=color)


def icon_search(c, cx, cy, s, color):
    w = max(1.6, s / 8)
    r = s * 0.3
    ox, oy = cx - s * 0.1, cy - s * 0.1          # lens centre, up and to the left
    c.create_oval(ox - r, oy - r, ox + r, oy + r, outline=color, width=w)
    k = 0.7071
    c.create_line(ox + (r + w * 0.3) * k, oy + (r + w * 0.3) * k, cx + s * 0.42, cy + s * 0.42,
                  fill=color, width=w * 1.15, capstyle="round")


def icon_folder(c, cx, cy, s, color):
    w = max(2, s // 9)
    x0, y0, x1, y1 = cx - s / 2, cy - s * 0.36, cx + s / 2, cy + s * 0.4
    c.create_line(x0, y1, x0, y0, cx - s * 0.08, y0, cx + s * 0.04, y0 + s * 0.12, x1, y0 + s * 0.12, x1, y1, x0, y1,
                  fill=color, width=w, joinstyle="round")


def icon_sliders(c, cx, cy, s, color):
    w = max(2, s // 9)
    for i, k in enumerate((0.25, 0.7, 0.4)):
        y = cy - s * 0.35 + i * s * 0.35
        c.create_line(cx - s / 2, y, cx + s / 2, y, fill=color, width=w, capstyle="round")
        kx = cx - s / 2 + s * k
        c.create_oval(kx - s * 0.12, y - s * 0.12, kx + s * 0.12, y + s * 0.12, fill=color, outline=color)


def icon_download(c, cx, cy, s, color):
    w = max(2, s // 8)
    c.create_line(cx, cy - s * 0.45, cx, cy + s * 0.15, fill=color, width=w, capstyle="round")
    c.create_line(cx - s * 0.28, cy - s * 0.1, cx, cy + s * 0.18, cx + s * 0.28, cy - s * 0.1,
                  fill=color, width=w, capstyle="round", joinstyle="round")
    c.create_line(cx - s * 0.45, cy + s * 0.45, cx + s * 0.45, cy + s * 0.45, fill=color, width=w, capstyle="round")


def icon_open(c, cx, cy, s, color):
    w = max(2, s // 8)
    c.create_line(cx - s * 0.1, cy - s * 0.45, cx + s * 0.45, cy - s * 0.45, cx + s * 0.45, cy + s * 0.1,
                  fill=color, width=w, capstyle="round", joinstyle="round")
    c.create_line(cx + s * 0.4, cy - s * 0.4, cx - s * 0.1, cy + s * 0.1, fill=color, width=w, capstyle="round")
    c.create_line(cx + s * 0.2, cy + s * 0.2, cx + s * 0.2, cy + s * 0.45, cx - s * 0.45, cy + s * 0.45,
                  cx - s * 0.45, cy - s * 0.2, cx - s * 0.2, cy - s * 0.2,
                  fill=color, width=w, capstyle="round", joinstyle="round")


def icon_usb(c, cx, cy, s, color, accent=None):
    """Filled USB stick for drive tiles."""
    accent = accent or color
    c.create_rectangle(cx - s * 0.22, cy - s * 0.5, cx + s * 0.22, cy - s * 0.18, fill="#9a9a9a", outline="")
    c.create_rectangle(cx - s * 0.12, cy - s * 0.42, cx - s * 0.04, cy - s * 0.3, fill=T.bg, outline="")
    c.create_rectangle(cx + s * 0.04, cy - s * 0.42, cx + s * 0.12, cy - s * 0.3, fill=T.bg, outline="")
    c.create_rectangle(cx - s * 0.32, cy - s * 0.2, cx + s * 0.32, cy + s * 0.5, fill=accent, outline="")


def icon_eject(c, cx, cy, s, color):
    c.create_polygon(cx - s * 0.42, cy + s * 0.08, cx, cy - s * 0.4, cx + s * 0.42, cy + s * 0.08,
                     fill=color, outline=color)
    c.create_rectangle(cx - s * 0.42, cy + s * 0.24, cx + s * 0.42, cy + s * 0.4, fill=color, outline=color)


def icon_check(c, cx, cy, s, color):
    w = max(2, s // 7)
    c.create_line(cx - s * 0.38, cy + s * 0.02, cx - s * 0.1, cy + s * 0.3, cx + s * 0.4, cy - s * 0.3,
                  fill=color, width=w, capstyle="round", joinstyle="round")


def icon_alert(c, cx, cy, s, color):
    w = max(2, s // 7)
    c.create_line(cx, cy - s * 0.4, cx, cy + s * 0.08, fill=color, width=w, capstyle="round")
    d = w * 1.1
    c.create_oval(cx - d / 2, cy + s * 0.32 - d / 2, cx + d / 2, cy + s * 0.32 + d / 2, fill=color, outline=color)


class _PilPen:
    """Lets the icon functions above draw into a Pillow image (anti-aliased),
    using the same calls they make on a Tk canvas."""

    def __init__(self, draw, k: float, ox: float, oy: float):
        self.d, self.k, self.ox, self.oy = draw, k, ox, oy

    def _p(self, coords):
        return [((coords[i] + self.ox) * self.k, (coords[i + 1] + self.oy) * self.k) for i in range(0, len(coords), 2)]

    def _cap(self, pt, width, color):
        r = width * self.k / 2
        self.d.ellipse((pt[0] - r, pt[1] - r, pt[0] + r, pt[1] + r), fill=color)

    def create_line(self, *coords, fill=None, width=1, capstyle=None, joinstyle=None, **_):
        pts = self._p(coords)
        self.d.line(pts, fill=fill, width=max(1, int(round(width * self.k))), joint="curve")
        if capstyle == "round" or joinstyle == "round":
            for pt in (pts if joinstyle == "round" else (pts[0], pts[-1])):
                self._cap(pt, width, fill)

    def create_polygon(self, *coords, fill=None, outline=None, **_):
        self.d.polygon(self._p(coords), fill=fill, outline=outline)

    def create_oval(self, x0, y0, x1, y1, fill=None, outline=None, width=1, **_):
        if not fill:  # outlined ring: keep the stroke centred like Tk does
            g = width / 2
            x0, y0, x1, y1 = x0 - g, y0 - g, x1 + g, y1 + g
        (a, b), (c, d) = self._p((x0, y0, x1, y1))
        self.d.ellipse((a, b, c, d), fill=fill, outline=outline if not fill else None,
                       width=max(1, int(round(width * self.k))))

    def create_rectangle(self, x0, y0, x1, y1, fill=None, outline=None, **_):
        (a, b), (c, d) = self._p((x0, y0, x1, y1))
        self.d.rectangle((a, b, c, d), fill=fill or None, outline=outline or None)

    def create_arc(self, x0, y0, x1, y1, start=0, extent=90, outline=None, width=1, **_):
        # Tk centres the stroke on the outline; Pillow draws it inside the box.
        g = width / 2
        (a, b), (c, d) = self._p((x0 - g, y0 - g, x1 + g, y1 + g))
        # Tk measures angles counter-clockwise, Pillow clockwise.
        self.d.arc((a, b, c, d), -(start + extent), -start, fill=outline, width=max(1, int(round(width * self.k))))


def icon_photo(fn: Callable, size: int, s: float, color: str, bg: str, badge: Optional[str] = None):
    """An icon as a PhotoImage `size` pixels square, optionally on a round badge."""
    if Image is None:
        return None
    key = ("iconphoto", fn.__name__, size, round(s, 1), color, bg, badge)
    if key in _cache:
        return _cache[key]
    k = 4
    img = Image.new("RGB", (size * k, size * k), bg)
    d = ImageDraw.Draw(img)
    if badge:
        d.ellipse((0, 0, size * k - 1, size * k - 1), fill=badge)
    fn(_PilPen(d, k, size / 2, size / 2), 0, 0, s, color)
    return _remember(key, ImageTk.PhotoImage(img.resize((size, size), Image.LANCZOS)))


def icon_cross(c, cx, cy, s, color):
    w = max(2, s / 7)
    c.create_line(cx - s * 0.3, cy - s * 0.3, cx + s * 0.3, cy + s * 0.3, fill=color, width=w, capstyle="round")
    c.create_line(cx + s * 0.3, cy - s * 0.3, cx - s * 0.3, cy + s * 0.3, fill=color, width=w, capstyle="round")


def icon_down(c, cx, cy, s, color):
    w = max(2, s / 7)
    c.create_line(cx, cy - s * 0.36, cx, cy + s * 0.3, fill=color, width=w, capstyle="round")
    c.create_line(cx - s * 0.28, cy + s * 0.04, cx, cy + s * 0.32, cx + s * 0.28, cy + s * 0.04,
                  fill=color, width=w, capstyle="round", joinstyle="round")


def icon_dot(c, cx, cy, s, color):
    r = s * 0.16
    c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=color, outline=color)


def draw_icon(c: tk.Canvas, fn: Callable, cx: float, cy: float, s: float, color: str, bg: str, **kw) -> None:
    """Draws an icon function smoothly (via Pillow) on a canvas; falls back to plain lines."""
    if Image is None or s < 4:
        fn(c, cx, cy, s, color, **kw)
        return
    size = int(s * 1.5) + 4
    key = ("icon", fn.__name__, size, round(s, 1), color, bg, tuple(sorted(kw.items())))
    photo = _cache.get(key)
    if photo is None:
        k = 4
        img = Image.new("RGB", (size * k, size * k), bg)
        fn(_PilPen(ImageDraw.Draw(img), k, size / 2 - 0, size / 2 - 0), 0, 0, s, color, **kw)
        photo = _remember(key, ImageTk.PhotoImage(img.resize((size, size), Image.LANCZOS)))
    c.create_image(int(round(cx)), int(round(cy)), image=photo, anchor="center", tags="shape")


# --------------------------------------------------------------------------
# Status lights (a coloured dot with a soft glow; can pulse while working)
# --------------------------------------------------------------------------

def glow_image(d: int, color: str, bg: str, strength: float):
    """A dot of diameter d with a blurred halo, on a square of side ~2.6·d."""
    if Image is None:
        return None
    strength = round(strength, 2)
    side = int(d * 2.6) | 1
    key = ("glow", d, color, bg, strength)
    if key in _cache:
        return _cache[key]
    from PIL import ImageFilter

    k = 4
    S = side * k
    halo = Image.new("L", (S, S), 0)
    r = d * k * 0.85
    ImageDraw.Draw(halo).ellipse((S / 2 - r, S / 2 - r, S / 2 + r, S / 2 + r), fill=int(255 * strength))
    halo = halo.filter(ImageFilter.GaussianBlur(d * k * 0.38))
    img = Image.composite(Image.new("RGB", (S, S), color), Image.new("RGB", (S, S), bg), halo)
    rd = d * k / 2
    ImageDraw.Draw(img).ellipse((S / 2 - rd, S / 2 - rd, S / 2 + rd, S / 2 + rd), fill=color)
    return _remember(key, ImageTk.PhotoImage(img.resize((side, side), Image.LANCZOS)))


class StatusLight(tk.Canvas):
    """A status light: green ready, orange recommended, red missing, grey idle.
    pulse=True breathes the glow while something is in progress."""

    STEPS = 18

    def __init__(self, parent, bg: Optional[str] = None, size: int = 8, color: str = T.faint, glow: bool = True):
        self.d = px(size)
        self.bgc = bg or parent.cget("bg")
        self.color, self.glow, self.pulsing, self.phase, self._job = color, glow, False, 0, None
        self.side = (int(self.d * 2.6) | 1) if glow else self.d
        super().__init__(parent, width=self.side, height=self.side, bg=self.bgc, highlightthickness=0, bd=0)
        self.redraw()

    def redraw(self) -> None:
        try:
            self.delete("all")
        except tk.TclError:
            return
        if self.glow and self.color != T.faint:
            import math

            wave = 0.5 - 0.5 * math.cos(2 * math.pi * self.phase / self.STEPS) if self.pulsing else 0.65
            img = glow_image(self.d, self.color, self.bgc, 0.3 + 0.6 * wave)
            if img is not None:
                self.create_image(self.side // 2, self.side // 2, image=img)
                return
        draw_circle(self, self.side / 2, self.side / 2, self.d, self.color, self.bgc)

    def set(self, color: str, pulse: bool = False) -> None:
        self.color = color
        if pulse != self.pulsing:
            self.pulsing = pulse
            if pulse and self._job is None:
                self._tick()
        self.redraw()

    def _tick(self) -> None:
        if not self.pulsing:
            self._job = None
            return
        try:
            self.phase = (self.phase + 1) % self.STEPS
            self.redraw()
            self._job = self.after(80, self._tick)
        except tk.TclError:
            self._job = None

    def configure(self, cnf=None, **kw):
        if "fg" in kw:
            self.color = kw.pop("fg")
            self.redraw()
        if "bg" in kw:
            self.bgc = kw["bg"]
        result = super().configure(cnf, **kw) if (cnf or kw) else None
        if "bg" in kw:
            self.redraw()
        return result

    config = configure


# --------------------------------------------------------------------------
# Thin scrollbar (rounded thumb, hidden when everything fits)
# --------------------------------------------------------------------------

class ThinScrollbar(tk.Canvas):
    """Drop-in for ttk.Scrollbar(orient="vertical") with a slim rounded thumb."""

    def __init__(self, parent, command: Optional[Callable] = None, bg: Optional[str] = None, width: int = 12):
        self.bgc = bg or parent.cget("bg")
        super().__init__(parent, width=px(width), bg=self.bgc, highlightthickness=0, bd=0)
        self.command = command
        self.first, self.last = 0.0, 1.0
        self.hover = False
        self.drag: Optional[tuple[int, float]] = None
        self._img = None
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", lambda e: (setattr(self, "drag", None), self.redraw()))

    def _hover(self, on: bool) -> None:
        self.hover = on
        self.redraw()

    def set(self, first, last) -> None:
        self.first, self.last = float(first), float(last)
        self.redraw()

    def get(self):
        return self.first, self.last

    def _thumb(self) -> tuple[int, int]:
        h = max(1, self.winfo_height())
        y0, y1 = self.first * h, self.last * h
        minimum = px(28)
        if y1 - y0 < minimum:
            mid = (y0 + y1) / 2
            y0 = max(0, min(h - minimum, mid - minimum / 2))
            y1 = y0 + minimum
        return int(y0), int(y1)

    def redraw(self) -> None:
        try:
            self.delete("all")
        except tk.TclError:
            return
        if self.last - self.first >= 0.999:
            return
        w = self.winfo_width()
        y0, y1 = self._thumb()
        tw = px(8) if (self.hover or self.drag) else px(6)
        color = "#9aa3b2" if self.drag else "#737c8c" if self.hover else "#454c59"
        x0 = (w - tw) // 2
        self._img = round_image(tw, max(2, y1 - y0 - px(2)), tw // 2, color, self.bgc, cache=False)
        if self._img is not None:
            self.create_image(x0, y0 + px(1), image=self._img, anchor="nw")
        else:
            self.create_rectangle(x0, y0, x0 + tw, y1, fill=color, outline="")

    def _press(self, e) -> None:
        if not self.command:
            return
        y0, y1 = self._thumb()
        if y0 <= e.y <= y1:
            self.drag = (e.y, self.first)
            self.redraw()
        else:
            self.command("scroll", -1 if e.y < y0 else 1, "pages")

    def _motion(self, e) -> None:
        if self.drag and self.command:
            start_y, start_first = self.drag
            self.command("moveto", start_first + (e.y - start_y) / max(1, self.winfo_height()))


# --------------------------------------------------------------------------
# Rounded panels
# --------------------------------------------------------------------------

class Rounded(tk.Frame):
    """A frame with rounded corners: four small corner pieces painted in the
    parent's colour sit on top of the frame's square corners."""

    def __init__(self, parent, fill: str, radius: int = 8, outer: Optional[str] = None, **kw):
        super().__init__(parent, bg=fill, **kw)
        self.fill = fill
        self.outer = outer or parent.cget("bg")
        self.radius = radius
        self.masks: list[tk.Canvas] = []
        px_, py_ = int(kw.get("padx", 0) or 0), int(kw.get("pady", 0) or 0)
        for corner, (rx, ry, anchor) in {"nw": (0, 0, "nw"), "ne": (1, 0, "ne"),
                                         "sw": (0, 1, "sw"), "se": (1, 1, "se")}.items():
            m = tk.Canvas(self, width=radius, height=radius, bg=self.outer, highlightthickness=0, bd=0)
            m.corner = corner
            # place() measures from inside the frame's padding, so step back out of it.
            m.place(relx=rx, rely=ry, anchor=anchor, x=px_ if rx else -px_, y=py_ if ry else -py_)
            self.masks.append(m)
        self._paint_masks()
        self.bind("<Configure>", lambda e: self._raise_masks(), add="+")
        self.bind("<Map>", lambda e: self._raise_masks(), add="+")

    def _paint_masks(self) -> None:
        r = self.radius
        for m in self.masks:
            fill = getattr(m, "fill", None) or self.fill
            img = round_image(r * 2, r * 2, r, fill, self.outer)
            m.delete("all")
            m.configure(bg=self.outer)
            ox = 0 if m.corner[1] == "w" else -r
            oy = 0 if m.corner[0] == "n" else -r
            if img is not None:
                m.create_image(ox, oy, image=img, anchor="nw")
            else:
                m.create_oval(ox, oy, ox + 2 * r, oy + 2 * r, fill=fill, outline=fill)

    def set_corner_fill(self, color: Optional[str], corners: Sequence[str] = ("nw", "ne")) -> None:
        """Paint some corners in another colour (e.g. a header gradient's top)."""
        for m in self.masks:
            if m.corner in corners:
                m.fill = color
        self._paint_masks()

    def _raise_masks(self) -> None:
        for m in self.masks:
            try:
                self.tk.call("raise", m._w)
            except tk.TclError:
                pass

    def set_fill(self, fill: str) -> None:
        old = self.fill
        if fill == old:
            return
        self.fill = fill

        def recolor(w):
            for child in w.winfo_children():
                if child in self.masks:
                    continue
                try:
                    if child.cget("bg") == old:
                        child.configure(bg=fill)
                        if isinstance(child, PillButton) or isinstance(child, Toggle):
                            child.redraw()
                except tk.TclError:
                    pass
                if not isinstance(child, Rounded):
                    recolor(child)

        self.configure(bg=fill)
        recolor(self)
        self._paint_masks()


# --------------------------------------------------------------------------
# Buttons
# --------------------------------------------------------------------------

STYLES = {
    "primary": dict(fill=T.accent, hover=T.accent_hover, fg=T.accent_text, font="bold"),
    "secondary": dict(fill=T.raised, hover=T.raised_hover, fg=T.text, font="bold"),
    "outline": dict(fill=None, hover=None, fg=T.text, outline=T.faint, outline_hover=T.text, font="bold"),
    "ghost": dict(fill=None, hover=T.raised, fg=T.muted, fg_hover=T.text, font="bold"),
    "nav": dict(fill=None, hover=T.surface2, fg=T.muted, fg_hover=T.text, font="bold", radius=6, align="w"),
    "danger": dict(fill=T.danger, hover=T.danger_hover, fg="#14171d", font="bold"),
    "chip": dict(fill=T.raised, hover=T.raised_hover, fg=T.text, font="small_bold"),
    "chip_on": dict(fill=T.accent, hover=T.accent_hover, fg=T.accent_text, font="small_bold"),
    "icon": dict(fill=None, hover=T.raised, fg=T.muted, fg_hover=T.text, circle=True),
    "play": dict(fill=T.accent, hover=T.accent_hover, fg=T.accent_text, circle=True),
}
SIZES = {"sm": 30, "md": 36, "lg": 44, "xl": 56}


def progress_ring(d: int, value: float, fill: str, bg: str):
    """A round button face (inset) with a progress ring around it."""
    k = 4
    S = d * k
    img = Image.new("RGB", (S, S), bg)
    dr = ImageDraw.Draw(img)
    w = max(2, px(3)) * k
    inset = w + px(2) * k
    dr.ellipse((inset, inset, S - inset - 1, S - inset - 1), fill=fill)
    dr.ellipse((w / 2, w / 2, S - w / 2 - 1, S - w / 2 - 1), outline=T.track, width=w)
    if value > 0:
        dr.arc((w / 2, w / 2, S - w / 2 - 1, S - w / 2 - 1), -90, -90 + 360 * min(1.0, value),
               fill=T.info, width=w)
    return ImageTk.PhotoImage(img.resize((d, d), Image.LANCZOS))


class PillButton(tk.Canvas):
    """Rounded button. kind: primary, secondary, outline, ghost, nav, danger,
    chip, chip_on, icon, play.  Works like a ttk.Button for .state() and
    .configure(text=, command=)."""

    def __init__(self, parent, text: str = "", command: Optional[Callable] = None, kind: str = "secondary",
                 size: str = "md", icon: Optional[Callable] = None, width: Optional[int] = None,
                 bg: Optional[str] = None, tooltip_text: str = "", grow_only: bool = False):
        """grow_only: the button never shrinks when its text changes (no jitter for countdowns)."""
        self.grow_only = grow_only
        self.ring: Optional[float] = None   # 0..1: progress ring around a round button
        self.style_ = dict(STYLES[kind])
        self.kind = kind
        self.h = px(SIZES[size])
        self.bgc = bg or parent.cget("bg")
        self._text, self._command, self.icon = text, command, icon
        self._disabled = self._hover = self._pressed = self._focus = False
        self._fixed_width = width
        super().__init__(parent, height=self.h, width=self._natural_width(), bg=self.bgc,
                         highlightthickness=0, bd=0, cursor="hand2", takefocus=1)
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False, pressed=False))
        self.bind("<ButtonPress-1>", lambda e: self._set(pressed=True))
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Return>", lambda e: self.invoke())
        self.bind("<space>", lambda e: self.invoke())
        self.bind("<FocusIn>", lambda e: (setattr(self, "_focus", True), self.redraw()))
        self.bind("<FocusOut>", lambda e: (setattr(self, "_focus", False), self.redraw()))
        self.redraw()

    def reset_width(self) -> None:
        """Let a grow_only button shrink back to fit its text."""
        tk.Canvas.configure(self, width=self._natural_width())

    # sizing / drawing
    def _font(self):
        return F.get(self.style_.get("font", "bold"))

    def _natural_width(self) -> int:
        if self._fixed_width:
            return self._fixed_width
        if self.style_.get("circle"):
            return self.h
        f = self._font()
        tw = f.measure(self._text) if (f and self._text) else 0
        iw = int(self.h * 0.42) + (px(8) if self._text else 0) if self.icon else 0
        return tw + iw + int(self.h * (0.9 if self._text else 1.0))

    def redraw(self) -> None:
        try:
            self.delete("all")
            tk.Canvas.configure(self, bg=self.bgc)
        except tk.TclError:
            return
        st, w, h = self.style_, max(self.winfo_width(), self._natural_width()), self.h
        if self.winfo_width() > 1:
            w = self.winfo_width()
        fill = st.get("hover") if (self._hover and st.get("hover")) else st.get("fill")
        fg = st.get("fg_hover", st["fg"]) if self._hover else st["fg"]
        outline = st.get("outline_hover") if (self._hover and st.get("outline_hover")) else st.get("outline")
        if self._disabled:
            fill = blend(fill, self.bgc, 0.55) if fill else None
            fg = blend(fg, self.bgc, 0.55) if fill else T.faint
            outline = blend(outline, self.bgc, 0.5) if outline else None
        if self._pressed and fill:
            fill = blend(fill, "#000000", 0.12)
        ring = self._focus and not self._disabled  # keyboard focus ring
        if st.get("circle") and self.ring is not None and Image is not None:
            self._progress_img = progress_ring(h, self.ring, fill or T.accent, self.bgc)
            self.create_image(0, 0, image=self._progress_img, anchor="nw")
        elif st.get("circle"):
            if fill or ring:
                draw_circle(self, w / 2, h / 2, h, fill or self.bgc, self.bgc,
                            ring=T.text if ring else None, ring_w=px(2) if ring else 0)
        else:
            r = st.get("radius", h // 2)
            r = px(r) if "radius" in st else r
            if ring:
                draw_round(self, 0, 0, w, h, r, fill or self.bgc, self.bgc, T.text, max(1, px(2)))
            elif fill:
                draw_round(self, 0, 0, w, h, r, fill, self.bgc)
            elif outline:
                draw_round(self, 0, 0, w, h, r, self.bgc, self.bgc, outline, max(1, px(1)))
        f = self._font()
        isz = int(h * (0.42 if not st.get("circle") else (0.4 if self.kind == "play" else 0.45)))
        align = st.get("align", "center")
        tw = f.measure(self._text) if (f and self._text) else 0
        gap = px(8) if (self.icon and self._text) else 0
        total = (isz if self.icon else 0) + gap + tw
        x = px(14) if align == "w" else (w - total) / 2
        if self.icon:
            draw_icon(self, self.icon, x + isz / 2, h / 2, isz, fg, fill or self.bgc)
            x += isz + gap
        if self._text:
            self.create_text(x, h / 2, text=self._text, fill=fg, font=f, anchor="w")

    def _set(self, hover=None, pressed=None) -> None:
        if hover is not None:
            self._hover = hover and not self._disabled
        if pressed is not None:
            self._pressed = pressed and not self._disabled
        self.redraw()

    def _release(self, event) -> None:
        inside = 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        self._set(pressed=False)
        if inside:
            self.invoke()

    def invoke(self) -> None:
        if not self._disabled and self._command:
            self._command()

    # ttk-like API
    def state(self, spec: Optional[Sequence[str]] = None):
        if spec is not None:
            for item in spec:
                if item == "disabled":
                    self._disabled = True
                elif item == "!disabled":
                    self._disabled = False
            self._hover = self._hover and not self._disabled
            tk.Canvas.configure(self, cursor="" if self._disabled else "hand2")
            self.redraw()
        return ("disabled",) if self._disabled else ()

    def configure(self, cnf=None, **kw):
        resize = False
        if "text" in kw:
            self._text = kw.pop("text")
            resize = True
        if "command" in kw:
            self._command = kw.pop("command")
        if "kind" in kw:
            self.kind = kw.pop("kind")
            self.style_ = dict(STYLES[self.kind])
            resize = True
        if "bg" in kw and not cnf:
            self.bgc = kw["bg"]
        result = tk.Canvas.configure(self, cnf, **kw) if (cnf or kw) else None
        if resize and not self._fixed_width:
            width = self._natural_width()
            if self.grow_only:
                width = max(width, int(tk.Canvas.cget(self, "width")))
            tk.Canvas.configure(self, width=width)
        if resize or "bg" in kw:
            self.redraw()
        return result

    config = configure


# --------------------------------------------------------------------------
# Toggle switch, radio buttons
# --------------------------------------------------------------------------

class Toggle(tk.Frame):
    """A switch with a label; replaces a checkbox. Bound to a BooleanVar."""

    def __init__(self, parent, text: str, variable: tk.BooleanVar, command: Optional[Callable] = None,
                 sub: str = "", bg: Optional[str] = None):
        bg = bg or parent.cget("bg")
        super().__init__(parent, bg=bg, cursor="hand2")
        self.var, self.command, self._disabled = variable, command, False
        self.w, self.h = px(40), px(22)
        self.sw = tk.Canvas(self, width=self.w, height=self.h, bg=bg, highlightthickness=0, bd=0)
        self.sw.grid(row=0, column=0, rowspan=2 if sub else 1, sticky="n", pady=(px(1), 0))
        self.label = tk.Label(self, text=text, bg=bg, fg=T.text, font=F.get("body"), anchor="w", justify="left")
        self.label.grid(row=0, column=1, sticky="w", padx=(px(12), 0))
        self.sub = None
        if sub:
            self.sub = tk.Label(self, text=sub, bg=bg, fg=T.faint, font=F.get("small"), anchor="w", justify="left")
            self.sub.grid(row=1, column=1, sticky="w", padx=(px(12), 0))
        for w in (self, self.sw, self.label) + ((self.sub,) if self.sub else ()):
            w.bind("<Button-1>", lambda e: self.toggle())
        self.var.trace_add("write", lambda *a: self.redraw())
        self.bind("<Configure>", lambda e: self.redraw())
        self.redraw()

    def toggle(self) -> None:
        if self._disabled:
            return
        self.var.set(not self.var.get())
        if self.command:
            self.command()

    def redraw(self) -> None:
        try:
            bg = self.cget("bg")
            self.sw.configure(bg=bg)
            for w in (self.label, self.sub):
                if w:
                    w.configure(bg=bg)
            self.sw.delete("all")
        except tk.TclError:
            return
        on = bool(self.var.get())
        track = T.accent if on else T.track
        knob = "#ffffff"
        if self._disabled:
            track, knob = blend(track, bg, 0.55), blend(knob, bg, 0.5)
        draw_round(self.sw, 0, 0, self.w, self.h, self.h // 2, track, bg)
        d = self.h - px(6)
        cx = self.w - px(3) - d / 2 if on else px(3) + d / 2
        draw_circle(self.sw, cx, self.h / 2, d, knob, track)
        self.label.configure(fg=T.faint if self._disabled else T.text)

    def state(self, spec: Optional[Sequence[str]] = None):
        if spec is not None:
            for item in spec:
                if item == "disabled":
                    self._disabled = True
                elif item == "!disabled":
                    self._disabled = False
            self.redraw()
        return ("disabled",) if self._disabled else ()

    def configure(self, cnf=None, **kw):
        if "text" in kw:
            self.label.configure(text=kw.pop("text"))
        return super().configure(cnf, **kw) if (cnf or kw) else None

    config = configure


class RadioGroup(tk.Frame):
    """Vertical list of choices with round markers. Bound to a StringVar."""

    def __init__(self, parent, variable: tk.StringVar, options: Sequence[tuple[str, str]],
                 bg: Optional[str] = None):
        bg = bg or parent.cget("bg")
        super().__init__(parent, bg=bg)
        self.var, self.rows = variable, []
        d = px(18)
        for value, text in options:
            row = tk.Frame(self, bg=bg, cursor="hand2")
            row.pack(anchor="w", pady=px(3))
            c = tk.Canvas(row, width=d, height=d, bg=bg, highlightthickness=0, bd=0)
            c.pack(side="left")
            lbl = tk.Label(row, text=text, bg=bg, fg=T.text, font=F.get("body"))
            lbl.pack(side="left", padx=(px(10), 0))
            for w in (row, c, lbl):
                w.bind("<Button-1>", lambda e, v=value: self.var.set(v))
            self.rows.append((value, c))
        self.var.trace_add("write", lambda *a: self.redraw())
        self.redraw()

    def redraw(self) -> None:
        bg, d = self.cget("bg"), px(18)
        for value, c in self.rows:
            c.delete("all")
            if self.var.get() == value:
                draw_circle(c, d / 2, d / 2, d, T.accent, bg, dot="#ffffff", dot_d=px(7))
            else:
                draw_circle(c, d / 2, d / 2, d, bg, bg, ring=T.faint, ring_w=max(1, px(2)))


# --------------------------------------------------------------------------
# Popup menu and dropdown
# --------------------------------------------------------------------------

def popup_menu(anchor: tk.Misc, items: Sequence, x: Optional[int] = None, y: Optional[int] = None,
               min_width: int = 0) -> tk.Toplevel:
    """A dark menu. items: dicts with label, command, [enabled, checked, danger], or "-"."""
    root = anchor.winfo_toplevel()
    prev_grab = root.grab_current()
    top = tk.Toplevel(root)
    top.withdraw()
    top.overrideredirect(True)
    top.configure(bg=T.menu, highlightthickness=1, highlightbackground=T.border)
    body = tk.Frame(top, bg=T.menu, padx=px(4), pady=px(4))
    body.pack(fill="both", expand=True)
    closed = {"done": False}

    def close(callback=None):
        if closed["done"]:
            return
        closed["done"] = True
        try:
            top.grab_release()
        except tk.TclError:
            pass

        def gone():
            try:
                top.destroy()
            except tk.TclError:
                pass

        if motion_on() and not callback:  # dismissed: lifts away and fades
            try:
                gx, gy = top.winfo_rootx(), top.winfo_rooty()

                def lift_away(t):
                    top.geometry(f"+{gx}+{int(gy - px(6) * ease_in(t))}")
                    top.attributes("-alpha", max(0.0, 1 - t))

                animate(top, 130, lift_away, gone)
            except tk.TclError:
                gone()
        else:
            gone()  # a choice was made: get out of the way at once
        if prev_grab is not None:
            try:
                prev_grab.grab_set()
            except tk.TclError:
                pass
        if callback:
            root.after(10, callback)

    for item in items:
        if item == "-":
            tk.Frame(body, bg=T.border, height=1).pack(fill="x", pady=px(4), padx=px(8))
            continue
        enabled = item.get("enabled", True)
        row = tk.Frame(body, bg=T.menu, cursor="hand2" if enabled else "")
        row.pack(fill="x")
        check = tk.Label(row, text="✓" if item.get("checked") else "", width=2, bg=T.menu,
                         fg=T.accent, font=F.get("bold"))
        check.pack(side="left", padx=(px(6), 0))
        fg = T.faint if not enabled else (T.danger if item.get("danger") else T.text)
        lbl = tk.Label(row, text=item["label"], bg=T.menu, fg=fg, font=F.get("body"), anchor="w",
                       padx=px(4), pady=px(8))
        lbl.pack(side="left", fill="x", expand=True, padx=(0, px(18)))
        if enabled:
            def enter(e, r=row):
                for w in (r,) + tuple(r.winfo_children()):
                    w.configure(bg=T.menu_hover)

            def leave(e, r=row):
                for w in (r,) + tuple(r.winfo_children()):
                    w.configure(bg=T.menu)

            for w in (row, check, lbl):
                w.bind("<Enter>", enter)
                w.bind("<Leave>", leave)
                w.bind("<ButtonRelease-1>", lambda e, cb=item.get("command"): close(cb))

    top.update_idletasks()
    w = max(top.winfo_reqwidth(), min_width)
    h = top.winfo_reqheight()
    if x is None:
        x = anchor.winfo_rootx()
        y = anchor.winfo_rooty() + anchor.winfo_height() + px(4)
    sw, sh = top.winfo_screenwidth(), top.winfo_screenheight()
    x = max(0, min(x, sw - w - 4))
    if y + h > sh - 40:
        y = max(0, (anchor.winfo_rooty() - h - px(4)) if anchor is not root else sh - h - 40)
    top.geometry(f"{w}x{h}+{x}+{y}")
    if motion_on():  # drips down into place and fades in: it only moves, never re-lays out
        drip = px(10)
        try:
            top.attributes("-alpha", 0.0)
        except tk.TclError:
            pass

        def drop_in(t):
            top.geometry(f"+{x}+{int(y - drip * (1 - spring(t)))}")
            try:
                top.attributes("-alpha", min(1.0, t * 2.5))
            except tk.TclError:
                pass

        drop_in(0.0)
        top.deiconify()
        animate(top, 320, drop_in)
    else:
        top.deiconify()
    top.lift()

    def outside(event):
        tx, ty = top.winfo_rootx(), top.winfo_rooty()
        if not (tx <= event.x_root <= tx + top.winfo_width() and ty <= event.y_root <= ty + top.winfo_height()):
            close()

    top.bind("<ButtonPress>", outside, add="+")
    top.bind("<Escape>", lambda e: close())
    try:
        top.wait_visibility()
        top.grab_set()
        top.focus_set()
    except tk.TclError:
        pass
    return top


class Dropdown(tk.Canvas):
    """A select box that opens a dark popup list. Bound to a StringVar."""

    def __init__(self, parent, variable: tk.StringVar, values: Sequence[str], width: int = 160,
                 command: Optional[Callable] = None, bg: Optional[str] = None):
        self.bgc = bg or parent.cget("bg")
        self.var, self.values, self.command = variable, list(values), command
        self.h, self.wd = px(36), px(width)
        self._disabled = self._hover = False
        super().__init__(parent, width=self.wd, height=self.h, bg=self.bgc, highlightthickness=0, bd=0,
                         cursor="hand2", takefocus=1)
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<ButtonRelease-1>", lambda e: self.open())
        self.bind("<space>", lambda e: self.open())
        self.var.trace_add("write", lambda *a: self.redraw())
        self.redraw()

    def _set_hover(self, on: bool) -> None:
        self._hover = on and not self._disabled
        self.redraw()

    def redraw(self) -> None:
        try:
            self.delete("all")
        except tk.TclError:
            return
        fill = T.raised_hover if self._hover else T.raised
        fg = T.text
        if self._disabled:
            fill, fg = blend(T.raised, self.bgc, 0.4), T.faint
        draw_round(self, 0, 0, self.wd, self.h, px(6), fill, self.bgc)
        self.create_text(px(12), self.h / 2, text=self.var.get(), fill=fg, font=F.get("body"), anchor="w")
        draw_icon(self, icon_chevron, self.wd - px(16), self.h / 2, px(12), T.muted if not self._disabled else T.faint,
                  fill)

    def open(self) -> None:
        if self._disabled:
            return
        current = self.var.get()

        def choose(v):
            self.var.set(v)
            if self.command:
                self.command()

        popup_menu(self, [{"label": v, "command": (lambda v=v: choose(v)), "checked": v == current}
                          for v in self.values], min_width=self.wd)

    def state(self, spec: Optional[Sequence[str]] = None):
        if spec is not None:
            for item in spec:
                if item == "disabled":
                    self._disabled = True
                elif item == "!disabled":
                    self._disabled = False
            self.redraw()
        return ("disabled",) if self._disabled else ()


# --------------------------------------------------------------------------
# Inputs, tabs, progress, status dot
# --------------------------------------------------------------------------

class InputBox(Rounded):
    """Rounded text field, optionally with a search icon and placeholder."""

    def __init__(self, parent, textvariable: Optional[tk.StringVar] = None, show: str = "",
                 placeholder: str = "", icon: Optional[Callable] = None, width: int = 30,
                 fill: str = T.raised, radius: Optional[int] = None):
        super().__init__(parent, fill=fill, radius=radius if radius is not None else px(6))
        self.var = textvariable or tk.StringVar()
        self.placeholder = placeholder
        self.icon, self.icon_canvas = icon, None
        # The rounded corners are painted over the frame, so keep content clear of them.
        edge = max(px(12), self.radius - px(4))
        if icon:
            c = tk.Canvas(self, width=px(22), height=px(34), bg=fill, highlightthickness=0, bd=0)
            c.pack(side="left", padx=(edge, 0))
            self.icon_canvas = c
            self._paint_icon()
        self.entry = tk.Entry(self, textvariable=self.var, show=show, bg=fill, fg=T.text, relief="flat",
                              insertbackground=T.text, highlightthickness=0, bd=0, font=F.get("body"),
                              width=width, selectbackground="#2f4f86", selectforeground=T.text)
        self.entry.pack(side="left", fill="x", expand=True, padx=(px(8) if icon else edge, edge), pady=px(8))
        if placeholder:
            self.entry.bind("<FocusIn>", lambda e: self._ph(False), add="+")
            self.entry.bind("<FocusOut>", lambda e: self._ph(True), add="+")
            self._ph(True)
            # text put in by the program (a pasted link, a name) replaces the placeholder
            self.var.trace_add("write", lambda *a: self._var_changed())
        self.entry.bind("<FocusIn>", lambda e: self.set_fill(T.raised_hover), add="+")
        self.entry.bind("<FocusOut>", lambda e: self.set_fill(T.raised), add="+")

    def set_placeholder(self, text: str) -> None:
        if text == self.placeholder:
            return
        self.placeholder = text
        if getattr(self, "showing_ph", False):
            self._ph_busy = True
            try:
                self.entry.delete(0, "end")
                self.entry.insert(0, text)
            finally:
                self._ph_busy = False

    def _paint_icon(self) -> None:
        if self.icon_canvas is not None:
            self.icon_canvas.delete("all")
            draw_icon(self.icon_canvas, self.icon, px(11), px(17), px(15), T.muted, self.fill)

    def set_fill(self, fill: str) -> None:
        super().set_fill(fill)
        self._paint_icon()

    def _ph(self, show: bool) -> None:
        # The flag is set before the text changes so variable traces see value() == "".
        self._ph_busy = True
        try:
            if show and not self.var.get():
                self.showing_ph = True
                self.entry.insert(0, self.placeholder)
                self.entry.configure(fg=T.faint)
            elif not show and getattr(self, "showing_ph", False):
                self.entry.delete(0, "end")
                self.entry.configure(fg=T.text)
                self.showing_ph = False
        finally:
            self._ph_busy = False

    def _var_changed(self) -> None:
        if getattr(self, "_ph_busy", False) or not getattr(self, "showing_ph", False):
            return
        if self.var.get() and self.var.get() != self.placeholder:
            self.showing_ph = False
            self.entry.configure(fg=T.text)

    def value(self) -> str:
        return "" if getattr(self, "showing_ph", False) else self.var.get()

    def focus_set(self):
        self.entry.focus_set()

    def select_range(self, a, b):
        self.entry.select_range(a, b)

    def bind_key(self, seq, fn):
        self.entry.bind(seq, fn, add="+")


class Tabs(tk.Frame):
    """Chip-style tabs (like Spotify's filter chips) switching between pages."""

    def __init__(self, parent, names: Sequence[str], bg: Optional[str] = None,
                 page_parent: Optional[tk.Misc] = None, on_select: Optional[Callable] = None):
        """page_parent: where the pages live (e.g. a scrolling area below the chips)."""
        bg = bg or parent.cget("bg")
        super().__init__(parent, bg=bg)
        bar = tk.Frame(self, bg=bg)
        bar.pack(fill="x", pady=(0, px(12)))
        self.pages, self.chips, self.on_select, self.index = [], [], on_select, 0
        for i, name in enumerate(names):
            chip = PillButton(bar, name, lambda i=i: self.select(i), kind="chip", size="sm", bg=bg)
            chip.pack(side="left", padx=(0, px(8)))
            self.chips.append(chip)
            page = tk.Frame(page_parent or self, bg=bg)
            self.pages.append(page)
        self.select(0)

    def select(self, index: int) -> None:
        self.index = index
        if self.on_select:
            self.on_select(index)
        for i, (chip, page) in enumerate(zip(self.chips, self.pages)):
            chip.configure(kind="chip_on" if i == index else "chip")
            if i == index:
                page.pack(fill="both", expand=True)
            else:
                page.pack_forget()


class ProgressLine(tk.Canvas):
    """Progress bar with rounded ends: a blue-to-cyan fill with a soft glow at its
    tip and a light that sweeps along it while work is going on.
    mode="indeterminate" + start() shows a gliding segment instead."""

    def __init__(self, parent, bg: Optional[str] = None, height: int = 6):
        self.bgc = bg or parent.cget("bg")
        self.th = px(height)
        super().__init__(parent, height=self.th + px(10), bg=self.bgc, highlightthickness=0, bd=0)
        self.value, self.anim, self.pos, self._img = 0.0, None, 0, None
        self._track_key = self._fill_key = None
        self._track_imgs = self._fill = None
        self.active = False      # sweep a highlight along the fill
        self.phase = 0.0
        self._job = None
        self.bind("<Configure>", lambda e: self.redraw())

    def configure(self, cnf=None, **kw):
        mode, value = kw.pop("mode", None), kw.pop("value", None)
        active = kw.pop("active", None)
        if mode == "determinate":
            self.stop()
        if value is not None:
            self.value = max(0.0, min(100.0, float(value)))
        if active is not None and active != self.active:
            self.active = active
            if active and self._job is None:
                self._shimmer()
        if value is not None or active is not None:
            self.redraw()
        return super().configure(cnf, **kw) if (cnf or kw) else None

    config = configure

    K = 2  # drawn at twice the size, then scaled down for smooth edges

    def _track(self, w: int, h: int):
        """The empty track, big and small (cached: it only changes with the size)."""
        key = (w, h, self.bgc, T.track)
        if self._track_key != key:
            k, th = self.K, self.th * self.K
            W, H = w * k, h * k
            big = Image.new("RGB", (W, H), self.bgc)
            y0 = (H - th) // 2
            ImageDraw.Draw(big).rounded_rectangle((0, y0, W - 1, y0 + th - 1), th // 2, fill=T.track)
            self._track_key, self._track_imgs = key, (big, big.resize((w, h), Image.LANCZOS))
        return self._track_imgs

    def _filled(self, w: int, h: int, a: float, b: float):
        """Track + gradient fill + glow at the tip, without the moving sheen.
        Only the stretch around the fill is drawn; the rest is the cached track.
        Returns (big image, small image, (x0, fill mask of that stretch))."""
        from PIL import ImageFilter

        k = self.K
        big_track, small_track = self._track(w, h)
        W, H, th = w * k, h * k, self.th * k
        a, b = a * k, b * k
        if b - a < th * 0.6:
            return big_track, small_track, None
        y0 = (H - th) // 2
        x0 = max(0, int(a - th * 6)) // k * k
        x1 = min(W, -(-int(b + th * 6) // k) * k)
        RW = x1 - x0
        la, lb = a - x0, b - x0
        reg = big_track.crop((x0, 0, x1, H))
        # a soft halo behind the end of the fill only: it never spills over the empty track
        gx = lb - th * 1.2
        gx0, gx1 = max(0, int(gx - th * 5)), min(RW, int(gx + th * 4))
        if gx1 - gx0 > 2:
            glow = Image.new("L", (gx1 - gx0, H), 0)
            ImageDraw.Draw(glow).ellipse((gx - gx0 - th * 2.2, y0 - th * 0.7, gx - gx0 + th * 1.0, y0 + th * 1.7),
                                         fill=70)
            glow = glow.filter(ImageFilter.GaussianBlur(th * 0.8))
            cut = int(lb - th * 0.2) - gx0
            if cut < glow.width:
                ImageDraw.Draw(glow).rectangle((max(0, cut), 0, glow.width, H), fill=0)
            part = reg.crop((gx0, 0, gx1, H))
            reg.paste(Image.composite(Image.new("RGB", part.size, T.info), part, glow), (gx0, 0))
        ImageDraw.Draw(reg).rounded_rectangle((-x0, y0, W - 1 - x0, y0 + th - 1), th // 2, fill=T.track)
        # blue -> cyan fill
        mask = Image.new("L", (RW, H), 0)
        ImageDraw.Draw(mask).rounded_rectangle((la, y0, lb - 1, y0 + th - 1), th // 2, fill=255)
        n = max(1, int(lb - la))
        grad = Image.linear_gradient("L").rotate(90, expand=True).resize((n, 1))
        lut = [blend(T.accent, T.info, i / 255) for i in range(256)]
        row = Image.merge("RGB", tuple(grad.point([int(c[1 + 2 * ch:3 + 2 * ch], 16) for c in lut])
                                       for ch in range(3)))
        fill = Image.new("RGB", (RW, H), T.accent)
        fill.paste(row.resize((n, H)), (int(la), 0))
        reg = Image.composite(fill, reg, mask)
        big = big_track.copy()
        big.paste(reg, (x0, 0))
        small = small_track.copy()
        small.paste(reg.resize((RW // k, h), Image.LANCZOS), (x0 // k, 0))
        return big, small, (x0, mask)

    def _render(self, w: int, fill_to: float, seg: Optional[tuple[float, float]] = None):
        """Draw the whole bar as one smooth image (track, gradient fill, glow, sheen)."""
        h = self.winfo_height()
        if Image is None:
            y = h / 2
            self.create_line(self.th, y, w - self.th, y, fill=T.track, width=self.th, capstyle="round")
            a, b = (seg if seg else (0, fill_to))
            if b - a > 1:
                self.create_line(max(self.th, a), y, max(self.th, b), y, fill=T.accent, width=self.th,
                                 capstyle="round")
            return
        a, b = (seg if seg else (0, fill_to))
        key = (w, h, int(a), int(b), self.bgc)
        if self._fill_key != key:
            self._fill_key, self._fill = key, self._filled(w, h, a, b)
        big, out, masked = self._fill
        if self.active and not seg and masked:
            # the moving sheen: only the little stretch it covers is redrawn
            from PIL import ImageFilter

            k, H, th = self.K, h * self.K, self.th * self.K
            mx0, mask = masked
            y0 = (H - th) // 2
            sx = a * k + ((b - a) * k + th * 6) * self.phase - th * 3
            x0 = max(mx0, int(sx - th * 7)) // k * k
            x1 = min(mx0 + mask.width, -(-int(sx + th * 7) // k) * k)
            if x1 - x0 >= k * 2:
                sheen = Image.new("L", (x1 - x0, H), 0)
                ImageDraw.Draw(sheen).ellipse((sx - x0 - th * 3, y0 - th, sx - x0 + th * 3, y0 + th * 2), fill=120)
                sheen = ImageChops_multiply(sheen.filter(ImageFilter.GaussianBlur(th)),
                                            mask.crop((x0 - mx0, 0, x1 - mx0, H)))
                part = big.crop((x0, 0, x1, H))
                part = Image.composite(Image.new("RGB", part.size, "#ffffff"), part, sheen)
                out = out.copy()
                out.paste(part.resize(((x1 - x0) // k, h), Image.LANCZOS), (x0 // k, 0))
        img = self._img
        if img is not None and img.width() == w and img.height() == h:
            img.paste(out)  # reuse the Tk image: no new image every frame
        else:
            self._img = img = ImageTk.PhotoImage(out)
        self.create_image(0, 0, image=img, anchor="nw")

    def redraw(self):
        self.delete("all")
        w = self.winfo_width()
        if w < 4:
            return
        if self.anim is None:
            self._render(w, w * self.value / 100)

    def _shimmer(self):
        if not self.active:
            self._job = None
            return
        try:
            self.phase = (self.phase + 0.012) % 1.0
            if self.anim is None and self.value > 0:
                self.redraw()
            self._job = self.after(50, self._shimmer)
        except tk.TclError:
            self._job = None

    def start(self, _interval=None):
        if self.anim is None:
            self._tick()

    def _tick(self):
        w = max(self.winfo_width(), 1)
        seg = w // 5
        self.pos = (self.pos + max(3, w // 110)) % (w + seg)
        self.delete("all")
        self._render(w, 0, (max(0, self.pos - seg), min(w, self.pos)))
        self.anim = self.after(30, self._tick)

    def stop(self):
        if self.anim is not None:
            self.after_cancel(self.anim)
            self.anim = None


class Dot(tk.Canvas):
    """A coloured status dot."""

    def __init__(self, parent, bg: str, size: int = 9):
        self.d = px(size)
        self.bgc, self.color = bg, T.faint
        super().__init__(parent, width=self.d, height=self.d, bg=bg, highlightthickness=0, bd=0)
        self.redraw()

    def redraw(self):
        self.delete("all")
        draw_circle(self, self.d / 2, self.d / 2, self.d, self.color, self.bgc)

    def configure(self, cnf=None, **kw):
        if "fg" in kw:
            self.color = kw.pop("fg")
            self.redraw()
        if "bg" in kw:
            self.bgc = kw["bg"]
        result = super().configure(cnf, **kw) if (cnf or kw) else None
        if "bg" in kw:
            self.redraw()
        return result

    config = configure
