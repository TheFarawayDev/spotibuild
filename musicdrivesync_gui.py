"""
MusicDriveSync desktop window (Windows + Linux), by TheFarawayDev.

A Tk/ttk interface on top of the sync engine in playlist_drive_sync.py.
Everything slow (tool checks, drive scans, spotDL, installers) runs on a
background thread; the window only ever touches widgets on the Tk thread,
via App.post().
"""

from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import filedialog, ttk
from tkinter import font as tkfont
from typing import Callable, Optional

import playlist_drive_sync as core
from musicdrivesync_icon import ICON_28, ICON_64

IS_WINDOWS = core.IS_WINDOWS


# --------------------------------------------------------------------------
# Look and feel
# --------------------------------------------------------------------------

class T:  # theme colors
    bg = "#0e1217"
    surface = "#161c24"
    surface2 = "#1d2530"
    raised = "#26303d"
    border = "#2b3543"
    text = "#e8edf3"
    muted = "#93a0b2"
    faint = "#5f6b7c"
    accent = "#22c55e"
    accent_hover = "#1fb455"
    accent_text = "#052e14"
    select = "#18382a"
    danger = "#ef4444"
    danger_hover = "#dc2626"
    warn = "#f5a524"
    info = "#60a5fa"
    sidebar = "#0a0d12"
    hover = "#1b232e"


UI_FONTS = ["Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Helvetica Neue", "Inter", "Cantarell", "Ubuntu", "Noto Sans",
            "DejaVu Sans", "Liberation Sans", "Helvetica"]
MONO_FONTS = ["Cascadia Mono", "Consolas", "SF Mono", "Menlo", "JetBrains Mono", "Ubuntu Mono", "DejaVu Sans Mono",
              "Noto Sans Mono", "Liberation Mono", "Courier New"]


def enable_dpi_awareness() -> None:
    """Crisp text on high-DPI Windows screens (must run before Tk starts)."""
    if not IS_WINDOWS:
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TheFarawayDev.MusicDriveSync")
    except Exception:
        pass


def dark_title_bar(win: tk.Misc) -> None:
    """Match the Windows 10/11 title bar to the dark theme."""
    if not IS_WINDOWS:
        return
    try:
        import ctypes

        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        value = ctypes.c_int(1)
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            ) == 0:
                break
    except Exception:
        pass


def work_area(root: tk.Tk) -> tuple[int, int, int, int]:
    """Usable screen area (x, y, width, height), leaving out the taskbar."""
    if IS_WINDOWS:
        try:
            import ctypes
            from ctypes import wintypes

            rect = wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
                return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
        except Exception:
            pass
        return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight() - 48
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight() - 64  # panels/docks


def open_path(path: Path) -> None:
    try:
        if IS_WINDOWS:
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif core.IS_MAC:
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


class Style:
    """Builds the ttk theme and holds fonts / pixel scaling."""

    def __init__(self, root: tk.Tk):
        self.root = root
        # Scale paddings with the screen DPI (fonts scale on their own).
        self.scale = max(1.0, min(2.5, root.winfo_fpixels("1i") / 96.0)) if IS_WINDOWS else 1.0
        families = set(tkfont.families(root))
        ui = next((f for f in UI_FONTS if f in families), "TkDefaultFont")
        mono = next((f for f in MONO_FONTS if f in families), "TkFixedFont")
        b = 13 if core.IS_MAC else 10  # macOS point sizes render smaller
        self.f_body = (ui, b)
        self.f_small = (ui, b - 1)
        self.f_bold = (ui, b, "bold")
        self.f_label = (ui, b - 2, "bold")
        self.f_title = (ui, b + 5, "bold")
        self.f_h2 = (ui, b + 2, "bold")
        self.f_mono = (mono, b - 1)
        self._build()

    def px(self, n: float) -> int:
        return int(round(n * self.scale))

    def _build(self) -> None:
        r, px = self.root, self.px
        r.configure(bg=T.bg)
        r.option_add("*Font", self.f_body)
        for key, value in {
            "*TCombobox*Listbox.background": T.surface2,
            "*TCombobox*Listbox.foreground": T.text,
            "*TCombobox*Listbox.selectBackground": T.select,
            "*TCombobox*Listbox.selectForeground": T.text,
            "*TCombobox*Listbox.font": self.f_body,
            "*TCombobox*Listbox.borderWidth": 0,
            "*Menu.background": T.surface2,
            "*Menu.foreground": T.text,
            "*Menu.activeBackground": T.select,
            "*Menu.activeForeground": T.text,
            "*Menu.borderWidth": 0,
        }.items():
            r.option_add(key, value)

        s = ttk.Style(r)
        s.theme_use("clam")
        s.configure(".", background=T.surface, foreground=T.text, font=self.f_body,
                    bordercolor=T.border, focuscolor=T.surface, troughcolor=T.surface2)

        def button(name, bg, hover, fg, border=None, bold=False, pad=(14, 7)):
            s.configure(name, background=bg, foreground=fg, bordercolor=border or bg,
                        lightcolor=bg, darkcolor=bg, focuscolor=bg, relief="flat",
                        padding=(px(pad[0]), px(pad[1])),
                        font=self.f_bold if bold else self.f_body)
            s.map(name,
                  background=[("disabled", T.surface2), ("pressed", hover), ("active", hover)],
                  foreground=[("disabled", T.faint)],
                  bordercolor=[("disabled", T.surface2), ("focus", T.accent)],
                  lightcolor=[("pressed", hover), ("active", hover)],
                  darkcolor=[("pressed", hover), ("active", hover)])

        button("TButton", T.raised, "#303b4a", T.text, border=T.border)
        button("Accent.TButton", T.accent, T.accent_hover, T.accent_text, bold=True)
        button("Big.Accent.TButton", T.accent, T.accent_hover, T.accent_text, bold=True, pad=(22, 10))
        button("Big.TButton", T.raised, "#303b4a", T.text, border=T.border, pad=(18, 10))
        button("Danger.TButton", T.danger, T.danger_hover, "#ffffff", bold=True)
        button("Ghost.TButton", T.bg, T.surface2, T.muted, pad=(10, 6))
        button("Small.TButton", T.raised, "#303b4a", T.text, border=T.border, pad=(10, 4))
        button("Side.TButton", T.sidebar, T.hover, T.muted, pad=(12, 7))
        s.configure("Side.TButton", anchor="w")
        button("Card.TButton", T.surface, T.surface2, T.muted, pad=(10, 5))
        s.configure("TMenubutton", background=T.raised, foreground=T.text, bordercolor=T.border,
                    lightcolor=T.raised, darkcolor=T.raised, arrowcolor=T.muted, relief="flat",
                    padding=(px(12), px(7)), font=self.f_body)
        s.map("TMenubutton", background=[("disabled", T.surface2), ("active", "#303b4a")],
              foreground=[("disabled", T.faint)], arrowcolor=[("disabled", T.faint)])

        for name, field in (("TEntry", T.surface2), ("TCombobox", T.surface2)):
            s.configure(name, fieldbackground=field, foreground=T.text, insertcolor=T.text,
                        bordercolor=T.border, lightcolor=field, darkcolor=field,
                        background=T.raised, arrowcolor=T.muted, selectbackground=T.select,
                        selectforeground=T.text, padding=px(6), arrowsize=px(14))
            s.map(name, bordercolor=[("focus", T.accent)],
                  fieldbackground=[("readonly", field), ("disabled", T.surface)],
                  foreground=[("disabled", T.faint), ("readonly", T.text)],
                  selectbackground=[("readonly", field)], selectforeground=[("readonly", T.text)],
                  background=[("active", "#303b4a"), ("pressed", "#303b4a")],
                  arrowcolor=[("disabled", T.faint), ("active", T.text)])

        s.configure("Settings.TNotebook", background=T.surface, borderwidth=0, bordercolor=T.border,
                    lightcolor=T.surface, darkcolor=T.surface, tabmargins=(0, 0, 0, px(8)))
        s.configure("Settings.TNotebook.Tab", background=T.surface2, foreground=T.muted, borderwidth=0,
                    bordercolor=T.border, lightcolor=T.surface2, darkcolor=T.surface2,
                    padding=(px(12), px(6)), font=self.f_bold)
        s.map("Settings.TNotebook.Tab", background=[("selected", T.raised)], foreground=[("selected", T.text)],
              lightcolor=[("selected", T.raised)], darkcolor=[("selected", T.raised)])

        for name, bg in (("TCheckbutton", T.surface), ("Bar.TCheckbutton", T.bg), ("TRadiobutton", T.surface)):
            s.configure(name, background=bg, foreground=T.text, focuscolor=bg,
                        indicatorbackground=T.surface2, indicatorforeground=T.accent_text,
                        indicatormargin=(0, 0, px(8), 0), padding=px(2), indicatorsize=px(14))
            s.map(name, indicatorbackground=[("selected", T.accent), ("active", T.raised)],
                  background=[("active", bg)], foreground=[("disabled", T.faint)])

        s.configure("Treeview", background=T.surface, fieldbackground=T.surface, foreground=T.text,
                    rowheight=px(42), borderwidth=0, relief="flat", font=self.f_body)
        s.map("Treeview", background=[("selected", T.select)], foreground=[("selected", T.text)])
        s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        s.configure("Treeview.Heading", background=T.surface2, foreground=T.muted, relief="flat",
                    font=self.f_label, bordercolor=T.border, lightcolor=T.surface2,
                    darkcolor=T.surface2, padding=(px(10), px(7)))
        s.map("Treeview.Heading", background=[("active", T.raised)])

        for orient in ("Vertical", "Horizontal"):
            s.configure(f"{orient}.TScrollbar", background=T.raised, troughcolor=T.surface,
                        bordercolor=T.surface, lightcolor=T.raised, darkcolor=T.raised,
                        arrowcolor=T.muted, gripcount=0, arrowsize=px(12))
            s.map(f"{orient}.TScrollbar", background=[("active", "#38455a")])

        s.configure("Accent.Horizontal.TProgressbar", troughcolor=T.surface2, background=T.accent,
                    bordercolor=T.surface2, lightcolor=T.accent, darkcolor=T.accent,
                    thickness=px(6))


# --------------------------------------------------------------------------
# Small widget helpers
# --------------------------------------------------------------------------


def card(parent: tk.Misc, st: Style, **grid) -> tk.Frame:
    frame = tk.Frame(parent, bg=T.surface, highlightthickness=1, highlightbackground=T.border,
                     highlightcolor=T.border, bd=0)
    return frame


def label(parent, text="", fg=T.text, bg=T.surface, font=None, **kw) -> tk.Label:
    return tk.Label(parent, text=text, fg=fg, bg=bg, font=font, anchor="w", justify="left", **kw)


class Dot(tk.Canvas):
    """A colored status dot (drawn, so it never depends on font glyphs)."""

    def __init__(self, parent, st: Style, bg: str, size: int = 9):
        d = st.px(size)
        super().__init__(parent, width=d + 2, height=d + 2, bg=bg, highlightthickness=0, bd=0)
        self.oval = self.create_oval(1, 1, d + 1, d + 1, fill=T.faint, outline="")

    def configure(self, cnf=None, **kw):  # accept fg= like a Label
        if "fg" in kw:
            self.itemconfigure(self.oval, fill=kw.pop("fg"))
        return super().configure(cnf, **kw) if (cnf or kw) else None

    config = configure


class Chip(tk.Frame):
    """Status pill: colored dot + text."""

    def __init__(self, parent, st: Style, text: str):
        super().__init__(parent, bg=T.surface2, padx=st.px(10), pady=st.px(4),
                         highlightthickness=1, highlightbackground=T.border)
        self.dot = Dot(self, st, T.surface2)
        self.dot.pack(side="left", padx=(0, st.px(7)))
        self.text = tk.Label(self, text=text, bg=T.surface2, fg=T.muted, font=st.f_small)
        self.text.pack(side="left")

    def set(self, text: str, color: str) -> None:
        self.dot.configure(fg=color)
        self.text.configure(text=text, fg=T.text if color != T.faint else T.muted)


