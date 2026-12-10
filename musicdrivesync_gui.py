"""
SpotiBuild desktop window (Windows, macOS, Linux, Chromebook), by TheFarawayDev.

A Spotify-style interface on top of the sync engine in playlist_drive_sync.py.
Everything slow (tool checks, drive scans, spotDL, installers, cover art) runs on a
background thread; widgets are only touched on the Tk thread, via App.post().
"""

from __future__ import annotations

import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tkinter import filedialog, ttk
from tkinter import font as tkfont
from typing import Callable, Optional

import playlist_drive_sync as core
import musicdrivesync_sources as sources
import musicdrivesync_update as updater
import musicdrivesync_widgets as wg
from musicdrivesync_icon import ICON_28, ICON_64, ICON_160
from musicdrivesync_widgets import (F, T, Dropdown, InputBox, PillButton, ProgressLine, RadioGroup,
                                    Rounded, StatusLight, Tabs, ThinScrollbar, Toggle, blend, draw_icon,
                                    draw_round, icon_alert, icon_check, icon_chevron, icon_dots,
                                    icon_cross, icon_dot, icon_down, icon_download, icon_eject, icon_folder, icon_open,
                                    icon_listadd, icon_photo, icon_plus, icon_search,
                                    icon_sliders, icon_stop, icon_sync, icon_usb, popup_menu, px)

IS_WINDOWS = core.IS_WINDOWS

UI_FONTS = ["Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Helvetica Neue", "Inter", "Cantarell",
            "Ubuntu", "Noto Sans", "DejaVu Sans", "Liberation Sans", "Helvetica"]
MONO_FONTS = ["Cascadia Mono", "Consolas", "SF Mono", "Menlo", "JetBrains Mono", "Ubuntu Mono",
              "DejaVu Sans Mono", "Noto Sans Mono", "Liberation Mono", "Courier New"]

D_BG = "#191d24"  # dialog background
TOAST_INFO = "#2f6fe0"
TOAST_WARN = "#8a5a14"


# --------------------------------------------------------------------------
# Platform helpers
# --------------------------------------------------------------------------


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

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TheFarawayDev.SpotiBuild")
    except Exception:
        pass


def _colorref(color: str) -> int:
    r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
    return r | (g << 8) | (b << 16)


def _dwm(hwnd: int, attribute: int, value: int) -> bool:
    import ctypes

    v = ctypes.c_int(value)
    return ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(v), ctypes.sizeof(v)) == 0


def dark_title_bar(win: tk.Misc, caption: str = "#000000") -> None:
    """Dark Windows title bar. On Windows 11 it also takes the window's own colour,
    so the minimise / maximise / close buttons sit on the app's background."""
    if not IS_WINDOWS:
        return
    try:
        import ctypes

        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old)
            if _dwm(hwnd, attribute, 1):
                break
        _dwm(hwnd, 35, _colorref(caption))     # DWMWA_CAPTION_COLOR (Windows 11)
        _dwm(hwnd, 36, _colorref("#ffffff"))   # DWMWA_TEXT_COLOR
        _dwm(hwnd, 34, _colorref(T.border))    # DWMWA_BORDER_COLOR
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


# --------------------------------------------------------------------------
# Fonts and ttk styling (only the playlist table and scrollbars are ttk)
# --------------------------------------------------------------------------