class ProgressLine(tk.Canvas):
    """A slim progress bar (ttk's ignores its thickness on some themes)."""

    def __init__(self, parent, st: Style, bg: str):
        super().__init__(parent, height=st.px(6), bg=T.surface2, highlightthickness=0, bd=0)
        self.bar = self.create_rectangle(0, 0, 0, st.px(6), fill=T.accent, outline="")
        self.value, self.anim, self.pos = 0.0, None, 0
        self.bind("<Configure>", lambda e: self.redraw())

    def configure(self, cnf=None, **kw):  # mimic ttk.Progressbar(mode=, value=)
        mode, value = kw.pop("mode", None), kw.pop("value", None)
        if mode == "determinate":
            self.stop()
        if value is not None:
            self.value = float(value)
            self.redraw()
        return super().configure(cnf, **kw) if (cnf or kw) else None

    config = configure

    def redraw(self):
        if self.anim is None:
            w = self.winfo_width()
            self.coords(self.bar, 0, 0, int(w * max(0.0, min(100.0, self.value)) / 100), self.winfo_height())

    def start(self, _interval=None):
        if self.anim is None:
            self._tick()

    def _tick(self):
        w = max(self.winfo_width(), 1)
        seg = w // 5
        self.pos = (self.pos + max(4, w // 90)) % (w + seg)
        self.coords(self.bar, self.pos - seg, 0, self.pos, self.winfo_height())
        self.anim = self.after(16, self._tick)

    def stop(self):
        if self.anim is not None:
            self.after_cancel(self.anim)
            self.anim = None
        self.redraw()


class DriveCard(tk.Frame):
    """A drive (or folder) in the sidebar: icon, name, storage bar."""

    def __init__(self, parent, app: "App", path: Path, name: str, sub: str, kind: str,
                 total: int = 0, free: int = 0, set_up: bool = False):
        st, px = app.st, app.st.px
        super().__init__(parent, bg=T.sidebar, highlightthickness=1, highlightbackground=T.sidebar,
                         padx=px(10), pady=px(9), cursor="hand2")
        self.app, self.path, self.selected = app, path, False
        self.icon = tk.Canvas(self, width=px(30), height=px(30), bg=T.sidebar, highlightthickness=0)
        self.icon.grid(row=0, column=0, rowspan=3, sticky="n", padx=(0, px(10)), pady=(px(2), 0))
        self._draw_icon(kind, px)
        self.name = tk.Label(self, text=name, bg=T.sidebar, fg=T.text, font=st.f_bold, anchor="w")
        self.name.grid(row=0, column=1, sticky="ew")
        self.sub = tk.Label(self, text=sub, bg=T.sidebar, fg=T.faint, font=st.f_small, anchor="w")
        self.sub.grid(row=1, column=1, sticky="ew")
        self.bar = None
        if total:
            used = max(0.0, min(1.0, (total - free) / total))
            self.bar = tk.Canvas(self, height=px(4), bg=T.raised, highlightthickness=0, bd=0)
            self.bar.grid(row=2, column=1, sticky="ew", pady=(px(6), px(2)))
            color = T.danger if used > 0.95 else T.warn if used > 0.85 else T.info
            self.bar.bind("<Configure>", lambda e, u=used, c=color: (
                self.bar.delete("all"), self.bar.create_rectangle(0, 0, int(e.width * u), e.height, fill=c, outline="")))
            self.space = tk.Label(self, text=f"{core.human_size(free)} free of {core.human_size(total)}",
                                  bg=T.sidebar, fg=T.faint, font=st.f_small, anchor="w")
            self.space.grid(row=3, column=1, sticky="ew")
        if set_up:
            self.badge = tk.Label(self, text="SET UP", bg=T.select, fg=T.accent, font=st.f_label, padx=px(5))
            self.badge.grid(row=1, column=2, sticky="e", padx=(px(6), 0))
        self.columnconfigure(1, weight=1)
        for w in self.winfo_children() + [self]:
            w.bind("<Button-1>", lambda e: app.select_root(self.path))
            w.bind("<Enter>", lambda e: self._paint(hover=True))
            w.bind("<Leave>", lambda e: self._paint(hover=False))

    def _draw_icon(self, kind: str, px) -> None:
        c, w = self.icon, px(30)
        if kind in ("folder", "shared folder"):
            c.create_rectangle(px(3), px(9), w - px(3), w - px(5), fill=T.warn, outline="")
            c.create_rectangle(px(3), px(6), px(13), px(10), fill=T.warn, outline="")
        else:  # a little USB stick / card
            c.create_rectangle(px(9), px(2), w - px(9), px(9), fill=T.muted, outline="")
            c.create_rectangle(px(6), px(8), w - px(6), w - px(2), fill=T.accent if kind != "fixed" else T.info,
                               outline="")
            c.create_rectangle(px(11), px(4), px(13), px(7), fill=T.sidebar, outline="")
            c.create_rectangle(w - px(13), px(4), w - px(11), px(7), fill=T.sidebar, outline="")

    def _paint(self, hover: bool = False) -> None:
        bg = T.surface2 if self.selected else (T.hover if hover else T.sidebar)
        self.configure(bg=bg, highlightbackground=T.accent if self.selected else bg)
        for w in (self.name, self.sub, self.icon) + ((self.space,) if self.bar else ()):
            w.configure(bg=bg)

    def set_selected(self, on: bool) -> None:
        self.selected = on
        self._paint()


class ScrollArea(tk.Frame):
    """A vertically scrolling area; put widgets in .inner."""

    def __init__(self, parent, bg: str):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self.window = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner.bind("<Configure>", lambda e: self._update())
        self.canvas.bind("<Configure>", lambda e: (self.canvas.itemconfigure(self.window, width=e.width),
                                                   self._update()))
        self.bind("<Enter>", lambda e: self._wheel(True))
        self.bind("<Leave>", lambda e: self._wheel(self._pointer_inside()))

    def _pointer_inside(self) -> bool:
        x, y = self.winfo_pointerxy()
        w = self.winfo_containing(x, y)
        while w is not None:
            if w is self:
                return True
            w = w.master
        return False

    def _update(self) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        needs = self.inner.winfo_reqheight() > self.canvas.winfo_height() > 1
        if needs and not self.bar.winfo_ismapped():
            self.bar.pack(side="right", fill="y", before=self.canvas)
        elif not needs and self.bar.winfo_ismapped():
            self.bar.pack_forget()
            self.canvas.yview_moveto(0)

    def _wheel(self, on: bool) -> None:
        if on:
            self.canvas.bind_all("<MouseWheel>", self._on_wheel)
            self.canvas.bind_all("<Button-4>", lambda e: self.canvas.yview_scroll(-2, "units"))
            self.canvas.bind_all("<Button-5>", lambda e: self.canvas.yview_scroll(2, "units"))
        else:
            for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.canvas.unbind_all(seq)

    def _on_wheel(self, event) -> None:
        if self.bar.winfo_ismapped():
            step = -1 if event.delta > 0 else 1
            self.canvas.yview_scroll(step * (1 if core.IS_MAC else 2), "units")


class SideTool(tk.Frame):
    """Status line for a helper tool in the sidebar (dot + name)."""

    def __init__(self, parent, st: Style, text: str, on_click):
        super().__init__(parent, bg=T.sidebar, cursor="hand2")
        self.dot = Dot(self, st, T.sidebar)
        self.dot.pack(side="left", padx=(0, st.px(8)))
        self.text = tk.Label(self, text=text, bg=T.sidebar, fg=T.muted, font=st.f_small, anchor="w")
        self.text.pack(side="left", fill="x")
        for w in (self, self.dot, self.text):
            w.bind("<Button-1>", lambda e: on_click())

    def set(self, text: str, color: str) -> None:
        self.dot.configure(fg=color)
        self.text.configure(text=text, fg=T.text if color == T.accent else T.muted)


class StatTile(tk.Frame):
    """A small summary box: big value, caption underneath."""

    def __init__(self, parent, st: Style, caption: str, clickable: bool = False):
        px = st.px
        super().__init__(parent, bg=T.surface, highlightthickness=1, highlightbackground=T.border,
                         padx=px(14), pady=px(10), cursor="hand2" if clickable else "")
        self.value = tk.Label(self, text="—", bg=T.surface, fg=T.text, font=st.f_h2, anchor="w")
        self.value.pack(fill="x")
        self.caption = tk.Label(self, text=caption, bg=T.surface, fg=T.muted, font=st.f_small, anchor="w")
        self.caption.pack(fill="x")

    def set(self, value: str, caption: Optional[str] = None, color: str = T.text) -> None:
        self.value.configure(text=value, fg=color)
        if caption is not None:
            self.caption.configure(text=caption)

    def on_click(self, fn) -> None:
        for w in (self, self.value, self.caption):
            w.bind("<Button-1>", lambda e: fn(e))


class Toast:
    """A notice that slides in at the bottom right and fades after a few seconds."""

    def __init__(self, app: "App", title: str, body: str = "", color: str = T.accent, seconds: float = 5):
        st, px = app.st, app.st.px
        host = app.main
        self.frame = tk.Frame(host, bg=T.raised, highlightthickness=1, highlightbackground=T.border,
                              padx=px(14), pady=px(10))
        tk.Frame(self.frame, bg=color, width=px(4)).pack(side="left", fill="y", padx=(0, px(10)))
        texts = tk.Frame(self.frame, bg=T.raised)
        texts.pack(side="left")
        tk.Label(texts, text=title, bg=T.raised, fg=T.text, font=st.f_bold, anchor="w").pack(fill="x")
        if body:
            tk.Label(texts, text=body, bg=T.raised, fg=T.muted, font=st.f_small, anchor="w",
                     justify="left", wraplength=px(300)).pack(fill="x")
        self.frame.place(relx=1.0, rely=1.0, x=-px(24), y=-px(130), anchor="se")
        self.frame.bind("<Button-1>", lambda e: self.close())
        app.root.after(int(seconds * 1000), self.close)

    def close(self) -> None:
        try:
            self.frame.destroy()
        except tk.TclError:
            pass


class Tooltip:
    def __init__(self, widget: tk.Widget, text: str, st: Style):
        self.widget, self.text, self.st, self.tip = widget, text, st, None
        widget.bind("<Enter>", self.show, add="+")
        widget.bind("<Leave>", self.hide, add="+")

    def show(self, _=None):
        if self.tip or not self.text:
            return
        x = self.widget.winfo_rootx() + self.st.px(8)
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + self.st.px(4)
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, bg=T.raised, fg=T.text, font=self.st.f_small,
                 padx=self.st.px(8), pady=self.st.px(4), justify="left",
                 wraplength=self.st.px(320)).pack()

    def hide(self, _=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None


# --------------------------------------------------------------------------
# Cover art
# --------------------------------------------------------------------------

try:  # Pillow is bundled in the apps; from source it's optional
    from PIL import Image, ImageDraw, ImageTk
    import PIL._tkinter_finder  # noqa: F401  (lets PyInstaller bundle Pillow's Tk bridge)
except Exception:  # pragma: no cover
    Image = None


class Covers:
    """Playlist cover thumbnails: from folder.jpg on the drive, a local cache,
    or downloaded from the public Spotify page in the background."""

    def __init__(self, app: "App"):
        self.app = app
        self.size = app.st.px(34)
        self.images: dict[str, object] = {}
        self.pending: set[str] = set()
        self.dir = core.app_settings_path().parent / "covers"
        self.ok = Image is not None
        try:
            self.placeholder = self._placeholder() if self.ok else None
        except Exception:  # Pillow present but can't talk to Tk: run without covers
            self.ok, self.placeholder = False, None

    @property
    def enabled(self) -> bool:
        return self.ok

    def _rounded(self, img, size: int):
        img = img.convert("RGB")
        img.thumbnail((size * 2, size * 2))
        w, h = img.size
        side = min(w, h)
        img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2)).resize((size, size))
        mask = Image.new("L", (size * 4, size * 4), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, size * 4 - 1, size * 4 - 1), radius=size // 2, fill=255)
        out = Image.new("RGBA", (size, size))
        out.paste(img, (0, 0), mask.resize((size, size)))
        return out

    def _placeholder(self):
        base = Image.new("RGB", (64, 64), T.raised)
        d = ImageDraw.Draw(base)
        d.ellipse((18, 38, 32, 50), fill=T.faint)
        d.rectangle((28, 14, 32, 44), fill=T.faint)
        d.polygon([(28, 14), (46, 10), (46, 18), (28, 22)], fill=T.faint)
        return ImageTk.PhotoImage(self._rounded(base, self.size))

    def photo_from_bytes(self, data: bytes, size: int):
        if not self.ok or not data:
            return None
        try:
            import io

            return ImageTk.PhotoImage(self._rounded(Image.open(io.BytesIO(data)), size))
        except Exception:
            return None

    def remember(self, pid: str, data: bytes) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / f"{pid}.jpg").write_bytes(data)
        except OSError:
            pass
        self.images.pop(pid, None)

    def get(self, cfg: core.DriveConfig, playlist: core.Playlist):
        if not self.ok:
            return None
        pid = core.parse_playlist_id(playlist.url) or playlist.folder
        if pid in self.images:
            return self.images[pid]
        for path in (cfg.playlist_dir(playlist) / core.COVER_NAMES[0], self.dir / f"{pid}.jpg"):
            try:
                if path.is_file():
                    photo = self.photo_from_bytes(path.read_bytes(), self.size)
                    if photo:
                        self.images[pid] = photo
                        return photo
            except OSError:
                pass
        if pid not in self.pending:
            self.pending.add(pid)

            def download():
                info = core.fetch_playlist_info(pid)
                return core._http_get(info["image"]) if info.get("image") else None

            def done(data):
                if data:
                    self.remember(pid, data)
                    self.app.refresh_thumbs()

            self.app.run_bg(download, done)
        return self.placeholder


# --------------------------------------------------------------------------
# Dialogs
# --------------------------------------------------------------------------


class Dialog(tk.Toplevel):
    """Themed modal dialog. Subclasses fill self.body and self.buttons."""

    def __init__(self, app: "App", title: str, heading: str = "", subtitle: str = "",
                 width: int = 460):
        super().__init__(app.root)
        self.app, self.st, self.result = app, app.st, None
        px = self.st.px
        self.withdraw()
        self.title(title)
        self.configure(bg=T.surface)
        self.transient(app.root)
        self.resizable(False, False)
        try:
            self.iconphoto(False, app.icon)
        except tk.TclError:
            pass
        outer = tk.Frame(self, bg=T.surface, padx=px(24), pady=px(20), highlightthickness=1,
                         highlightbackground=T.border)
        outer.pack(fill="both", expand=True)
        if heading:
            label(outer, heading, font=self.st.f_h2).pack(fill="x")
        if subtitle:
            label(outer, subtitle, fg=T.muted, wraplength=px(width)).pack(fill="x", pady=(px(4), 0))
        self.body = tk.Frame(outer, bg=T.surface)
        self.body.pack(fill="both", expand=True, pady=(px(14), 0))
        self.buttons = tk.Frame(outer, bg=T.surface)
        self.buttons.pack(fill="x", pady=(px(18), 0))
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", lambda e: self.cancel())

    def add_button(self, text: str, command: Callable, style: str = "TButton") -> ttk.Button:
        b = ttk.Button(self.buttons, text=text, command=command, style=style)
        b.pack(side="right", padx=(self.st.px(8), 0))
        return b

    def field_label(self, parent, text: str) -> None:
        label(parent, text.upper(), fg=T.muted, font=self.st.f_label).pack(fill="x", pady=(self.st.px(10), self.st.px(4)))

    def cancel(self) -> None:
        self.result = None
        self.destroy()

    def show(self):
        self.update_idletasks()
        parent = self.app.root
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 3)
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.deiconify()
        dark_title_bar(self)
        try:
            self.wait_visibility()
            self.grab_set()
        except tk.TclError:
            pass
        self.focus_set()
        self.app.dialog_opened(self)
        self.wait_window()
        return self.result


class ConfirmDialog(Dialog):
    def __init__(self, app, title, message, details=None, ok_text="OK", cancel_text="Cancel",
                 danger=False, default=False):
        super().__init__(app, title, heading=title, subtitle=message)
        px = self.st.px
        if details:
            box = tk.Frame(self.body, bg=T.surface2, highlightthickness=1, highlightbackground=T.border)
            box.pack(fill="both", expand=True)
            lb = tk.Listbox(box, bg=T.surface2, fg=T.text, bd=0, highlightthickness=0,
                            selectbackground=T.select, activestyle="none", height=min(10, len(details)),
                            font=self.st.f_small)
            sb = ttk.Scrollbar(box, orient="vertical", command=lb.yview)
            lb.configure(yscrollcommand=sb.set)
            lb.pack(side="left", fill="both", expand=True, padx=px(8), pady=px(6))
            if len(details) > 10:
                sb.pack(side="right", fill="y")
            for item in details:
                lb.insert("end", f"  {item}")
        ok = self.add_button(ok_text, self.accept, "Danger.TButton" if danger else "Accent.TButton")
        cancel = self.add_button(cancel_text, self.cancel)
        (ok if default else cancel).focus_set()
        self.bind("<Return>", lambda e: self.accept() if default else None)

    def accept(self):
        self.result = True
        self.destroy()


class TextPromptDialog(Dialog):
    def __init__(self, app, title, heading, prompt, initial="", ok_text="Save"):
        super().__init__(app, title, heading=heading)
        self.field_label(self.body, prompt)
        self.var = tk.StringVar(value=initial)
        entry = ttk.Entry(self.body, textvariable=self.var, width=46)
        entry.pack(fill="x")
        entry.focus_set()
        entry.select_range(0, "end")
        self.add_button(ok_text, self.accept, "Accent.TButton")
        self.add_button("Cancel", self.cancel)
        self.bind("<Return>", lambda e: self.accept())

    def accept(self):
        if self.var.get().strip():
            self.result = self.var.get().strip()
            self.destroy()


class DriveSetupDialog(Dialog):
    def __init__(self, app, root: Path):
        super().__init__(app, "Set up drive", heading="Set up this drive",
                         subtitle=f"MusicDriveSync will keep its settings in a small file on {root}, "
                                  "so the drive remembers its playlists on any computer.")
        self.field_label(self.body, "Folder for your music")
        self.folder = tk.StringVar(value="Music")
        ttk.Entry(self.body, textvariable=self.folder, width=40).pack(fill="x")
        label(self.body, "Leave empty to put playlist folders at the top of the drive.",
              fg=T.faint, font=self.st.f_small).pack(fill="x", pady=(self.st.px(4), 0))
        self.field_label(self.body, "Audio format")
        self.fmt = tk.StringVar(value="mp3")
        ttk.Combobox(self.body, textvariable=self.fmt, values=core.AUDIO_FORMATS, state="readonly",
                     width=10).pack(anchor="w")
        label(self.body, "MP3 plays on almost every device. M4A/Opus sound better at the same size.",
              fg=T.faint, font=self.st.f_small).pack(fill="x", pady=(self.st.px(4), 0))
        self.add_button("Set up drive", self.accept, "Accent.TButton").focus_set()
        self.add_button("Cancel", self.cancel)
        self.bind("<Return>", lambda e: self.accept())

    def accept(self):
        self.result = (self.folder.get(), self.fmt.get())
        self.destroy()


class AddPlaylistDialog(Dialog):
    def __init__(self, app, cfg: core.DriveConfig):
        super().__init__(app, "Add playlist", heading="Add a Spotify playlist",
                         subtitle="In Spotify, open the playlist, choose ⋯ → Share → Copy link to "
                                  "playlist, then paste it here.")
        self.cfg = cfg
        px = self.st.px
        self.field_label(self.body, "Playlist link")
        self.url = tk.StringVar()
        self.url_entry = ttk.Entry(self.body, textvariable=self.url, width=56)
        self.url_entry.pack(fill="x")
        found = tk.Frame(self.body, bg=T.surface)
        found.pack(fill="x", pady=(px(6), 0))
        self.cover = tk.Label(found, bg=T.surface)
        self.cover.pack(side="left")
        self.status = label(found, " ", fg=T.faint, font=self.st.f_small)
        self.status.pack(side="left", fill="x", padx=(px(2), 0))
        self.cover_photo = None

        self.field_label(self.body, "Folder name on the drive")
        self.folder = tk.StringVar()
        self.folder_entry = ttk.Entry(self.body, textvariable=self.folder, width=56)
        self.folder_entry.pack(fill="x")
        self.folder_edited = False
        self.folder_entry.bind("<Key>", lambda e: setattr(self, "folder_edited", True))

        self.sync_now = tk.BooleanVar(value=True)
        ttk.Checkbutton(self.body, text="Download it right away", variable=self.sync_now).pack(
            anchor="w", pady=(px(14), 0))

        self.ok = self.add_button("Add playlist", self.accept, "Accent.TButton")
        self.add_button("Cancel", self.cancel)
        self.bind("<Return>", lambda e: self.accept())
        self.playlist_id: Optional[str] = None
        self.title_found: Optional[str] = None
        self._lookup_token = 0
        self.url.trace_add("write", lambda *a: self.on_url())

        # Pre-fill from the clipboard when it holds a playlist link.
        try:
            clip = app.root.clipboard_get()
            if core.parse_playlist_id(clip or ""):
                self.url.set(clip.strip())
        except tk.TclError:
            pass
        self.on_url()
        self.url_entry.focus_set()

    def on_url(self):
        pid = core.parse_playlist_id(self.url.get())
        self.playlist_id, self.title_found = pid, None
        self._lookup_token += 1
        if not self.url.get().strip():
            self.set_status(" ", T.faint)
            self.ok.state(["disabled"])
            return
        if not pid:
            self.set_status("That isn't a Spotify playlist link yet.", T.warn)
            self.ok.state(["disabled"])
            return
        existing = core.find_existing(self.cfg, pid)
        if existing:
            self.set_status(f"Already on this drive as “{existing.folder}”.", T.warn)
            self.ok.state(["disabled"])
            return
        self.ok.state(["!disabled"])
        if not self.folder_edited:
            self.folder.set(f"Playlist {pid[:8]}")
        self.set_status("Looking up the playlist name…", T.muted)
        token = self._lookup_token
        def lookup():
            info = core.fetch_playlist_info(pid)
            info["cover"] = core._http_get(info["image"]) if info.get("image") else None
            return info

        self.cover.configure(image="")
        self.app.run_bg(lookup, lambda info: self.got_title(token, info or {}))

    def got_title(self, token, info: dict):
        if token != self._lookup_token or not self.winfo_exists():
            return
        title = info.get("title")
        self.title_found = title
        if info.get("cover"):
            self.app.covers.remember(self.playlist_id, info["cover"])
            self.cover_photo = self.app.covers.photo_from_bytes(info["cover"], self.st.px(56))
            if self.cover_photo:
                self.cover.configure(image=self.cover_photo)
                self.status.pack_configure(padx=(self.st.px(10), 0))
        if title:
            self.set_status(f"✔  {title}", T.accent)
            if not self.folder_edited:
                self.folder.set(core.safe_folder_name(title))
        else:
            self.set_status("Couldn't read the name (private or offline). You can still add it.", T.muted)

    def set_status(self, text, color):
        if self.winfo_exists():
            self.status.configure(text=text, fg=color)

    def accept(self):
        if not self.playlist_id or "disabled" in self.ok.state():
            return
        self.result = (self.playlist_id, self.title_found,
                       self.folder.get().strip() or f"Playlist {self.playlist_id[:8]}",
                       self.sync_now.get())
        self.destroy()


class RemoveDialog(Dialog):
    def __init__(self, app, cfg: core.DriveConfig, playlist: core.Playlist):
        tracks = core.count_tracks(cfg.playlist_dir(playlist))
        super().__init__(app, "Remove playlist", heading=f"Stop syncing “{playlist.name}”?",
                         subtitle="It will no longer be updated. Its songs stay on the drive unless "
                                  "you tick the box below.")
        self.delete = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.body, variable=self.delete,
                        text=f"Also delete the folder “{playlist.folder}” and its {tracks} song(s)").pack(anchor="w")
        self.add_button("Remove", self.accept, "Danger.TButton")
        self.add_button("Cancel", self.cancel).focus_set()

    def accept(self):
        self.result = self.delete.get()
        self.destroy()