class Style:
    def __init__(self, root: tk.Tk):
        self.root = root
        scale = max(1.0, min(2.5, root.winfo_fpixels("1i") / 96.0)) if IS_WINDOWS else 1.0
        try:  # tests: look the way a high-DPI Windows screen does
            scale = float(os.environ.get("MDS_UI_SCALE") or scale)
        except ValueError:
            pass
        families = set(tkfont.families(root))
        ui = next((f for f in UI_FONTS if f in families), "TkDefaultFont")
        mono = next((f for f in MONO_FONTS if f in families), "TkFixedFont")
        base = 13 if core.IS_MAC else 10  # macOS point sizes render smaller
        wg.init(root, ui, mono, base, scale)
        self.scale = scale
        self.f_body, self.f_small, self.f_bold = F["body"], F["small"], F["bold"]
        self.f_label, self.f_h2, self.f_mono = F["label"], F["h2"], F["mono"]
        self._build()

    @staticmethod
    def px(n: float) -> int:
        return px(n)

    def _build(self) -> None:
        r = self.root
        r.configure(bg=T.root)
        r.option_add("*Font", F["body"])
        s = ttk.Style(r)
        s.theme_use("clam")
        s.configure(".", background=T.bg, foreground=T.text, font=F["body"], bordercolor=T.bg,
                    focuscolor=T.bg, troughcolor=T.bg)
        s.configure("Treeview", background=T.bg, fieldbackground=T.bg, foreground=T.text,
                    rowheight=px(56), borderwidth=0, relief="flat", font=F["body"])
        s.map("Treeview", background=[("selected", T.select)], foreground=[("selected", T.text)])
        s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        s.configure("Treeview.Heading", background=T.bg, foreground=T.muted, relief="flat",
                    font=F["label"], bordercolor=T.bg, lightcolor=T.bg, darkcolor=T.bg,
                    padding=(px(10), px(8)))
        s.map("Treeview.Heading", background=[("active", T.bg)], foreground=[("active", T.text)])
        # compact lists inside dialogs (Make a playlist)
        s.configure("Picker.Treeview", background=T.surface, fieldbackground=T.surface, foreground=T.text,
                    rowheight=px(28), borderwidth=0, relief="flat", font=F["small"])
        s.map("Picker.Treeview", background=[("selected", T.select)], foreground=[("selected", T.text)])
        s.layout("Picker.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        s.configure("Picker.Treeview.Heading", background=T.surface, foreground=T.muted, relief="flat",
                    font=F["label"], bordercolor=T.surface, lightcolor=T.surface, darkcolor=T.surface,
                    padding=(px(8), px(5)))
        for orient, layout in (("Vertical", "ns"), ("Horizontal", "ew")):
            name = f"{orient}.TScrollbar"
            s.layout(name, [(f"{orient}.Scrollbar.trough", {"sticky": layout, "children": [
                (f"{orient}.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
            s.configure(name, background=T.track, troughcolor=T.bg, bordercolor=T.bg,
                        lightcolor=T.track, darkcolor=T.track, gripcount=0, arrowsize=px(8),
                        width=px(8))
            s.map(name, background=[("active", "#7a7a7a")])
            s.configure(f"Log.{name}", troughcolor=T.surface, bordercolor=T.surface)


def label(parent, text="", fg=T.text, bg=None, font=None, **kw) -> tk.Label:
    return tk.Label(parent, text=text, fg=fg, bg=bg or parent.cget("bg"), font=font, anchor="w",
                    justify="left", **kw)


class Tooltip:
    def __init__(self, widget: tk.Widget, text: str, st: Optional[Style] = None):
        self.widget, self.text, self.tip = widget, text, None
        widget.bind("<Enter>", self.show, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def show(self, _=None):
        if self.tip or not self.text:
            return
        x = self.widget.winfo_rootx() + px(8)
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + px(6)
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, bg=T.menu, fg=T.text, font=F["small"], padx=px(10), pady=px(6),
                 justify="left", wraplength=px(300)).pack()

    def hide(self, _=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None


class ScrollArea(tk.Frame):
    """A vertically scrolling area; put widgets in .inner."""

    def __init__(self, parent, bg: str):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.bar = ThinScrollbar(self, command=self.canvas.yview, width=10)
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
        if not self.bar.winfo_ismapped():
            self.bar.pack(side="right", fill="y", before=self.canvas)  # empty until needed
        if not needs:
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
        if self.inner.winfo_reqheight() > self.canvas.winfo_height():
            step = -1 if event.delta > 0 else 1
            self.canvas.yview_scroll(step * (1 if core.IS_MAC else 2), "units")


# --------------------------------------------------------------------------
# Windows: the app's own title bar (Spotify-style minimise / maximise / close)
# --------------------------------------------------------------------------

WIN_GLYPHS = {"min": "\ue921", "max": "\ue922", "restore": "\ue923", "close": "\ue8bb"}


class WindowChrome:
    """Replaces the Windows title bar with one drawn in the app's colours.

    The window keeps its taskbar button, Alt+Tab entry and Alt+F4; it can be
    dragged by the bar, double-clicked to maximise, resized from any edge, and
    minimised from the bar or the taskbar. Anything going wrong while setting this
    up falls back to the normal (dark) Windows title bar.
    """

    HEIGHT = 34
    EDGE = 6

    def __init__(self, app: "App"):
        import ctypes

        self.app, self.root = app, app.root
        self.user32 = ctypes.windll.user32
        self.maximized = False
        self.fullscreen = False
        self.normal_geometry = ""
        self.full_geometry = ""
        self.hwnd = 0
        self._taking_over = False
        self._pending_geometry = ""
        self._geometry_job = None
        self.freeze = os.environ.get("MDS_NO_FREEZE") is None
        self.root.overrideredirect(True)

    # -- building --
    def build(self, row: int) -> tk.Frame:
        root = self.root
        bar = tk.Frame(root, bg=T.root, height=px(self.HEIGHT))
        bar.grid(row=row, column=0, columnspan=3, sticky="ew")
        bar.grid_propagate(False)
        self.bar = bar
        icon = tk.Label(bar, image=self.app.icon_tiny, bg=T.root)
        icon.pack(side="left", padx=(px(14), px(8)))
        title = tk.Label(bar, text=core.APP_NAME, bg=T.root, fg=T.muted, font=F["small_bold"])
        title.pack(side="left")
        families = set(tkfont.families(root))
        glyph_font = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in families), None)
        self.glyph_font = tkfont.Font(root, family=glyph_font, size=7) if glyph_font else None
        self.buttons = {}
        for key, command in (("close", self.close), ("max", self.toggle_maximize), ("min", self.minimize)):
            c = tk.Canvas(bar, width=px(46), height=px(self.HEIGHT), bg=T.root, highlightthickness=0, bd=0)
            c.pack(side="right")
            c.bind("<Enter>", lambda e, k=key: self.paint(k, True))
            c.bind("<Leave>", lambda e, k=key: self.paint(k, False))
            c.bind("<ButtonRelease-1>", lambda e, cmd=command, w=c: (
                0 <= e.x <= w.winfo_width() and 0 <= e.y <= w.winfo_height()) and cmd())
            self.buttons[key] = c
            self.paint(key, False)
        for w in (bar, icon, title):
            w.bind("<ButtonPress-1>", self.start_move)
            w.bind("<B1-Motion>", self.do_move)
            w.bind("<Double-Button-1>", lambda e: self.toggle_maximize())
        root.bind("<Alt-F4>", lambda e: self.close(), add="+")
        root.after(10, self.install)
        self.make_grips()
        return bar

    def paint(self, key: str, hover: bool) -> None:
        c = self.buttons[key]
        c.delete("all")
        bg = ("#c42b1c" if key == "close" else T.surface2) if hover else T.root
        fg = "#ffffff" if hover else T.muted
        c.configure(bg=bg)
        w, h = px(46), px(self.HEIGHT)
        glyph = "restore" if (key == "max" and self.maximized) else key
        if self.glyph_font:
            c.create_text(w / 2, h / 2, text=WIN_GLYPHS[glyph], font=self.glyph_font, fill=fg)
            return
        s = px(10)
        x0, y0 = (w - s) // 2, (h - s) // 2
        if glyph == "min":
            c.create_line(x0, h // 2, x0 + s, h // 2, fill=fg)
        elif glyph == "max":
            c.create_rectangle(x0, y0, x0 + s, y0 + s, outline=fg)
        elif glyph == "restore":
            c.create_rectangle(x0, y0 + 2, x0 + s - 2, y0 + s, outline=fg)
            c.create_line(x0 + 2, y0 + 2, x0 + 2, y0, x0 + s, y0, x0 + s, y0 + s - 2, x0 + s - 2, y0 + s - 2, fill=fg)
        else:
            c.create_line(x0, y0, x0 + s + 1, y0 + s + 1, fill=fg)
            c.create_line(x0 + s, y0, x0 - 1, y0 + s + 1, fill=fg)

    WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = 0x00000080, 0x00040000

    def install(self, tries: int = 0) -> None:
        """Give the borderless window its taskbar button back (and Windows 11 corners)."""
        try:
            self.root.update_idletasks()
            hwnd = self.user32.GetParent(self.root.winfo_id())
            if not hwnd:  # the window frame isn't made yet: try again in a moment
                if tries < 60:
                    self.root.after(30, lambda: self.install(tries + 1))
                return
            self.hwnd = hwnd
            self.apply_styles()
            _dwm(hwnd, 33, 2)                         # DWMWCP_ROUND corners (Windows 11)
            _dwm(hwnd, 34, _colorref(T.border))       # border colour
            self.root.withdraw()                      # re-show so the taskbar picks up the change
            self.root.after(10, self.root.deiconify)
            self.root.bind("<Map>", self._on_map, add="+")
            self.root.bind("<Configure>", self._on_configure, add="+")
        except Exception as exc:
            self.app.log(f"! Custom title bar unavailable ({exc}); using the standard one.", "faint")

    def apply_styles(self) -> None:
        u, hwnd = self.user32, self.hwnd
        GWL_STYLE, GWL_EXSTYLE = -16, -20
        ex = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
        u.SetWindowLongW(hwnd, GWL_EXSTYLE, (ex & ~self.WS_EX_TOOLWINDOW) | self.WS_EX_APPWINDOW)
        style = u.GetWindowLongW(hwnd, GWL_STYLE)
        u.SetWindowLongW(hwnd, GWL_STYLE, style | 0x00020000 | 0x00080000)  # MINIMIZEBOX, SYSMENU
        u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)  # FRAMECHANGED

    def taskbar_ok(self) -> bool:
        """The window has what Windows needs to give it a taskbar button."""
        if not self.hwnd:
            return False
        ex = self.user32.GetWindowLongW(self.hwnd, -20)
        return bool(ex & self.WS_EX_APPWINDOW) and not (ex & self.WS_EX_TOOLWINDOW) \
            and bool(self.user32.IsWindowVisible(self.hwnd))

    def ensure_taskbar(self) -> None:
        """Tk can reset the styles (e.g. while the window fades in): put them back."""
        if not self.hwnd:
            return
        ex = self.user32.GetWindowLongW(self.hwnd, -20)
        if (ex & self.WS_EX_TOOLWINDOW) or not (ex & self.WS_EX_APPWINDOW):
            self.apply_styles()
            self.user32.ShowWindow(self.hwnd, 0)  # SW_HIDE
            self.user32.ShowWindow(self.hwnd, 5)  # SW_SHOW

    def _on_map(self, e) -> None:
        if e.widget is self.root:
            self.root.after(20, self.ensure_taskbar)

    def _on_configure(self, e) -> None:
        """Windows itself maximised the window (Win+Up, the taskbar's menu, snapping):
        a borderless window would then cover the taskbar and get out of step with the
        title bar's button. Undo that and maximise the app's own way instead."""
        if e.widget is not self.root or self._taking_over:
            return
        try:
            zoomed = self.root.state() == "zoomed"
        except tk.TclError:
            return
        if zoomed:
            self._taking_over = True
            self.root.after_idle(self._take_over_maximize)

    def _take_over_maximize(self) -> None:
        try:
            if self.root.state() == "zoomed":
                self.user32.ShowWindow(self.hwnd or self.user32.GetParent(self.root.winfo_id()), 9)  # SW_RESTORE
                self.root.update_idletasks()
                if not self.maximized and not self.fullscreen:
                    self.toggle_maximize()
        except (tk.TclError, OSError):
            pass
        finally:
            self._taking_over = False

    def make_grips(self) -> None:
        e = px(self.EDGE)
        spec = {"w": dict(x=0, y=0, width=e, relheight=1, cursor="size_we"),
                "e": dict(relx=1, x=-e, y=0, width=e, relheight=1, cursor="size_we"),
                "n": dict(x=0, y=0, relwidth=1, height=max(2, e // 2), cursor="size_ns"),
                "s": dict(x=0, rely=1, y=-e, relwidth=1, height=e, cursor="size_ns"),
                "nw": dict(x=0, y=0, width=e * 2, height=e * 2, cursor="size_nw_se"),
                "ne": dict(relx=1, x=-e * 2, y=0, width=e * 2, height=e * 2, cursor="size_ne_sw"),
                "sw": dict(x=0, rely=1, y=-e * 2, width=e * 2, height=e * 2, cursor="size_ne_sw"),
                "se": dict(relx=1, x=-e * 2, rely=1, y=-e * 2, width=e * 2, height=e * 2, cursor="size_nw_se")}
        self.grips = []
        for edges, opts in spec.items():
            cursor = opts.pop("cursor")
            g = tk.Frame(self.root, bg=T.root, cursor=cursor)
            g.place(**opts)
            g.bind("<ButtonPress-1>", lambda ev, ed=edges: self.start_resize(ev, ed))
            g.bind("<B1-Motion>", self.do_resize)
            self.grips.append(g)
        self.root.after(50, self.raise_grips)

    def raise_grips(self) -> None:
        for g in self.grips:
            if self.maximized or self.fullscreen:
                g.lower()
            else:
                g.tk.call("raise", g._w)

    # -- moving / resizing --
    def start_move(self, e) -> None:
        if self.maximized:  # dragging a maximised window restores it under the pointer
            w = int(self.normal_geometry.split("x")[0]) if self.normal_geometry else px(1000)
            ratio = e.x_root / max(1, self.root.winfo_width())
            self.toggle_maximize()
            self.root.update_idletasks()
            x = int(e.x_root - w * ratio)
            self.root.geometry(f"+{x}+{max(0, e.y_root - px(14))}")
        self.move = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())

    def do_move(self, e) -> None:
        if getattr(self, "move", None) and not self.maximized and not self.fullscreen:
            self.set_geometry(f"+{e.x_root - self.move[0]}+{e.y_root - self.move[1]}")

    def set_geometry(self, geometry: str) -> None:
        """The mouse reports far more often than the window can re-lay itself out:
        apply only the latest position/size, once the app is free, so dragging never lags behind."""
        self._pending_geometry = geometry
        if self._geometry_job is None:
            self._geometry_job = self.root.after_idle(self._apply_geometry)

    def _apply_geometry(self) -> None:
        self._geometry_job = None
        geometry, self._pending_geometry = self._pending_geometry, ""
        if geometry:
            self.resize_to(geometry)

    def resize_to(self, geometry: str) -> None:
        """Move/resize the window with painting held back until everything inside has
        been laid out, then paint once: Windows otherwise repaints every part of the
        window several times over while Tk re-arranges it."""
        hwnd = self.root.winfo_id() if self.hwnd else 0  # the inside of the window, not its frame
        frozen = False
        if hwnd and "x" in geometry and self.freeze:
            try:
                self.user32.SendMessageW(hwnd, 0x000B, 0, 0)  # WM_SETREDRAW off
                frozen = True
            except Exception:
                frozen = False
        try:
            self.root.geometry(geometry)
            if frozen:
                self.root.update_idletasks()
        except tk.TclError:
            pass
        finally:
            if frozen:
                try:
                    self.user32.SendMessageW(hwnd, 0x000B, 1, 0)  # WM_SETREDRAW on
                    # RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_FRAME | RDW_UPDATENOW
                    self.user32.RedrawWindow(hwnd, None, None, 0x0001 | 0x0004 | 0x0080 | 0x0400 | 0x0100)
                except Exception:
                    pass

    def start_resize(self, e, edges: str) -> None:
        r = self.root
        self.resize = (edges, e.x_root, e.y_root, r.winfo_x(), r.winfo_y(), r.winfo_width(), r.winfo_height())

    def do_resize(self, e) -> None:
        if self.maximized or self.fullscreen or not getattr(self, "resize", None):
            return
        edges, x0, y0, x, y, w, h = self.resize
        dx, dy = e.x_root - x0, e.y_root - y0
        min_w, min_h = self.root.minsize()
        if "e" in edges:
            w = max(min_w, w + dx)
        if "s" in edges:
            h = max(min_h, h + dy)
        if "w" in edges:
            nw = max(min_w, w - dx)
            x, w = x + (w - nw), nw
        if "n" in edges:
            nh = max(min_h, h - dy)
            y, h = y + (h - nh), nh
        self.set_geometry(f"{w}x{h}+{x}+{y}")

    # -- buttons --
    def monitor_work_area(self, whole: bool = False) -> tuple[int, int, int, int]:
        """The usable part of the screen the window is on (whole=True: the entire screen)."""
        try:
            import ctypes
            from ctypes import wintypes

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                            ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

            mon = self.user32.MonitorFromWindow(self.hwnd or self.user32.GetParent(self.root.winfo_id()), 2)
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if self.user32.GetMonitorInfoW(mon, ctypes.byref(info)):
                r = info.rcMonitor if whole else info.rcWork
                return r.left, r.top, r.right - r.left, r.bottom - r.top
        except Exception:
            pass
        if whole:
            return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        return work_area(self.root)

    def set_fullscreen(self, on: bool) -> None:
        """Fill the whole screen, taskbar and title bar hidden (F11). Tk's own
        fullscreen refuses borderless windows, so the window is sized by hand."""
        if on == self.fullscreen:
            return
        if on:
            self.full_geometry = self.normal_geometry if self.maximized else self.root.geometry()
            x, y, w, h = self.monitor_work_area(whole=True)
            self.fullscreen = True
            self.bar.grid_remove()
            self.resize_to(f"{w}x{h}+{x}+{y}")
            try:
                self.root.attributes("-topmost", True)
            except tk.TclError:
                pass
        else:
            self.fullscreen = False
            try:
                self.root.attributes("-topmost", False)
            except tk.TclError:
                pass
            self.bar.grid()
            if self.maximized:
                x, y, w, h = self.monitor_work_area()
                self.resize_to(f"{w}x{h}+{x}+{y}")
            elif self.full_geometry:
                self.resize_to(self.full_geometry)
        self.raise_grips()

    def toggle_maximize(self) -> None:
        if self.fullscreen:
            self.set_fullscreen(False)
            return
        if self.maximized:
            self.maximized = False
            self.resize_to(self.normal_geometry)
        else:
            self.normal_geometry = self.root.geometry()
            x, y, w, h = self.monitor_work_area()
            self.maximized = True
            self.resize_to(f"{w}x{h}+{x}+{y}")
        self.paint("max", False)
        self.raise_grips()

    def minimize(self) -> None:
        try:
            self.user32.ShowWindow(self.hwnd or self.user32.GetParent(self.root.winfo_id()), 6)  # SW_MINIMIZE
        except Exception:
            pass

    def close(self) -> None:
        self.app.on_close()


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
        self.size = px(40)
        self.images: dict[str, object] = {}
        self.pending: set[str] = set()
        self.dir = core.app_settings_path().parent / "covers"
        self.ok = Image is not None
        try:
            self.placeholder = self._placeholder() if self.ok else None
        except Exception:  # Pillow present but can't talk to Tk: run without covers
            self.ok, self.placeholder = False, None
        self._mosaic_key, self._mosaic = None, (None, None)
        self._sources: dict[tuple, tuple] = {}

    @property
    def enabled(self) -> bool:
        return self.ok

    def _rounded(self, img, size: int, radius: Optional[int] = None):
        img = img.convert("RGB")
        w, h = img.size
        side = min(w, h)
        img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
        img = img.resize((size * 4, size * 4), Image.LANCZOS)
        mask = Image.new("L", (size * 4, size * 4), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, size * 4 - 1, size * 4 - 1),
                                               radius=(radius if radius is not None else max(2, size // 10)) * 4,
                                               fill=255)
        out = Image.new("RGBA", (size * 4, size * 4), (0, 0, 0, 0))
        out.paste(img, (0, 0), mask)
        return out.resize((size, size), Image.LANCZOS)

    def placeholder_at(self, size: int):
        """The music-note placeholder at another size (or None without Pillow)."""
        if not self.ok:
            return None
        try:
            return ImageTk.PhotoImage(self._rounded(self._placeholder_base(), size))
        except Exception:
            return None

    def _placeholder(self):
        return ImageTk.PhotoImage(self._rounded(self._placeholder_base(), self.size))

    @staticmethod
    def _placeholder_base():
        base = Image.new("RGB", (64, 64), "#2a303b")
        d = ImageDraw.Draw(base)
        d.ellipse((18, 38, 32, 50), fill="#7f7f7f")
        d.rectangle((28, 14, 32, 44), fill="#7f7f7f")
        d.polygon([(28, 14), (46, 10), (46, 18), (28, 22)], fill="#7f7f7f")
        return base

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
        self._sources.clear()
        self._mosaic_key = None

    def _source(self, cfg: core.DriveConfig, playlist: core.Playlist) -> Optional[Path]:
        """Where this playlist's cover is. Remembered for a few seconds: the header and the
        list ask on every redraw, and looking on a slow USB drive each time adds up."""
        pid = core.parse_playlist_id(playlist.url) or playlist.folder
        key, now = (str(cfg.root), playlist.folder, pid), time.monotonic()
        hit = self._sources.get(key)
        if hit and now - hit[0] < 10:
            return hit[1]
        found = None
        for path in (cfg.playlist_dir(playlist) / core.COVER_NAMES[0], self.dir / f"{pid}.jpg"):
            try:
                if path.is_file():
                    found = path
                    break
            except OSError:
                pass
        self._sources[key] = (now, found)
        return found

    def forget_sources(self) -> None:
        self._sources.clear()
        self._mosaic_key = None

    def get(self, cfg: core.DriveConfig, playlist: core.Playlist, size: Optional[int] = None):
        if not self.ok:
            return None
        size = size or self.size
        if playlist.kind == "custom":  # made on the player: the MP3-player tile
            return wg.drive_tile("player", size, T.bg)
        pid = core.parse_playlist_id(playlist.url) or playlist.folder
        key = f"{pid}@{size}"
        if key in self.images:
            return self.images[key]
        path = self._source(cfg, playlist)
        if path:
            try:
                photo = self.photo_from_bytes(path.read_bytes(), size)
                if photo:
                    self.images[key] = photo
                    return photo
            except OSError:
                pass
        if pid not in self.pending and not playlist.kind:  # others bring their own folder.jpg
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

    def mosaic(self, cfg: core.DriveConfig, size: int):
        """(PhotoImage, average colour) built from up to four playlist covers."""
        if not self.ok or not cfg.playlists:
            return None, None
        paths = []
        for pl in cfg.playlists:  # stop at four: no need to look at every playlist
            path = self._source(cfg, pl)
            if path:
                paths.append(path)
                if len(paths) == 4:
                    break
        key = (str(cfg.root), tuple(str(p) for p in paths), size)
        if key == self._mosaic_key:
            return self._mosaic
        self._mosaic_key = key
        if not paths:
            self._mosaic = (None, None)
            return self._mosaic
        try:
            imgs = [Image.open(p).convert("RGB") for p in paths]
            canvas = Image.new("RGB", (size * 2, size * 2))
            if len(imgs) < 4:
                canvas.paste(imgs[0].resize((size * 2, size * 2)), (0, 0))
            else:
                for i, img in enumerate(imgs):
                    canvas.paste(img.resize((size, size)), ((i % 2) * size, (i // 2) * size))
            avg = canvas.resize((1, 1), Image.LANCZOS).getpixel((0, 0))
            # Spotify-ish header colour: keep the hue, tame the brightness.
            lum = (0.3 * avg[0] + 0.59 * avg[1] + 0.11 * avg[2]) or 1
            k = min(1.0, 120 / lum)
            color = "#%02x%02x%02x" % tuple(int(min(255, c * k * 0.9)) for c in avg)
            photo = ImageTk.PhotoImage(self._rounded(canvas, size, radius=px(6)))
            self._mosaic = (photo, color)
        except Exception:
            self._mosaic = (None, None)
        return self._mosaic


# --------------------------------------------------------------------------
# Branding: the author's profile picture, startup animation
# --------------------------------------------------------------------------


class Avatar:
    """TheFarawayDev's profile picture as round images of any size.

    Taken from a copy bundled with the app (assets/avatar.png) or saved earlier;
    otherwise fetched from GitHub in the background and kept. Until then a
    blue "TF" monogram stands in."""

    def __init__(self, app: "App"):
        self.app = app
        self.cache = core.app_settings_path().parent / "avatar.png"
        self.image = None            # PIL image once known
        self.photos: dict[int, object] = {}
        self.listeners: list[Callable[[], None]] = []
        self.ok = Image is not None
        if not self.ok:
            return
        try:  # the picture ships with the app
            import base64
            import io

            from musicdrivesync_avatar import AVATAR_PNG

            self.image = Image.open(io.BytesIO(base64.b64decode(AVATAR_PNG))).convert("RGB")
            return
        except Exception:
            pass
        for path in (self._bundled(), self.cache):
            try:
                if path and path.is_file():
                    self.image = Image.open(path).convert("RGB")
                    break
            except Exception:
                pass
        stale = True
        try:
            import time as _time

            stale = (not self.cache.is_file()) or (_time.time() - self.cache.stat().st_mtime > 7 * 86400)
        except OSError:
            pass
        if stale and not os.environ.get("MDS_OFFLINE"):
            app.run_bg(lambda: core._http_get(core.AVATAR_URL, limit=1_000_000, timeout=10), self._fetched)

    @staticmethod
    def _bundled() -> Optional[Path]:
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        return base / "assets" / "avatar.png"

    def _fetched(self, data) -> None:
        if not data:
            return
        try:
            import io

            img = Image.open(io.BytesIO(data)).convert("RGB")
        except Exception:
            return
        try:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            img.save(self.cache, "PNG")
        except OSError:
            pass
        self.image, self.photos = img, {}
        for fn in list(self.listeners):
            try:
                fn()
            except tk.TclError:
                self.listeners.remove(fn)

    def photo(self, size: int, ring: Optional[str] = None):
        """A round picture `size` pixels wide (with an optional ring colour)."""
        if not self.ok:
            return None
        key = (size, ring)
        if key in self.photos:
            return self.photos[key]
        k = 4
        big = size * k
        if self.image is not None:
            img = self.image
            w, h = img.size
            side = min(w, h)
            img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2)).resize(
                (big, big), Image.LANCZOS)
        else:  # monogram
            img = Image.new("RGB", (big, big))
            top, bottom = (92, 160, 255), (44, 70, 214)
            px_ = img.load()
            for y in range(big):
                t = y / big
                c = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
                for x in range(big):
                    px_[x, y] = c
            d = ImageDraw.Draw(img)
            try:
                from PIL import ImageFont

                font = ImageFont.load_default(size=int(big * 0.42))
            except Exception:
                font = None
            d.text((big / 2, big / 2), "TF", fill="white", font=font, anchor="mm")
        mask = Image.new("L", (big, big), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
        out = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        out.paste(img, (0, 0), mask)
        if ring:
            ImageDraw.Draw(out).ellipse((k, k, big - k - 1, big - k - 1), outline=ring, width=max(2, big // 22))
        photo = ImageTk.PhotoImage(out.resize((size, size), Image.LANCZOS))
        self.photos[key] = photo
        return photo

    def on_change(self, fn: Callable[[], None]) -> None:
        self.listeners.append(fn)


def logo_image(size: int, fade: float = 1.0, bg: str = T.root):
    """The app logo at any size, optionally faded towards `bg` (for animations)."""
    if Image is None:
        return None
    import base64
    import io

    logo = Image.open(io.BytesIO(base64.b64decode(ICON_160))).convert("RGBA").resize((size, size), Image.LANCZOS)
    if fade < 1:
        logo.putalpha(logo.getchannel("A").point(lambda v: int(v * fade)))
    base = Image.new("RGBA", (size, size), bg)
    base.alpha_composite(logo)
    return ImageTk.PhotoImage(base)


def logo_rgba(size: int):
    """The logo as a PIL RGBA image (None without Pillow)."""
    if Image is None:
        return None
    import base64
    import io

    return Image.open(io.BytesIO(base64.b64decode(ICON_160))).convert("RGBA").resize((size, size), Image.LANCZOS)


class Splash:
    """Startup animation, console-style: a blue glow rises behind the logo, the logo
    springs in and a light sweeps across it while rings ripple outwards, the name
    writes itself in letter by letter, then a slim loading bar follows what the app
    is really doing (checking tools, finding drives) before everything fades away.
    About 3.5 seconds; click or press a key to skip."""

    INTRO = 0.7          # logo springs in
    BAR_FROM = 1.85      # loading bar appears
    MIN_READY = 3.0      # the bar takes at least this long to fill
    MAX_WAIT = 5.5       # never hold the app back longer than this
    OUTRO = 0.45

    def __init__(self, app: "App"):
        import math as _math
        import time as _time

        self.app, self.math, self.time = app, _math, _time
        self.c = tk.Canvas(app.root, bg=T.root, highlightthickness=0, bd=0, cursor="watch")
        self.c.place(x=0, y=0, relwidth=1, relheight=1)
        self.c.tk.call("raise", self.c._w)
        for seq in ("<Button-1>", "<Key>"):
            self.c.bind(seq, lambda e: self.skip())
        app.root.bind("<Escape>", lambda e: self.skip(), add="+")
        self.c.focus_set()
        self.size = px(132)
        self.done = False
        self.outro_start: Optional[float] = None
        self.ready_at: Optional[float] = None
        self.on_done: list[Callable[[], None]] = []
        self.glows: list = []
        self.glow_size = 0
        self.letters = core.APP_NAME
        self.avatar = app.avatar.photo(px(22))
        self._prepare_logo()
        self.start = _time.monotonic()
        self.tick()

    # -- artwork, made once --
    def _prepare_logo(self) -> None:
        self.springs, self.shines = [], []
        logo = logo_rgba(self.size)
        if logo is None:
            self.springs = [tk.PhotoImage(data=ICON_64)]
            return
        from PIL import ImageChops

        for i in range(18):  # spring in: grow with a little overshoot, fade in
            t = i / 17
            c1, c3 = 1.70158, 2.70158
            ease = 1 + c3 * (t - 1) ** 3 + c1 * (t - 1) ** 2      # ease-out-back
            size = max(4, int(self.size * (0.55 + 0.45 * ease)))
            frame = logo.resize((size, size), Image.LANCZOS)
            frame.putalpha(frame.getchannel("A").point(lambda v, k=min(1.0, t * 1.6): int(v * k)))
            self.springs.append(ImageTk.PhotoImage(frame))
        alpha = logo.getchannel("A")
        for i in range(16):  # a diagonal band of light sweeping across the logo
            pos = -0.4 + 1.8 * i / 15
            band = Image.new("L", (self.size, self.size), 0)
            d = ImageDraw.Draw(band)
            x = pos * self.size
            w = self.size * 0.22
            d.polygon([(x, 0), (x + w, 0), (x + w - self.size * 0.5, self.size), (x - self.size * 0.5, self.size)],
                      fill=150)
            from PIL import ImageFilter

            band = ImageChops.multiply(band.filter(ImageFilter.GaussianBlur(self.size * 0.05)), alpha)
            frame = logo.copy()
            frame.alpha_composite(Image.merge("RGBA", (Image.new("L", band.size, 255),) * 3 + (band,)))
            self.shines.append(ImageTk.PhotoImage(frame))
        self.logo_final = ImageTk.PhotoImage(logo)
        self.outros = []
        for i in range(12):  # on the way out: drift a little closer and fade
            t = (i + 1) / 12
            size = int(self.size * (1 + 0.14 * t))
            frame = logo.resize((size, size), Image.LANCZOS)
            frame.putalpha(frame.getchannel("A").point(lambda v, k=1 - t: int(v * k)))
            self.outros.append(ImageTk.PhotoImage(frame))

    def _prepare_glow(self, w: int, h: int) -> None:
        """A soft blue glow behind the logo, at several strengths."""
        if Image is None or min(w, h) < 50:  # window not laid out yet
            return
        size = int(min(max(w, h) * 0.95, px(1100)))
        if abs(size - self.glow_size) < 40 and self.glows:
            return
        self.glow_size = size
        small = Image.radial_gradient("L").resize((size // 2, size // 2), Image.BILINEAR)
        mask = small.point(lambda v: max(0, 255 - int(v * 1.25))).resize((size, size), Image.BILINEAR)
        base = Image.new("RGB", (size, size), T.root)
        tint = Image.new("RGB", (size, size), "#1a4299")
        full = Image.composite(tint, base, mask)
        self.glows = [ImageTk.PhotoImage(Image.blend(base, full, k / 9)) for k in range(10)]

    # -- helpers --
    @staticmethod
    def _span(t: float, a: float, b: float) -> float:
        return 0.0 if t <= a else 1.0 if t >= b else (t - a) / (b - a)

    @staticmethod
    def _ease(k: float) -> float:
        return 1 - (1 - k) ** 3

    def app_status(self) -> tuple[str, bool]:
        app = self.app
        if not app.tool_status:
            return "Checking spotDL and FFmpeg…", False
        if not hasattr(app, "_drive_sig"):
            return "Looking for your drives…", False
        n = len(app.drives)
        return (f"Found {n} drive{'s' if n != 1 else ''}" if n else "Ready"), True

    # -- frames --
    def tick(self) -> None:
        if self.done:
            return
        try:
            self.draw()
            self.c.after(16, self.tick)
        except tk.TclError:
            self.done = True

    def draw(self) -> None:
        now = self.time.monotonic()
        t = now - self.start
        c = self.c
        w, h = max(2, c.winfo_width()), max(2, c.winfo_height())
        self._prepare_glow(w, h)
        cx, cy = w / 2, h / 2 - px(46)
        out = self._span(now, self.outro_start, self.outro_start + self.OUTRO) if self.outro_start else 0.0
        fade = 1 - self._ease(out)        # everything dims during the outro
        c.delete("all")

        # glow
        if self.glows:
            k = self._ease(self._span(t, 0.0, 0.9))
            breathe = 0.85 + 0.15 * self.math.sin(t * 2.2) if t > 0.9 else 1.0
            level = int(round(9 * k * breathe * fade))
            c.create_image(cx, cy, image=self.glows[max(0, min(9, level))])

        # rings rippling out from the logo
        for i, start in enumerate((0.55, 0.95, 1.35, 1.95, 2.55)):
            k = self._span(t, start, start + 1.4)
            if 0 < k < 1:
                r = self.size * (0.52 + 1.25 * self._ease(k))
                color = blend(T.root, "#5d97ff", (1 - k) * 0.55 * fade)
                c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=color, width=max(1, px(2)))

        # logo: spring in, then a sweep of light, then still; drifts away at the end
        if out > 0 and getattr(self, "outros", None):
            c.create_image(cx, cy, image=self.outros[min(len(self.outros) - 1, int(out * len(self.outros)))])
        elif t < self.INTRO:
            idx = min(len(self.springs) - 1, int(t / self.INTRO * (len(self.springs) - 1)))
            c.create_image(cx, cy, image=self.springs[idx])
        elif self.shines and 0.85 <= t < 1.5:
            idx = min(len(self.shines) - 1, int((t - 0.85) / 0.65 * len(self.shines)))
            c.create_image(cx, cy, image=self.shines[idx])
        else:
            c.create_image(cx, cy, image=getattr(self, "logo_final", self.springs[-1]))

        # the name, letter by letter
        font = F["h1"]
        total_w = font.measure(self.letters)
        x = cx - total_w / 2
        ty = cy + self.size / 2 + px(48)
        for i, ch in enumerate(self.letters):
            k = self._ease(self._span(t, 1.0 + i * 0.05, 1.32 + i * 0.05))
            if k > 0:
                c.create_text(x, ty + (1 - k) * px(10), text=ch, font=font, anchor="w",
                              fill=blend(T.root, T.text, k * fade))
            x += font.measure(ch)

        # credit
        k = self._ease(self._span(t, 1.6, 2.0)) * fade
        if k > 0:
            credit = "Made by " + core.APP_AUTHOR
            fw = F["small_bold"].measure(credit) + (px(28) if self.avatar else 0)
            x, y = cx - fw / 2, ty + px(38)
            if self.avatar and k > 0.6:
                c.create_image(x + px(11), y, image=self.avatar)
            c.create_text(x + (px(28) if self.avatar else 0), y, text=credit, anchor="w", font=F["small_bold"],
                          fill=blend(T.root, T.muted, k))

        # loading bar that follows what the app is doing
        status, ready = self.app_status()
        if ready and self.ready_at is None:
            self.ready_at = now
        k = self._ease(self._span(t, self.BAR_FROM, self.BAR_FROM + 0.35)) * fade
        if k > 0:
            bw, by = px(220), h - px(92)
            target = min(0.9, (t - self.BAR_FROM) / (self.MIN_READY - self.BAR_FROM) * 0.9)
            if ready:
                target = min(1.0, 0.9 + (now - self.ready_at) / 0.3 * 0.1)
                target = max(target, (t - self.BAR_FROM) / (self.MIN_READY - self.BAR_FROM))
            fill = max(0.0, min(1.0, target))
            track = blend(T.root, T.track, k)
            c.create_line(cx - bw / 2, by, cx + bw / 2, by, fill=track, width=px(3), capstyle="round")
            if fill > 0.02:
                c.create_line(cx - bw / 2, by, cx - bw / 2 + bw * fill, by, width=px(3), capstyle="round",
                              fill=blend(T.root, T.accent, k))
            c.create_text(cx, by + px(22), text=status, font=F["small"], fill=blend(T.root, T.muted, k))
            c.create_text(cx, h - px(26), text=f"Version {core.VERSION}  ·  {core.version_name()}",
                          font=F["small"], fill=blend(T.root, T.faint, k))
            if self.outro_start is None and fill >= 1.0 and t >= self.MIN_READY:
                self.outro_start = now
        if self.outro_start is None and t >= self.MAX_WAIT:
            self.outro_start = now
        if self.outro_start and now - self.outro_start >= self.OUTRO:
            self.finish()

    # -- ending --
    def skip(self) -> None:
        if self.outro_start is None:
            self.outro_start = self.time.monotonic()

    def finish(self) -> None:
        if self.done:
            return
        self.done = True
        root = self.app.root
        try:  # a quick dip through black hides the switch to the app
            root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        try:
            self.c.destroy()
        except tk.TclError:
            pass
        self._fade_in(0)
        for fn in self.on_done:
            try:
                root.after(50, fn)
            except tk.TclError:
                pass

    def _fade_in(self, step: int) -> None:
        try:
            self.app.root.attributes("-alpha", min(1.0, step / 12))
            if step < 12:
                self.app.root.after(18, lambda: self._fade_in(step + 1))
            elif self.app.chrome:
                self.app.chrome.ensure_taskbar()
        except tk.TclError:
            pass


def circle_dot(d: int, color: str, bg: str):
    from musicdrivesync_widgets import circle_image

    return circle_image(d, color, bg)


# --------------------------------------------------------------------------
# Sidebar drive item and toasts
# --------------------------------------------------------------------------


class DriveItem(Rounded):
    """A drive (or folder) in the sidebar, Spotify-library style."""

    def __init__(self, parent, app: "App", path: Path, name: str, sub: str, kind: str, set_up: bool):
        super().__init__(parent, fill=T.bg, radius=px(6), padx=px(8), pady=px(7), cursor="hand2")
        self.app, self.path, self.kind, self.selected = app, path, kind, False
        self.device = ""
        if set_up:  # what the drive is set up for decides its picture (MP3 player, USB stick…)
            data = core.read_json(path / core.CONFIG_NAME)
            self.device = str(data.get("device", "")) if isinstance(data, dict) else ""
        self.art = tk.Canvas(self, width=px(46), height=px(46), bg=T.bg, highlightthickness=0, bd=0)
        self.art.grid(row=0, column=0, rowspan=2, padx=(0, px(12)))
        self.name = label(self, App.fit(name, F["bold"], px(168)), font=F["bold"])
        self.name.grid(row=0, column=1, sticky="sw")
        line = tk.Frame(self, bg=T.bg)
        line.grid(row=1, column=1, sticky="nw")
        self.light = None
        if set_up:
            self.light = StatusLight(line, T.bg, size=6, color=T.ok)
            self.light.pack(side="left", padx=(0, px(3)))
            Tooltip(self.light, "Set up for SpotiBuild")
        label(line, App.fit(sub, F["small"], px(160)), fg=T.muted, font=F["small"]).pack(side="left")
        self.columnconfigure(1, weight=1)
        self.paint_art()
        for w in [self, self.art, self.name, line] + list(line.winfo_children()):
            w.bind("<Button-1>", lambda e: app.select_root(self.path))
            w.bind("<Enter>", lambda e: self.hover(True))
            w.bind("<Leave>", lambda e: self.hover(False))

    def art_kind(self) -> str:
        if self.device in ("mp3player", "car"):  # a player plugged in as a folder is still a player
            return "player"
        if self.kind in ("folder", "shared folder"):
            return "folder"
        return {"fixed": "disk", "network": "network"}.get(self.kind, "usb")

    def paint_art(self) -> None:
        c, s = self.art, px(46)
        c.delete("all")
        c.configure(bg=self.fill)
        img = wg.drive_tile(self.art_kind(), s, self.fill)
        if img is not None:
            c.create_image(0, 0, image=img, anchor="nw")
            return
        bg = self.fill  # no Pillow: plain shapes
        if self.kind in ("folder", "shared folder"):
            tile, color = "#2b3140", "#9fb3d1"
        elif self.kind in ("fixed", "network"):
            tile, color = "#1b3346", T.info
        else:
            tile, color = T.accent_soft, T.accent
        draw_round(c, 0, 0, s, s, px(6), tile, bg)
        if self.kind in ("folder", "shared folder"):
            draw_icon(c, icon_folder, s / 2, s / 2, s * 0.46, color, tile)
        else:
            draw_icon(c, icon_usb, s / 2, s / 2, s * 0.5, color, tile, accent=color)

    def set_syncing(self, on: bool) -> None:
        if self.light:
            self.light.set(T.ok, pulse=on)

    def hover(self, on: bool) -> None:
        if not self.selected:
            self.set_fill(T.surface2 if on else T.bg)
            self.paint_art()

    def set_selected(self, on: bool) -> None:
        self.selected = on
        self.set_fill(T.raised if on else T.bg)
        self.name.configure(fg=T.accent if on else T.text)
        self.paint_art()


class Toast:
    """A notice at the bottom of the window. It falls in as a droplet, splashes out
    into its pill and fills in; closing draws it back into a drop that slides away."""

    OPEN_MS, CLOSE_MS = 560, 320

    def __init__(self, app: "App", title: str, body: str = "", color: str = TOAST_INFO, seconds: float = 5,
                 action: Optional[tuple[str, Callable[[], None]]] = None):
        behind = T.bg  # what the toast floats over
        self.app, self.color, self.behind = app, color, behind
        self.closed = False
        self.fx: Optional[tk.Canvas] = None
        self.frame = Rounded(app.main, fill=color, radius=px(8), outer=behind, padx=px(14), pady=px(10))
        mark = tk.Canvas(self.frame, width=px(22), height=px(22), bg=color, highlightthickness=0, bd=0)
        mark.pack(side="left", padx=(0, px(10)), anchor="n" if body else "center")
        draw_icon(mark, icon_check if color == TOAST_INFO else icon_alert, px(11), px(11), px(14), "#ffffff", color)
        texts = tk.Frame(self.frame, bg=color)
        texts.pack(side="left")
        # never wider than the panel it floats over (it's narrower while Activity is open)
        try:
            app.root.update_idletasks()
            room = app.main.winfo_width() - px(40) - px(64) - (px(130) if action else 0)
        except tk.TclError:
            room = px(360)
        wrap = max(px(160), min(px(360), room))
        label(texts, title, font=F["bold"], fg="#ffffff", wraplength=wrap).pack(anchor="w")
        if body:
            label(texts, body, font=F["small"], fg="#f2f2f2", wraplength=wrap).pack(anchor="w")
        if action:
            text, fn = action
            PillButton(self.frame, text, lambda: (self.close(), fn()), kind="secondary", size="sm",
                       bg=color).pack(side="left", padx=(px(16), 0))
        for w in [self.frame, mark, texts] + list(texts.winfo_children()):
            w.bind("<Button-1>", lambda e: self.close())
        if wg.motion_on() and Image is not None:
            self.splash_in()
        else:
            self.place_frame()
        app.root.after(int(seconds * 1000) + self.OPEN_MS, self.close)

    def place_frame(self) -> None:
        self.frame.place(relx=0.5, rely=1.0, y=-px(20), anchor="s")

    # -- the droplet --
    def _canvas(self):
        self.frame.update_idletasks()
        self.w, self.h = self.frame.winfo_reqwidth(), self.frame.winfo_reqheight()
        self.pad = px(18)  # room for the wobble and the splash
        cw, ch = self.w + 2 * self.pad, self.h + self.pad
        c = tk.Canvas(self.app.main, width=cw, height=ch, bg=self.behind, highlightthickness=0, bd=0)
        self.fx, self.cw, self.ch = c, cw, ch  # placed once its frames are ready
        return c

    def _render(self, shape_at: Callable[[float], list], n: int) -> list:
        """Every frame drawn up front, so playing them is just swapping pictures."""
        return [wg.blob_image(self.cw, self.ch, self.behind, self.color, shape_at(i / (n - 1))) for i in range(n)]

    def _play(self, frames: list, ms: int, done: Callable[[], None]) -> None:
        c = self.fx
        item = c.create_image(0, 0, image=frames[0], anchor="nw")
        c.frames = frames
        c.place(relx=0.5, rely=1.0, y=-px(20) + self.pad // 2, anchor="s")
        c.update_idletasks()
        n = len(frames)
        wg.animate(self.app.root, ms, lambda t: c.itemconfigure(item, image=frames[min(n - 1, int(t * (n - 1) + 0.5))]),
                   done)

    def splash_in(self) -> None:
        self._canvas()
        w, h, pad = self.w, self.h, self.pad
        cx, cy = self.cw / 2, pad / 2 + h / 2
        d = min(h * 0.62, px(30))
        r_final = px(8)

        def shapes(t):
            if t < 0.3:  # a drop falls into place, stretched by its speed
                u = wg.ease_in(t / 0.3)
                y = d / 2 + (cy - d / 2) * u
                return [(cx, y, d * (1 - 0.12 * u), d * (1 + 0.22 * u), d)]
            u = (t - 0.3) / 0.7  # it splashes out into the pill and settles
            e = wg.spring(u)
            bw = d + (w - d) * e
            bh = (d + (h - d) * min(1.0, e * 1.15)) * (1 - wg.wobble(u, 0.16, 3))
            r = r_final + (bh / 2 - r_final) * (1 - wg.ease_out(u)) ** 2
            out = [(cx, cy, bw, bh, r)]
            if u < 0.55:  # two little droplets thrown out by the splash
                k = u / 0.55
                for side in (-1, 1):
                    out.append((cx + side * (bw / 2 + k * pad * 1.6), cy - math.sin(k * math.pi) * h * 0.45,
                                d * 0.24 * (1 - k), d * 0.24 * (1 - k), d))
            return out

        def filled():
            if self.fx is not None:
                self.fx.destroy()
                self.fx = None
            if not self.closed:
                self.place_frame()  # the text fills in

        self._play(self._render(shapes, 30), self.OPEN_MS, filled)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            animated = wg.motion_on() and Image is not None and self.frame.winfo_ismapped()
        except tk.TclError:
            animated = False
        if not animated:
            self._gone()
            return
        self._canvas()
        w, h, pad = self.w, self.h, self.pad
        cx, cy = self.cw / 2, pad / 2 + h / 2
        d = min(h * 0.62, px(30))

        def shapes(t):
            if t < 0.55:  # the pill draws itself back into a drop
                u = wg.ease_in(t / 0.55)
                bw = w - (w - d) * u
                bh = h - (h - d) * u
                return [(cx, cy, bw, bh, px(8) + (bh / 2 - px(8)) * u)]
            u = wg.ease_in((t - 0.55) / 0.45)  # …that slides away downwards
            return [(cx, cy + u * (self.ch - cy + d), d * (1 - 0.15 * u), d * (1 + 0.2 * u), d)]

        frames = self._render(shapes, 18)
        self._play(frames, self.CLOSE_MS, self._gone)
        self.frame.place_forget()  # the first frame already shows the toast exactly

    def _gone(self) -> None:
        for w in (self.fx, self.frame):
            try:
                if w is not None:
                    w.destroy()
            except tk.TclError:
                pass
        self.fx = None


class Updates:
    """Looks for a newer SpotiBuild in the background, downloads and tests it quietly,
    then offers a restart. Nothing installs in the middle of a sync, and an update
    that's ready also installs when SpotiBuild closes."""

    def __init__(self, app: "App"):
        self.app = app
        self.state, self.message, self.percent = "idle", "", 0
        self.info: Optional[dict] = None
        self.listeners: list[Callable[[], None]] = []
        self.restart_when_idle = False
        try:
            self.supported, self.why = updater.can_update()
            self.info = updater.pending() if self.supported else None
        except Exception as exc:
            self.supported, self.why = False, str(exc)
        if app.smoke_test and os.environ.get("MDS_DEMO_UPDATE"):  # screenshots only
            self.info = {"version": os.environ["MDS_DEMO_UPDATE"], "name": "Preview", "notes": ""}
        if self.info:
            self.state = "ready"
        elif not self.supported:
            self.state, self.message = "unavailable", self.why

    def on_change(self, fn: Callable[[], None]) -> None:
        self.listeners.append(fn)

    def _notify(self) -> None:
        for fn in list(self.listeners):
            try:
                fn()
            except tk.TclError:  # its window has closed
                self.listeners.remove(fn)

    def start(self) -> None:
        if self.app.smoke_test and not os.environ.get(updater.ENV_FEED):
            return  # automated runs never go online
        if self.info:
            self.app.root.after(4500, self.announce)
        self.app.root.after(6000, self.tick)

    def due(self) -> bool:
        last = core.parse_time(self.app.settings.update_checked)
        return not last or abs((datetime.now() - last).total_seconds()) >= updater.CHECK_EVERY

    def tick(self) -> None:
        if (self.app.settings.auto_update and self.supported and self.due()
                and self.state not in ("checking", "downloading", "ready")):
            self.check(quiet=True)
        try:
            self.app.root.after(15 * 60 * 1000, self.tick)
        except tk.TclError:
            pass

    def check(self, quiet: bool = False) -> None:
        if self.state in ("checking", "downloading"):
            return
        self.state, self.message = "checking", ""
        self._notify()
        supported = self.supported

        def progress(got: int, total: int) -> None:
            pct = int(got * 100 / total) if total else 0
            if pct != self.percent or self.state != "downloading":
                self.app.post(lambda: self._downloading(pct))

        def work():
            try:
                if not supported:  # can't install here, but still say whether there's something new
                    return ("newer", updater.check())
                return ("staged", updater.fetch_and_stage(progress))
            except updater.UpdateError as exc:
                return ("error", str(exc))
            except Exception as exc:
                return ("error", f"Update failed: {exc}")

        self.app.run_bg(work, lambda result: self._checked(result, quiet))

    def _downloading(self, pct: int) -> None:
        self.state, self.percent = "downloading", pct
        self._notify()

    def _checked(self, result, quiet: bool) -> None:
        kind, value = result
        s = self.app.settings
        s.update_checked = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        s.save()
        if kind == "error":
            self.state, self.message = "error", value
            self.app.log(f"! Update check: {value}", "faint")
            if not quiet:
                Toast(self.app, "Couldn't check for updates", value, TOAST_WARN)
        elif value is None:
            self.state, self.message = ("current" if self.supported else "unavailable"), self.why
            if not quiet:
                Toast(self.app, "You're up to date", f"SpotiBuild {core.VERSION} is the newest version.", seconds=4)
        elif kind == "newer":
            self.state, self.message = "newer", f"SpotiBuild {value.version} is out"
            if not quiet:
                Toast(self.app, self.message, self.why, action=("Download", lambda: webbrowser.open(
                    core.RELEASES_URL + "/latest")), seconds=10)
        else:
            self.info, self.state = value, "ready"
            self.app.log(f"{updater.describe(value)} downloaded. Restart SpotiBuild to use it.", "ok")
            self.announce()
            if self.app.smoke_test and os.environ.get("MDS_DEMO_RESTART"):  # automated test of the restart
                self.app.root.after(1500, self.restart)
        self._notify()

    def announce(self) -> None:
        if not self.info:
            return
        notes = self.info.get("notes") or ""
        Toast(self.app, f"Update ready: {updater.describe(self.info)}",
              (notes + ". " if notes else "") + "Restart to use it, or it installs when you close SpotiBuild.",
              action=("Restart", self.restart), seconds=14)

    def restart(self) -> None:
        if not self.info:
            return
        if self.app.busy:
            self.restart_when_idle = True
            Toast(self.app, "Restarting after this sync", "SpotiBuild updates itself as soon as it's done.")
            return
        self.restart_when_idle = False
        try:
            target = updater.install(self.info)
        except Exception as exc:
            self._failed(exc)
            return
        try:
            updater.relaunch(target)
        finally:
            self.app.quitting = True
            self.app.root.destroy()

    def install_on_quit(self) -> None:
        if self.info and self.state == "ready":
            try:
                updater.install(self.info)
            except Exception:
                pass  # tried again (or downloaded again) next time

    def _failed(self, exc: Exception) -> None:
        self.info, self.state, self.message = None, "error", f"Couldn't install the update: {exc}"
        self.app.log(f"✖ {self.message}", "err")
        Toast(self.app, "Couldn't install the update", str(exc), TOAST_WARN)
        self._notify()


class UpdateCard(Rounded):
    """Sidebar card that appears when an update is downloaded and ready."""

    def __init__(self, parent, app: "App"):
        fill = T.accent_soft
        super().__init__(parent, fill=fill, radius=px(8), padx=px(10), pady=px(9), cursor="hand2")
        self.app = app
        art = tk.Canvas(self, width=px(26), height=px(26), bg=fill, highlightthickness=0, bd=0)
        art.pack(side="left", padx=(0, px(8)))
        wg.draw_circle(art, px(13), px(13), px(26), T.accent, fill)
        draw_icon(art, icon_download, px(13), px(13), px(13), "#ffffff", T.accent)
        words = tk.Frame(self, bg=fill)
        words.pack(side="left", fill="x", expand=True)
        label(words, "Update ready", font=F["small_bold"], bg=fill).pack(anchor="w")
        self.sub = label(words, "", fg=T.muted, font=F["small"], bg=fill)
        self.sub.pack(anchor="w")
        self.btn = PillButton(self, "Restart", app.updates.restart, kind="primary", size="sm", bg=fill)
        self.btn.pack(side="right")
        for w in (self, art, words) + tuple(words.winfo_children()):
            w.bind("<Button-1>", lambda e: app.updates.restart())
        Tooltip(self, "A new version of SpotiBuild is downloaded and tested. Restart to start using it; "
                      "it also installs when you close the app.")

    def refresh(self) -> None:
        u = self.app.updates
        if u.state == "ready" and u.info:
            self.sub.configure(text=f"Version {u.info.get('version')}"
                                    + (" · after this sync" if u.restart_when_idle else ""))
            if not self.winfo_ismapped():
                self.pack(fill="x", pady=(0, px(6)), before=self.app.tools_card)
        elif self.winfo_ismapped():
            self.pack_forget()


# --------------------------------------------------------------------------
# Dialogs
# --------------------------------------------------------------------------


class Dialog(tk.Toplevel):
    """Themed modal dialog. Subclasses fill self.body and add buttons."""

    def __init__(self, app: "App", title: str, heading: str = "", subtitle: str = "", width: int = 460):
        super().__init__(app.root)
        self.app, self.st, self.result = app, app.st, None
        self.withdraw()
        self.title(title)
        self.configure(bg=D_BG)
        self.transient(app.root)
        self.resizable(False, False)
        try:
            self.iconphoto(False, app.icon)
        except tk.TclError:
            pass
        outer = tk.Frame(self, bg=D_BG, padx=px(28), pady=px(24), highlightthickness=1,
                         highlightbackground=T.border)
        outer.pack(fill="both", expand=True)
        self.outer = outer
        self._closing = False
        if heading:
            label(outer, heading, font=F["h2"]).pack(fill="x")
        if subtitle:
            label(outer, subtitle, fg=T.muted, wraplength=px(width)).pack(fill="x", pady=(px(6), 0))
        self.body = tk.Frame(outer, bg=D_BG)
        self.body.pack(fill="both", expand=True, pady=(px(16), 0))
        self.buttons = tk.Frame(outer, bg=D_BG)
        self.buttons.pack(fill="x", pady=(px(22), 0))
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", lambda e: self.cancel())

    def add_button(self, text: str, command: Callable, kind: str = "ghost") -> PillButton:
        kinds = {"Accent.TButton": "primary", "Danger.TButton": "danger"}
        b = PillButton(self.buttons, text, command, kind=kinds.get(kind, kind), size="md", bg=D_BG)
        b.pack(side="right", padx=(px(8), 0))
        return b

    def field_label(self, parent, text: str, first: bool = False) -> tk.Label:
        widget = label(parent, text, font=F["small_bold"], fg=T.text)
        widget.pack(fill="x", pady=(0 if first else px(14), px(6)))
        return widget

    def cancel(self) -> None:
        self.result = None
        self.destroy()

    # -- liquid open / close, pre-rendered so the dialog itself never changes size --
    def _fx_margins(self, w: int, h: int) -> tuple[int, int, int]:
        return int(w * 0.1) + px(12), px(72) + max(18, int(h * 0.08)), int(h * 0.16) + px(16)

    def _liquid_open(self, x: int, y: int, w: int, h: int) -> bool:
        """Play a drop falling in and filling the dialog's space, then show the real
        dialog in one go. False when this computer can't (the dialog just appears)."""
        side, top, bottom = self._fx_margins(w, h)
        rx, ry, rw, rh = x - side, y - top, w + 2 * side, h + top + bottom
        transparent = core.IS_MAC
        if transparent:
            backdrop = Image.new("RGBA", (rw, rh), (0, 0, 0, 0)) if Image is not None else None
        else:
            backdrop = wg.grab_screen(rx, ry, rw, rh)
        if backdrop is None:
            return False
        try:
            frames = wg.liquid_open_frames(backdrop, (side, top, w, h), D_BG, T.border)
        except Exception:
            return False
        self._fx = {"region": (rx, ry, rw, rh), "backdrop": None if transparent else backdrop}
        overlay = wg.Overlay(self.app.root, rx, ry, rw, rh, transparent=transparent)
        overlay.show(frames[0])
        self.geometry(f"{w}x{h}+{x}+{y}")

        def filled():
            # the real dialog takes over from the last frame, which matches it exactly
            try:
                self.deiconify()
                dark_title_bar(self, D_BG)
                self.update_idletasks()
                if core.IS_WINDOWS or core.IS_MAC:  # cross-fade from the last frame to the dialog
                    overlay.lift()
                    self.after(30, overlay.fade_away)
                else:  # the dialog is already drawn on top: just remove the frames underneath
                    overlay.close()
            except tk.TclError:
                overlay.close()

        overlay.play(frames, 470, filled)
        return True

    def destroy(self):
        """Closing drains the dialog away (unless the whole app is closing)."""
        if self._closing or getattr(self.app, "quitting", False) or not wg.motion_on():
            return tk.Toplevel.destroy(self)
        self._closing = True
        try:
            self.grab_release()
        except tk.TclError:
            pass
        overlay = None
        try:
            if self.winfo_viewable():
                overlay = self._liquid_close()
        except Exception:
            overlay = None
        tk.Toplevel.destroy(self)  # the overlay already shows it, so it can go at once
        if overlay is not None:
            overlay[0].play(overlay[1], 250, overlay[0].close)

    def _liquid_close(self):
        fx = getattr(self, "_fx", None)
        if not fx or not fx.get("backdrop"):
            if core.IS_MAC:
                self._fade_close()
            return None
        self.update_idletasks()
        # the whole window as it looks now, title bar included
        ox, oy = self.winfo_x(), self.winfo_y()
        cx, cy, w, h = self.winfo_rootx(), self.winfo_rooty(), self.winfo_width(), self.winfo_height()
        edge = max(0, cx - ox)
        ow, oh = w + 2 * edge, (cy - oy) + h + edge
        rx, ry, rw, rh = fx["region"]
        slide = max(30, int(oh * 0.12))
        if ox < rx or oy < ry or ox + ow > rx + rw or oy + oh + slide > ry + rh:
            return None  # the dialog was dragged away from where it opened
        snap = wg.grab_screen(ox, oy, ow, oh)
        now = wg.grab_screen(rx, ry, rw, rh)
        if snap is None or now is None:
            return None
        # behind the dialog: the screen around it now, and beneath it the screen from before it opened
        base = now.copy()
        under = (ox - rx, oy - ry, ox - rx + ow, oy - ry + oh)
        base.paste(fx["backdrop"].crop(under), under[:2])
        frames = wg.liquid_close_frames(base, snap, (ox - rx, oy - ry))
        overlay = wg.Overlay(self.app.root, rx, ry, rw, rh)
        overlay.show(frames[0])
        return overlay, frames

    def _fade_close(self) -> None:
        """macOS (whose screen can't be read without permission): fade and slide only."""
        try:
            gx, gy = self.winfo_x(), self.winfo_y()
            for i in range(1, 9):
                self.attributes("-alpha", 1 - i / 8)
                self.geometry(f"+{gx}+{gy + int(px(24) * wg.ease_in(i / 8))}")
                self.update()
                self.after(16)
        except tk.TclError:
            pass

    def show(self):
        splash = getattr(self.app, "splash", None)
        if splash and not splash.done:  # a question needs answering: don't hide it behind the intro
            splash.finish()
        self.update_idletasks()
        parent = self.app.root
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 3)
        x, y = max(0, x), max(0, y)
        if not (wg.motion_on() and self._liquid_open(x, y, w, h)):
            self.geometry(f"+{x}+{y}")
            self.deiconify()
            dark_title_bar(self, D_BG)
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
        if details:
            box = Rounded(self.body, fill=T.raised, radius=px(8), padx=px(6), pady=px(6))
            box.pack(fill="both", expand=True)
            lb = tk.Listbox(box, bg=T.raised, fg=T.text, bd=0, highlightthickness=0, selectbackground="#2f4f86",
                            activestyle="none", height=min(10, len(details)), font=F["small"])
            sb = ThinScrollbar(box, command=lb.yview)
            lb.configure(yscrollcommand=sb.set)
            lb.pack(side="left", fill="both", expand=True, padx=px(8), pady=px(4))
            if len(details) > 10:
                sb.pack(side="right", fill="y")
            for item in details:
                lb.insert("end", f"  {item}")
        ok = self.add_button(ok_text, self.accept, "danger" if danger else "primary")
        cancel = self.add_button(cancel_text, self.cancel)
        (ok if default else cancel).focus_set()
        self.bind("<Return>", lambda e: self.accept() if default else None)

    def accept(self):
        self.result = True
        self.destroy()


class TextPromptDialog(Dialog):
    def __init__(self, app, title, heading, prompt, initial="", ok_text="Save"):
        super().__init__(app, title, heading=heading)
        self.field_label(self.body, prompt, first=True)
        self.var = tk.StringVar(value=initial)
        box = InputBox(self.body, self.var, width=40)
        box.pack(fill="x")
        box.focus_set()
        box.select_range(0, "end")
        self.add_button(ok_text, self.accept, "primary")
        self.add_button("Cancel", self.cancel)
        self.bind("<Return>", lambda e: self.accept())

    def accept(self):
        if self.var.get().strip():
            self.result = self.var.get().strip()
            self.destroy()


class DriveSetupDialog(Dialog):
    def __init__(self, app, root: Path):
        super().__init__(app, "Set up drive", heading="Set up this drive",
                         subtitle=f"SpotiBuild keeps a small settings file on {root}, so the drive "
                                  "remembers its playlists on any computer.")
        self.field_label(self.body, "Folder for your music", first=True)
        self.folder = tk.StringVar(value="Music")
        InputBox(self.body, self.folder, width=36).pack(fill="x")
        label(self.body, "Leave empty to put playlist folders at the top of the drive.",
              fg=T.faint, font=F["small"]).pack(fill="x", pady=(px(6), 0))
        self.field_label(self.body, "What is this drive for?")
        name = app.drive_name(root).lower()
        guess = "mp3player" if any(k in name for k in ("agptek", "mp3", "player", "walkman")) else "generic"
        self.device_names = {key: title for key, (title, _) in core.DEVICES.items()}
        self.device = tk.StringVar(value=self.device_names[guess])
        Dropdown(self.body, self.device, list(self.device_names.values()), width=260,
                 command=self.device_changed).pack(anchor="w")
        self.device_note = label(self.body, "", fg=T.faint, font=F["small"], wraplength=px(420))
        self.device_note.pack(fill="x", pady=(px(6), 0))
        self.field_label(self.body, "Audio format")
        self.fmt = tk.StringVar(value="mp3")
        Dropdown(self.body, self.fmt, core.AUDIO_FORMATS, width=120).pack(anchor="w")
        label(self.body, "MP3 plays on almost every device. M4A and Opus sound better at the same size.",
              fg=T.faint, font=F["small"]).pack(fill="x", pady=(px(6), 0))
        self.device_changed()
        self.add_button("Set up drive", self.accept, "primary").focus_set()
        self.add_button("Cancel", self.cancel)
        self.bind("<Return>", lambda e: self.accept())

    def device_key(self) -> str:
        return next((k for k, t in self.device_names.items() if t == self.device.get()), "generic")

    def device_changed(self):
        key = self.device_key()
        self.fmt.set(core.DEVICES[key][1].get("audio_format", self.fmt.get()))
        self.device_note.configure(text={
            "mp3player": "Sets up MP3 at 320 kbps, songs in playlist order, lyrics and small album art "
                         "the player's screen can show.",
            "car": "Sets up MP3, simple file names, songs in playlist order and small album art.",
        }.get(key, "Works with phones, computers and most players."))

    def accept(self):
        self.result = (self.folder.get(), self.fmt.get(), self.device_key())
        self.destroy()


class AddPlaylistDialog(Dialog):
    """Paste a link: a Spotify, YouTube / YouTube Music or SoundCloud playlist gets its own
    folder; a single song (YouTube video, SoundCloud track) joins a collection."""

    def __init__(self, app, cfg: core.DriveConfig):
        super().__init__(app, "Add music", heading="Add music",
                         subtitle="Paste a link to a playlist or a song from Spotify, YouTube, "
                                  "YouTube Music or SoundCloud.", width=480)
        self.cfg = cfg
        self.field_label(self.body, "Link", first=True)
        self.url = tk.StringVar()
        self.url_box = InputBox(self.body, self.url, width=52,
                                placeholder="open.spotify.com/playlist/…  ·  youtube.com/…  ·  soundcloud.com/…")
        self.url_box.pack(fill="x")

        self.found = Rounded(self.body, fill=T.raised, radius=px(8), padx=px(10), pady=px(10))
        self.found.pack(fill="x", pady=(px(12), 0))
        self.cover = tk.Label(self.found, bg=T.raised)
        self.cover.pack(side="left")
        texts = tk.Frame(self.found, bg=T.raised)
        texts.pack(side="left", fill="x", padx=(px(12), 0))
        self.found_title = label(texts, "Paste a link to see what it is", font=F["bold"], wraplength=px(330))
        self.found_title.pack(anchor="w")
        self.status = label(texts, " ", fg=T.muted, font=F["small"], wraplength=px(330))
        self.status.pack(anchor="w")
        self.cover_photo = None
        self.blank = app.covers.placeholder_at(px(56)) or tk.PhotoImage(width=px(56), height=px(56))
        self.cover.configure(image=self.blank)

        self.just_song = tk.BooleanVar(value=False)
        self.just_song_toggle = Toggle(self.body, "Only this song", self.just_song,
                                       sub="You opened a song inside a YouTube playlist.")
        self.just_song.trace_add("write", lambda *a: self.on_url())
        self.folder_label = self.field_label(self.body, "Folder name on the drive")
        self.folder = tk.StringVar()
        self.folder_box = InputBox(self.body, self.folder, width=52)
        self.folder_box.pack(fill="x")
        self.folder_edited = False
        self.folder_box.bind_key("<Key>", lambda e: setattr(self, "folder_edited", True))

        self.sync_now = tk.BooleanVar(value=True)
        Toggle(self.body, "Download it right away", self.sync_now).pack(anchor="w", pady=(px(16), 0))

        self.ok = self.add_button("Add", self.accept, "primary")
        self.add_button("Cancel", self.cancel)
        self.bind("<Return>", lambda e: self.accept())
        self.link: Optional[sources.Link] = None
        self.single = False
        self.title_found: Optional[str] = None
        self._lookup_token = 0
        self._last_url = None
        self.url.trace_add("write", lambda *a: self.on_url())
        try:  # pre-fill from the clipboard when it holds a link we can use
            clip = app.root.clipboard_get()
            if sources.parse_link(clip or ""):
                self.url.set(clip.strip())
        except tk.TclError:
            pass
        self.on_url()
        self.url_box.focus_set()

    # -- what was pasted --
    def on_url(self):
        text = self.url_box.value() if hasattr(self, "url_box") else ""
        link = sources.parse_link(text)
        if link and link.song_url and self.just_song.get():
            link = sources.parse_link(link.song_url)
        key = (text, self.just_song.get())
        if key == self._last_url:
            return
        self._last_url = key
        self.link, self.title_found = link, None
        self._lookup_token += 1
        self.cover.configure(image=self.blank)
        original = sources.parse_link(text)
        if original and original.song_url:
            if not self.just_song_toggle.winfo_ismapped():
                self.just_song_toggle.pack(anchor="w", pady=(px(12), 0), before=self.folder_label)
        else:
            self.just_song_toggle.pack_forget()
        if not text.strip():
            self.set_found("Paste a link to see what it is", " ", T.muted)
            self.ok.state(["disabled"])
            return
        if not link:
            self.set_found("That link isn't one SpotiBuild can use yet",
                           "Spotify playlists, YouTube and YouTube Music videos or playlists, "
                           "and SoundCloud tracks, playlists or artists.", T.warn)
            self.ok.state(["disabled"])
            return
        existing = sources.find_existing(self.cfg, link)
        if existing:
            self.set_found("Already on this drive", f"In “{existing.name}”.", T.warn)
            self.ok.state(["disabled"])
            return
        self.single = bool(link.single)
        self.show_folder_field()
        self.ok.state(["!disabled"])
        if link.kind == "spotify":
            self.lookup_spotify(link)
        else:
            self.lookup_media(link)

    def show_folder_field(self):
        if self.single:
            self.folder_label.configure(text="Add the song to")
            if not self.folder_edited:
                have = sources.collections(self.cfg)
                self.folder.set(have[0].name if have else "Singles")
            self.ok.configure(text="Add song")
        else:
            self.folder_label.configure(text="Folder name on the drive")
            self.ok.configure(text="Add playlist")

    def lookup_spotify(self, link):
        pid = link.key
        if not self.folder_edited:
            self.folder.set(f"Playlist {pid[:8]}")
        self.set_found("Looking it up…", "Getting the name and cover from Spotify", T.muted)
        token = self._lookup_token

        def lookup():
            info = core.fetch_playlist_info(pid)
            info["cover"] = core._http_get(info["image"]) if info.get("image") else None
            return info

        def done(info):
            if token != self._lookup_token or not self.winfo_exists():
                return
            info = info or {}
            if info.get("cover"):
                self.app.covers.remember(pid, info["cover"])
            self.show_found(info.get("title"), "Spotify playlist · ready to add", info.get("cover"))

        self.app.run_bg(lookup, done)

    def lookup_media(self, link):
        if not self.folder_edited and not self.single:
            self.folder.set(link.source)
        if self.app.tools is None:
            self.set_found(f"{link.source} {'song' if self.single else 'link'}",
                           "Set up spotDL first (Setup & tools) so SpotiBuild can read it; "
                           "you can add it now and it downloads after.", T.muted)
            return
        self.set_found("Looking it up…", f"Reading it from {link.source}", T.muted)
        token = self._lookup_token
        tools = self.app.tools

        def lookup():
            got = sources.lookup(tools, [link.url], timeout=90)
            info = got[0] if got else {"error": "no answer"}
            thumb = info.get("thumbnail") or next((e.get("thumbnail") for e in info.get("entries", [])
                                                   if e.get("thumbnail")), None)
            info["cover"] = core._http_get(thumb, limit=4_000_000) if thumb else None
            return info

        def done(info):
            if token != self._lookup_token or not self.winfo_exists():
                return
            info = info or {}
            if info.get("error"):
                friendly = core.friendly_problem(info["error"])
                self.set_found(f"Couldn't read this {link.source} link",
                               friendly[2][:1].upper() + friendly[2][1:] + "." if friendly[0] else info["error"][:160],
                               T.warn)
                return
            if info.get("single") is not None and bool(info["single"]) != self.single:
                self.single = bool(info["single"])  # a short link turned out to be the other kind
                self.show_folder_field()
            n = len([e for e in info.get("entries", []) if not e.get("unavailable")])
            if self.single:
                entry = (info.get("entries") or [{}])[0]
                title, artists = sources.clean_song(entry.get("title", ""), entry.get("artist", ""))
                self.show_found(f"{', '.join(artists)} – {title}", f"{link.source} song · joins the collection below",
                                info.get("cover"))
            else:
                self.show_found(info.get("title"), f"{link.source} playlist · {n} song{'s' if n != 1 else ''}",
                                info.get("cover"))

        self.app.run_bg(lookup, done)

    def show_found(self, title, text, cover):
        self.title_found = title
        if cover:
            self.cover_photo = self.app.covers.photo_from_bytes(cover, px(56))
            if self.cover_photo:
                self.cover.configure(image=self.cover_photo)
        if title:
            self.set_found(title, text, T.ok)
            if not self.folder_edited and not self.single:
                self.folder.set(core.safe_folder_name(title))
        else:
            self.set_found("Found it", "Couldn't read its name (private or offline); you can still add it.",
                           T.muted)

    def set_found(self, title, text, color):
        if self.winfo_exists():
            self.found_title.configure(text=title)
            self.status.configure(text=text, fg=color)

    def accept(self):
        if not self.link or "disabled" in self.ok.state():
            return
        folder = self.folder.get().strip() or ("Singles" if self.single else self.link.source)
        self.result = (self.link, self.title_found, folder, self.sync_now.get(), self.single)
        self.destroy()


class BuildPlaylistDialog(Dialog):
    """Make (or edit) a playlist on the player from songs already on the drive:
    every song on the left, your playlist on the right, in the order it will play."""

    def __init__(self, app, cfg: core.DriveConfig, playlist: Optional[core.Playlist] = None):
        editing = playlist is not None
        super().__init__(app, "Make a playlist", heading="Edit your playlist" if editing else "Make a playlist",
                         subtitle="Pick songs that are already on this drive, from any playlist. The player "
                                  "gets a playlist file for them; no song is copied twice.", width=760)
        self.cfg, self.playlist = cfg, playlist
        self.field_label(self.body, "Name", first=True)
        self.name = tk.StringVar(value=playlist.name if editing else "")
        name_box = InputBox(self.body, self.name, width=40, placeholder="My playlist")
        name_box.pack(fill="x")

        cols = tk.Frame(self.body, bg=D_BG)
        cols.pack(fill="both", expand=True, pady=(px(14), 0))
        cols.columnconfigure(0, weight=1, uniform="c")
        cols.columnconfigure(2, weight=1, uniform="c")
        self.all_songs = sources.drive_songs(cfg)
        left = tk.Frame(cols, bg=D_BG)
        left.grid(row=0, column=0, sticky="nsew")
        head = tk.Frame(left, bg=D_BG)
        head.pack(fill="x")
        label(head, f"On this drive ({len(self.all_songs):,})", font=F["small_bold"], bg=D_BG).pack(side="left")
        self.query = InputBox(left, placeholder="Search songs", icon=icon_search, width=24, radius=px(16))
        self.query.pack(fill="x", pady=(px(6), px(6)))
        self.pool = self._tree(left, ("song", "from"), ("Song", "From"))
        middle = tk.Frame(cols, bg=D_BG)
        middle.grid(row=0, column=1, padx=px(10))
        PillButton(middle, "Add", self.add_selected, kind="primary", size="sm", bg=D_BG).pack(pady=(px(80), px(6)))
        PillButton(middle, "Remove", self.remove_selected, kind="secondary", size="sm", bg=D_BG).pack()
        right = tk.Frame(cols, bg=D_BG)
        right.grid(row=0, column=2, sticky="nsew")
        rhead = tk.Frame(right, bg=D_BG)
        rhead.pack(fill="x")
        self.count = label(rhead, "", font=F["small_bold"], bg=D_BG)
        self.count.pack(side="left")
        moves = tk.Frame(right, bg=D_BG)
        moves.pack(fill="x", pady=(px(6), px(6)))
        PillButton(moves, "Up", lambda: self.move(-1), kind="secondary", size="sm", bg=D_BG).pack(side="left")
        PillButton(moves, "Down", lambda: self.move(1), kind="secondary", size="sm", bg=D_BG).pack(
            side="left", padx=(px(6), 0))
        self.picked_tree = self._tree(right, ("song",), ("In your playlist",))

        self.picked: list[str] = list(playlist.songs) if editing else []
        self.labels = {rel: (Path(rel).stem, src_name) for rel, src_name in self.all_songs}
        self.query.entry.bind("<KeyRelease>", lambda e: self.fill_pool())
        self.pool.bind("<Double-Button-1>", lambda e: self.add_selected())
        self.picked_tree.bind("<Double-Button-1>", lambda e: self.remove_selected())
        self.picked_tree.bind("<Delete>", lambda e: self.remove_selected())
        self.fill_pool()
        self.fill_picked()
        self.ok = self.add_button("Save playlist" if editing else "Make playlist", self.accept, "primary")
        self.add_button("Cancel", self.cancel)
        name_box.focus_set()

    def _tree(self, parent, columns, titles):
        frame = tk.Frame(parent, bg=T.surface, highlightthickness=1, highlightbackground=T.border)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=columns, show="headings", height=12, selectmode="extended",
                            style="Picker.Treeview")
        for col, title in zip(columns, titles):
            tree.heading(col, text=title, anchor="w")
            tree.column(col, anchor="w", width=px(200) if col == "song" else px(110), stretch=col == "song")
        bar = ThinScrollbar(frame, command=tree.yview, bg=T.surface)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        return tree

    def fill_pool(self):
        q = self.query.value().strip().lower()
        self.pool.delete(*self.pool.get_children())
        for rel, src_name in self.all_songs:
            song = Path(rel).stem
            if q and q not in song.lower() and q not in src_name.lower():
                continue
            self.pool.insert("", "end", iid=rel, values=(song, src_name))

    def fill_picked(self):
        self.picked_tree.delete(*self.picked_tree.get_children())
        for i, rel in enumerate(self.picked):
            self.picked_tree.insert("", "end", iid=str(i), values=(Path(rel).stem,))
        n = len(self.picked)
        self.count.configure(text=f"Your playlist ({n} song{'s' if n != 1 else ''})")

    def add_selected(self):
        added = [rel for rel in self.pool.selection() if rel not in self.picked]
        self.picked += added
        self.fill_picked()
        if added:
            self.picked_tree.see(str(len(self.picked) - 1))

    def remove_selected(self):
        drop = {int(i) for i in self.picked_tree.selection()}
        self.picked = [rel for i, rel in enumerate(self.picked) if i not in drop]
        self.fill_picked()

    def move(self, step):
        sel = sorted(int(i) for i in self.picked_tree.selection())
        if not sel:
            return
        if (step < 0 and sel[0] == 0) or (step > 0 and sel[-1] == len(self.picked) - 1):
            return
        order = sel if step < 0 else list(reversed(sel))
        for i in order:
            self.picked[i], self.picked[i + step] = self.picked[i + step], self.picked[i]
        self.fill_picked()
        self.picked_tree.selection_set([str(i + step) for i in sel])

    def accept(self):
        name = self.name.get().strip() or "My playlist"
        if not self.picked:
            self.count.configure(text="Add at least one song", fg=T.warn)
            return
        self.result = (name, list(self.picked))
        self.destroy()


class RemoveDialog(Dialog):
    def __init__(self, app, cfg: core.DriveConfig, playlist: core.Playlist):
        if playlist.kind == "custom":
            super().__init__(app, "Remove playlist", heading=f"Remove “{playlist.name}”?",
                             subtitle="Its playlist file goes from the player. The songs stay: they belong "
                                      "to your other playlists.")
            self.delete = tk.BooleanVar(value=True)
            self.add_button("Remove", self.accept, "danger")
            self.add_button("Cancel", self.cancel).focus_set()
            return
        tracks = core.count_tracks(cfg.playlist_dir(playlist))
        super().__init__(app, "Remove playlist", heading=f"Remove “{playlist.name}”?",
                         subtitle="It won't be synced anymore. Its songs stay on the drive unless you "
                                  "switch on the option below.")
        self.delete = tk.BooleanVar(value=False)
        Toggle(self.body, f"Also delete its folder and {tracks} song{'s' if tracks != 1 else ''}",
               self.delete, sub=f"“{playlist.folder}” on the drive").pack(anchor="w")
        self.add_button("Remove", self.accept, "danger")
        self.add_button("Cancel", self.cancel).focus_set()

    def accept(self):
        self.result = self.delete.get()
        self.destroy()


class SettingsDialog(Dialog):
    """Two tabs: settings saved on the drive, and settings for this computer."""

    def __init__(self, app, tab: str = "drive"):
        super().__init__(app, "Settings", heading="Settings", width=540)
        s, cfg = app.settings, app.cfg
        self.cfg = cfg
        self.area = ScrollArea(self.body, D_BG)
        tabs = Tabs(self.body, ["This drive", "This computer", "About"], page_parent=self.area.inner,
                    on_select=lambda i: self.area.canvas.yview_moveto(0))
        tabs.pack(fill="x")
        self.area.pack(fill="both", expand=True)
        self.tabs = tabs
        drive_tab, pc_tab, about_tab = tabs.pages
        self.build_about(about_tab)

        if cfg:
            label(drive_tab, f"Saved on {cfg.root}, so these travel with the drive.", fg=T.faint,
                  font=F["small"]).pack(fill="x")
            self.field_label(drive_tab, "Device")
            self.device_names = {key: title for key, (title, _) in core.DEVICES.items()}
            self.device = tk.StringVar(value=self.device_names.get(cfg.device, self.device_names["generic"]))
            dev_row = tk.Frame(drive_tab, bg=D_BG)
            dev_row.pack(fill="x")
            Dropdown(dev_row, self.device, list(self.device_names.values()), width=260,
                     command=self.device_changed).pack(side="left")
            self.device_note = label(dev_row, "", fg=T.faint, font=F["small"], wraplength=px(240))
            self.device_note.pack(side="left", padx=(px(12), 0))
            row = tk.Frame(drive_tab, bg=D_BG)
            row.pack(fill="x")
            self.fmt = tk.StringVar(value=cfg.audio_format)
            self.bitrate = tk.StringVar(value=cfg.bitrate)
            self.naming = tk.StringVar(value=core.NAMING.get(cfg.naming, ("Custom", ""))[0])
            self.every = tk.StringVar(value=core.human_interval(cfg.sync_every))
            for col, (title, var, values, width) in enumerate((
                ("Format", self.fmt, core.AUDIO_FORMATS, 96),
                ("Quality", self.bitrate, core.BITRATES, 96),
                ("File names", self.naming, [v[0] for v in core.NAMING.values()], 140),
                ("Auto-sync", self.every, [core.human_interval(m) for m in core.SYNC_INTERVALS], 140),
            )):
                cell = tk.Frame(row, bg=D_BG)
                cell.grid(row=0, column=col, sticky="w", padx=(0, px(10)))
                self.field_label(cell, title)
                Dropdown(cell, var, values, width=width).pack(anchor="w")
            self.flags = {name: tk.BooleanVar(value=getattr(cfg, name)) for name in cfg.BOOL_OPTIONS}

            self.field_label(drive_tab, "Songs removed from a playlist on Spotify")
            self.removed = tk.StringVar(value=cfg.removed_songs)
            RadioGroup(drive_tab, self.removed, list(core.REMOVED_POLICIES.items())).pack(anchor="w")

            self.field_label(drive_tab, "MP3 player & car stereo")
            self.toggle(drive_tab, "player_order", "Play songs in playlist order",
                        "Players like AGPTEK play a folder in copy order; this re-orders the files after each sync.")
            self.toggle(drive_tab, "small_art", "Album art the player's screen can show",
                        "Shrinks the cover inside each song to a small standard JPEG.")
            self.fs_note = label(drive_tab, "", fg=T.warn, font=F["small"], wraplength=px(480))
            self.fs_note.pack(fill="x")

            self.field_label(drive_tab, "Cover art  ·  album art is always built into every song")
            self.toggle(drive_tab, "save_cover", "Save each playlist's cover as folder.jpg")
            self.toggle(drive_tab, "playlist_album", "Show each playlist as one album with its cover")

            self.field_label(drive_tab, "Extras")
            self.toggle(drive_tab, "m3u", "Make a playlist file for each playlist",
                        "MP3 players get an .m3u at the top of the drive for their Playlists menu; "
                        "other devices get an .m3u8 in each folder.")
            self.toggle(drive_tab, "simple_names", "Simple file names (A–Z, 0–9) for older players")
            self.toggle(drive_tab, "lyrics", "Save synced lyrics (.lrc) when available")
            self.toggle(drive_tab, "skip_explicit", "Skip explicit songs")
            self.device_changed(apply=False)
        else:
            label(drive_tab, "Choose a drive first; its settings are stored on the drive itself.",
                  fg=T.muted, wraplength=px(460)).pack(fill="x", pady=px(20))

        label(pc_tab, "Saved on this computer only, never on your drives.", fg=T.faint,
              font=F["small"]).pack(fill="x")
        self.field_label(pc_tab, "Syncing")
        self.auto_sync = tk.BooleanVar(value=s.auto_sync)
        Toggle(pc_tab, "Sync right away when a set-up drive is plugged in", self.auto_sync).pack(anchor="w")
        speed = tk.Frame(pc_tab, bg=D_BG)
        speed.pack(fill="x", pady=(px(12), 0))
        self.threads = tk.StringVar(value=str(s.threads))
        Dropdown(speed, self.threads, [str(n) for n in range(1, 17)], width=70).pack(side="left")
        label(speed, "songs download at once (lower it if YouTube blocks you)", fg=T.muted,
              font=F["small"]).pack(side="left", padx=(px(10), 0))

        self.title_bar = tk.BooleanVar(value=not s.system_title_bar)
        self.splash = tk.BooleanVar(value=s.splash)
        self.field_label(pc_tab, "Window")
        Toggle(pc_tab, "Play the startup animation", self.splash).pack(anchor="w", pady=(0, px(6)))
        self.animations = tk.BooleanVar(value=s.animations)
        Toggle(pc_tab, "Liquid animations", self.animations,
               sub="Windows, menus and notices drop in and fill out, then drain away.").pack(
            anchor="w", pady=(0, px(6)))
        if IS_WINDOWS:
            Toggle(pc_tab, "Use the app's own dark title bar", self.title_bar,
                   sub="Switch off to use the standard Windows title bar (after restarting the app).").pack(anchor="w")

        self.field_label(pc_tab, "Finding songs")
        self.lookup_names = dict(core.LOOKUP_MODES)
        self.lookup = tk.StringVar(value=self.lookup_names.get(s.lookup, self.lookup_names["auto"]))
        Dropdown(pc_tab, self.lookup, list(self.lookup_names.values()), width=280).pack(anchor="w")
        label(pc_tab, "Spotify's API (through spotDL) handles any size of playlist but can be rate-limited. "
                      "Spotify's public page needs no keys and is never rate-limited: SpotiBuild then finds "
                      "each song on YouTube Music itself (up to 100 songs per playlist). Automatic uses the "
                      "public page when Spotify is limiting the API.",
              fg=T.muted, font=F["small"], wraplength=px(500)).pack(fill="x", pady=(px(6), 0))

        self.field_label(pc_tab, "Spotify API keys (optional)")
        label(pc_tab, "If syncs stall with a “rate/request limit” message, create your own free keys and "
                      "paste them here.", fg=T.muted, font=F["small"], wraplength=px(500)).pack(fill="x")
        self.cid = tk.StringVar(value=s.client_id)
        self.secret = tk.StringVar(value=s.client_secret)
        keys = tk.Frame(pc_tab, bg=D_BG)
        keys.pack(fill="x", pady=(px(8), 0))
        self.cid_box = InputBox(keys, self.cid, placeholder="Client ID", width=22)
        self.cid_box.pack(side="left", fill="x", expand=True)
        InputBox(keys, self.secret, show="•", width=22).pack(side="left", fill="x", expand=True, padx=(px(8), 0))
        link = label(pc_tab, "Create keys at developer.spotify.com/dashboard  ↗", fg=T.accent,
                     font=F["small_bold"], cursor="hand2")
        link.pack(fill="x", pady=(px(6), 0))
        link.bind("<Button-1>", lambda e: webbrowser.open("https://developer.spotify.com/dashboard"))

        self.field_label(pc_tab, "YouTube Music cookies file (optional)")
        label(pc_tab, "Only needed if many songs fail with “sign in to confirm you're not a bot”.",
              fg=T.muted, font=F["small"], wraplength=px(500)).pack(fill="x")
        row = tk.Frame(pc_tab, bg=D_BG)
        row.pack(fill="x", pady=(px(8), 0))
        self.cookie = tk.StringVar(value=s.cookie_file)
        self.cookie_box = InputBox(row, self.cookie, placeholder="cookies.txt", width=30)
        self.cookie_box.pack(side="left", fill="x", expand=True)
        PillButton(row, "Browse…", self.pick_cookie, kind="secondary", size="md", bg=D_BG).pack(
            side="left", padx=(px(8), 0))

        self.add_button("Save", self.accept, "primary")
        self.add_button("Cancel", self.cancel)
        self.fit_to_screen(2 if tab == "about" else 1 if (tab == "computer" or not cfg) else 0)

    def build_about(self, page: tk.Frame) -> None:
        app = self.app
        head = tk.Frame(page, bg=D_BG)
        head.pack(fill="x", pady=(px(4), 0))
        self.about_logo = logo_image(px(84), bg=D_BG) or app.icon
        tk.Label(head, image=self.about_logo, bg=D_BG).pack(side="left", padx=(0, px(18)))
        texts = tk.Frame(head, bg=D_BG)
        texts.pack(side="left", fill="x")
        label(texts, core.APP_NAME, font=F["h2"]).pack(anchor="w")
        ver = tk.Frame(texts, bg=D_BG)
        ver.pack(anchor="w", pady=(px(4), 0))
        name = core.version_name()
        label(ver, f"Version {core.VERSION}" + (f"  “{name}”" if name else ""), fg=T.text,
              font=F["small_bold"]).pack(side="left")
        copy = label(ver, "Copy", fg=T.accent, font=F["small_bold"], cursor="hand2")
        copy.pack(side="left", padx=(px(10), 0))
        copy.bind("<Button-1>", lambda e: (app.copy(f"{core.APP_NAME} {core.VERSION}"), copy.configure(text="Copied")))
        built, commit = core.build_info()
        if built:
            try:
                when = datetime.strptime(built, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone()
                built_text = f"Compiled {when:%B} {when.day}, {when.year} at {when:%I:%M %p}".replace(" 0", " ")
            except ValueError:
                built_text = f"Compiled {built}"
            if commit:
                built_text += f"  ·  build {commit[:7]}"
        else:
            built_text = "Running from source (not a compiled build)"
        label(texts, built_text, fg=T.muted, font=F["small"]).pack(anchor="w", pady=(px(2), 0))
        label(texts, "Spotify playlists, synced to your drives and MP3 players.", fg=T.faint,
              font=F["small"]).pack(anchor="w", pady=(px(4), 0))

        # Updates: status, Check now / Restart, and the automatic-download switch
        card = Rounded(page, fill=T.surface, radius=px(10), padx=px(14), pady=px(12), outer=D_BG)
        card.pack(fill="x", pady=(px(18), 0))
        top = tk.Frame(card, bg=T.surface)
        top.pack(fill="x")
        self.upd_light = StatusLight(top, T.surface, size=10)
        self.upd_light.pack(side="left", padx=(0, px(10)))
        words = tk.Frame(top, bg=T.surface)
        words.pack(side="left", fill="x", expand=True)
        self.upd_title = label(words, "", font=F["bold"], bg=T.surface)
        self.upd_title.pack(anchor="w")
        self.upd_sub = label(words, "", fg=T.muted, font=F["small"], bg=T.surface, wraplength=px(300))
        self.upd_sub.pack(anchor="w")
        self.upd_btn = PillButton(top, "Check now", self.update_action, kind="secondary", size="sm", bg=T.surface)
        self.upd_btn.pack(side="right")
        self.auto_update = tk.BooleanVar(value=app.settings.auto_update)
        Toggle(card, "Download updates automatically", self.auto_update, bg=T.surface,
               sub="New versions download in the background and install when SpotiBuild restarts."
               ).pack(anchor="w", pady=(px(12), 0))
        app.updates.on_change(self.show_update_state)
        self.show_update_state()

        maker = Rounded(page, fill=T.surface, radius=px(10), padx=px(14), pady=px(12), outer=D_BG)
        maker.pack(fill="x", pady=(px(18), 0))
        pic = tk.Label(maker, bg=T.surface, image=app.avatar.photo(px(44), ring=T.accent) or "")
        pic.pack(side="left", padx=(0, px(14)))
        who = tk.Frame(maker, bg=T.surface)
        who.pack(side="left", fill="x", expand=True)
        label(who, "Made by", fg=T.faint, font=F["small"]).pack(anchor="w")
        label(who, core.APP_AUTHOR, font=F["bold"]).pack(anchor="w")
        PillButton(maker, "GitHub", lambda: webbrowser.open(core.AUTHOR_URL), kind="secondary", size="sm",
                   icon=icon_open, bg=T.surface).pack(side="right")
        app.avatar.on_change(lambda: pic.winfo_exists() and pic.configure(
            image=app.avatar.photo(px(44), ring=T.accent) or ""))

        links = tk.Frame(page, bg=D_BG)
        links.pack(fill="x", pady=(px(14), 0))
        PillButton(links, "All releases", lambda: webbrowser.open(core.RELEASES_URL), kind="outline",
                   size="sm", bg=D_BG).pack(side="left")
        self.credits_btn = PillButton(links, "Credits", self.toggle_credits, kind="chip", size="sm", bg=D_BG,
                                      icon=icon_chevron)
        self.credits_btn.pack(side="left", padx=(px(8), 0))
        self.history_btn = PillButton(links, "Version history", self.toggle_history, kind="chip", size="sm",
                                      bg=D_BG, icon=icon_chevron)
        self.history_btn.pack(side="left", padx=(px(8), 0))
        self.history = tk.Frame(page, bg=D_BG)
        for version, vname, note in core.VERSION_HISTORY:
            row = tk.Frame(self.history, bg=D_BG)
            row.pack(fill="x", pady=px(3))
            current = version == core.VERSION
            label(row, version, fg=T.accent if current else T.muted, font=F["small_bold"], width=7).pack(
                side="left", anchor="n")
            col = tk.Frame(row, bg=D_BG)
            col.pack(side="left", fill="x", expand=True)
            label(col, vname + ("  (this version)" if current else ""), fg=T.text, font=F["small_bold"]).pack(
                anchor="w")
            label(col, note, fg=T.faint, font=F["small"], wraplength=px(400)).pack(anchor="w")
        self.credits = tk.Frame(page, bg=D_BG)
        for title, names in (("Finds and downloads songs", "spotDL · yt-dlp"),
                             ("Converts audio", "FFmpeg"),
                             ("Gets past YouTube's checks", "Deno"),
                             ("Pictures and song tags", "Pillow · mutagen"),
                             ("Built with", "Python · Tk"),
                             ("Music data", "Spotify (playlists) · YouTube Music (audio)")):
            row = tk.Frame(self.credits, bg=D_BG)
            row.pack(fill="x", pady=px(2))
            label(row, title, fg=T.faint, font=F["small"], width=24).pack(side="left")
            label(row, names, fg=T.text, font=F["small"]).pack(side="left")
        label(self.credits, "Design, code and logo by TheFarawayDev. Please only download music you have the "
                            "right to use.", fg=T.faint, font=F["small"], wraplength=px(480)).pack(
            fill="x", pady=(px(8), 0))

    def show_update_state(self) -> None:
        if not self.winfo_exists():
            return
        u = self.app.updates
        checked = core.parse_time(self.app.settings.update_checked)
        when = f"Last checked {core.human_ago(checked)}" if checked else "Not checked yet"
        title, sub, color, pulse, button = {
            "checking": ("Checking for updates…", "Looking at the newest release on GitHub", T.info, True, None),
            "downloading": (f"Downloading the update… {u.percent}%", "You can keep using SpotiBuild",
                            T.info, True, None),
            "ready": (f"{updater.describe(u.info or {})} is ready", "Restart SpotiBuild to start using it. "
                      "It also installs when you close the app.", T.ok, False, "Restart now"),
            "error": ("Couldn't check for updates", u.message, T.warn, False, "Try again"),
            "unavailable": ("Automatic updates are off for this copy", u.message, T.muted, False, "Check now"),
            "newer": (u.message, "Get it from the Releases page.", T.ok, False, "Download"),
        }.get(u.state, ("SpotiBuild is up to date", when, T.ok, False, "Check now"))
        self.upd_title.configure(text=title)
        self.upd_sub.configure(text=sub)
        self.upd_light.set(color, pulse=pulse)
        if button:
            self.upd_btn.configure(text=button, kind="primary" if u.state in ("ready", "newer") else "secondary")
            self.upd_btn.state(["!disabled"])
        else:
            self.upd_btn.configure(text="Working…", kind="secondary")
            self.upd_btn.state(["disabled"])

    def update_action(self) -> None:
        u = self.app.updates
        if u.state == "ready":
            self.destroy()
            u.restart()
        elif u.state == "newer":
            webbrowser.open(core.RELEASES_URL + "/latest")
        else:
            u.check(quiet=False)

    def toggle_credits(self) -> None:
        self._toggle(self.credits, self.credits_btn, (self.history, self.history_btn))

    def toggle_history(self) -> None:
        self._toggle(self.history, self.history_btn, (self.credits, self.credits_btn))

    def _toggle(self, frame, button, other) -> None:
        """Show one of the folding sections (credits / version history) at a time."""
        other[0].pack_forget()
        other[1].configure(kind="chip")
        if frame.winfo_ismapped():
            frame.pack_forget()
            button.configure(kind="chip")
        else:
            frame.pack(fill="x", pady=(px(12), 0))
            button.configure(kind="chip_on")

    def fit_to_screen(self, start_tab: int) -> None:
        """Scroll the settings instead of growing past the bottom of small screens."""
        heights, width = [], 0
        for i in range(len(self.tabs.pages)):
            self.tabs.select(i)
            self.area.inner.update_idletasks()
            heights.append(self.area.inner.winfo_reqheight())
            width = max(width, self.area.inner.winfo_reqwidth())
        self.tabs.select(start_tab)
        avail = work_area(self.app.root)[3] - px(250)
        self.area.canvas.configure(height=max(px(240), min(max(heights), avail)), width=width)

    def toggle(self, parent, name: str, text: str, sub: str = "") -> None:
        Toggle(parent, text, self.flags[name], sub=sub).pack(anchor="w", pady=px(3))

    def device_key(self) -> str:
        return next((k for k, t in self.device_names.items() if t == self.device.get()), "generic")

    def device_changed(self, apply: bool = True) -> None:
        """Choosing a device fills in the settings that suit it (you can still change them)."""
        key = self.device_key()
        if apply:
            for name, value in core.DEVICES[key][1].items():
                if name == "audio_format":
                    if self.fmt.get() not in core.PLAYER_FORMATS:  # FLAC/WAV already play fine
                        self.fmt.set(value)
                elif name == "bitrate":
                    if self.fmt.get() == "mp3":
                        self.bitrate.set(value)
                elif name in self.flags:
                    self.flags[name].set(value)
        self.device_note.configure(text="Recommended settings filled in below." if apply and key != "generic"
                                   else "")
        fs = self.app.filesystem(self.cfg.root)
        probe = core.DriveConfig(root=self.cfg.root, device=key)
        self.fs_note.configure(text=core.filesystem_advice(fs, probe))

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
                if not ConfirmDialog(self.app, "Download songs again?",
                                     "Changing the format or file names means songs download again under "
                                     "the new names. Files already on the drive stay where they are.",
                                     ok_text="Change it").show():
                    return
            cfg.audio_format, cfg.bitrate, cfg.naming = self.fmt.get(), self.bitrate.get(), naming
            cfg.device = self.device_key()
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
        keys_before = (s.client_id, s.client_secret)
        s.client_id, s.client_secret = self.cid_box.value().strip(), self.secret.get().strip()
        if (s.client_id, s.client_secret) != keys_before:
            s.slow_until = ""  # a Spotify pause belonged to the old keys
        s.cookie_file = self.cookie_box.value().strip()
        s.auto_sync, s.threads = self.auto_sync.get(), int(self.threads.get() or 8)
        s.system_title_bar = not self.title_bar.get()
        s.splash = self.splash.get()
        s.animations = self.animations.get()
        if not self.app.smoke_test:
            wg.MOTION["on"] = s.animations
        s.auto_update = self.auto_update.get()
        s.lookup = next((k for k, v in self.lookup_names.items() if v == self.lookup.get()), "auto")
        s.save()
        self.result = True
        self.destroy()


class ToolsDialog(Dialog):
    """Shows spotDL / FFmpeg / Deno status and installs what's missing."""

    def __init__(self, app, auto: bool = False):
        self.auto, self.tried, self.todo = auto, set(), []
        super().__init__(app, "Setup & tools", heading="Setup & tools",
                         subtitle="SpotiBuild uses these free tools to find songs and save them "
                                  "as audio files.", width=520)
        self.widgets = {}
        for key, name, desc in (("spotdl", "spotDL", "Finds each song and downloads it. Required."),
                                ("ffmpeg", "FFmpeg", "Converts audio to your format. Required."),
                                ("deno", "Deno", "Gets downloads past YouTube's checks. Strongly recommended.")):
            row = Rounded(self.body, fill=T.raised, radius=px(8), padx=px(14), pady=px(12))
            row.pack(fill="x", pady=(0, px(8)))
            dot = StatusLight(row, T.raised, size=10)
            dot.pack(side="left", padx=(0, px(10)))
            texts = tk.Frame(row, bg=T.raised)
            texts.pack(side="left", fill="x", expand=True)
            label(texts, name, font=F["bold"]).pack(fill="x")
            detail = label(texts, desc, fg=T.muted, font=F["small"], wraplength=px(300))
            detail.pack(fill="x")
            button = PillButton(row, "…", None, kind="outline", size="sm", bg=T.raised)
            button.pack(side="right")
            self.widgets[key] = (dot, detail, button, desc)

        self.field_label(self.body, "Output")
        box = Rounded(self.body, fill=T.root, radius=px(8), padx=px(4), pady=px(4))
        box.pack(fill="both", expand=True)
        self.log = tk.Text(box, height=7, width=70, bg=T.root, fg=T.muted, bd=0, highlightthickness=0,
                           font=F["mono"], wrap="word", padx=px(8), pady=px(6), state="disabled")
        self.log.pack(fill="both", expand=True)
        self.add_button("Done", self.cancel, "primary")
        self.recheck = self.add_button("Re-check", self.refresh)
        self.all_btn = self.add_button("Set up everything", self.setup_all, "primary")
        self.all_btn.pack_forget()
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
            dot.set(T.muted, pulse=True)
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
            dot.set(T.ok if found else (T.warn if optional else T.danger))
            detail.configure(text=text)
            if action_text:
                button.configure(text=action_text, command=action,
                                 kind="primary" if (action and not found) else "outline")
                button.state(["!disabled"] if (action and not self.busy) else ["disabled"])
                button.pack(side="right")
            else:
                button.pack_forget()

        install = status.get("install_steps")
        if spotdl_cmd:
            set_row("spotdl", True, f"Version {status['spotdl_version']}",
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
            set_row("ffmpeg", True, "Ready")
        elif spotdl_cmd:
            set_row("ffmpeg", False, "Not found. spotDL can download a private copy.", "Download",
                    lambda: self.run([spotdl_cmd + ["--download-ffmpeg"]], "Downloading FFmpeg"))
        else:
            set_row("ffmpeg", False, "Install spotDL first, then download FFmpeg here.", "Download")

        # What "Set up everything" would do, in order.
        self.todo = []
        if not spotdl_cmd and install:
            self.todo.append(("spotdl", install, "Installing spotDL"))
        elif not spotdl_cmd and py_install:
            self.todo.append(("python", [py_install], "Installing Python"))
        if spotdl_cmd and not ffmpeg:
            self.todo.append(("ffmpeg", [spotdl_cmd + ["--download-ffmpeg"]], "Downloading FFmpeg"))
        if spotdl_cmd and not status["deno"]:
            self.todo.append(("deno", [spotdl_cmd + ["--download-deno"]], "Downloading Deno"))

        deno = status["deno"]
        if deno:
            set_row("deno", True, "Ready")
        elif spotdl_cmd:
            set_row("deno", False, "Not installed. Without it, YouTube often refuses downloads.", "Download",
                    lambda: self.run([spotdl_cmd + ["--download-deno"]], "Downloading Deno"), optional=True)
        else:
            set_row("deno", False, "Recommended. Available after spotDL is installed.", "Download", optional=True)

        waiting = [t for t in self.todo if t[0] not in self.tried]
        if waiting and not self.busy:
            self.all_btn.pack(side="right", padx=(px(8), 0))
        else:
            self.all_btn.pack_forget()
        if self.auto and not self.busy:
            if waiting:
                key, steps, title = waiting[0]
                self.tried.add(key)
                self.run(steps, title)
            else:
                self.auto = False
                if spotdl_cmd and ffmpeg:
                    self.write("✔ Everything is set up. You're ready to sync.")

    def setup_all(self):
        self.auto = True
        self.tried.clear()
        self.refresh()

    def run(self, steps: Optional[list[list[str]]], title: str):
        if not steps or self.busy:
            return
        self.all_btn.pack_forget()
        self.busy = True
        self.recheck.state(["disabled"])
        for key in self.widgets:
            self.widgets[key][2].state(["disabled"])
        self.write(f"── {title} ──")
        cmd = steps[-1]
        key = "spotdl" if ("pip" in " ".join(steps[-1]) or "python" in title.lower()) else \
            "ffmpeg" if "ffmpeg" in title.lower() else "deno"
        self.widgets[key][0].set(T.info, pulse=True)
        self.widgets[key][1].configure(text=f"{title}…")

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
# Activity panel
# --------------------------------------------------------------------------


class ActivityPanel(Rounded):
    """A side panel listing what syncs did: songs downloaded, notes and problems,
    grouped by sync, with filters and Copy / Save."""

    KINDS = {  # kind: (icon, icon colour, text colour)
        "song": (icon_down, T.accent, T.text),
        "ok": (icon_check, T.ok, T.text),
        "warn": (icon_alert, T.warn, T.warn),
        "err": (icon_cross, T.danger, "#ffb3ba"),
        "info": (icon_dot, T.faint, T.muted),
    }
    FILTERS = ("All", "Downloads", "Problems")

    def __init__(self, parent, app: "App"):
        super().__init__(parent, fill=T.bg, radius=px(10), outer=T.root, width=px(340))
        self.pack_propagate(False)
        self.app = app
        self.entries: list[dict] = []   # time, kind, text, raw lines, count of the same problem…
        self.dropped = 0                # entries removed so far (keeps line ids unique)
        self.in_summary = False
        self.filter = "All"
        self.unseen_problems = 0
        self.icons = {}

        head = tk.Frame(self, bg=T.bg, padx=px(18), pady=px(14))
        head.pack(fill="x")
        texts = tk.Frame(head, bg=T.bg)
        texts.pack(side="left", fill="x", expand=True)
        label(texts, "Activity", font=F["h2"]).pack(anchor="w")
        self.summary = label(texts, "Nothing yet", fg=T.muted, font=F["small"])
        self.summary.pack(anchor="w")
        PillButton(head, "", lambda: app.show_log(False), kind="icon", size="sm", icon=icon_cross).pack(
            side="right", anchor="n")

        chips = tk.Frame(self, bg=T.bg, padx=px(16))
        chips.pack(fill="x")
        self.chips = {}
        for name in self.FILTERS:
            chip = PillButton(chips, name, lambda n=name: self.set_filter(n), kind="chip", size="sm")
            chip.pack(side="left", padx=(0, px(6)))
            self.chips[name] = chip

        foot = tk.Frame(self, bg=T.bg, padx=px(12), pady=px(10))
        foot.pack(side="bottom", fill="x")
        PillButton(foot, "Copy", self.copy, kind="ghost", size="sm").pack(side="left")
        PillButton(foot, "Save…", self.save, kind="ghost", size="sm").pack(side="left")
        PillButton(foot, "Clear", self.clear, kind="ghost", size="sm").pack(side="right")

        box = tk.Frame(self, bg=T.bg, padx=px(6))
        box.pack(fill="both", expand=True, pady=(px(10), 0))
        self.text = tk.Text(box, bg=T.bg, fg=T.text, bd=0, highlightthickness=0, wrap="word", font=F["small"],
                            padx=px(10), pady=px(4), state="disabled", cursor="arrow",
                            selectbackground="#2f4f86", spacing1=px(3), spacing3=px(3))
        sb = ThinScrollbar(box, command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        self.text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        indent = px(66)
        self.text.tag_configure("time", foreground=T.faint, font=F["small"])
        for kind, (_, _, color) in self.KINDS.items():
            self.text.tag_configure(kind, foreground=color, lmargin2=indent)
        self.text.tag_configure("header", foreground=T.text, font=F["small_bold"], spacing1=px(12),
                                spacing3=px(4))
        self.text.tag_configure("session", foreground=T.accent, font=F["label"], spacing1=px(16), spacing3=px(6))
        self.empty = tk.Label(box, text="Sync a drive and everything it does shows up here.", bg=T.bg,
                              fg=T.faint, font=F["small"], wraplength=px(240), justify="center")
        self.set_filter("All")

    # -- entries --
    def icon(self, kind: str):
        if kind not in self.icons:
            fn, color, _ = self.KINDS[kind]
            self.icons[kind] = icon_photo(fn, px(18), px(11), color, T.bg, badge=blend(color, T.bg, 0.82))
        return self.icons[kind]

    @staticmethod
    def classify(text: str, tag: str) -> tuple[str, str]:
        """(kind, cleaned text) for a log line."""
        if tag == "header":
            return ("session" if text.startswith("Sync started") or text.startswith(core.APP_NAME) else "header",
                    text)
        for prefix, kind in (("↓ ", "song"), ("✔ ", "ok"), ("! ", "warn"), ("✖ ", "err")):
            if text.startswith(prefix):
                return kind, text[len(prefix):]
        return {"ok": "ok", "warn": "warn", "err": "err"}.get(tag, "info"), text

    def add(self, text: str, tag: str) -> None:
        import time as _time

        kind, text = self.classify(text, tag)
        now = datetime.now().strftime("%H:%M")
        if kind in ("session", "header"):
            self.in_summary = kind == "header" and text in ("Summary", "Cancelled")
        entry = {"id": len(self.entries) + self.dropped, "t": now, "kind": kind, "text": text, "raw": [text],
                 "count": 1, "key": "", "songs": [], "mt": _time.monotonic(),
                 "summary": self.in_summary}  # the recap at the end repeats problems already counted
        if kind in ("warn", "err"):
            key, song, reason, advice = core.friendly_problem(text)
            if key:
                if self.merge_problem(kind, key, song, text, reason, advice):
                    return
                entry.update(key=key, songs=[song] if song else [], reason=reason, advice=advice,
                             text=core.problem_text(reason, advice, [song] if song else [], 1))
            else:  # the very same message again in this sync: count it instead of repeating it
                if self.merge_problem(kind, "same:" + text, "", text, text, ""):
                    return
                entry.update(key="same:" + text, reason=text, advice="", base=text)
        self.entries.append(entry)
        if len(self.entries) > 4000:
            self.dropped += 1000
            del self.entries[:1000]
            self.render()
        elif self.matches(kind):
            self.write(entry)
        if kind in ("warn", "err") and not entry["summary"] and not self.app.log_visible and self.app.busy:
            self.unseen_problems += 1
        self.update_summary()

    def merge_problem(self, kind, key, song, raw, reason, advice) -> bool:
        """The same problem again in this sync: count it on the existing line."""
        import time as _time

        now = _time.monotonic()
        for e in reversed(self.entries):
            if e["kind"] == "session":
                break
            if e["kind"] not in ("warn", "err") or not e["key"]:
                continue
            # spotDL often follows a specific YouTube error with a generic one for the same song
            if key == "dl" and e["key"] not in ("dl",) and not e["key"].startswith("same:") and now - e["mt"] < 3:
                e["raw"].append(raw)
                return True
            if e["key"] == key and e["kind"] == kind:
                e["count"] += 1
                e["mt"] = now
                e["t"] = datetime.now().strftime("%H:%M")
                if song and song not in e["songs"]:
                    e["songs"].append(song)
                e["raw"].append(raw)
                if e.get("base"):
                    e["text"] = f"{e['base']}  (×{e['count']})"
                else:
                    e["text"] = core.problem_text(e["reason"], e["advice"], e["songs"], e["count"])
                self.rewrite(e)
                if not self.app.log_visible and self.app.busy:
                    self.unseen_problems += 1
                self.update_summary()
                return True
        return False

    def matches(self, kind: str) -> bool:
        if self.filter == "Downloads":
            return kind in ("song", "session", "header")
        if self.filter == "Problems":
            return kind in ("warn", "err", "session")
        return True

    def at_bottom(self) -> bool:
        try:
            return self.text.yview()[1] >= 0.995
        except tk.TclError:
            return True

    def write(self, entry, follow: Optional[bool] = None) -> None:
        stamp, kind, text = entry["t"], entry["kind"], entry["text"]
        t = self.text
        follow = self.at_bottom() if follow is None else follow  # don't yank someone reading back
        t.configure(state="normal")
        tag = f"e{entry['id']}"
        if kind in ("session", "header"):
            t.insert("end", (text.upper() if kind == "session" else text) + "\n", kind)
        else:
            img = self.icon(kind)
            if img is not None:
                t.image_create("end", image=img, padx=px(2))
            t.insert("end", f"  {stamp}  ", ("time", tag + "t"))
            t.insert("end", text, (kind, tag))
            t.insert("end", "\n", kind)
        t.configure(state="disabled")
        if follow:
            t.yview_moveto(1.0)
        self.empty.place_forget()

    def rewrite(self, entry) -> None:
        """Update a line in place (a problem that happened again)."""
        t, tag = self.text, f"e{entry['id']}"
        ranges = t.tag_ranges(tag)
        if not ranges:
            return
        follow = self.at_bottom()
        t.configure(state="normal")
        t.delete(ranges[0], ranges[1])
        t.insert(ranges[0], entry["text"], (entry["kind"], tag))
        stamp = t.tag_ranges(tag + "t")
        if stamp:
            t.delete(stamp[0], stamp[1])
            t.insert(stamp[0], f"  {entry['t']}  ", ("time", tag + "t"))
        t.configure(state="disabled")
        if follow:
            t.yview_moveto(1.0)

    def render(self) -> None:
        t = self.text
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.configure(state="disabled")
        shown = [e for e in self.entries if self.matches(e["kind"])]
        for e in shown:
            self.write(e, follow=False)
        t.yview_moveto(1.0)
        if not [e for e in shown if e["kind"] not in ("session", "header")]:
            self.empty.configure(text={"Problems": "No problems. Nice!",
                                       "Downloads": "No songs downloaded yet."}.get(
                self.filter, "Sync a drive and everything it does shows up here."))
            self.empty.place(relx=0.5, rely=0.4, anchor="center")

    def set_filter(self, name: str) -> None:
        self.filter = name
        for n, chip in self.chips.items():
            chip.configure(kind="chip_on" if n == name else "chip")
        self.render()

    def update_summary(self) -> None:
        songs = sum(1 for e in self.entries if e["kind"] == "song")
        problems = sum(e["count"] for e in self.entries if e["kind"] in ("warn", "err") and not e["summary"])
        parts = []
        if songs:
            parts.append(f"{songs} song{'s' if songs != 1 else ''} downloaded")
        if problems:
            parts.append(f"{problems} problem{'s' if problems != 1 else ''}")
        self.summary.configure(text=" · ".join(parts) or "Nothing yet")
        self.chips["Problems"].configure(text=f"Problems ({problems})" if problems else "Problems")
        self.app.update_activity_button()

    def plain(self) -> str:
        lines = []
        for e in self.entries:
            if e["kind"] in ("session", "header"):
                lines.append(f"\n== {e['text']} ==")
                continue
            lines.append(f"{e['t']}  {e['text']}")
            if e["key"] and not e["key"].startswith("same:"):  # the original messages, for digging in
                lines += [f"        {r}" for r in e["raw"]]
        return "\n".join(lines)

    def copy(self) -> None:
        self.app.root.clipboard_clear()
        self.app.root.clipboard_append(self.plain())
        Toast(self.app, "Activity copied to clipboard", seconds=3)

    def save(self) -> None:
        path = filedialog.asksaveasfilename(parent=self.app.root, title="Save activity",
                                            defaultextension=".txt",
                                            initialfile=f"SpotiBuild activity {datetime.now():%Y-%m-%d %H%M}.txt",
                                            filetypes=[("Text files", "*.txt")])
        if path:
            try:
                Path(path).write_text(self.plain() + "\n", encoding="utf-8")
                Toast(self.app, "Activity saved", Path(path).name, seconds=3)
            except OSError as exc:
                Toast(self.app, "Couldn't save", str(exc), TOAST_WARN)

    def clear(self) -> None:
        self.dropped += len(self.entries)
        self.entries.clear()
        self.unseen_problems = 0
        self.render()
        self.update_summary()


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
            text = re.sub(r": (Downloading|Converting|Embedding metadata|Processing|Done)$", r"  ·  \1", line)
            self.app.post(lambda: self.app.set_detail(text))
        elif kind == "downloaded":
            self.app.new_songs += 1  # only read on the Tk thread after the sync ends
            m = re.match(r'Downloaded "(.*)":', line)
            self._log("↓ " + (m.group(1) if m else line), "ok")
        elif kind == "skipped":
            self.skipped += 1
        elif kind == "ratelimit":
            if not getattr(self, "rate_hinted", False):
                self.rate_hinted = True  # the engine already logged the details
                own = self.app.settings.has_keys
                self.app.post(lambda: Toast(
                    self.app, "Spotify is slowing look-ups down",
                    "This is Spotify's limit on your keys; syncing carries on more slowly." if own else
                    "Add your own free Spotify keys in Settings to speed it up.", TOAST_WARN, seconds=10))
        elif kind in ("progress", "found"):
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
        self.app.post(lambda: self.app.now_syncing(index, count, playlist))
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
    BANNER_H = 216

    def __init__(self, root: tk.Tk, path: Optional[str] = None, smoke_test: Optional[float] = None,
                 setup_tools: bool = False):
        self.root = root
        self.smoke_test = smoke_test
        self.setup_tools = setup_tools  # just installed: set up spotDL, FFmpeg and Deno straight away
        self.errors: list[str] = []
        root.report_callback_exception = self.on_tk_error
        self.st = Style(root)
        self.covers = Covers(self)
        self.icon = tk.PhotoImage(data=ICON_64)
        self.icon_small = tk.PhotoImage(data=ICON_28)
        self.icon_tiny = self.icon.subsample(3)
        if Image is not None:
            try:
                import base64
                import io

                img = Image.open(io.BytesIO(base64.b64decode(ICON_64))).convert("RGBA")
                self.icon_tiny = ImageTk.PhotoImage(img.resize((px(18), px(18)), Image.LANCZOS))
            except Exception:
                pass
        root.iconphoto(True, self.icon)
        self.settings = core.AppSettings.load()
        self.quitting = False
        # Liquid open/close animations (off in automated runs unless asked for)
        wg.MOTION["on"] = self.settings.animations and (not smoke_test or bool(os.environ.get("MDS_ANIMATE")))
        self.chrome: Optional[WindowChrome] = None
        if IS_WINDOWS and not self.settings.system_title_bar and not os.environ.get("MDS_SYSTEM_TITLEBAR"):
            try:
                self.chrome = WindowChrome(self)
            except Exception:
                self.chrome = None
        root.title(core.APP_NAME)
        x0, y0, work_w, work_h = work_area(root)
        title_bar = px(40)
        width = min(px(1120), work_w - px(24))
        height = min(px(820), work_h - title_bar - px(12))
        x = x0 + max(0, (work_w - width) // 2)
        y = y0 + max(0, (work_h - height - title_bar) // 2)
        root.geometry(f"{width}x{height}+{x}+{y}")
        root.minsize(min(px(820), width), min(px(560), height))
        self.banner_h = px(self.BANNER_H) if height >= px(760) else px(172)

        self.queue: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._usage_cache: dict[str, tuple] = {}
        self.fs_cache: dict[str, str] = {}
        self.avatar = Avatar(self)
        self.tools: Optional[core.Tools] = None
        self.tool_status: dict = {}
        self.cfg: Optional[core.DriveConfig] = None
        self.drives: list[core.Drive] = []
        self.custom_roots: list[Path] = []
        self.choices: list[Path] = []
        self.drive_items: dict[Path, DriveItem] = {}
        self.busy = False
        self.automatic = False
        self.sync_ui: Optional[GuiUI] = None
        self.initial_path = path
        self.scanning = False
        self.total_songs = 0
        self.new_songs = 0
        self.sync_count = 0
        self.auto_hold_until = datetime.min
        self.hover_row = ""
        self.banner_color = "#1f3f7a"
        self.syncing_now: Optional[tuple[str, str]] = None  # the playlist being synced
        self.result_status: Optional[tuple] = None  # (drive, title, detail) of the last sync
        self.updates = Updates(self)

        self.build()
        if not self.chrome:
            dark_title_bar(root, T.root)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(40, self.drain)
        root.after(100, self.startup)
        self.splash = None
        if (self.settings.splash and not os.environ.get("MDS_NO_SPLASH")
                and (not smoke_test or os.environ.get("MDS_SPLASH"))):
            self.splash = Splash(self)
        if smoke_test:
            root.after(int(smoke_test * 1000), self.root.destroy)
            if self.chrome:  # automated check: the window must have a taskbar button
                root.after(max(500, int(smoke_test * 1000) - 1500), self.check_taskbar)

    def stress_test(self) -> None:
        """Automated runs (MDS_STRESS=1): put the window through everything people do to it —
        maximize / restore (own title bar and Windows' own, e.g. Win+Up or snapping), true
        fullscreen, minimize, quick resizes, the Activity panel — timing each step. Results go
        to $MDS_STRESS_LOG; anything slow or broken is recorded as an error."""
        import time as _time

        root, results, profile = self.root, [], []
        hwnd = (self.chrome.hwnd if self.chrome else 0) or 0
        user32 = None
        if IS_WINDOWS:
            try:
                import ctypes

                user32 = ctypes.windll.user32
                hwnd = hwnd or user32.GetParent(root.winfo_id())
            except Exception:
                user32 = None

        def show(cmd):
            if user32 and hwnd:
                user32.ShowWindow(hwnd, cmd)

        def area(whole=False):
            if self.chrome:
                return self.chrome.monitor_work_area(whole)[2:]
            return None

        before: dict = {}  # step name -> window size just before it ran
        # what size the window must be after each step (checked with the custom title bar)
        expect = {"maximize (title bar)": lambda: area(), "fullscreen on (F11)": lambda: area(True),
                  "fullscreen while maximized": lambda: area(True),
                  "restore (title bar)": lambda: before["maximize (title bar)"],
                  "fullscreen off (Esc)": lambda: before["fullscreen on (F11)"],
                  "medium": lambda: (1100, 720)}

        steps = [("maximize (title bar)", lambda: self.chrome.toggle_maximize() if self.chrome else
                  root.state("zoomed") if IS_WINDOWS else root.attributes("-zoomed", True)),
                 ("restore (title bar)", lambda: self.chrome.toggle_maximize() if self.chrome else
                  root.state("normal") if IS_WINDOWS else root.attributes("-zoomed", False)),
                 ("maximize (Windows, Win+Up)", lambda: show(3)),
                 ("restore (Windows)", lambda: show(9)),
                 ("fullscreen on (F11)", lambda: self.toggle_fullscreen(True)),
                 ("fullscreen off (Esc)", lambda: self.toggle_fullscreen(False)),
                 ("activity open", lambda: self.show_log(True)),
                 ("maximize with activity", lambda: self.chrome.toggle_maximize() if self.chrome else None),
                 ("restore with activity", lambda: self.chrome.toggle_maximize() if self.chrome else None),
                 ("minimize", lambda: show(6)),
                 ("restore from minimized", lambda: show(9)),
                 ("double-click maximize x6", lambda: [self.chrome.toggle_maximize() or root.update()
                                                       for _ in range(6)] if self.chrome else None),
                 ("fullscreen while maximized", lambda: (self.chrome and self.chrome.toggle_maximize(),
                                                         self.toggle_fullscreen(True))),
                 ("leave fullscreen", lambda: (self.toggle_fullscreen(False), self.chrome
                                               and self.chrome.maximized and self.chrome.toggle_maximize())),
                 ("Windows maximize, then title bar", lambda: (show(3), root.update(),
                                                               self.chrome and self.chrome.toggle_maximize())),
                 ("rapid resizes x40 (plain)", lambda: [
                     root.geometry(f"{700 + (k * 97) % 1400}x{500 + (k * 61) % 700}") or root.update()
                     for k in range(40)]),
                 ("rapid resizes x40 (as when dragging an edge)", lambda: [
                     (self.chrome.resize_to if self.chrome else root.geometry)(
                         f"{700 + (k * 97) % 1400}x{500 + (k * 61) % 700}") or root.update() for k in range(40)]),
                 ("sync running, maximize", lambda: (self.sync_button(), self.chrome
                                                     and self.chrome.toggle_maximize())),
                 ("sync running, restore", lambda: self.chrome and self.chrome.toggle_maximize()),
                 ("small", lambda: root.geometry("700x520")),
                 ("big", lambda: root.geometry(f"{root.winfo_screenwidth() - 40}x{root.winfo_screenheight() - 80}+0+0")),
                 ("activity closed", lambda: self.show_log(False)),
                 ("medium", lambda: root.geometry("1100x720"))]

        def run(i=0):
            if i >= len(steps):
                try:
                    alive = bool(root.winfo_exists()) and root.winfo_viewable()
                except tk.TclError:
                    alive = False
                summary = {"steps": results, "alive": alive, "errors": len(self.errors),
                           "messages": [e.strip().splitlines()[-1] for e in self.errors][:10],
                           "profile": profile}
                out = os.environ.get("MDS_STRESS_LOG")
                if out:
                    try:
                        Path(out).write_text(json.dumps(summary, indent=1), encoding="utf-8")
                    except OSError:
                        pass
                sys.stderr.write(f"STRESS {json.dumps({k: v for k, v in summary.items() if k != 'profile'})}\n")
                return
            name, action = steps[i]
            prof = None
            if os.environ.get("MDS_STRESS_PROFILE") and name.startswith("rapid"):
                import cProfile

                prof = cProfile.Profile()
                prof.enable()
            before[name] = (root.winfo_width(), root.winfo_height())
            t = _time.perf_counter()
            try:
                action()
                root.update()
                if prof:
                    import io
                    import pstats

                    prof.disable()
                    for order in ("tottime", "cumulative"):
                        buf = io.StringIO()
                        pstats.Stats(prof, stream=buf).sort_stats(order).print_stats(30)
                        profile.append(buf.getvalue())
                ms = round((_time.perf_counter() - t) * 1000)
                results.append([name, ms, root.winfo_width(), root.winfo_height()])
                want = expect.get(name)
                want = want() if (want and self.chrome) else None
                if want and (abs(root.winfo_width() - want[0]) > 2 or abs(root.winfo_height() - want[1]) > 2):
                    self.errors.append(f"'{name}': window is {root.winfo_width()}x{root.winfo_height()}, "
                                       f"should be {want[0]}x{want[1]}")
                limit = 40 * 250 if "x40" in name else 6 * 400 if "x6" in name else 1500
                if ms > limit:  # (a cloud test machine draws without a graphics card: generous limits)
                    self.errors.append(f"'{name}' took {ms} ms")
            except Exception as exc:
                results.append([name, -1, str(exc)])
                self.errors.append(f"'{name}' failed: {exc}")
            root.after(450, lambda: run(i + 1))

        run()

    def check_taskbar(self) -> None:
        if self.chrome and not self.chrome.taskbar_ok():
            self.errors.append("The window has no taskbar button")
            sys.stderr.write("✖ The window has no taskbar button\n")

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
        try:
            self.root.after(40, self.drain)
        except tk.TclError:
            pass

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
        """Any error in a button, timer or redraw: noted (Activity, errors.log), never fatal."""
        try:
            import traceback

            text = "".join(traceback.format_exception(exc_type, exc, tb))
        except Exception:
            text = f"{exc_type}: {exc}"
        if len(self.errors) < 200:
            self.errors.append(text)
        write_error_log(text)
        try:
            if sys.stderr:
                sys.stderr.write(text)
        except Exception:
            pass
        now = time.monotonic()
        if now - getattr(self, "_last_err_log", 0) < 2 and str(exc) == getattr(self, "_last_err", None):
            return  # the same error over and over (e.g. in a timer): say it once
        self._last_err_log, self._last_err = now, str(exc)
        try:
            self.log(f"✖ Something went wrong: {exc}", "err")
        except Exception:
            pass

    def dialog_opened(self, dialog: tk.Toplevel) -> None:
        if self.smoke_test:  # never block an automated run on a dialog
            self.root.after(int(self.smoke_test * 1000) - 300, lambda: dialog.winfo_exists() and dialog.destroy())

    # ---------- layout ----------

    def build(self) -> None:
        r = self.root
        r.columnconfigure(1, weight=1)
        r.rowconfigure(1, weight=1)
        gap = px(8)
        if self.chrome:
            self.chrome.build(row=0)
        top_gap = 0 if self.chrome else gap
        self.top_gap = top_gap

        # ===== Sidebar =====
        side = Rounded(r, fill=T.bg, radius=px(10), outer=T.root, width=px(268))
        side.grid(row=1, column=0, sticky="nsew", padx=(gap, gap), pady=(top_gap, 0))
        side.pack_propagate(False)

        if not self.chrome:  # the Windows title bar already shows the name
            brand = tk.Frame(side, bg=T.bg, padx=px(18), pady=px(16))
            brand.pack(fill="x")
            tk.Label(brand, image=self.icon_small, bg=T.bg).pack(side="left", padx=(0, px(10)))
            label(brand, core.APP_NAME, font=F["h2"]).pack(side="left")

        head = tk.Frame(side, bg=T.bg, padx=px(18))
        head.pack(fill="x", pady=(px(18) if self.chrome else px(4), px(8)))
        label(head, "Your drives", font=F["bold"], fg=T.muted).pack(side="left")
        self.btn_browse = PillButton(head, "", self.browse, kind="icon", size="sm", icon=icon_plus)
        self.btn_browse.pack(side="right")
        Tooltip(self.btn_browse, "Add a folder: a player that only shows up as a device, a phone's music "
                                 "folder, or any folder on this computer.")
        self.btn_rescan = PillButton(head, "", lambda: self.scan_drives(user=True), kind="icon", size="sm",
                                     icon=icon_sync)
        self.btn_rescan.pack(side="right", padx=(0, px(4)))
        Tooltip(self.btn_rescan, "Look for drives again")

        bottom = tk.Frame(side, bg=T.bg, padx=px(10), pady=px(10))
        bottom.pack(side="bottom", fill="x")
        self.update_card = UpdateCard(bottom, self)
        self.tools_card = ToolsCard(bottom, self.open_tools)
        self.tools_card.pack(fill="x")
        self.updates.on_change(self.update_card.refresh)
        self.update_card.refresh()
        Tooltip(self.tools_card, "spotDL finds and downloads songs, FFmpeg converts them, Deno gets past "
                                 "YouTube's checks.  Green: ready · Red: missing · Orange: recommended.  "
                                 "Click for Setup & tools.")
        PillButton(bottom, "Settings", lambda: self.open_settings("computer"), kind="nav",
                   icon=icon_sliders).pack(fill="x", pady=(px(6), 0))

        self.drive_hint = label(side, "", fg=T.faint, font=F["small"], wraplength=px(220))
        scroll = ScrollArea(side, T.bg)
        scroll.pack(fill="both", expand=True, padx=(px(8), px(4)))
        self.drive_list = scroll.inner

        # ===== Main panel =====
        main = Rounded(r, fill=T.bg, radius=px(10), outer=T.root)
        main.grid(row=1, column=1, sticky="nsew", padx=(0, gap), pady=(top_gap, 0))
        main.columnconfigure(0, weight=1)
        main.rowconfigure(3, weight=1)
        self.main = main

        self.banner = tk.Canvas(main, height=self.banner_h, bg=T.bg, highlightthickness=0, bd=0)
        self.banner.grid(row=0, column=0, sticky="ew")
        self.banner.bind("<Configure>", lambda e: self.queue_banner())

        actions = tk.Frame(main, bg=T.bg, padx=px(24), pady=px(14))
        actions.grid(row=1, column=0, sticky="ew")
        self.btn_sync_all = PillButton(actions, "", lambda: self.sync_button(), kind="play", size="xl",
                                       icon=icon_sync)
        self.btn_sync_all.pack(side="left")
        self.sync_tip = Tooltip(self.btn_sync_all, "Sync every playlist on this drive now (F5)")
        self.btn_sync_sel = PillButton(actions, "Sync selected", lambda: self.start_sync(self.selected()),
                                       kind="outline", size="md")
        self.btn_sync_sel.pack(side="left", padx=(px(18), 0))
        self.auto_chip = PillButton(actions, "Next sync in 00:00", self.interval_menu, kind="chip", size="md",
                                    icon=icon_sync, grow_only=True)
        self.auto_chip.pack(side="left", padx=(px(10), 0))
        Tooltip(self.auto_chip, "Click to change how often this drive syncs by itself. The schedule and the "
                                "last sync time are saved on the drive.")
        self.prune_var = tk.BooleanVar(value=False)
        self.chk_prune = Toggle(actions, "Clean up removed songs", self.prune_var)
        self.chk_prune.pack(side="left", padx=(px(18), 0))
        self.prune_tip = Tooltip(self.chk_prune, "")
        self.btn_drive_settings = PillButton(actions, "", lambda: self.open_settings("drive"), kind="icon",
                                             size="lg", icon=icon_sliders)
        self.btn_drive_settings.pack(side="right", before=self.btn_sync_sel)
        Tooltip(self.btn_drive_settings, "Drive settings")
        self.btn_open_drive = PillButton(actions, "", lambda: self.cfg and open_path(self.cfg.music_root),
                                         kind="icon", size="lg", icon=icon_open)
        self.btn_open_drive.pack(side="right", padx=(0, px(4)), before=self.btn_sync_sel)
        Tooltip(self.btn_open_drive, "Open the music folder")
        self.btn_eject = PillButton(actions, "", self.eject, kind="icon", size="lg", icon=icon_eject)
        self.btn_eject.pack(side="right", padx=(0, px(4)), before=self.btn_sync_sel)
        Tooltip(self.btn_eject, "Eject: safe to unplug the drive or MP3 player afterwards")
        self.actions = actions
        actions.bind("<Configure>", lambda e: self.fit_actions(e.width))
        self.compact = None

        # Header of the list: title and count on the left; search, Add and More on the right.
        # A grid keeps them aligned on one baseline and lets the search box give way first.
        listhead = tk.Frame(main, bg=T.bg, padx=px(24))
        listhead.grid(row=2, column=0, sticky="ew", pady=(px(2), px(8)))
        listhead.columnconfigure(2, weight=1)
        title = tk.Frame(listhead, bg=T.bg)
        title.grid(row=0, column=0, sticky="w")
        label(title, "Playlists", font=F["h2"]).pack(side="left")
        self.count_label = label(title, "", fg=T.muted, font=F["small"])
        self.count_label.pack(side="left", padx=(px(10), 0), pady=(px(5), 0))
        self.search = InputBox(listhead, placeholder="Search playlists", icon=icon_search, width=20,
                               radius=px(18))
        self.search.grid(row=0, column=3, sticky="e", padx=(px(16), px(8)))
        self.btn_make = PillButton(listhead, "", self.make_playlist, kind="icon", size="md", icon=icon_listadd)
        self.btn_make.grid(row=0, column=4, sticky="e", padx=(0, px(6)))
        Tooltip(self.btn_make, "Make a playlist on the player from songs already on this drive")
        self.btn_add = PillButton(listhead, "Add music", self.add_playlist, kind="primary", size="md",
                                  icon=icon_plus)
        self.btn_add.grid(row=0, column=5, sticky="e")
        Tooltip(self.btn_add, "Add a playlist or song from Spotify, YouTube or SoundCloud (Ctrl+N)")
        self.btn_more = PillButton(listhead, "", self.more_menu_open, kind="icon", size="md", icon=icon_dots)
        self.btn_more.grid(row=0, column=6, sticky="e", padx=(px(4), 0))
        Tooltip(self.btn_more, "More for the selected playlist")
        self.listhead = listhead
        listhead.bind("<Configure>", lambda e: self.fit_listhead(e.width))
        self.list_compact = None
        self._search_text = ""

        def searched(*_):
            # the placeholder changing (e.g. on resize) is not a new search
            text = self.search.value()
            if text != self._search_text:
                self._search_text = text
                self.refresh_playlists()

        self.search.var.trace_add("write", searched)
        self.btn_folder = self.btn_rename = self.btn_remove = self.btn_more

        table = tk.Frame(main, bg=T.bg)
        table.grid(row=3, column=0, sticky="nsew", padx=px(14), pady=(0, px(12)))
        cols = ("name", "tracks", "removed", "last")
        show = "tree headings" if self.covers.enabled else "headings"
        self.tree = ttk.Treeview(table, columns=cols, show=show, selectmode="extended")
        self.tree.column("#0", width=px(64), minwidth=px(64), stretch=False, anchor="center")
        self.tree.heading("#0", text="")
        self.sort_key, self.sort_reverse = "name", False
        self.columns = {"name": ("TITLE", 320, "w", True), "tracks": ("SONGS", 80, "e", False),
                        "removed": ("LEFT THE PLAYLIST", 160, "e", False), "last": ("SYNCED", 110, "e", False)}
        for col, (text, width, anchor, stretch) in self.columns.items():
            self.tree.heading(col, text=text, anchor=anchor, command=lambda c=col: self.sort_by(c))
            self.tree.column(col, width=px(width), anchor=anchor, stretch=stretch, minwidth=px(40))
        self.tree.bind("<Configure>", lambda e: self.fit_columns(e.width), add="+")
        self.tree.tag_configure("hover", background=T.surface2)
        self.tree.tag_configure("pending", foreground=T.text)
        sb = ThinScrollbar(table, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        # A hairline under the column titles, like Spotify's track list
        self.head_line = tk.Frame(self.tree, bg=T.line, height=1)
        self.tree.bind("<Configure>", lambda e: self.place_head_line(), add="+")
        self.tree.bind("<<TreeviewSelect>>", lambda e: (self.set_hover_row(""), self.update_buttons()))
        self.tree.bind("<Double-1>", lambda e: self.open_selected())
        self.tree.bind("<Button-3>", self.context_menu)
        self.tree.bind("<Button-2>" if core.IS_MAC else "<Control-Button-1>", self.context_menu)
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.tree.bind("<Motion>", self.on_row_hover)
        self.tree.bind("<Leave>", lambda e: self.set_hover_row(""))
        self.empty = tk.Frame(table, bg=T.bg)
        self.empty_title = tk.Label(self.empty, bg=T.bg, fg=T.text, font=F["h2"], justify="center")
        self.empty_title.pack()
        self.empty_text = tk.Label(self.empty, bg=T.bg, fg=T.muted, font=F["body"], justify="center")
        self.empty_text.pack(pady=(px(8), 0))
        self.empty_button = PillButton(self.empty, "Add music", self.add_playlist, kind="primary", size="md",
                                       icon=icon_plus)
        # ===== Activity panel (right) =====
        # The panel sits in a holder whose width slides open, so the panel itself
        # never re-flows while it moves.
        self.activity_w = px(340)
        self.activity_holder = tk.Frame(r, bg=T.root, width=self.activity_w, height=1)
        self.activity_holder.grid_propagate(False)
        self.activity_holder.pack_propagate(False)
        self.activity = ActivityPanel(self.activity_holder, self)
        self.activity.place(x=0, y=0, width=self.activity_w, relheight=1)
        self.log_visible = False
        self._log_anim = 0

        # ===== Bottom bar (like Spotify's player bar) =====
        bar = tk.Frame(r, bg=T.root, padx=px(16), pady=px(12))
        bar.grid(row=2, column=0, columnspan=3, sticky="ew")
        bar.columnconfigure(0, weight=3, uniform="bar")
        bar.columnconfigure(1, weight=4, uniform="bar")
        bar.columnconfigure(2, weight=3, uniform="bar")
        now = tk.Frame(bar, bg=T.root)
        now.grid(row=0, column=0, sticky="w")
        self.now_art = tk.Label(now, bg=T.root, image=self.icon_small)
        self.now_art.pack(side="left", padx=(0, px(12)))
        now_text = tk.Frame(now, bg=T.root)
        now_text.pack(side="left")
        self.status = label(now_text, "Starting…", font=F["bold"])
        self.status.pack(anchor="w")
        self.detail = label(now_text, "", fg=T.muted, font=F["small"])
        self.detail.pack(anchor="w")
        mid = tk.Frame(bar, bg=T.root)
        mid.grid(row=0, column=1, sticky="ew")
        self.progress = ProgressLine(mid, bg=T.root)
        self.progress.pack(fill="x")
        counts = tk.Frame(mid, bg=T.root)
        counts.pack(fill="x")
        self.left_count = label(counts, "", fg=T.muted, font=F["small"])
        self.left_count.pack(side="left")
        self.pct = label(counts, "", fg=T.text, font=F["small_bold"])
        self.pct.pack(side="left", expand=True)
        self.right_count = label(counts, "", fg=T.muted, font=F["small"])
        self.right_count.pack(side="right")
        self.rate = {"key": None, "start": 0.0, "done0": 0}
        right = tk.Frame(bar, bg=T.root)
        right.grid(row=0, column=2, sticky="e")
        self.btn_log = PillButton(right, "Activity", self.toggle_log, kind="ghost", size="sm",
                                  grow_only=True)
        self.btn_log.pack(side="right")
        self.activity_light = StatusLight(right, T.root, size=7, glow=False)
        self.activity_light.pack(side="right", padx=(0, px(2)))
        state = tk.Frame(right, bg=T.root)
        state.pack(side="right", padx=(0, px(14)))
        self.state_light = StatusLight(state, T.root, size=9)
        self.state_light.pack(side="left", padx=(0, px(4)))
        self.state_text = label(state, "", fg=T.muted, font=F["small_bold"])
        self.state_text.pack(side="left")
        self.state_tip = Tooltip(state, "")

        r.bind("<Control-n>", lambda e: self.add_playlist())
        r.bind("<Control-f>", lambda e: (self.search.focus_set(), "break")[1])
        r.bind("<F5>", lambda e: self.start_sync(None))
        r.bind("<F11>", lambda e: self.toggle_fullscreen())
        r.bind("<Escape>", lambda e: self.is_fullscreen() and self.toggle_fullscreen(False), add="+")
        self.update_buttons()

    # ---------- fullscreen ----------

    def is_fullscreen(self) -> bool:
        if self.chrome:
            return self.chrome.fullscreen
        try:
            return bool(int(self.root.attributes("-fullscreen")))
        except (tk.TclError, ValueError):
            return False

    def toggle_fullscreen(self, on: Optional[bool] = None) -> None:
        """F11: fill the screen; F11 or Esc again to go back."""
        on = (not self.is_fullscreen()) if on is None else on
        try:
            if self.chrome:
                self.chrome.set_fullscreen(on)
            else:
                self.root.attributes("-fullscreen", on)
        except tk.TclError as exc:
            self.log(f"! Couldn't change fullscreen: {exc}", "warn")

    # ---------- banner ----------

    def queue_banner(self) -> None:
        """Resizing sends a burst of size changes: redraw the header once, when they settle."""
        if not getattr(self, "_banner_job", None):
            self._banner_job = self.root.after_idle(self._banner_now)

    def _banner_now(self) -> None:
        self._banner_job = None
        try:
            self.draw_banner()
        except tk.TclError:
            pass

    def disk_usage(self, root: Path):
        """Free space on the drive, asked at most every 15 seconds (a sleeping USB drive
        can take a moment to answer, and the header redraws on every resize)."""
        key, now = str(root), time.monotonic()
        hit = self._usage_cache.get(key)
        if hit and now - hit[0] < 15:
            return hit[1]
        usage = shutil.disk_usage(root)
        self._usage_cache[key] = (now, usage)
        return usage

    def draw_banner(self) -> None:
        c, cfg = self.banner, self.cfg
        w, h = max(c.winfo_width(), 200), self.banner_h
        c.delete("fg")
        art_size = h - px(66)
        k = art_size / px(150)  # vertical spacing scales with the cover size
        photo, color = (self.covers.mosaic(cfg, art_size) if cfg else (None, None))
        # cover colours are steered towards slate blue so the header always suits the theme
        top = blend(color, "#29406e", 0.45) if color else ("#1f3f7a" if cfg else "#252b36")
        self.banner_color = top
        if getattr(self, "_banner_grad", None) != (top, h, T.bg):
            # the gradient only changes with the colour: drawn wide once, so resizing never redraws it
            self._banner_grad = (top, h, T.bg)
            c.delete("grad")
            steps = 48
            for i in range(steps):
                y0, y1 = int(h * i / steps), int(h * (i + 1) / steps) + 1
                c.create_rectangle(0, y0, 20000, y1, outline="", fill=blend(top, T.bg, (i / steps) ** 0.9),
                                   tags="grad")
            self.main.set_corner_fill(top)
        try:
            self._draw_banner_content(c, cfg, w, h, art_size, k, photo, top)
        finally:
            c.addtag_all("fg")
            c.dtag("grad", "fg")

    def _draw_banner_content(self, c, cfg, w, h, art_size, k, photo, top) -> None:
        ax, ay = px(24), h - art_size - px(24)
        if photo:
            c.create_image(ax, ay, image=photo, anchor="nw")
            self._banner_art = photo
        else:
            behind = blend(top, T.bg, (ay / h) ** 0.9)
            kind = "player" if (cfg and cfg.device in ("mp3player", "car")) else "usb"
            tile = wg.drive_tile(kind, art_size, behind)
            if tile is not None:
                c.create_image(ax, ay, image=tile, anchor="nw")
            else:
                draw_round(c, ax, ay, art_size, art_size, px(6), blend(top, "#000000", 0.35), behind)
                draw_icon(c, icon_usb, ax + art_size / 2, ay + art_size / 2, art_size * 0.42, T.accent,
                          blend(top, "#000000", 0.35), accent=T.accent)
        tx = ax + art_size + px(22)
        max_w = w - tx - px(24)
        if not cfg:
            c.create_text(tx, ay + px(40) * k, text="NO DRIVE", fill=T.text, font=F["label"], anchor="w")
            c.create_text(tx, ay + px(80) * k, text=self.fit("Pick a drive", F["h1"], max_w), fill=T.text,
                          font=F["h1"], anchor="w")
            c.create_text(tx, ay + px(122) * k, anchor="w", fill="#d0d0d0", font=F["small"],
                          text="Plug in a USB drive, SD card or MP3 player, or add a folder on the left.")
            return
        kind = next((d.kind for d in self.drives if Path(d.path) == cfg.root), "folder")
        caption = {"mp3player": "MP3 PLAYER", "car": "CAR STEREO"}.get(
            cfg.device, "USB DRIVE" if kind == "removable" else kind.upper())
        fs = self.filesystem(cfg.root)
        if fs in ("FAT32", "exFAT", "NTFS", "FAT"):
            caption += f"  ·  {fs}"
        c.create_text(tx, ay + px(30) * k, text=caption,
                      fill=T.text, font=F["label"], anchor="w")
        c.create_text(tx, ay + px(72) * k, text=self.fit(self.drive_name(cfg.root), F["h1"], max_w), fill=T.text,
                      font=F["h1"], anchor="w")
        self.banner_max_w = max_w
        self.banner_meta = c.create_text(tx, ay + px(114) * k, anchor="w", fill="#e8e8e8", font=F["small_bold"],
                                         text=self.meta_text(max_w))
        try:
            usage = self.disk_usage(cfg.root)
            used = (usage.total - usage.free) / usage.total if usage.total else 0
            free = f"{core.human_size(usage.free)} free of {core.human_size(usage.total)}"
            if F["small"].measure(free) + px(12) + px(90) > max_w:
                free = f"{core.human_size(usage.free)} free"  # narrow: keep the part that matters
            # the bar gives up room so the words always fit beside it
            bw = max(px(60), min(px(260), max_w - F["small"].measure(free) - px(12)))
            by = ay + px(140) * k
            c.create_line(tx + 2, by, tx + bw, by, fill="#4a5161", width=px(4), capstyle="round")
            c.create_line(tx + 2, by, tx + max(3, bw * used), by, width=px(4), capstyle="round",
                          fill=T.danger if used > 0.95 else T.warn if used > 0.85 else "#ffffff")
            c.create_text(tx + bw + px(12), by, anchor="w", fill="#cfcfcf", font=F["small"],
                          text=self.fit(free, F["small"], max(px(40), max_w - bw - px(12))))
        except OSError:
            pass

    @staticmethod
    def fit(text: str, font, width: int) -> str:
        """Shorten text with … to fit (a binary search: a handful of measurements, not one per letter)."""
        if font.measure(text) <= width:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if font.measure(text[:mid] + "…") <= width:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo] + "…"

    def meta_text(self, max_w: Optional[int] = None) -> str:
        """The stats line under the drive name; when room is short, the least useful
        parts drop off instead of the line running out of the header."""
        parts = self.meta_parts()
        max_w = max_w or getattr(self, "banner_max_w", 0)
        if max_w:
            while len(parts) > 2 and F["small_bold"].measure("  •  ".join(parts)) > max_w:
                parts.pop()
            return self.fit("  •  ".join(parts), F["small_bold"], max_w)
        return "  •  ".join(parts)

    def meta_parts(self) -> list[str]:
        cfg = self.cfg
        if not cfg:
            return []
        last = cfg.last_synced_at() or max(
            (t for t in (core.parse_time(p.last_synced) for p in cfg.playlists) if t), default=None)
        n = len(cfg.playlists)
        parts = [f"{n} playlist{'s' if n != 1 else ''}", f"{self.total_songs:,} songs",
                 f"synced {core.human_ago(last)}" if last else "never synced",
                 cfg.audio_format.upper() + ("" if cfg.bitrate == "auto" else f" {cfg.bitrate}")]
        if cfg.last_result == "problems":
            parts.insert(2, "last sync had problems")
        return parts

    # ---------- logging / status ----------

    def log(self, text: str, tag: str = "info") -> None:
        self.activity.add(text, tag)

    def clear_log(self) -> None:
        self.activity.clear()

    def toggle_log(self) -> None:
        self.show_log(not self.log_visible)

    def show_log(self, on: bool) -> None:
        if on == self.log_visible:
            return
        holder, panel, full = self.activity_holder, self.activity, self.activity_w
        self._log_anim += 1
        run = self._log_anim  # a newer open/close takes over from this one
        if on:
            self.activity.unseen_problems = 0
            holder.configure(width=full)
            holder.grid(row=1, column=2, sticky="nsew", padx=(0, px(8)), pady=(self.top_gap, 0))
            if wg.motion_on():  # the panel slides in from the edge and sloshes to a stop
                panel.place_configure(x=full)
                wg.animate(self.root, 420, lambda t: run == self._log_anim and panel.place_configure(
                    x=int(full * (1 - wg.spring(t)))))
            else:
                panel.place_configure(x=0)
        elif wg.motion_on():
            def gone():
                if run == self._log_anim:
                    holder.grid_remove()
                    panel.place_configure(x=0)

            wg.animate(self.root, 220, lambda t: run == self._log_anim and panel.place_configure(
                x=int(full * wg.ease_in(t))), gone)
        else:
            holder.grid_remove()
        self.log_visible = on
        self.update_activity_button()

    def fit_listhead(self, width: int) -> None:
        """Size the search box to the room there is; on narrow windows the count hides
        and "Add music" becomes a round + button."""
        level = 0 if width >= px(680) else 1 if width >= px(520) else 2
        if level == self.list_compact:
            return
        self.list_compact = level
        self.search.entry.configure(width=(20, 14, 9)[level])
        self.search.set_placeholder("Search" if level == 2 else "Search playlists")
        if level == 2:
            self.count_label.pack_forget()
            self.btn_add.configure(text="", kind="play")
        else:
            if not self.count_label.winfo_ismapped():
                self.count_label.pack(side="left", padx=(px(10), 0), pady=(px(5), 0))
            self.btn_add.configure(text="Add music", kind="primary")

    def fit_actions(self, width: int) -> None:
        """Narrow window (or Activity open): drop "Sync selected" (it's also in the
        right-click menu) and shorten the clean-up switch's label."""
        level = 0 if width >= px(760) else 1 if width >= px(600) else 2
        if level == self.compact:
            return
        self.compact = level
        if level:
            self.btn_sync_sel.pack_forget()
        else:
            self.btn_sync_sel.pack(side="left", padx=(px(18), 0), after=self.btn_sync_all)
        self.auto_chip.reset_width()
        self.update_auto_chip(force=True)
        self.prune_label()

    def update_activity_button(self) -> None:
        if not hasattr(self, "btn_log"):
            return
        problems = self.activity.unseen_problems
        self.btn_log.configure(text=f"Activity · {problems} new" if (problems and not self.log_visible)
                               else "Activity", kind="chip_on" if self.log_visible else "ghost")
        if self.busy:
            self.activity_light.set(T.accent, pulse=True)
        elif problems and not self.log_visible:
            self.activity_light.set(T.warn)
        else:
            self.activity_light.set(T.faint)

    def use_own_finder_now(self) -> None:
        """Switch Finding songs to Automatic and sync again (after a long Spotify pause)."""
        self.settings.lookup = "auto"
        try:
            self.settings.save()
        except OSError:
            pass
        self.log("Finding songs is now set to Automatic (Settings › This computer).", "info")
        self.start_sync(None)

    def mark_syncing(self, playlist: Optional[core.Playlist]) -> None:
        """'Syncing now' in the playlist's row; the one before it reads 'Just now'."""
        if not self.cfg:
            return
        for i, p in enumerate(self.cfg.playlists):
            iid = str(i)
            if not self.tree.exists(iid):
                continue
            if playlist is not None and (p.url, p.folder) == (playlist.url, playlist.folder):
                self.tree.set(iid, "last", "Syncing now")
            elif self.tree.set(iid, "last") == "Syncing now":
                self.tree.set(iid, "last", "Just now")

    def set_status(self, text: str) -> None:
        self.status.configure(text=text)

    def set_detail(self, text: str) -> None:
        room = max(px(140), int(self.root.winfo_width() * 0.3) - px(80))
        self.detail.configure(text=self.fit(text, F["small"], room))

    def set_progress(self, index: int, count: int, done: int, total: int) -> None:
        import time as _time

        within = (done / total) if total else 0.0
        value = (index + within) / max(count, 1) * 100
        self.progress.configure(mode="determinate", value=value, active=self.busy)
        self.btn_sync_all.ring = value / 100 if self.busy else None
        self.btn_sync_all.redraw()
        # left: where we are · middle: the whole sync · right: time left for this playlist
        songs = f"{done} of {total} songs" if total else ""
        where = f"Playlist {index + 1} of {count}" if count > 1 else ""
        self.left_count.configure(text=" · ".join(x for x in (where, songs) if x))
        self.pct.configure(text=(f"{int(value)}% overall" if count > 1 else f"{int(value)}%") if self.busy else "")
        # songs-per-second for this playlist gives a time estimate
        key = (index, total)
        now = _time.monotonic()
        if self.rate["key"] != key:
            self.rate = {"key": key, "start": now, "done0": done}
        left = ""
        got = done - self.rate["done0"]
        if total and got >= 2 and done < total:
            secs = (now - self.rate["start"]) / got * (total - done)
            left = "about a minute left" if secs < 90 else f"about {round(secs / 60)} min left"
            if count > 1:
                left += " in this playlist"
        self.right_count.configure(text=left)
        self.root.title(f"{int(value)}%  ·  {core.APP_NAME}")

    def now_syncing(self, index: int, count: int, playlist: core.Playlist) -> None:
        self.syncing_now = (playlist.url, playlist.folder)
        self.mark_syncing(playlist)
        self.set_status(playlist.name)
        self.set_detail("Checking for new songs…")
        art = self.covers.get(self.cfg, playlist, px(48)) if (self.cfg and self.covers.enabled) else None
        self.now_art.configure(image=art or self.icon_small)
        self._now_art = art

    # ---------- startup / tools ----------

    def startup(self) -> None:
        self.log(f"{core.APP_NAME} {core.VERSION} by {core.APP_AUTHOR}", "header")
        self.set_status("Getting ready")
        self.set_detail("Checking spotDL and FFmpeg…")
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        self.check_tools(self.after_first_check)
        self.scan_drives(first=True)
        self.root.after(4000, self.auto_rescan)
        self.root.after(1000, self.tick)
        self.updates.start()
        if self.smoke_test and os.environ.get("MDS_STRESS"):
            self.root.after(2500, self.stress_test)
        if self.smoke_test and os.environ.get("MDS_DEMO_DIALOG"):
            self.root.after(1500, self.demo_dialog)

    def demo_dialog(self) -> None:
        """Automated screenshots only: open one of the dialogs."""
        which = os.environ.get("MDS_DEMO_DIALOG")
        if which == "add" and self.cfg:
            self.root.clipboard_clear()
            self.root.clipboard_append("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=1")
            AddPlaylistDialog(self, self.cfg).show()
        elif which == "add-link" and self.cfg:
            self.root.clipboard_clear()
            self.root.clipboard_append(os.environ.get("MDS_DEMO_LINK", "https://youtube.com/playlist?list=PLdemo0001"))
            AddPlaylistDialog(self, self.cfg).show()
        elif which == "make" and self.cfg:
            dialog = BuildPlaylistDialog(self, self.cfg)
            dialog.name.set("Road trip favourites")
            kids = dialog.pool.get_children()
            dialog.pool.selection_set(kids[1:6:2])
            dialog.add_selected()
            dialog.show()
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
        elif which == "about":
            dialog = SettingsDialog(self, tab="about")
            dialog.toggle_history()
            dialog.show()
        elif which == "menu" and self.cfg and self.cfg.playlists:
            self.tree.selection_set(self.tree.get_children()[0])
            self.more_menu_open()
        elif which == "syncing" and self.cfg and self.cfg.playlists:
            import time as _time

            self.busy = True
            self.update_buttons()
            self.update_auto_chip()
            self.update_state_light()
            self.show_log(True)
            pl = self.cfg.playlists[1 % len(self.cfg.playlists)]
            for text, tag in (("Sync started · 4 playlists", "header"), ("Syncing: Road Trip Anthems", "header"),
                              ("No changes on Spotify (42 songs, checked in 0.6 s).", "ok"),
                              ("Syncing: Lo-fi Study Beats", "header"), ("Checking for changes…", "info"),
                              ("↓ Artist 1 - Track 36", "ok"), ("↓ Artist 2 - Track 37", "ok"),
                              ("LookupError: No results found for song: Artist 9 - Rare B-Side", "err"),
                              ("↓ Artist 4 - Track 38", "ok")):
                self.log(text, tag)
            self.now_syncing(1, 4, pl)
            self.rate = {"key": (1, 118), "start": _time.monotonic() - 95, "done0": 12}
            self.set_progress(1, 4, 37, 118)
            self.set_detail("Artist 3 - Track 38  ·  Converting")

    def check_tools(self, callback: Optional[Callable[[dict], None]] = None) -> None:
        if not self.tool_status:
            self.tools_card.checking()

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
            self.tools_card.show(status)
            self.update_buttons()
            self.update_state_light()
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
                         "open Setup & tools → Deno → Download.", "warn")
                if self.setup_tools:
                    self.root.after(300, lambda: self.open_tools(auto=True))
        else:
            missing = [n for n, k in (("spotDL", "spotdl"), ("FFmpeg", "ffmpeg")) if not status[k]]
            self.log(f"! Missing: {', '.join(missing)}. Open Setup & tools to install.", "warn")
            if not self.smoke_test or os.environ.get("MDS_SHOW_SETUP"):
                opener = lambda: self.open_tools(auto=self.setup_tools)  # noqa: E731
                if self.splash and not self.splash.done:
                    self.splash.on_done.append(opener)
                else:
                    self.root.after(300, opener)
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

    def filesystem(self, path: Path) -> str:
        key = str(path)
        if key not in self.fs_cache:
            self.fs_cache[key] = core.filesystem_type(path)
        return self.fs_cache[key]

    def drive_kind(self, path: Path) -> str:
        return next((d.kind for d in self.drives if Path(d.path) == path), "folder")

    def can_eject(self) -> bool:
        return bool(self.cfg) and self.drive_kind(self.cfg.root) in ("removable", "volume", "mount")

    def eject(self) -> None:
        if not self.cfg or self.busy:
            return
        root = self.cfg.root
        self.set_status("Ejecting…")
        self.set_detail(self.drive_name(root))
        self.btn_eject.state(["disabled"])

        def done(result):
            ok, message = result or (False, "Couldn't eject.")
            if ok:
                self.log(f"Ejected {root}. {message}", "ok")
                Toast(self, "Safe to unplug", f"{self.drive_name(root)} · {message}")
                self.cfg = None
                self.refresh_playlists()
                self.scan_drives(user=True)
            else:
                self.log(f"! {message}", "warn")
                Toast(self, "Couldn't eject", message, TOAST_WARN)
                self.update_buttons()
                self.refresh_idle_status()

        self.run_bg(lambda: core.eject_drive(root), done)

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
        self.drive_items = {}
        known = {Path(d.path) for d in self.drives}
        entries = []
        for d in self.drives:
            kind_name = {"removable": "USB drive", "fixed": "Disk", "network": "Network drive",
                         "volume": "Volume", "mount": "Drive"}.get(d.kind, d.kind.capitalize())
            fs = self.filesystem(Path(d.path)) if d.kind != "shared folder" else ""
            sub = " · ".join(x for x in (kind_name, fs if fs in ("FAT32", "exFAT", "NTFS", "FAT") else "",
                                          f"{core.human_size(d.free)} free" if (d.total and d.free) else "") if x)
            entries.append((Path(d.path), self.drive_name(Path(d.path)), sub,
                            "folder" if d.kind == "shared folder" else d.kind, d.has_config))
        for p in self.custom_roots:
            if p in known:
                continue
            try:
                sub = f"Folder · {core.human_size(shutil.disk_usage(p).free)} free"
            except OSError:
                sub = "Folder"
            entries.append((p, p.name or str(p), sub, "folder", (p / core.CONFIG_NAME).is_file()))
        for path, name, sub, kind, set_up in entries:
            item = DriveItem(self.drive_list, self, path, name, sub, kind, set_up)
            item.pack(fill="x", pady=(0, px(2)))
            self.drive_items[path] = item
        self.choices = [e[0] for e in entries]
        current = self.cfg.root if self.cfg else None
        for path, item in self.drive_items.items():
            if current is not None and path == current:
                item.set_selected(True)
        if not entries:
            self.drive_hint.configure(text=(
                "No drives yet. In the Files app, right-click your USB drive and choose “Share with Linux”."
                if core.IS_CHROMEOS else "No drives found. Plug in a USB drive, SD card or MP3 player."))
            self.drive_hint.pack(fill="x", padx=px(20), pady=(0, px(8)), before=self.drive_list.master.master)
        else:
            self.drive_hint.pack_forget()

    def set_drives(self, drives: list[core.Drive], first: bool = False, user: bool = False) -> None:
        old = {str(d.path) for d in self.drives}
        signature = [(str(d.path), d.free // 2**24, d.has_config) for d in drives]
        changed = signature != getattr(self, "_drive_sig", None)
        self.drives, self._drive_sig = drives, signature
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
            else:
                self.refresh_playlists()
            self.refresh_idle_status()
            return

        if current and not current.exists() and not self.busy:
            self.log(f"! {current} was removed.", "warn")
            Toast(self, "Drive removed", str(current), TOAST_WARN)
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
                Toast(self, "Drive connected", self.drive_name(Path(added[0])))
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
        for p, item in self.drive_items.items():
            try:
                item.set_selected(p.resolve() == path)
            except OSError:
                item.set_selected(False)
        self.settings.last_root = str(path)
        self.settings.save()
        self.update_prune_option()
        self.refresh_playlists()
        self.log(f"Using {path}", "info")
        advice = core.filesystem_advice(self.filesystem(path), cfg)
        if advice:
            self.log("! " + advice, "warn")
            Toast(self, "Check the drive format", advice, TOAST_WARN, seconds=9)

    # ---------- auto-sync ----------

    def update_auto_chip(self, force: bool = False) -> None:
        cfg = self.cfg
        short = (getattr(self, "compact", 0) or 0) >= 2
        if not cfg:
            self.auto_chip.configure(text="Auto-sync")
            return
        if cfg.sync_every <= 0:
            text = "Auto-sync off"
        elif self.busy:
            text = "Syncing…"
        elif not cfg.playlists:
            text = f"Auto-sync {core.human_interval(cfg.sync_every).lower()}"
        else:
            due = cfg.next_sync_at()
            left = int((due - datetime.now()).total_seconds()) if due else 0
            if left <= 0:
                text = "Auto-sync due" if self.tools else "Auto-sync waiting"
            elif left >= 3600:
                text = f"Next sync in {left // 3600} h {left % 3600 // 60} min"
            else:
                text = f"Next sync in {left // 60}:{left % 60:02d}"
        if short:  # narrow window: just the time
            text = (text.replace("Next sync in ", "").replace("Auto-sync ", "").replace(" min", "m")
                    .replace(" h ", "h ").capitalize())
        if force or text != self.auto_chip._text:
            self.auto_chip.configure(text=text)

    def tick(self) -> None:
        """Runs every second: refresh the countdown and start syncs when due."""
        try:
            self.update_auto_chip()
            if self.cfg and getattr(self, "banner_meta", None):
                self.banner.itemconfigure(self.banner_meta, text=self.meta_text())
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

    def interval_menu(self) -> None:
        if not self.cfg:
            return
        items = [{"label": core.human_interval(m), "command": (lambda m=m: self.set_interval(m)),
                  "checked": m == self.cfg.sync_every} for m in core.SYNC_INTERVALS]
        popup_menu(self.auto_chip, items)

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
        self.update_auto_chip()

    # ---------- playlists ----------

    def sort_by(self, column: str) -> None:
        if self.sort_key == column:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_key, self.sort_reverse = column, column in ("tracks", "removed", "last")
        self.refresh_playlists()

    def search_text(self) -> str:
        return self.search.value().strip().lower()

    def refresh_playlists(self) -> None:
        self.covers.forget_sources()  # look again: a sync may have just saved covers
        self.tree.delete(*self.tree.get_children())
        self.hover_row = ""
        self.refresh_headings()
        cfg = self.cfg
        self.total_songs = 0
        if not cfg:
            self.count_label.configure(text="")
            self.show_empty("No drive selected", (
                "On a Chromebook, open the Files app, right-click your USB drive\n"
                "and choose “Share with Linux”. It then appears on the left."
                if core.IS_CHROMEOS else "Plug in a USB drive, SD card or MP3 player\nand pick it on the left."))
            self.update_buttons()
            self.draw_banner()
            self.refresh_idle_status()
            return
        rows = []
        for i, p in enumerate(cfg.playlists):
            if p.kind == "custom":  # songs that live in other playlists' folders
                tracks = len(sources.custom_songs(cfg, p)[0])
                rows.append((i, p, tracks, 0))
                continue
            folder = cfg.playlist_dir(p)
            tracks = core.count_tracks(folder)
            self.total_songs += tracks
            rows.append((i, p, tracks, len(core.load_pending(folder)) if not p.kind else 0))
        query = self.search_text()
        if query:
            rows = [r for r in rows if query in r[1].name.lower() or query in r[1].folder.lower()]
        keys = {"name": lambda r: r[1].name.lower(), "tracks": lambda r: r[2],
                "removed": lambda r: r[3], "last": lambda r: r[1].last_synced or ""}
        rows.sort(key=keys[self.sort_key], reverse=self.sort_reverse)
        for i, p, tracks, pending in rows:
            extra = {"image": self.covers.get(cfg, p)} if self.covers.enabled else {}
            last = core.human_ago(core.parse_time(p.last_synced)) if p.last_synced else "Never"
            if self.busy and self.syncing_now == (p.url, p.folder):
                last = "Syncing now"
            self.tree.insert("", "end", iid=str(i), tags=["pending"] if pending else [], values=(
                p.name, f"{tracks:,}", f"{pending} kept" if pending else "—", last), **extra)
        n = len(cfg.playlists)
        self.count_label.configure(text=(f"{len(rows)} of {n}" if query else f"{n} on this drive") if n else "")
        if rows:
            self.empty.place_forget()
        elif n:
            self.show_empty("No matches", f"No playlist matches “{self.search_text()}”.")
        else:
            self.show_empty("Add your first playlist", "Paste a Spotify, YouTube or SoundCloud link\n"
                                                       "and its songs download to this drive.", button=True)
        self.update_buttons()
        self.draw_banner()
        self.refresh_idle_status()

    def fit_columns(self, width: int) -> None:
        """Keep every column visible: narrow windows get a shorter title for, then drop,
        the "removed" column, and the playlist name takes whatever is left."""
        avail = width - (px(64) if self.covers.enabled else 0) - px(4)
        removed = px(160) if avail >= px(640) else px(96) if avail >= px(480) else 0
        title = "LEFT THE PLAYLIST" if removed >= px(160) else "LEFT"
        if self.columns["removed"][0] != title:
            self.columns["removed"] = (title,) + self.columns["removed"][1:]
            self.refresh_headings()
        shown = ("name", "tracks", "removed", "last") if removed else ("name", "tracks", "last")
        if tuple(self.tree.cget("displaycolumns")) != shown:
            self.tree.configure(displaycolumns=shown)
        fixed = {"tracks": px(80), "removed": removed, "last": px(110)}
        for col, w in fixed.items():
            if w:
                self.tree.column(col, width=w)
        self.tree.column("name", width=max(px(120), avail - sum(fixed.values())))

    def refresh_headings(self) -> None:
        for col, (text, *_rest) in self.columns.items():
            arrow = (" ↓" if self.sort_reverse else " ↑") if col == self.sort_key else ""
            self.tree.heading(col, text=text + arrow)

    def place_head_line(self) -> None:
        """Find where the column titles end and draw the hairline there."""
        y = 0
        for y in range(2, px(60)):
            if self.tree.identify_region(px(80), y) != "heading":
                break
        self.head_line.place(x=px(8), y=y - 1, relwidth=1, width=-px(16))

    def update_state_light(self) -> None:
        """The light at the bottom right: what the app is doing right now."""
        cfg = self.cfg
        if self.busy:
            state = (T.accent, True, "Auto-syncing" if self.automatic else "Syncing", "Songs are downloading.")
        elif not self.tool_status:
            state = (T.muted, True, "Starting", "Checking spotDL and FFmpeg…")
        elif not self.tools:
            state = (T.danger, False, "Setup needed", "spotDL or FFmpeg is missing. Open Setup & tools.")
        elif not cfg:
            state = (T.faint, False, "No drive", "Pick a drive or folder on the left.")
        elif cfg.last_result == "problems":
            state = (T.warn, False, "Check activity", "The last sync couldn't download every song.")
        elif cfg.sync_every > 0 and cfg.playlists:
            state = (T.ok, False, "Auto-sync on",
                     f"Syncs {core.human_interval(cfg.sync_every).lower()} while this window is open.")
        else:
            state = (T.faint, False, "Auto-sync off", "Sync by hand with the green button.")
        color, pulse, text, tip = state
        self.state_light.set(color, pulse=pulse)
        if self.state_text.cget("text") != text:
            self.state_text.configure(text=text)
        self.state_tip.text = tip
        item = self.drive_items.get(cfg.root) if cfg else None
        for path, drive_item in self.drive_items.items():
            drive_item.set_syncing(self.busy and drive_item is item)

    def refresh_thumbs(self) -> None:
        if not self.cfg or not self.covers.enabled:
            return
        self.covers.forget_sources()
        for iid in self.tree.get_children():
            index = int(iid)
            if index < len(self.cfg.playlists):
                self.tree.item(iid, image=self.covers.get(self.cfg, self.cfg.playlists[index]))
        self.draw_banner()

    def on_row_hover(self, event) -> None:
        self.set_hover_row(self.tree.identify_row(event.y))

    def set_hover_row(self, iid: str) -> None:
        if iid == self.hover_row:
            return
        selected = set(self.tree.selection())
        for row, add in ((self.hover_row, False), (iid, True)):
            if row and self.tree.exists(row) and not (add and row in selected):
                tags = [t for t in self.tree.item(row, "tags") if t != "hover"]
                self.tree.item(row, tags=tags + (["hover"] if add else []))
        self.hover_row = iid

    def prune_label(self) -> None:
        policy = self.cfg.removed_songs if self.cfg else "keep"
        level = getattr(self, "compact", 0) or 0
        base = ("Clean up removed songs", "Clean up", "")[level]
        self.chk_prune.configure(text=base + (" (auto)" if policy == "delete" else ""))

    def update_prune_option(self) -> None:
        """The clean-up switch starts from the drive's setting."""
        policy = self.cfg.removed_songs if self.cfg else "keep"
        self.prune_var.set(policy in ("ask", "delete"))
        self.prune_label()
        self.prune_tip.text = ("Songs you removed from a playlist on Spotify are deleted from the drive "
                               + ("automatically (Drive settings)." if policy == "delete"
                                  else "after you confirm a list of them."))

    def show_empty(self, title: str, text: str = "", button: bool = False) -> None:
        self.empty_title.configure(text=title)
        self.empty_text.configure(text=text)
        if button:
            self.empty_button.pack(pady=(px(18), 0))
        else:
            self.empty_button.pack_forget()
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
        enable(self.btn_make, idle and has_cfg)
        enable(self.btn_more, sel == 1)
        enable(self.btn_sync_all, self.busy or (has_cfg and bool(self.cfg and self.cfg.playlists)))
        enable(self.btn_sync_sel, idle and sel > 0)
        enable(self.chk_prune, idle and has_cfg)
        enable(self.btn_open_drive, has_cfg)
        enable(self.btn_eject, idle and self.can_eject())
        enable(self.btn_drive_settings, idle and has_cfg)
        enable(self.auto_chip, idle and has_cfg)
        enable(self.btn_rescan, idle)
        enable(self.btn_browse, idle)
        self.btn_sync_all.icon = icon_stop if self.busy else icon_sync
        self.btn_sync_all.configure(kind="play")
        self.sync_tip.text = "Stop syncing" if self.busy else "Sync every playlist on this drive now (F5)"

    def refresh_idle_status(self) -> None:
        if self.busy:
            return
        self.left_count.configure(text="")
        self.right_count.configure(text="")
        self.pct.configure(text="")
        self.now_art.configure(image=self.icon_small)
        if not self.tools and self.tool_status:
            self.set_status("Helper tools missing")
            self.set_detail("Open Setup & tools to install spotDL and FFmpeg")
        elif not self.cfg:
            self.set_status("No drive selected")
            self.set_detail("Choose a drive to get started")
        elif not self.cfg.playlists:
            self.set_status(self.drive_name(self.cfg.root))
            self.set_detail("Add a playlist to get started")
        elif self.result_status and self.result_status[0] == self.cfg.root:
            self.set_status(self.result_status[1])  # how the last sync went stays until the next one
            self.set_detail(self.result_status[2])
        else:
            self.set_status(self.drive_name(self.cfg.root))
            self.set_detail("Ready to sync")
        self.root.title(core.APP_NAME)
        self.update_state_light()

    def playlist_menu_items(self, playlist: core.Playlist) -> list:
        busy = self.busy
        if playlist.kind == "custom":
            return [
                {"label": "Edit songs…", "command": lambda: self.make_playlist(playlist), "enabled": not busy},
                {"label": "Update on the player", "command": lambda: self.start_sync([playlist]),
                 "enabled": not busy},
                {"label": "Open music folder", "command": self.open_selected},
                "-",
                {"label": "Rename…", "command": self.rename_selected, "enabled": not busy},
                {"label": "Remove…", "command": self.remove_selected, "enabled": not busy, "danger": True},
            ]
        items = [{"label": "Sync this playlist" if playlist.kind != "links" else "Sync these songs",
                  "command": lambda: self.start_sync([playlist]), "enabled": not busy}]
        if not playlist.kind:
            items.append({"label": "Check every song again",
                          "command": lambda: self.start_sync([playlist], full=True), "enabled": not busy})
        items.append({"label": "Open folder", "command": self.open_selected})
        if playlist.kind == "links":
            items.append({"label": "Add a song link…", "command": self.add_playlist, "enabled": not busy})
        else:
            where = sources.kind_name(playlist)
            items += [{"label": f"Open in {where}", "command": lambda: webbrowser.open(playlist.url)},
                      {"label": f"Copy {where} link", "command": lambda: self.copy(playlist.url)}]
        return items + [
            "-",
            {"label": "Rename folder…", "command": self.rename_selected, "enabled": not busy},
            {"label": "Remove…", "command": self.remove_selected, "enabled": not busy, "danger": True},
        ]

    def more_menu_open(self) -> None:
        sel = self.selected()
        if len(sel) == 1:
            popup_menu(self.btn_more, self.playlist_menu_items(sel[0]), min_width=px(220))

    def context_menu(self, event) -> None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        popup_menu(self.tree, self.playlist_menu_items(self.selected()[0]), x=event.x_root, y=event.y_root,
                   min_width=px(220))

    def add_playlist(self) -> None:
        if self.busy or not self.cfg:
            return
        answer = AddPlaylistDialog(self, self.cfg).show()
        if not answer:
            return
        link, title, folder, sync_now, single = answer
        try:
            playlist = sources.add_from_link(self.cfg, link, title, folder, single=single)
        except OSError as exc:
            self.log(f"✖ Could not add it: {exc}", "err")
            return
        if single:
            self.log(f"Added {title or 'the song'} to “{playlist.name}” → {self.cfg.playlist_dir(playlist)}", "ok")
            Toast(self, f"Added to “{playlist.name}”", title or link.url)
        else:
            self.log(f"Added “{playlist.name}” ({link.source}) → {self.cfg.playlist_dir(playlist)}", "ok")
            Toast(self, "Added to your drive", playlist.name)
        self.refresh_playlists()
        index = self.cfg.playlists.index(playlist)
        self.tree.selection_set(str(index))
        if sync_now:
            self.start_sync([playlist])

    def make_playlist(self, playlist: Optional[core.Playlist] = None) -> None:
        """Build (or edit) a playlist on the player from songs already on the drive."""
        if self.busy or not self.cfg:
            return
        if not sources.drive_songs(self.cfg):
            Toast(self, "No songs on this drive yet", "Add and sync some music first, then pick from it.",
                  TOAST_WARN)
            return
        answer = BuildPlaylistDialog(self, self.cfg, playlist).show()
        if not answer:
            return
        name, songs = answer
        if playlist is None:
            playlist = sources.create_custom(self.cfg, name, songs)
            self.log(f"Made “{playlist.name}” on the player ({len(songs)} songs).", "ok")
        else:
            if name != playlist.name:
                try:
                    core.rename_folder(self.cfg, playlist, name)
                except OSError:
                    pass
                playlist.name = name
            playlist.songs = songs
            self.log(f"Updated “{playlist.name}” ({len(songs)} songs).", "ok")
        sources.sync_custom(self.cfg, playlist, GuiUI(self), quiet=True)
        self.cfg.save()
        self.refresh_playlists()
        self.tree.selection_set(str(self.cfg.playlists.index(playlist)))
        Toast(self, f"“{playlist.name}” is on the player",
              f"{len(songs)} song{'s' if len(songs) != 1 else ''} · in the player's Playlists menu"
              if self.cfg.is_player else f"{len(songs)} song{'s' if len(songs) != 1 else ''} · playlist file "
              f"{core.player_playlist_path(self.cfg, playlist).name}")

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
            if playlist.kind == "custom":
                playlist.name = name
                sources.sync_custom(self.cfg, playlist, GuiUI(self), quiet=True)
                self.log(f"Renamed to “{name}”.", "ok")
            else:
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
        if playlist.kind == "custom":
            try:
                core.player_playlist_path(self.cfg, playlist).unlink()
            except OSError:
                pass
            self.log(f"Removed “{playlist.name}” from the player. Its songs are still on the drive.", "info")
        elif delete:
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
            if sel[0].kind == "custom":
                open_path(self.cfg.music_root)
                return
            folder = self.cfg.playlist_dir(sel[0])
            folder.mkdir(parents=True, exist_ok=True)
            open_path(folder)

    def copy(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        Toast(self, "Link copied to clipboard", seconds=3)

    # ---------- syncing ----------

    def sync_button(self) -> None:
        if self.busy:
            self.cancel_sync()
        else:
            self.start_sync(None)

    def start_sync(self, playlists: Optional[list[core.Playlist]], automatic: bool = False,
                   full: bool = False) -> None:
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
        self.result_status = None
        self.new_songs = 0
        self.sync_ui = GuiUI(self)
        self.update_buttons()
        self.update_auto_chip()
        self.update_state_light()
        self.progress.configure(mode="determinate", value=0, active=True)
        self.btn_sync_all.ring = 0.0
        self.update_activity_button()
        what = targets[0].name if len(targets) == 1 else f"{len(targets)} playlists"
        self.log(f"Sync started · {what}" + (" · automatic" if automatic else ""), "header")
        self.set_status("Auto-sync" if automatic else "Syncing")
        self.set_detail("Starting…")
        prune, yes = (self.prune_var.get(), False) if not automatic else self.cfg.unattended_cleanup()
        cfg, tools, ui, settings = self.cfg, self.tools, self.sync_ui, self.settings
        self.sync_count = len(targets)

        def work():
            # by hand: always ask Spotify; automatic: may lean on a recent check
            return core.sync_many(tools, cfg, targets, prune, yes, ui, settings, full=full, quick=automatic)

        self.run_bg(work, self.sync_finished)

    def sync_finished(self, success) -> None:
        paused = getattr(self.sync_ui, "spotify_paused", None)
        cancelled = bool(self.sync_ui and self.sync_ui.cancelled)
        self.busy = False
        self.syncing_now = None
        self.sync_ui = None
        self.progress.configure(value=0 if cancelled else 100, active=False)
        self.btn_sync_all.ring = None
        self.btn_sync_all.redraw()
        self.refresh_playlists()
        self.update_auto_chip()
        self.update_state_light()
        songs = f"{self.new_songs} new song{'s' if self.new_songs != 1 else ''}"
        lists = f"{self.sync_count} playlist{'s' if self.sync_count != 1 else ''}"
        self.log("Stopped" if cancelled else f"Done · {songs}" if success else "Done, with problems",
                 "info" if cancelled else "ok" if success else "warn")
        self.update_activity_button()
        self.now_art.configure(image=self.icon_small)
        if cancelled:
            result = ("Sync stopped",
                      "Sync again to pick up where it left off")
        elif success:
            result = (f"Synced {lists}",
                      f"{songs} · eject before unplugging" if self.can_eject() else songs)
            if self.new_songs or not self.automatic:
                Toast(self, "Auto-sync finished" if self.automatic else "Sync finished", f"{songs} · {lists}")
        elif paused and self.settings.lookup == "spotify":
            # Spotify paused its API for hours and this computer only uses that: offer the other way
            when = core.clock_time(paused)
            result = ("Spotify paused look-ups",
                      f"Until {when} · see Activity")
            self.show_log(True)
            Toast(self, f"Spotify paused look-ups until {when}",
                  "SpotiBuild can find the songs itself in the meantime (Spotify's public page + YouTube Music).",
                  TOAST_WARN, seconds=14, action=("Use it now", self.use_own_finder_now))
        else:
            result = ("Finished with problems",
                      "Some songs couldn't be downloaded · see Activity")
            self.show_log(True)
            Toast(self, "Sync finished with problems", "Some songs couldn't be downloaded. See Activity.",
                  TOAST_WARN)
        # shown now and kept (refreshes don't replace it) until the next sync
        self.result_status = (self.cfg.root, *result) if self.cfg else None
        self.set_status(result[0])
        self.set_detail(result[1])
        self.left_count.configure(text="")
        self.right_count.configure(text="")
        self.pct.configure(text="")
        self.root.title(core.APP_NAME)
        if self.updates.restart_when_idle:
            self.root.after(2500, self.updates.restart)
        try:
            self.root.bell()
        except tk.TclError:
            pass

    def cancel_sync(self) -> None:
        if self.sync_ui:
            self.set_detail("Stopping…")
            self.sync_ui.cancel()

    # ---------- dialogs ----------

    def open_tools(self, auto: bool = False) -> None:
        if any(isinstance(w, ToolsDialog) for w in self.root.winfo_children()):
            return
        ToolsDialog(self, auto=auto).show()
        self.check_tools(lambda s: self.refresh_idle_status())

    def open_settings(self, tab: str = "drive") -> None:
        if self.busy:
            return
        if SettingsDialog(self, tab=tab if (self.cfg or tab == "about") else "computer").show():
            self.log("Settings saved.", "ok")
            if self.cfg:
                self.update_prune_option()
                self.refresh_playlists()

    def on_close(self) -> None:
        if self.busy and not self.smoke_test:
            if not ConfirmDialog(self, "Sync in progress", "A sync is still running. Stop it and quit?",
                                 ok_text="Stop and quit", cancel_text="Keep syncing", danger=True).show():
                return
            if self.sync_ui:
                self.sync_ui.cancel()
        if not self.smoke_test:
            self.updates.install_on_quit()
        self.quitting = True
        self.root.destroy()


class ToolsCard(Rounded):
    """Sidebar card: one status light for "ready to sync" plus a light per helper tool."""

    def __init__(self, parent, on_click):
        super().__init__(parent, fill=T.surface, radius=px(8), padx=px(10), pady=px(10), cursor="hand2")
        top = tk.Frame(self, bg=T.surface)
        top.pack(fill="x")
        self.light = StatusLight(top, T.surface, size=10)
        self.light.pack(side="left", padx=(0, px(6)), pady=(px(2), 0) if IS_WINDOWS else 0)
        texts = tk.Frame(top, bg=T.surface)
        texts.pack(side="left", fill="x", expand=True)
        self.title = label(texts, "Checking tools…", font=F["bold"])
        self.title.pack(anchor="w")
        self.sub = label(texts, "spotDL, FFmpeg and Deno", fg=T.muted, font=F["small"])
        self.sub.pack(anchor="w")
        self.chev = tk.Canvas(top, width=px(16), height=px(16), bg=T.surface, highlightthickness=0, bd=0)
        self.chev.pack(side="right")
        row = tk.Frame(self, bg=T.surface)
        row.pack(fill="x", pady=(px(8), 0))
        self.items = {}
        nudge = (px(2), 0) if IS_WINDOWS else (0, 0)  # Segoe UI sits low in its line box
        for key, name in (("spotdl", "spotDL"), ("ffmpeg", "FFmpeg"), ("deno", "Deno")):
            cell = Rounded(row, fill=T.raised, radius=px(10), outer=T.surface, padx=px(6), pady=px(3))
            cell.pack(side="left", padx=(0, px(4)))
            inner = tk.Frame(cell, bg=T.raised)
            inner.pack()
            light = StatusLight(inner, T.raised, size=7, glow=False)
            light.pack(side="left", pady=nudge)
            text = label(inner, name, fg=T.muted, font=F["small"])
            text.pack(side="left", padx=(px(4), px(1)))
            self.items[key] = (light, text)
        self.paint_chevron()
        self.all = [self, top, texts, self.title, self.sub, self.chev, row, self.light]
        for cell_light, cell_text in self.items.values():
            self.all += [cell_light, cell_text, cell_light.master, cell_light.master.master]
        for w in self.all:
            w.bind("<Button-1>", lambda e: on_click(), add="+")
            w.bind("<Enter>", lambda e: self.hover(True), add="+")
            w.bind("<Leave>", lambda e: self.hover(False), add="+")
        self.checking()

    def paint_chevron(self) -> None:
        self.chev.delete("all")
        s = px(16)
        # a right-pointing chevron: rotate the down chevron by drawing it directly
        draw_icon(self.chev, _chevron_right, s / 2, s / 2, px(10), T.muted, self.fill)

    def hover(self, on: bool) -> None:
        self.set_fill(T.surface2 if on else T.surface)
        for light, _ in self.items.values():
            light.master.master.outer = self.fill  # pill corners follow the card colour
            light.master.master._paint_masks()
        self.paint_chevron()

    def checking(self) -> None:
        self.light.set(T.muted, pulse=True)
        self.title.configure(text="Checking tools…")
        self.sub.configure(text="spotDL, FFmpeg and Deno")
        for light, _ in self.items.values():
            light.set(T.faint)

    def show(self, status: dict) -> None:
        colors = {"spotdl": T.ok if status.get("spotdl") else T.danger,
                  "ffmpeg": T.ok if status.get("ffmpeg") else T.danger,
                  "deno": T.ok if status.get("deno") else T.warn}
        for key, (light, text) in self.items.items():
            light.set(colors[key])
            text.configure(fg=T.text if colors[key] == T.ok else T.muted)
        missing = [n for k, n in (("spotdl", "spotDL"), ("ffmpeg", "FFmpeg")) if not status.get(k)]
        if missing:
            self.light.set(T.danger)
            self.title.configure(text="Setup needed")
            self.sub.configure(text=f"Install {' and '.join(missing)}")
        elif not status.get("deno"):
            self.light.set(T.warn)
            self.title.configure(text="Ready to sync")
            self.sub.configure(text="Deno recommended")
        else:
            self.light.set(T.ok)
            self.title.configure(text="Ready to sync")
            self.sub.configure(text=f"spotDL {status.get('spotdl_version') or ''}".strip())


def _chevron_right(c, cx, cy, s, color):
    w = max(2, s // 6)
    c.create_line(cx - s * 0.15, cy - s * 0.35, cx + s * 0.2, cy, cx - s * 0.15, cy + s * 0.35,
                  fill=color, width=w, capstyle="round", joinstyle="round")


def error_log_path() -> Path:
    return core.app_settings_path().parent / "errors.log"


def write_error_log(text: str) -> None:
    """Keep what went wrong on disk (newest last, trimmed to the last ~200 KB), so a problem
    can be looked into even after the app has closed. Never raises."""
    try:
        log = error_log_path()
        log.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(log, "a", encoding="utf-8", errors="replace") as f:
            f.write(f"--- {stamp}  {core.APP_NAME} {core.VERSION} ({sys.platform})\n{text.rstrip()}\n")
        if log.stat().st_size > 400_000:
            log.write_text(log.read_text(encoding="utf-8", errors="replace")[-200_000:], encoding="utf-8")
    except Exception:
        pass


def _hard_crash_log():
    """If Tk or Python itself ever crashes, say where in errors.log (faulthandler)."""
    try:
        import faulthandler

        log = error_log_path()
        log.parent.mkdir(parents=True, exist_ok=True)
        f = open(log, "a", encoding="utf-8", errors="replace")
        faulthandler.enable(file=f, all_threads=True)
        return f
    except Exception:
        return None


def run_gui(path: Optional[str] = None, smoke_test: Optional[float] = None, setup_tools: bool = False) -> int:
    enable_dpi_awareness()
    crash_file = _hard_crash_log()  # noqa: F841  (kept open for as long as the app runs)
    root = tk.Tk(className="SpotiBuild")
    app = App(root, path=path, smoke_test=smoke_test, setup_tools=setup_tools)
    while True:
        try:
            root.mainloop()
            break
        except KeyboardInterrupt:
            break
        except Exception:  # never let one bad moment close the app: note it and carry on
            app.on_tk_error(*sys.exc_info())
            try:
                if not root.winfo_exists():
                    break
            except tk.TclError:
                break
    if app.sync_ui:
        app.sync_ui.cancel()
    return 1 if (smoke_test and app.errors) else 0


if __name__ == "__main__":
    sys.exit(run_gui())