class SettingsDialog(Dialog):
    """Two tabs: settings saved on the drive, and settings for this computer."""

    def __init__(self, app, tab: str = "drive"):
        super().__init__(app, "Settings", heading="Settings", width=520)
        s, px, cfg = app.settings, self.st.px, app.cfg
        self.cfg = cfg
        nb = ttk.Notebook(self.body, style="Settings.TNotebook")
        nb.pack(fill="both", expand=True)
        drive_tab = tk.Frame(nb, bg=T.surface, padx=px(4), pady=px(6))
        pc_tab = tk.Frame(nb, bg=T.surface, padx=px(4), pady=px(6))
        nb.add(drive_tab, text="  This drive  ")
        nb.add(pc_tab, text="  This computer  ")

        # ---- This drive ----
        if cfg:
            label(drive_tab, f"Saved on {cfg.root}, so they travel with the drive.", fg=T.faint,
                  font=self.st.f_small).pack(fill="x")
            row = tk.Frame(drive_tab, bg=T.surface)
            row.pack(fill="x")
            self.fmt = tk.StringVar(value=cfg.audio_format)
            self.bitrate = tk.StringVar(value=cfg.bitrate)
            self.naming = tk.StringVar(value=core.NAMING.get(cfg.naming, ("Custom", ""))[0])
            intervals = [core.human_interval(m) for m in core.SYNC_INTERVALS]
            self.every = tk.StringVar(value=core.human_interval(cfg.sync_every))
            for col, (title, var, values, width) in enumerate((
                ("Format", self.fmt, core.AUDIO_FORMATS, 6),
                ("Quality", self.bitrate, core.BITRATES, 6),
                ("File names", self.naming, [v[0] for v in core.NAMING.values()], 13),
                ("Auto-sync", self.every, intervals, 12),
            )):
                cell = tk.Frame(row, bg=T.surface)
                cell.grid(row=0, column=col, sticky="w", padx=(0, px(12)))
                self.field_label(cell, title)
                ttk.Combobox(cell, textvariable=var, values=values, state="readonly", width=width).pack(anchor="w")
            self.flags = {name: tk.BooleanVar(value=getattr(cfg, name)) for name in cfg.BOOL_OPTIONS}
            self.check(drive_tab, "simple_names", "Simple file names (A–Z, 0–9) for older MP3 players")

            self.field_label(drive_tab, "Songs removed from a playlist on Spotify")
            self.removed = tk.StringVar(value=cfg.removed_songs)
            for key, text in core.REMOVED_POLICIES.items():
                ttk.Radiobutton(drive_tab, text=text, value=key, variable=self.removed).pack(anchor="w", pady=px(1))

            self.field_label(drive_tab, "Cover art")
            label(drive_tab, "Album art is always built into every song.", fg=T.faint,
                  font=self.st.f_small).pack(fill="x")
            self.check(drive_tab, "save_cover", "Save each playlist's cover as folder.jpg (players show it for the folder)")
            self.check(drive_tab, "playlist_album", "Show each playlist as one album, with the playlist cover as its art")

            self.field_label(drive_tab, "Extras")
            self.check(drive_tab, "m3u", "Make a playlist file (.m3u8) in each folder for your player")
            self.check(drive_tab, "lyrics", "Save synced lyrics (.lrc) when available")
            self.check(drive_tab, "skip_explicit", "Skip explicit songs")
        else:
            label(drive_tab, "Choose a drive first; its settings are stored on the drive itself.",
                  fg=T.muted, wraplength=px(460)).pack(fill="x", pady=px(20))

        # ---- This computer ----
        label(pc_tab, "Saved on this computer only, never on your drives.", fg=T.faint,
              font=self.st.f_small).pack(fill="x")
        self.field_label(pc_tab, "Syncing")
        self.auto_sync = tk.BooleanVar(value=s.auto_sync)
        ttk.Checkbutton(pc_tab, text="Sync automatically when a set-up drive is plugged in",
                        variable=self.auto_sync).pack(anchor="w", pady=px(2))
        speed = tk.Frame(pc_tab, bg=T.surface)
        speed.pack(fill="x", pady=(px(6), 0))
        label(speed, "Download", fg=T.text).pack(side="left")
        self.threads = tk.StringVar(value=str(s.threads))
        ttk.Combobox(speed, textvariable=self.threads, values=[str(n) for n in range(1, 9)],
                     state="readonly", width=3).pack(side="left", padx=px(8))
        label(speed, "songs at a time (lower it if YouTube blocks you)", fg=T.muted, font=self.st.f_small).pack(side="left")

        self.field_label(pc_tab, "Spotify API keys (optional)")
        label(pc_tab, "If syncs stall with a “rate/request limit” message, create your own free keys and "
                      "paste them here.", fg=T.muted, font=self.st.f_small, wraplength=px(480)).pack(fill="x")
        grid = tk.Frame(pc_tab, bg=T.surface)
        grid.pack(fill="x", pady=(px(6), 0))
        self.cid = tk.StringVar(value=s.client_id)
        self.secret = tk.StringVar(value=s.client_secret)
        for r, (text, var, show) in enumerate((("Client ID", self.cid, ""), ("Client secret", self.secret, "•"))):
            label(grid, text, fg=T.muted, font=self.st.f_small).grid(row=r, column=0, sticky="w", padx=(0, px(10)), pady=px(3))
            ttk.Entry(grid, textvariable=var, show=show, width=44).grid(row=r, column=1, sticky="ew", pady=px(3))
        grid.columnconfigure(1, weight=1)
        link = label(pc_tab, "Create keys at developer.spotify.com/dashboard  ↗", fg=T.info,
                     font=self.st.f_small, cursor="hand2")
        link.pack(fill="x", pady=(px(2), 0))
        link.bind("<Button-1>", lambda e: webbrowser.open("https://developer.spotify.com/dashboard"))

        self.field_label(pc_tab, "YouTube Music cookies file (optional)")
        label(pc_tab, "Only needed if many songs fail with “sign in to confirm you're not a bot”.",
              fg=T.muted, font=self.st.f_small, wraplength=px(480)).pack(fill="x")
        row = tk.Frame(pc_tab, bg=T.surface)
        row.pack(fill="x", pady=(px(6), 0))
        self.cookie = tk.StringVar(value=s.cookie_file)
        ttk.Entry(row, textvariable=self.cookie).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Browse…", style="Small.TButton", command=self.pick_cookie).pack(side="left", padx=(px(8), 0))

        if tab == "computer" or not cfg:
            nb.select(1)
        self.add_button("Save", self.accept, "Accent.TButton")
        self.add_button("Cancel", self.cancel)

    def check(self, parent, name: str, text: str) -> None:
        ttk.Checkbutton(parent, text=text, variable=self.flags[name]).pack(anchor="w", pady=self.st.px(1))

    def pick_cookie(self):
        path = filedialog.askopenfilename(parent=self, title="Choose cookies.txt",
                                          filetypes=[("Cookie files", "*.txt"), ("All files", "*")])
        if path:
            self.cookie.set(path)

    def accept(self):
        cfg = self.cfg
        if cfg:
            naming = next((k for k, (t, _) in core.NAMING.items() if t == self.naming.get()), cfg.naming)
            renames = (self.fmt.get() != cfg.audio_format or naming != cfg.naming
                       or self.flags["simple_names"].get() != cfg.simple_names)
            if renames and any(p.last_synced for p in cfg.playlists):
                if not ConfirmDialog(self.app, "Re-download songs?",
                                     "Changing the format or file names means songs download again under "
                                     "the new names. Files already on the drive stay where they are.",
                                     ok_text="Change it").show():
                    return
            cfg.audio_format, cfg.bitrate, cfg.naming = self.fmt.get(), self.bitrate.get(), naming
            cfg.removed_songs = self.removed.get()
            cfg.sync_every = next((m for m in core.SYNC_INTERVALS if core.human_interval(m) == self.every.get()),
                                  cfg.sync_every)
            for name, var in self.flags.items():
                setattr(cfg, name, var.get())
            try:
                cfg.save()
            except OSError as exc:
                self.app.log(f"✖ Could not save drive settings: {exc}", "err")
        s = self.app.settings
        s.client_id, s.client_secret, s.cookie_file = self.cid.get().strip(), self.secret.get().strip(), self.cookie.get().strip()
        s.auto_sync, s.threads = self.auto_sync.get(), int(self.threads.get() or 4)
        s.save()
        self.result = True
        self.destroy()


class ToolsDialog(Dialog):
    """Shows spotDL / FFmpeg / Deno status and installs what's missing."""

    def __init__(self, app):
        super().__init__(app, "Setup & tools", heading="Setup & tools",
                         subtitle="MusicDriveSync uses these free tools to find songs and save them "
                                  "as audio files.", width=520)
        px = self.st.px
        self.rows = tk.Frame(self.body, bg=T.surface)
        self.rows.pack(fill="x")
        self.widgets = {}
        for key, name, desc in (("spotdl", "spotDL", "Finds each song and downloads it. Required."),
                                ("ffmpeg", "FFmpeg", "Converts audio to your format. Required."),
                                ("deno", "Deno", "Gets downloads past YouTube's checks. Strongly recommended.")):
            row = tk.Frame(self.rows, bg=T.surface2, padx=px(12), pady=px(10),
                           highlightthickness=1, highlightbackground=T.border)
            row.pack(fill="x", pady=(0, px(8)))
            dot = Dot(row, self.st, T.surface2, size=11)
            dot.pack(side="left", padx=(0, px(12)))
            texts = tk.Frame(row, bg=T.surface2)
            texts.pack(side="left", fill="x", expand=True)
            tk.Label(texts, text=name, bg=T.surface2, fg=T.text, font=self.st.f_bold, anchor="w").pack(fill="x")
            detail = tk.Label(texts, text=desc, bg=T.surface2, fg=T.muted, font=self.st.f_small,
                              anchor="w", justify="left", wraplength=px(300))
            detail.pack(fill="x")
            button = ttk.Button(row, text="…", style="Small.TButton")
            button.pack(side="right")
            self.widgets[key] = (dot, detail, button, desc)

        self.field_label(self.body, "Output")
        box = tk.Frame(self.body, bg=T.bg, highlightthickness=1, highlightbackground=T.border)
        box.pack(fill="both", expand=True)
        self.log = tk.Text(box, height=8, width=70, bg=T.bg, fg=T.muted, bd=0, highlightthickness=0,
                           font=self.st.f_mono, wrap="word", padx=px(8), pady=px(6), state="disabled")
        self.log.pack(fill="both", expand=True)
        self.recheck = self.add_button("Re-check", self.refresh)
        self.add_button("Close", self.cancel, "Accent.TButton")
        self.busy = False
        self.refresh()

    def write(self, line: str):
        if not self.winfo_exists():
            return
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def refresh(self):
        for key in self.widgets:
            dot, detail, button, desc = self.widgets[key]
            dot.configure(fg=T.faint)
            detail.configure(text="Checking…")
            button.state(["disabled"])
        self.app.check_tools(self.show_status)

    def show_status(self, status: dict):
        if not self.winfo_exists():
            return
        spotdl_cmd = status["spotdl"]
        py_install = status.get("py_install")

        def set_row(key, found, text, action_text=None, action=None, optional=False):
            dot, detail, button, desc = self.widgets[key]
            dot.configure(fg=T.accent if found else (T.faint if optional else T.danger))
            detail.configure(text=text)
            if action and not self.busy:
                button.configure(text=action_text, command=action)
                button.state(["!disabled"])
                button.pack(side="right")
            elif action_text:
                button.configure(text=action_text)
                button.state(["disabled"])
                button.pack(side="right")
            else:
                button.pack_forget()

        install = status.get("install_steps")
        if spotdl_cmd:
            set_row("spotdl", True, f"Version {status['spotdl_version']}  ·  {' '.join(spotdl_cmd)}",
                    "Update", (lambda: self.run(install, "Updating spotDL")) if install else None)
        elif install:
            set_row("spotdl", False, "Not installed. Click Install (takes a minute).", "Install",
                    lambda: self.run(install, "Installing spotDL"))
        elif py_install:
            set_row("spotdl", False, "spotDL needs Python, which isn't installed. Install Python first, "
                                     "then install spotDL.", "Install Python",
                    lambda: self.run([py_install], "Installing Python"))
        elif core.IS_MAC:
            set_row("spotdl", False, "spotDL needs Python. Install it from python.org (or Homebrew), "
                                     "then click Re-check.",
                    "Get Python", lambda: webbrowser.open("https://www.python.org/downloads/macos/"))
        else:
            set_row("spotdl", False, "spotDL needs Python 3.10 or newer. Get it from python.org (tick "
                                     "“Add python.exe to PATH”), then click Re-check.",
                    "Get Python", lambda: webbrowser.open("https://www.python.org/downloads/"))

        ffmpeg = status["ffmpeg"]
        if ffmpeg:
            set_row("ffmpeg", True, ffmpeg)
        elif spotdl_cmd:
            set_row("ffmpeg", False, "Not found. spotDL can download a private copy.", "Download",
                    lambda: self.run([spotdl_cmd + ["--download-ffmpeg"]], "Downloading FFmpeg"))
        else:
            set_row("ffmpeg", False, "Install spotDL first, then download FFmpeg here.", "Download")

        deno = status["deno"]
        if deno:
            set_row("deno", True, deno)
        elif spotdl_cmd:
            set_row("deno", False, "Not installed. Without it, YouTube often refuses downloads.", "Download",
                    lambda: self.run([spotdl_cmd + ["--download-deno"]], "Downloading Deno"), optional=True)
            self.widgets["deno"][0].configure(fg=T.warn)
        else:
            set_row("deno", False, "Recommended. Available after spotDL is installed.", "Download", optional=True)

    def run(self, steps: Optional[list[list[str]]], title: str):
        if not steps or self.busy:
            return
        self.busy = True
        self.recheck.state(["disabled"])
        for key in self.widgets:
            self.widgets[key][2].state(["disabled"])
        self.write(f"── {title} ──")
        cmd = steps[-1]

        def work():
            return core.run_steps(steps, lambda line: self.app.post(lambda l=line: self.write(l)))

        def done(code):
            self.busy = False
            if self.winfo_exists():
                self.recheck.state(["!disabled"])
                self.write("✔ Done." if code == 0 else f"✖ Failed (exit code {code}).")
                if code != 0 and core.IS_LINUX and "pip" in " ".join(cmd):
                    self.write("Tip: in a terminal run  sudo apt install pipx  then click Install again.")
                elif code != 0 and core.IS_MAC and "pip" in " ".join(cmd):
                    self.write("Tip: install Homebrew (brew.sh), run  brew install pipx  then click Install again.")
                self.refresh()

        self.app.run_bg(work, done)


# --------------------------------------------------------------------------
# Bridge between the sync engine (worker thread) and the window
# --------------------------------------------------------------------------


class GuiUI:
    """Implements the engine's UI interface by posting to the Tk thread."""

    capture = True
    interactive = True

    def __init__(self, app: "App"):
        self.app = app
        self.cancelled = False
        self.proc: Optional[subprocess.Popen] = None
        self.index, self.count = 0, 1
        self.skipped = 0
        self.hinted = False

    def _log(self, text: str, tag: str) -> None:
        self.app.post(lambda: self.app.log(text, tag))

    def header(self, title):
        if self.skipped:
            self._log(f"{self.skipped} song(s) were already on the drive.", "faint")
            self.skipped = 0
        self._log(title, "header")

    def info(self, msg):
        self._log(msg, "info")

    def ok(self, msg):
        if self.skipped:
            self._log(f"{self.skipped} song(s) were already on the drive.", "faint")
            self.skipped = 0
        self._log("✔ " + msg, "ok")

    def warn(self, msg):
        self._log("! " + msg, "warn")

    def err(self, msg):
        self._log("✖ " + msg, "err")

    def output(self, line: str, kind: str) -> None:
        if kind == "song":
            text = re.sub(r": (Downloading|Converting|Embedding metadata|Processing|Done)$", r"  —  \1", line)
            self.app.post(lambda: self.app.set_detail(text))
        elif kind == "downloaded":
            self.app.new_songs += 1  # only read on the Tk thread after the sync ends
            m = re.match(r'Downloaded "(.*)":', line)
            self._log("↓ " + (m.group(1) if m else line), "ok")
        elif kind == "skipped":
            self.skipped += 1
        elif kind in ("progress", "found", "ratelimit"):
            pass
        elif kind == "deleted":
            self._log(line, "warn")
        elif kind == "error":
            self._log(line, "err")
            if "YT-DLP download error" in line and not self.app.tool_status.get("deno") and not self.hinted:
                self.hinted = True
                self._log("! Tip: install Deno in Setup & tools; it fixes most YouTube download errors.", "warn")
        else:
            self._log(line, "faint")

    def progress(self, done: int, total: int) -> None:
        self.app.post(lambda: self.app.set_progress(self.index, self.count, done, total))

    def playlist_started(self, index, count, playlist):
        self.index, self.count, self.skipped = index, count, 0
        self.app.post(lambda: self.app.set_status(f"Playlist {index + 1} of {count}  ·  {playlist.name}"))
        self.app.post(lambda: self.app.set_progress(index, count, 0, 0))

    def set_process(self, proc):
        self.proc = proc

    def confirm(self, prompt, default=False, details=None, danger=False) -> bool:
        if self.cancelled:
            return False
        done, box = threading.Event(), {}

        def ask():
            box["answer"] = ConfirmDialog(self.app, "Clean up removed songs" if danger else "Confirm",
                                          prompt, details=details,
                                          ok_text=f"Delete {len(details)} song(s)" if (danger and details) else "Yes",
                                          cancel_text="Keep them" if danger else "No",
                                          danger=danger, default=default).show()
            done.set()

        self.app.post(ask)
        done.wait()
        return bool(box.get("answer"))

    def cancel(self):
        self.cancelled = True
        core.kill_tree(self.proc)


# --------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------


class App:
    def __init__(self, root: tk.Tk, path: Optional[str] = None, smoke_test: Optional[float] = None):
        self.root = root
        self.smoke_test = smoke_test
        self.errors: list[str] = []
        root.report_callback_exception = self.on_tk_error
        self.st = Style(root)
        self.covers = Covers(self)
        self.icon = tk.PhotoImage(data=ICON_64)
        self.icon_small = tk.PhotoImage(data=ICON_28)
        root.iconphoto(True, self.icon)
        root.title(core.APP_NAME)
        px = self.st.px
        x0, y0, work_w, work_h = work_area(root)
        title_bar = px(40)
        width = min(px(1060), work_w - px(24))
        height = min(px(800), work_h - title_bar - px(12))
        x = x0 + max(0, (work_w - width) // 2)
        y = y0 + max(0, (work_h - height - title_bar) // 2)
        root.geometry(f"{width}x{height}+{x}+{y}")
        root.minsize(min(px(780), width), min(px(540), height))

        self.queue: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self.settings = core.AppSettings.load()
        self.tools: Optional[core.Tools] = None
        self.tool_status: dict = {}
        self.cfg: Optional[core.DriveConfig] = None
        self.drives: list[core.Drive] = []
        self.custom_roots: list[Path] = []
        self.choices: list[Path] = []
        self.busy = False
        self.sync_ui: Optional[GuiUI] = None
        self.initial_path = path
        self.scanning = False
        self.total_songs = 0
        self.drive_cards: dict = {}
        self.auto_hold_until = datetime.min
        self.new_songs = 0

        self.build()
        dark_title_bar(root)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(40, self.drain)
        root.after(100, self.startup)
        if smoke_test:
            root.after(int(smoke_test * 1000), self.root.destroy)

    # ---------- plumbing ----------

    def post(self, fn: Callable[[], None]) -> None:
        self.queue.put(fn)

    def drain(self) -> None:
        try:
            for _ in range(200):
                self.queue.get_nowait()()
        except queue.Empty:
            pass
        except Exception as exc:  # keep the loop alive no matter what
            self.on_tk_error(type(exc), exc, exc.__traceback__)
        if self.root.winfo_exists():
            self.root.after(40, self.drain)

    def run_bg(self, work: Callable[[], object], done: Optional[Callable[[object], None]] = None) -> None:
        def runner():
            try:
                result = work()
            except Exception as exc:
                result = None
                self.post(lambda e=exc: self.log(f"✖ {e}", "err"))
            if done:
                self.post(lambda: done(result))

        threading.Thread(target=runner, daemon=True).start()

    def on_tk_error(self, exc_type, exc, tb) -> None:
        import traceback

        text = "".join(traceback.format_exception(exc_type, exc, tb))
        self.errors.append(text)
        sys.stderr.write(text)
        try:
            self.log(f"✖ Something went wrong: {exc}", "err")
        except Exception:
            pass

    def dialog_opened(self, dialog: tk.Toplevel) -> None:
        if self.smoke_test:  # never block an automated run on a dialog
            self.root.after(int(self.smoke_test * 1000) - 300, lambda: dialog.winfo_exists() and dialog.destroy())

    # ---------- layout ----------

    def build(self) -> None:
        st, px, r = self.st, self.st.px, self.root
        r.columnconfigure(2, weight=1)
        r.rowconfigure(0, weight=1)

        # ===== Sidebar: brand, drives, helper tools =====
        side = tk.Frame(r, bg=T.sidebar, width=px(252))
        side.grid(row=0, column=0, sticky="nsew")
        side.pack_propagate(False)
        tk.Frame(r, bg=T.border, width=1).grid(row=0, column=1, sticky="ns")

        brand = tk.Frame(side, bg=T.sidebar, padx=px(18), pady=px(18))
        brand.pack(fill="x")
        tk.Label(brand, image=self.icon_small, bg=T.sidebar).pack(side="left", padx=(0, px(10)))
        names = tk.Frame(brand, bg=T.sidebar)
        names.pack(side="left")
        label(names, core.APP_NAME, bg=T.sidebar, font=st.f_h2).pack(anchor="w")
        label(names, f"by {core.APP_AUTHOR}", bg=T.sidebar, fg=T.faint, font=st.f_small).pack(anchor="w")

        head = tk.Frame(side, bg=T.sidebar, padx=px(18))
        head.pack(fill="x", pady=(px(6), px(6)))
        label(head, "DRIVES", bg=T.sidebar, fg=T.faint, font=st.f_label).pack(side="left")
        self.btn_rescan = ttk.Button(head, text="Rescan", style="Side.TButton",
                                     command=lambda: self.scan_drives(user=True))
        self.btn_rescan.pack(side="right")
        bottom = tk.Frame(side, bg=T.sidebar, padx=px(10), pady=px(14))
        bottom.pack(side="bottom", fill="x")  # packed first so it always stays visible
        self.btn_browse = ttk.Button(side, text="+  Choose folder…", style="Side.TButton", command=self.browse)
        self.btn_browse.pack(side="bottom", fill="x", padx=px(10), pady=(px(4), 0))
        Tooltip(self.btn_browse, "Use any folder: a player that only shows up as a device, a phone's "
                                 "music folder, or a folder on this computer.", st)
        self.drive_hint = label(side, "", bg=T.sidebar, fg=T.faint, font=st.f_small, wraplength=px(210))
        scroll = ScrollArea(side, T.sidebar)
        scroll.pack(fill="both", expand=True, padx=(px(10), px(4)))
        self.drive_list = scroll.inner
        label(bottom, "HELPER TOOLS", bg=T.sidebar, fg=T.faint, font=st.f_label).pack(fill="x", padx=px(8))
        tools = tk.Frame(bottom, bg=T.sidebar, padx=px(8), pady=px(6))
        tools.pack(fill="x")
        self.chip_spotdl = SideTool(tools, st, "spotDL", self.open_tools)
        self.chip_ffmpeg = SideTool(tools, st, "FFmpeg", self.open_tools)
        self.chip_deno = SideTool(tools, st, "Deno", self.open_tools)
        for chip in (self.chip_spotdl, self.chip_ffmpeg, self.chip_deno):
            chip.pack(fill="x", pady=px(2))
            Tooltip(chip, "Green: ready.  Red: missing (required).  Amber: missing (recommended).  "
                          "Click to open Setup & tools.", st)
        ttk.Button(bottom, text="Setup & tools", style="Side.TButton", command=self.open_tools).pack(fill="x", pady=(px(4), 0))
        ttk.Button(bottom, text="Settings", style="Side.TButton", command=self.open_settings).pack(fill="x")

        # ===== Main area =====
        main = tk.Frame(r, bg=T.bg)
        main.grid(row=0, column=2, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)
        self.main = main

        top = tk.Frame(main, bg=T.bg, padx=px(24), pady=px(18))
        top.grid(row=0, column=0, sticky="ew")
        titles = tk.Frame(top, bg=T.bg)
        titles.pack(side="left", fill="x", expand=True)
        self.title_lbl = label(titles, "No drive selected", bg=T.bg, font=st.f_title)
        self.title_lbl.pack(fill="x")
        self.subtitle_lbl = label(titles, "", bg=T.bg, fg=T.muted, font=st.f_small)
        self.subtitle_lbl.pack(fill="x")
        storage = tk.Frame(titles, bg=T.bg)
        storage.pack(fill="x", pady=(px(8), 0))
        self.storage = tk.Canvas(storage, height=px(6), width=px(220), bg=T.surface2, highlightthickness=0)
        self.storage.pack(side="left")
        self.storage_lbl = label(storage, "", bg=T.bg, fg=T.faint, font=st.f_small)
        self.storage_lbl.pack(side="left", padx=(px(10), 0))
        self.btn_drive_settings = ttk.Button(top, text="Drive settings", command=lambda: self.open_settings("drive"))
        self.btn_drive_settings.pack(side="right", anchor="n")
        self.btn_open_drive = ttk.Button(top, text="Open", command=lambda: self.cfg and open_path(self.cfg.music_root))
        self.btn_open_drive.pack(side="right", anchor="n", padx=(0, px(8)))

        tiles = tk.Frame(main, bg=T.bg, padx=px(24))
        tiles.grid(row=1, column=0, sticky="ew")
        self.tile_playlists = StatTile(tiles, st, "Playlists")
        self.tile_songs = StatTile(tiles, st, "Songs on the drive")
        self.tile_last = StatTile(tiles, st, "Last synced")
        self.tile_auto = StatTile(tiles, st, "Auto-sync", clickable=True)
        self.tile_auto.on_click(self.interval_menu)
        Tooltip(self.tile_auto, "Click to change how often this drive syncs automatically. "
                                "The schedule is saved on the drive.", st)
        for i, tile in enumerate((self.tile_playlists, self.tile_songs, self.tile_last, self.tile_auto)):
            tile.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else px(10), 0))
            tiles.columnconfigure(i, weight=1, uniform="tiles")

        split = tk.PanedWindow(main, orient="vertical", bg=T.bg, sashwidth=px(10), bd=0,
                               sashrelief="flat", showhandle=False)
        split.grid(row=2, column=0, sticky="nsew", padx=px(24), pady=(px(14), 0))

        pl_card = card(split, st)
        bar = tk.Frame(pl_card, bg=T.surface, padx=px(16), pady=px(12))
        bar.pack(fill="x")
        label(bar, "Playlists", font=st.f_h2).pack(side="left")
        self.count_label = label(bar, "", fg=T.muted, font=st.f_small)
        self.count_label.pack(side="left", padx=(px(8), 0), pady=(px(3), 0))
        self.more_menu = tk.Menu(self.root, tearoff=False)
        self.btn_more = ttk.Menubutton(bar, text="More", menu=self.more_menu)
        self.btn_more.pack(side="right")
        self.btn_add = ttk.Button(bar, text="+  Add playlist", style="Accent.TButton", command=self.add_playlist)
        self.btn_add.pack(side="right", padx=(0, px(8)))
        self.search_var = tk.StringVar()
        self.search = tk.Entry(bar, textvariable=self.search_var, bg=T.surface2, fg=T.faint, relief="flat",
                               insertbackground=T.text, highlightthickness=1, highlightbackground=T.border,
                               highlightcolor=T.accent, font=st.f_small, width=20)
        self.search.pack(side="right", padx=(0, px(10)), ipady=px(5))
        self._search_hint = "Search playlists"
        self.search.insert(0, self._search_hint)
        self.search.bind("<FocusIn>", lambda e: self._search_focus(True))
        self.search.bind("<FocusOut>", lambda e: self._search_focus(False))
        self.search_var.trace_add("write", lambda *a: self.refresh_playlists())
        # Old names kept for the right-click menu and keyboard shortcuts.
        self.btn_folder = self.btn_rename = self.btn_remove = self.btn_more

        table = tk.Frame(pl_card, bg=T.surface)
        table.pack(fill="both", expand=True, padx=px(1), pady=(0, px(1)))
        cols = ("name", "tracks", "removed", "last")
        show = "tree headings" if self.covers.enabled else "headings"
        self.tree = ttk.Treeview(table, columns=cols, show=show, selectmode="extended")
        self.tree.column("#0", width=px(58), minwidth=px(58), stretch=False, anchor="center")
        self.tree.heading("#0", text="")
        self.sort_key, self.sort_reverse = "name", False
        self.columns = {"name": ("PLAYLIST", 300, "w", True), "tracks": ("SONGS", 90, "center", False),
                        "removed": ("REMOVED ON SPOTIFY", 160, "center", False),
                        "last": ("LAST SYNC", 150, "w", False)}
        for col, (text, width, anchor, stretch) in self.columns.items():
            self.tree.heading(col, text=text, anchor=anchor, command=lambda c=col: self.sort_by(c))
            self.tree.column(col, width=px(width), anchor=anchor, stretch=stretch, minwidth=px(70))
        self.tree.tag_configure("odd", background=T.surface)
        self.tree.tag_configure("even", background="#19202a")
        self.tree.tag_configure("pending", foreground=T.warn)
        sb = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.update_buttons())
        self.tree.bind("<Double-1>", lambda e: self.open_selected())
        self.tree.bind("<Button-3>", self.context_menu)
        self.tree.bind("<Button-2>" if core.IS_MAC else "<Control-Button-1>", self.context_menu)
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.empty = tk.Label(table, bg=T.surface, fg=T.muted, font=st.f_body, justify="center")
        split.add(pl_card, minsize=px(150), stretch="always")

        log_card = card(split, st)
        lt = tk.Frame(log_card, bg=T.surface, padx=px(16), pady=px(8))
        lt.pack(fill="x")
        label(lt, "Activity", font=st.f_bold).pack(side="left")
        ttk.Button(lt, text="Clear", style="Card.TButton", command=self.clear_log).pack(side="right")
        logbox = tk.Frame(log_card, bg=T.bg)
        logbox.pack(fill="both", expand=True, padx=px(1), pady=(0, px(1)))
        self.text = tk.Text(logbox, bg=T.bg, fg=T.text, bd=0, highlightthickness=0, wrap="word",
                            font=st.f_mono, padx=px(14), pady=px(8), state="disabled",
                            insertbackground=T.text, selectbackground=T.select, height=6)
        lsb = ttk.Scrollbar(logbox, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=lsb.set)
        self.text.pack(side="left", fill="both", expand=True)
        lsb.pack(side="right", fill="y")
        for tag, color in (("info", T.muted), ("ok", T.accent), ("warn", T.warn), ("err", T.danger),
                           ("faint", T.faint)):
            self.text.tag_configure(tag, foreground=color)
        self.text.tag_configure("header", foreground=T.text, font=(st.f_mono[0], st.f_mono[1], "bold"),
                                spacing1=px(8))
        split.add(log_card, minsize=px(70), stretch="always")
        self.split = split
        r.after(200, lambda: split.sash_place(0, 0, int(split.winfo_height() * 0.68)))

        foot = tk.Frame(main, bg=T.bg, padx=px(24), pady=px(12))
        foot.grid(row=3, column=0, sticky="ew")
        status_row = tk.Frame(foot, bg=T.bg)
        status_row.pack(fill="x")
        self.status = label(status_row, "Starting…", bg=T.bg, fg=T.text, font=st.f_small)
        self.status.pack(side="left")
        self.detail = label(status_row, "", bg=T.bg, fg=T.faint, font=st.f_small)
        self.detail.pack(side="right")
        self.progress = ProgressLine(foot, st, T.bg)
        self.progress.pack(fill="x", pady=(px(6), px(12)))
        actions = tk.Frame(foot, bg=T.bg)
        actions.pack(fill="x")
        self.btn_sync_all = ttk.Button(actions, text="Sync now", style="Big.Accent.TButton",
                                       command=lambda: self.start_sync(None))
        self.btn_sync_all.pack(side="left")
        Tooltip(self.btn_sync_all, "Download new songs for every playlist on this drive (F5).", st)
        self.btn_sync_sel = ttk.Button(actions, text="Sync selected", style="Big.TButton",
                                       command=lambda: self.start_sync(self.selected()))
        self.btn_sync_sel.pack(side="left", padx=(px(8), 0))
        self.prune_var = tk.BooleanVar(value=False)
        self.chk_prune = ttk.Checkbutton(actions, text="Clean up removed songs",
                                         variable=self.prune_var, style="Bar.TCheckbutton")
        self.chk_prune.pack(side="left", padx=(px(16), 0))
        self.prune_tip = Tooltip(self.chk_prune, "", st)
        self.btn_cancel = ttk.Button(actions, text="Stop", style="Danger.TButton", command=self.cancel_sync)

        r.bind("<Control-n>", lambda e: self.add_playlist())
        r.bind("<Control-f>", lambda e: (self.search.focus_set(), "break"))
        r.bind("<F5>", lambda e: self.start_sync(None))
        self.update_buttons()
        self.update_header()

    def _search_focus(self, focused: bool) -> None:
        text = self.search_var.get()
        if focused and text == self._search_hint:
            self.search.delete(0, "end")
            self.search.configure(fg=T.text)
        elif not focused and not text:
            self.search.insert(0, self._search_hint)
            self.search.configure(fg=T.faint)

    def search_text(self) -> str:
        text = self.search_var.get().strip()
        return "" if text == self._search_hint else text.lower()


    # ---------- logging / status ----------

    def log(self, text: str, tag: str = "info") -> None:
        self.text.configure(state="normal")
        if tag == "header":
            text = f"── {text} "
        self.text.insert("end", text + "\n", tag)
        lines = int(self.text.index("end-1c").split(".")[0])
        if lines > 3000:
            self.text.delete("1.0", f"{lines - 2500}.0")
        self.text.see("end")
        self.text.configure(state="disabled")

    def clear_log(self) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    def set_status(self, text: str) -> None:
        self.status.configure(text=text)

    def set_detail(self, text: str) -> None:
        if len(text) > 80:
            text = text[:77] + "…"
        self.detail.configure(text=text)

    def set_progress(self, index: int, count: int, done: int, total: int) -> None:
        within = (done / total) if total else 0.0
        value = (index + within) / max(count, 1) * 100
        self.progress.configure(mode="determinate", value=value)
        if total:
            self.set_detail(f"{done} of {total} songs")
        self.root.title(f"{int(value)}%  ·  {core.APP_NAME}")

    # ---------- startup / tools ----------

    def startup(self) -> None:
        self.log(f"{core.APP_NAME} {core.VERSION} by {core.APP_AUTHOR}", "header")
        self.set_status("Checking spotDL and FFmpeg…")
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        self.check_tools(self.after_first_check)
        self.scan_drives(first=True)
        self.root.after(4000, self.auto_rescan)
        self.root.after(1000, self.tick)
        if self.smoke_test and os.environ.get("MDS_DEMO_DIALOG"):
            self.root.after(1500, self.demo_dialog)

    def demo_dialog(self) -> None:
        """Automated screenshots only: open one of the dialogs."""
        which = os.environ.get("MDS_DEMO_DIALOG")
        if which == "add" and self.cfg:
            self.root.clipboard_clear()
            self.root.clipboard_append("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=1")
            AddPlaylistDialog(self, self.cfg).show()
        elif which == "prune":
            ConfirmDialog(self, "Clean up removed songs",
                          "Delete these 3 track(s) from the drive? This can't be undone.",
                          details=["Someone - Old Song 0", "Someone - Old Song 1", "Someone - Old Song 2"],
                          ok_text="Delete 3 song(s)", cancel_text="Keep them", danger=True).show()
        elif which == "drive":
            DriveSetupDialog(self, self.cfg.root if self.cfg else Path.home()).show()
        elif which == "settings":
            SettingsDialog(self).show()
        elif which == "settings-pc":
            SettingsDialog(self, tab="computer").show()
        elif which == "syncing":
            self.busy = True
            self.btn_cancel.pack(side="right")
            self.update_buttons()
            self.set_status("Playlist 2 of 4  ·  Lo-fi Study Beats")
            self.set_progress(1, 4, 37, 118)
            self.set_detail("Artist 3 - Track 38  —  Converting")
            for text, tag in (("Syncing: Lo-fi Study Beats", "header"), ("Checking for changes…", "info"),
                              ("↓ Artist 1 - Track 36", "ok"), ("↓ Artist 2 - Track 37", "ok"),
                              ("LookupError: No results found for song: Artist 9 - Rare B-Side", "err")):
                self.log(text, tag)

    def check_tools(self, callback: Optional[Callable[[dict], None]] = None) -> None:
        def work():
            cmd, version = core.find_spotdl()
            return {"spotdl": cmd, "spotdl_version": version,
                    "ffmpeg": core.find_ffmpeg(), "deno": core.find_deno(),
                    "install_steps": core.spotdl_install_steps(),
                    "py_install": core.python_install_command()}

        def done(status):
            status = status or {"spotdl": None, "spotdl_version": "", "ffmpeg": None, "deno": None}
            self.tool_status = status
            self.tools = (core.Tools(status["spotdl"], status["spotdl_version"], status["ffmpeg"])
                          if status["spotdl"] and status["ffmpeg"] else None)
            self.chip_spotdl.set(f"spotDL {status['spotdl_version']}" if status["spotdl"] else "spotDL",
                                 T.accent if status["spotdl"] else T.danger)
            self.chip_ffmpeg.set("FFmpeg",
                                 T.accent if status["ffmpeg"] else T.danger)
            self.chip_deno.set("Deno",
                               T.accent if status["deno"] else T.warn)
            self.update_buttons()
            if callback:
                callback(status)

        self.run_bg(work, done)

    def after_first_check(self, status: dict) -> None:
        self.progress.stop()
        self.progress.configure(mode="determinate", value=0)
        if self.tools:
            self.log(f"spotDL {status['spotdl_version']} and FFmpeg are ready.", "ok")
            if not status["deno"]:
                self.log("! Deno isn't installed. YouTube often blocks downloads without it; "
                         "click Setup & tools → Deno → Download.", "warn")
        else:
            missing = [n for n, k in (("spotDL", "spotdl"), ("FFmpeg", "ffmpeg")) if not status[k]]
            self.log(f"! Missing: {', '.join(missing)}. Open Setup & tools to install.", "warn")
            if not self.smoke_test or os.environ.get("MDS_SHOW_SETUP"):
                self.root.after(300, self.open_tools)
        self.refresh_idle_status()

    # ---------- drives ----------

    def scan_drives(self, first: bool = False, user: bool = False) -> None:
        if self.scanning:
            return
        self.scanning = True

        def done(drives):
            self.scanning = False
            self.set_drives(drives or [], first=first, user=user)

        self.run_bg(core.detect_drives, done)

    def auto_rescan(self) -> None:
        try:
            if not self.busy and self.root.winfo_exists():
                self.scan_drives()
            self.root.after(4000, self.auto_rescan)
        except tk.TclError:
            pass

    def drive_name(self, path: Path) -> str:
        for d in self.drives:
            if Path(d.path) == path:
                if IS_WINDOWS:
                    return f"{d.label} ({str(d.path).rstrip(chr(92))})"
                return d.label
        return path.name or str(path)

    def render_drive_list(self) -> None:
        for w in self.drive_list.winfo_children():
            w.destroy()
        self.drive_cards: dict[Path, DriveCard] = {}
        px = self.st.px
        known = {Path(d.path) for d in self.drives}
        entries = []
        for d in self.drives:
            sub = d.kind if IS_WINDOWS else f"{d.path}"
            entries.append((Path(d.path), self.drive_name(Path(d.path)), sub,
                            "folder" if d.kind == "shared folder" else d.kind, d.total, d.free, d.has_config))
        for p in self.custom_roots:
            if p in known:
                continue
            try:
                usage = shutil.disk_usage(p)
                total, free = usage.total, usage.free
            except OSError:
                total = free = 0
            entries.append((p, p.name or str(p), str(p.parent), "folder", total, free,
                            (p / core.CONFIG_NAME).is_file()))
        for path, name, sub, kind, total, free, set_up in entries:
            cardw = DriveCard(self.drive_list, self, path, name, sub, kind, total, free, set_up)
            cardw.pack(fill="x", pady=(0, px(6)))
            self.drive_cards[path] = cardw
        self.choices = [e[0] for e in entries]
        current = self.cfg.root if self.cfg else None
        for path, cardw in self.drive_cards.items():
            cardw.set_selected(current is not None and path == current)
        if not entries:
            self.drive_hint.configure(text=(
                "No drives yet. In the Files app, right-click your USB drive and choose “Share with Linux”."
                if core.IS_CHROMEOS else "No drives found. Plug in a USB drive, SD card or MP3 player."))
            self.drive_hint.pack(side="bottom", fill="x", padx=px(20), pady=(px(4), 0), before=self.btn_browse)
        else:
            self.drive_hint.pack_forget()

    def set_drives(self, drives: list[core.Drive], first: bool = False, user: bool = False) -> None:
        old = {str(d.path) for d in self.drives}
        changed = (old != {str(d.path) for d in drives}
                   or [(d.free // 2**24, d.has_config) for d in drives] != getattr(self, "_drive_sig", None))
        self.drives = drives
        self._drive_sig = [(d.free // 2**24, d.has_config) for d in drives]
        if changed or first or user:
            self.render_drive_list()
        current = self.cfg.root if self.cfg else None

        if first:
            pick = None
            if self.initial_path:
                pick = Path(self.initial_path)
            elif self.settings.last_root and Path(self.settings.last_root).is_dir():
                pick = Path(self.settings.last_root)
            else:
                configured = [d.path for d in drives if d.has_config]
                if len(configured) == 1:
                    pick = configured[0]
            if pick:
                self.select_root(pick)
            self.refresh_idle_status()
            return

        if current and not current.exists() and not self.busy:
            self.log(f"! {current} was removed.", "warn")
            Toast(self, "Drive removed", str(current), T.warn)
            self.cfg = None
            self.refresh_playlists()
        added = [p for p in (str(d.path) for d in drives) if p not in old]
        if added and not user:
            self.log(f"Drive connected: {', '.join(added)}", "info")
            set_up = [d for d in drives if str(d.path) in added and d.has_config]
            if self.settings.auto_sync and set_up and self.tools and not self.busy:
                self.log(f"Auto-sync: {set_up[0].path} is set up, syncing now.", "ok")
                self.select_root(set_up[0].path)
                if self.cfg and self.cfg.root == Path(set_up[0].path).resolve():
                    self.start_sync(None, automatic=True)
            elif not self.cfg and len(added) == 1:
                Toast(self, "Drive connected", self.drive_name(Path(added[0])), T.info)
                self.select_root(Path(added[0]))
        if user:
            self.log(f"Found {len(drives)} drive(s).", "faint")

    def browse(self) -> None:
        path = self.ask_directory()
        if path:
            root = Path(path).resolve()
            if root not in self.custom_roots:
                self.custom_roots.append(root)
            self.render_drive_list()
            self.select_root(root)

    def ask_directory(self) -> Optional[str]:
        # Prefer the desktop's own folder picker on Linux; Tk's is basic.
        if not IS_WINDOWS and not core.IS_MAC:
            for cmd in (["zenity", "--file-selection", "--directory", "--title=Choose a folder for your music"],
                        ["kdialog", "--getexistingdirectory", str(Path.home())]):
                if shutil.which(cmd[0]):
                    try:
                        out = subprocess.run(cmd, capture_output=True, text=True)
                        return out.stdout.strip() or None
                    except OSError:
                        break
        return filedialog.askdirectory(parent=self.root, title="Choose a drive or folder for your music",
                                       mustexist=True) or None

    def select_root(self, root: Path) -> None:
        if self.busy:
            return
        path, reason = core.check_root(str(root))
        if not path:
            self.log(f"✖ {reason}", "err")
            return
        if path not in self.choices and Path(root) not in self.choices:
            self.custom_roots.append(path)
            self.render_drive_list()
        cfg = core.DriveConfig.load(path)
        if cfg.load_warning:
            self.log("! " + cfg.load_warning, "warn")
        if cfg.is_new:
            if self.smoke_test:
                cfg.initialize("Music", "mp3")
            else:
                answer = DriveSetupDialog(self, path).show()
                if not answer:
                    return
                try:
                    cfg.initialize(*answer)
                except OSError as exc:
                    self.log(f"✖ Could not set up the drive: {exc}", "err")
                    return
                self.log(f"Set up {path} (music folder: {cfg.music_root})", "ok")
                self.render_drive_list()
        self.cfg = cfg
        for p, cardw in getattr(self, "drive_cards", {}).items():
            cardw.set_selected(p.resolve() == path if p.exists() else False)
        self.settings.last_root = str(path)
        self.settings.save()
        self.update_prune_option()
        self.refresh_playlists()
        self.log(f"Using {path}", "info")

    # ---------- header, tiles and the auto-sync clock ----------

    def update_header(self) -> None:
        cfg, px = self.cfg, self.st.px
        self.storage.delete("all")
        if not cfg:
            self.title_lbl.configure(text="No drive selected")
            self.subtitle_lbl.configure(text="Pick a drive on the left to see and sync its playlists.")
            self.storage_lbl.configure(text="")
            for tile in (self.tile_playlists, self.tile_songs, self.tile_last, self.tile_auto):
                tile.set("—")
            return
        self.title_lbl.configure(text=self.drive_name(cfg.root))
        where = f"music in “{cfg.music_dir}”" if cfg.music_dir else "music at the top of the drive"
        quality = "" if cfg.bitrate == "auto" else f" {cfg.bitrate}"
        self.subtitle_lbl.configure(text=f"{cfg.root}  ·  {where}  ·  {cfg.audio_format.upper()}{quality}")
        try:
            usage = shutil.disk_usage(cfg.root)
            used = (usage.total - usage.free) / usage.total if usage.total else 0
            w = int(self.storage.cget("width"))
            color = T.danger if used > 0.95 else T.warn if used > 0.85 else T.info
            self.storage.create_rectangle(0, 0, int(w * used), px(6), fill=color, outline="")
            self.storage_lbl.configure(text=f"{core.human_size(usage.free)} free of {core.human_size(usage.total)}")
        except OSError:
            self.storage_lbl.configure(text="")
        self.update_tiles()

    def update_tiles(self) -> None:
        cfg = self.cfg
        if not cfg:
            return
        self.tile_playlists.set(str(len(cfg.playlists)))
        self.tile_songs.set(f"{self.total_songs:,}")
        last = cfg.last_synced_at() or max(
            (t for t in (core.parse_time(p.last_synced) for p in cfg.playlists) if t), default=None)
        problems = cfg.last_result == "problems"
        self.tile_last.set(core.human_ago(last), "Last synced · had problems" if problems else "Last synced",
                           T.warn if problems else T.text)
        if cfg.sync_every <= 0:
            self.tile_auto.set("Off", "Auto-sync · click to set", T.muted)
        elif self.busy:
            self.tile_auto.set("Syncing…", f"Auto-sync {core.human_interval(cfg.sync_every).lower()}", T.accent)
        elif not cfg.playlists:
            self.tile_auto.set(core.human_interval(cfg.sync_every), "Auto-sync · no playlists yet", T.muted)
        else:
            due = cfg.next_sync_at()
            left = int((due - datetime.now()).total_seconds()) if due else 0
            if left <= 0:
                value = "Due now" if self.tools else "Waiting"
            elif left >= 3600:
                value = f"in {left // 3600} h {left % 3600 // 60} min"
            else:
                value = f"in {left // 60}:{left % 60:02d}"
            self.tile_auto.set(value, f"Auto-sync {core.human_interval(cfg.sync_every).lower()}", T.accent)

    def tick(self) -> None:
        """Runs every second: refresh the countdown and start syncs when due."""
        try:
            self.update_tiles()
            self.maybe_auto_sync()
            self.root.after(1000, self.tick)
        except tk.TclError:
            pass

    def maybe_auto_sync(self) -> None:
        cfg = self.cfg
        if (not cfg or self.busy or not self.tools or not cfg.sync_due()
                or datetime.now() < self.auto_hold_until or self.root.grab_current() is not None):
            return
        if self.smoke_test and not os.environ.get("MDS_AUTOSYNC"):
            return
        if not cfg.root.exists():
            return
        self.auto_hold_until = datetime.now() + timedelta(minutes=1)  # never retry in a tight loop
        self.log(f"Auto-sync ({core.human_interval(cfg.sync_every).lower()})", "faint")
        self.start_sync(None, automatic=True)

    def interval_menu(self, event=None) -> None:
        if not self.cfg:
            return
        menu = tk.Menu(self.root, tearoff=False)
        current = tk.IntVar(value=self.cfg.sync_every)
        for minutes in core.SYNC_INTERVALS:
            menu.add_radiobutton(label=core.human_interval(minutes), value=minutes, variable=current,
                                 command=lambda m=minutes: self.set_interval(m))
        x = self.tile_auto.winfo_rootx()
        y = self.tile_auto.winfo_rooty() + self.tile_auto.winfo_height()
        menu.tk_popup(x, y)

    def set_interval(self, minutes: int) -> None:
        if not self.cfg:
            return
        self.cfg.sync_every = minutes
        try:
            self.cfg.save()
        except OSError as exc:
            self.log(f"✖ Couldn't save to the drive: {exc}", "err")
            return
        self.log(f"Auto-sync: {core.human_interval(minutes).lower()} (saved on the drive).", "ok")
        self.update_tiles()

    # ---------- playlists ----------

    def sort_by(self, column: str) -> None:
        if self.sort_key == column:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_key, self.sort_reverse = column, column in ("tracks", "removed", "last")
        self.refresh_playlists()

    def refresh_playlists(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for col, (text, *_rest) in self.columns.items():
            arrow = (" ↓" if self.sort_reverse else " ↑") if col == self.sort_key else ""
            self.tree.heading(col, text=text + arrow)
        cfg = self.cfg
        self.total_songs = 0
        if not cfg:
            self.count_label.configure(text="")
            if core.IS_CHROMEOS:
                self.show_empty("No drive selected.\n\nOn a Chromebook, open the Files app, right-click your USB drive\n"
                                "and choose “Share with Linux”. It then appears on the left.")
            else:
                self.show_empty("No drive selected.\n\nPlug in a USB drive, SD card or MP3 player and pick it on the left.")
            self.update_buttons()
            self.update_header()
            self.refresh_idle_status()
            return
        rows = []
        for i, p in enumerate(cfg.playlists):
            folder = cfg.playlist_dir(p)
            tracks = core.count_tracks(folder)
            self.total_songs += tracks
            rows.append((i, p, tracks, len(core.load_pending(folder))))
        query = self.search_text()
        if query:
            rows = [r for r in rows if query in r[1].name.lower() or query in r[1].folder.lower()]
        keys = {"name": lambda r: r[1].name.lower(), "tracks": lambda r: r[2],
                "removed": lambda r: r[3], "last": lambda r: r[1].last_synced or ""}
        rows.sort(key=keys[self.sort_key], reverse=self.sort_reverse)
        for pos, (i, p, tracks, pending) in enumerate(rows):
            tags = ["even" if pos % 2 else "odd"] + (["pending"] if pending else [])
            extra = {"image": self.covers.get(cfg, p)} if self.covers.enabled else {}
            last = core.human_ago(core.parse_time(p.last_synced)) if p.last_synced else "Never"
            self.tree.insert("", "end", iid=str(i), tags=tags, values=(
                p.name, f"{tracks:,}", f"{pending} kept" if pending else "—", last), **extra)
        n = len(cfg.playlists)
        self.count_label.configure(text=(f"{len(rows)} of {n}" if query else f"{n} on this drive") if n else "")
        if rows:
            self.empty.place_forget()
        elif n:
            self.show_empty("No playlists match your search.")
        else:
            self.show_empty("No playlists on this drive yet.\n\nClick “+ Add playlist” and paste a Spotify playlist link.")
        self.update_buttons()
        self.update_header()
        self.refresh_idle_status()

    def refresh_thumbs(self) -> None:
        if not self.cfg or not self.covers.enabled:
            return
        for iid in self.tree.get_children():
            index = int(iid)
            if index < len(self.cfg.playlists):
                self.tree.item(iid, image=self.covers.get(self.cfg, self.cfg.playlists[index]))

    def update_prune_option(self) -> None:
        """The clean-up checkbox starts from the drive's setting."""
        policy = self.cfg.removed_songs if self.cfg else "keep"
        self.prune_var.set(policy in ("ask", "delete"))
        self.chk_prune.configure(text="Clean up removed songs" + (" (auto)" if policy == "delete" else ""))
        self.prune_tip.text = ("Songs you removed from a playlist on Spotify are deleted from the drive "
                               + ("automatically (Drive settings)." if policy == "delete"
                                  else "after you confirm a list of them."))

    def show_empty(self, text: str) -> None:
        self.empty.configure(text=text)
        self.empty.place(relx=0.5, rely=0.5, anchor="center")

    def selected(self) -> list[core.Playlist]:
        if not self.cfg:
            return []
        out = []
        for iid in self.tree.selection():
            index = int(iid)
            if 0 <= index < len(self.cfg.playlists):
                out.append(self.cfg.playlists[index])
        return out

    def update_buttons(self) -> None:
        has_cfg = self.cfg is not None
        sel = len(self.tree.selection()) if has_cfg else 0
        idle = not self.busy

        def enable(widget, on):
            widget.state(["!disabled"] if on else ["disabled"])

        enable(self.btn_add, idle and has_cfg)
        enable(self.btn_more, sel == 1)
        enable(self.btn_sync_all, idle and has_cfg and bool(self.cfg and self.cfg.playlists))
        enable(self.btn_sync_sel, idle and sel > 0)
        enable(self.chk_prune, idle)
        enable(self.btn_open_drive, has_cfg)
        enable(self.btn_drive_settings, idle and has_cfg)
        enable(self.btn_rescan, idle)
        enable(self.btn_browse, idle)
        self.more_menu.delete(0, "end")
        if sel == 1:
            self.fill_playlist_menu(self.more_menu, self.selected()[0])

    def fill_playlist_menu(self, menu: tk.Menu, playlist: core.Playlist) -> None:
        state = "disabled" if self.busy else "normal"
        menu.add_command(label="Sync this playlist", command=lambda: self.start_sync([playlist]), state=state)
        menu.add_command(label="Open folder", command=self.open_selected)
        menu.add_command(label="Open in Spotify", command=lambda: webbrowser.open(playlist.url))
        menu.add_command(label="Copy Spotify link", command=lambda: self.copy(playlist.url))
        menu.add_separator()
        menu.add_command(label="Rename folder…", command=self.rename_selected, state=state)
        menu.add_command(label="Remove…", command=self.remove_selected, state=state)

    def refresh_idle_status(self) -> None:
        if self.busy:
            return
        if not self.tools and self.tool_status:
            self.set_status("spotDL or FFmpeg is missing  ·  open Setup & tools")
        elif not self.cfg:
            self.set_status("Choose a drive to get started")
        elif not self.cfg.playlists:
            self.set_status("Add a playlist to get started")
        else:
            self.set_status("Ready")
        self.root.title(core.APP_NAME)

    def add_playlist(self) -> None:
        if self.busy or not self.cfg:
            return
        answer = AddPlaylistDialog(self, self.cfg).show()
        if not answer:
            return
        playlist_id, title, folder, sync_now = answer
        try:
            playlist = core.create_playlist(self.cfg, playlist_id, title, folder)
        except OSError as exc:
            self.log(f"✖ Could not add the playlist: {exc}", "err")
            return
        self.log(f"Added “{playlist.name}” → {self.cfg.playlist_dir(playlist)}", "ok")
        self.refresh_playlists()
        index = self.cfg.playlists.index(playlist)
        self.tree.selection_set(str(index))
        if sync_now:
            self.start_sync([playlist])

    def rename_selected(self) -> None:
        sel = self.selected()
        if self.busy or len(sel) != 1:
            return
        playlist = sel[0]
        name = TextPromptDialog(self, "Rename folder", f"Rename “{playlist.folder}”",
                                "New folder name", playlist.folder, "Rename").show()
        if not name:
            return
        try:
            final = core.rename_folder(self.cfg, playlist, name)
            self.log(f"Folder renamed to “{final}”.", "ok")
        except OSError as exc:
            self.log(f"✖ Could not rename (is a file in it open?): {exc}", "err")
        self.refresh_playlists()

    def remove_selected(self) -> None:
        sel = self.selected()
        if self.busy or len(sel) != 1:
            return
        playlist = sel[0]
        delete = RemoveDialog(self, self.cfg, playlist).show()
        if delete is None:
            return
        self.cfg.playlists.remove(playlist)
        self.cfg.save()
        if delete:
            if core.delete_playlist_folder(self.cfg, playlist):
                self.log(f"Removed “{playlist.name}” and deleted its folder.", "warn")
            else:
                self.log("✖ That folder isn't inside the music folder, so it was left alone.", "err")
        else:
            self.log(f"Removed “{playlist.name}”. Its songs are still in {self.cfg.playlist_dir(playlist)}.", "info")
        self.refresh_playlists()

    def open_selected(self) -> None:
        sel = self.selected()
        if len(sel) == 1 and self.cfg:
            folder = self.cfg.playlist_dir(sel[0])
            folder.mkdir(parents=True, exist_ok=True)
            open_path(folder)

    def context_menu(self, event) -> None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        menu = tk.Menu(self.root, tearoff=False)
        self.fill_playlist_menu(menu, self.selected()[0])
        menu.tk_popup(event.x_root, event.y_root)

    def copy(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.log("Link copied.", "faint")

    # ---------- syncing ----------

    def start_sync(self, playlists: Optional[list[core.Playlist]], automatic: bool = False) -> None:
        if self.busy or not self.cfg:
            return
        if not self.tools:
            self.log("! spotDL and FFmpeg are needed before syncing.", "warn")
            if not automatic:
                self.open_tools()
            return
        targets = list(self.cfg.playlists) if playlists is None else playlists
        if not targets:
            return
        if not self.cfg.root.exists():
            self.log("✖ The drive isn't connected anymore.", "err")
            return
        self.busy = True
        self.automatic = automatic
        self.new_songs = 0
        self.sync_ui = GuiUI(self)
        self.btn_cancel.pack(side="right")
        self.update_buttons()
        self.update_tiles()
        self.progress.configure(mode="determinate", value=0)
        self.set_status("Auto-sync starting…" if automatic else "Starting…")
        prune, yes = (self.prune_var.get(), False) if not automatic else self.cfg.unattended_cleanup()
        cfg, tools, ui, settings, count = self.cfg, self.tools, self.sync_ui, self.settings, len(targets)
        self.sync_count = count

        def work():
            return core.sync_many(tools, cfg, targets, prune, yes, ui, settings)

        self.run_bg(work, self.sync_finished)

    def sync_finished(self, success) -> None:
        cancelled = bool(self.sync_ui and self.sync_ui.cancelled)
        self.busy = False
        self.sync_ui = None
        self.btn_cancel.pack_forget()
        self.progress.configure(value=0 if cancelled else 100)
        self.set_detail("")
        self.refresh_playlists()
        songs = f"{self.new_songs} new song{'s' if self.new_songs != 1 else ''}"
        lists = f"{self.sync_count} playlist{'s' if self.sync_count != 1 else ''}"
        if cancelled:
            self.set_status("Stopped. Sync again to pick up where it left off.")
        elif success:
            self.set_status(f"✔ Synced {lists} · {songs}. You can safely eject the drive.")
            if self.new_songs or not self.automatic:
                Toast(self, "Auto-sync finished" if self.automatic else "Sync finished", f"{songs} · {lists}")
        else:
            self.set_status("Finished with problems  ·  see Activity")
            Toast(self, "Sync finished with problems", "Some songs couldn't be downloaded. See Activity.", T.warn)
        self.root.title(core.APP_NAME)
        try:
            self.root.bell()
        except tk.TclError:
            pass

    def cancel_sync(self) -> None:
        if self.sync_ui:
            self.set_status("Stopping…")
            self.sync_ui.cancel()

    # ---------- dialogs ----------

    def open_tools(self) -> None:
        if any(isinstance(w, ToolsDialog) for w in self.root.winfo_children()):
            return
        ToolsDialog(self).show()
        self.check_tools(lambda s: self.refresh_idle_status())

    def open_settings(self, tab: str = "drive") -> None:
        if self.busy:
            return
        if SettingsDialog(self, tab=tab if self.cfg else "computer").show():
            self.log("Settings saved.", "ok")
            if self.cfg:
                self.update_prune_option()
                self.update_header()

    def open_drive_settings(self) -> None:
        self.open_settings()

    def on_close(self) -> None:
        if self.busy and not self.smoke_test:
            if not ConfirmDialog(self, "Sync in progress", "A sync is still running. Stop it and quit?",
                                 ok_text="Stop and quit", cancel_text="Keep syncing", danger=True).show():
                return
            if self.sync_ui:
                self.sync_ui.cancel()
        self.root.destroy()


def run_gui(path: Optional[str] = None, smoke_test: Optional[float] = None) -> int:
    enable_dpi_awareness()
    root = tk.Tk(className="MusicDriveSync")
    app = App(root, path=path, smoke_test=smoke_test)
    root.mainloop()
    if app.sync_ui:
        app.sync_ui.cancel()
    return 1 if (smoke_test and app.errors) else 0


if __name__ == "__main__":
    sys.exit(run_gui())
