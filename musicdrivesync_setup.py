"""SpotiBuild Setup for Windows: one styled program that installs, updates and uninstalls.

The setup program is the app itself (SpotiBuild-Setup-Windows-x64.exe). Started under a
name containing "setup" (or with --install), it shows this installer instead of the app:

  * installs for the current user in %LOCALAPPDATA%\\Programs\\SpotiBuild (no admin rights)
  * adds Start menu (and optional desktop) shortcuts and a Settings > Apps entry
  * can set up spotDL, FFmpeg and Deno right after, so everything is ready in one go

`SpotiBuild.exe --uninstall` (what Settings > Apps runs) shows the matching uninstaller.
Both have a --quiet mode for scripts and tests.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import tkinter as tk
from tkinter import font as tkfont
from pathlib import Path
from typing import Callable, Optional

import playlist_drive_sync as core
from musicdrivesync_update import parse_version

IS_WINDOWS = os.name == "nt"
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\SpotiBuild"
PREVIEW = bool(os.environ.get("MDS_SETUP_PREVIEW"))  # screenshots on any system: nothing is installed


# ---------------------------------------------------------------- where things go

def install_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Programs" / "SpotiBuild"


def installed_exe() -> Path:
    return install_dir() / "SpotiBuild.exe"


def _known_folder(csidl: int, fallback: Path) -> Path:
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(520)
        if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0 and buf.value:
            return Path(buf.value)
    except Exception:
        pass
    return fallback


def start_menu_link() -> Path:
    programs = _known_folder(0x02, Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu"
                             / "Programs")
    return programs / "SpotiBuild.lnk"


def desktop_link() -> Path:
    return _known_folder(0x10, Path.home() / "Desktop") / "SpotiBuild.lnk"


def is_setup_program() -> bool:
    """True for the downloaded installer (its file name has "setup" in it)."""
    return core.FROZEN and IS_WINDOWS and "setup" in Path(sys.executable).stem.lower()


def installed_version() -> str:
    if not IS_WINDOWS:
        return ""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            return str(winreg.QueryValueEx(key, "DisplayVersion")[0])
    except OSError:
        return ""


def running_from_install() -> bool:
    try:
        return Path(sys.executable).resolve().parent == install_dir().resolve()
    except OSError:
        return False


# ---------------------------------------------------------------- the work

def _ps_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def make_shortcut(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    script = (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({_ps_quote(link)}); "
              f"$s.TargetPath = {_ps_quote(target)}; $s.WorkingDirectory = {_ps_quote(target.parent)}; "
              f"$s.IconLocation = {_ps_quote(str(target) + ',0')}; "
              f"$s.Description = 'Sync Spotify playlists to USB drives and MP3 players'; $s.Save()")
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script], capture_output=True, text=True, creationflags=NO_WINDOW, timeout=60)
    if r.returncode != 0 or not link.exists():
        raise OSError(f"Couldn't create the shortcut {link.name}: {(r.stderr or r.stdout).strip()[:200]}")


def close_running_app(wait: float = 6.0) -> bool:
    """Ask a running SpotiBuild to close (then insist). True if one was running."""
    def running() -> bool:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq SpotiBuild.exe", "/NH"], capture_output=True,
                           text=True, creationflags=NO_WINDOW)
        return "SpotiBuild.exe" in (r.stdout or "")

    if not running():
        return False
    subprocess.run(["taskkill", "/IM", "SpotiBuild.exe"], capture_output=True, creationflags=NO_WINDOW)
    end = time.time() + wait
    while time.time() < end and running():
        time.sleep(0.3)
    if running():
        subprocess.run(["taskkill", "/F", "/IM", "SpotiBuild.exe"], capture_output=True, creationflags=NO_WINDOW)
        time.sleep(0.8)
    return True


def register(exe: Path) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
        values = {
            "DisplayName": "SpotiBuild", "DisplayIcon": f"{exe},0", "Publisher": core.APP_AUTHOR,
            "DisplayVersion": core.VERSION, "InstallLocation": str(exe.parent),
            "UninstallString": f'"{exe}" --uninstall', "QuietUninstallString": f'"{exe}" --uninstall --quiet',
            "URLInfoAbout": "https://github.com/TheFarawayDev/spotibuild", "HelpLink": core.RELEASES_URL,
            "Comments": "Keeps Spotify playlists in sync on USB drives and MP3 players",
        }
        for name, value in values.items():
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, max(1, exe.stat().st_size // 1024))
        for name in ("NoModify", "NoRepair"):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, 1)


def install(desktop: bool, step: Callable[[str, float], None]) -> Path:
    """Copy the app into place, add shortcuts and the Settings > Apps entry."""
    exe = installed_exe()
    if PREVIEW:
        for text, at in (("Closing SpotiBuild", 0.1), ("Copying SpotiBuild", 0.35), ("Adding shortcuts", 0.65),
                         ("Registering with Windows", 0.85)):
            step(text, at)
            time.sleep(0.6)
        return exe
    step("Closing SpotiBuild if it's open", 0.08)
    close_running_app()
    step("Copying SpotiBuild", 0.25)
    exe.parent.mkdir(parents=True, exist_ok=True)
    source = Path(sys.executable)
    if source.resolve() != exe.resolve():
        new, old = exe.with_name("SpotiBuild.exe.new"), exe.with_name("SpotiBuild.exe.old")
        shutil.copy2(source, new)
        if exe.exists():
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                os.replace(exe, old)  # works even if a copy is still closing
            except OSError:
                pass
        os.replace(new, exe)
        try:
            old.unlink(missing_ok=True)
        except OSError:
            pass
    for leftover in ("uninstall.ps1", "Uninstall SpotiBuild.cmd", "README.txt"):  # the old script installer
        try:
            (exe.parent / leftover).unlink(missing_ok=True)
        except OSError:
            pass
    step("Adding shortcuts", 0.55)
    make_shortcut(start_menu_link(), exe)
    if desktop:
        make_shortcut(desktop_link(), exe)
    else:
        try:
            desktop_link().unlink(missing_ok=True)
        except OSError:
            pass
    step("Registering with Windows", 0.82)
    register(exe)
    step("Finishing up", 0.95)
    return exe


def uninstall(remove_settings: bool, step: Callable[[str, float], None]) -> None:
    if PREVIEW:
        for text, at in (("Removing shortcuts", 0.3), ("Removing SpotiBuild", 0.7)):
            step(text, at)
            time.sleep(0.6)
        return
    import winreg

    step("Removing shortcuts", 0.2)
    for link in (start_menu_link(), desktop_link()):
        try:
            link.unlink(missing_ok=True)
        except OSError:
            pass
    step("Removing the Settings > Apps entry", 0.45)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except OSError:
        pass
    settings_dir = core.app_settings_path().parent
    shutil.rmtree(settings_dir / "updates", ignore_errors=True)
    if remove_settings:
        step("Removing your settings", 0.65)
        shutil.rmtree(settings_dir, ignore_errors=True)
    step("Removing SpotiBuild", 0.85)
    folder = install_dir()
    if running_from_install():
        # This program is inside the folder: delete it a moment after we exit.
        subprocess.Popen(f'cmd.exe /c ping 127.0.0.1 -n 6 > nul & rmdir /s /q "{folder}"',
                         creationflags=NO_WINDOW | 0x00000008, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        shutil.rmtree(folder, ignore_errors=True)


def launch(exe: Path, setup_tools: bool) -> None:
    if PREVIEW or not exe.exists():
        return
    env = dict(os.environ)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # a fresh app, not a child of this program
    subprocess.Popen([str(exe)] + (["--setup-tools"] if setup_tools else []), env=env, cwd=str(exe.parent),
                     creationflags=0x00000008 | 0x00000200, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- the window

class SetupWindow:
    """Installer / uninstaller in the app's own look: a glowing logo on top, one
    short page at a time underneath (choose → working → done)."""

    W, H = 600, 468

    def __init__(self, mode: str = "install"):
        import musicdrivesync_gui as gui
        import musicdrivesync_widgets as wg
        from musicdrivesync_widgets import F, T, PillButton, ProgressLine, Toggle, px

        self.gui, self.wg, self.F, self.T, self.px = gui, wg, F, T, px
        self.PillButton, self.ProgressLine, self.Toggle = PillButton, ProgressLine, Toggle
        self.mode = mode
        gui.enable_dpi_awareness()
        self.root = root = tk.Tk(className="SpotiBuild")
        root.withdraw()
        self.st = gui.Style(root)
        title = "SpotiBuild Setup" if mode == "install" else "Uninstall SpotiBuild"
        root.title(title)
        root.configure(bg=T.root)
        root.resizable(False, False)
        try:
            self.icon = tk.PhotoImage(data=gui.ICON_64)
            root.iconphoto(True, self.icon)
        except tk.TclError:
            pass
        w, h = px(self.W), px(self.H)
        x0, y0, ww, wh = gui.work_area(root)
        root.geometry(f"{w}x{h}+{x0 + (ww - w) // 2}+{y0 + max(0, (wh - h) // 2 - px(20))}")
        family = F["h2"].actual("family")
        self.f_title = tkfont.Font(root=root, family=family, size=max(18, int(F["h2"].actual("size") * 1.45)),
                                    weight="bold")
        self.busy = False
        self.result_exe: Optional[Path] = None
        self.build_hero()
        self.page = tk.Frame(root, bg=T.root)
        self.page.pack(fill="both", expand=True, padx=px(36), pady=(0, px(8)))
        self.footer = tk.Frame(root, bg=T.root)
        self.footer.pack(fill="x", side="bottom", padx=px(28), pady=(0, px(22)))
        root.protocol("WM_DELETE_WINDOW", self.cancel)
        root.bind("<Escape>", lambda e: self.cancel())
        (self.page_choose if mode == "install" else self.page_confirm_uninstall)()
        root.deiconify()
        gui.dark_title_bar(root, T.root)
        root.lift()
        root.focus_force()

    # -- pieces --
    def build_hero(self) -> None:
        T, px, gui = self.T, self.px, self.gui
        w, h = px(self.W), px(208)
        c = tk.Canvas(self.root, width=w, height=h, bg=T.root, highlightthickness=0, bd=0)
        c.pack(fill="x")
        self.hero = c
        self._hero_imgs = []
        glow = self._glow(w, h)
        if glow is not None:
            self._hero_imgs.append(glow)
            c.create_image(w // 2, 0, image=glow, anchor="n")
        logo = gui.logo_rgba(px(92))
        if logo is not None:
            from PIL import ImageTk

            photo = ImageTk.PhotoImage(logo)
            self._hero_imgs.append(photo)
            c.create_image(w // 2, px(70), image=photo)
        else:
            c.create_image(w // 2, px(70), image=self.icon)
        heading = "SpotiBuild" if self.mode == "install" else "Uninstall SpotiBuild"
        c.create_text(w // 2, px(146), text=heading, fill=T.text, font=self.f_title)
        name = core.version_name()
        sub = f"Version {core.VERSION}" + (f" “{name}”" if name else "") + f"   ·   by {core.APP_AUTHOR}"
        c.create_text(w // 2, px(176), text=sub, fill=T.muted, font=self.F["small"])

    def _glow(self, w: int, h: int):
        try:
            from PIL import Image, ImageDraw, ImageFilter, ImageTk
        except Exception:
            return None
        img = Image.new("RGB", (w, h), self.T.root)
        d = ImageDraw.Draw(img)
        cx, cy, r = w // 2, int(h * 0.36), int(h * 0.62)
        d.ellipse((cx - r * 1.5, cy - r, cx + r * 1.5, cy + r), fill="#173a86")
        img = img.filter(ImageFilter.GaussianBlur(r * 0.55))
        fade = Image.linear_gradient("L").resize((w, h))  # fade the glow out towards the page
        img = Image.composite(Image.new("RGB", (w, h), self.T.root), img, fade)
        return ImageTk.PhotoImage(img)

    def clear(self) -> None:
        for frame in (self.page, self.footer):
            for child in frame.winfo_children():
                child.destroy()

    def text(self, parent, text, fg=None, font=None, **kw) -> tk.Label:
        return tk.Label(parent, text=text, bg=self.T.root, fg=fg or self.T.text, font=font or self.F["body"],
                        justify="left", anchor="w", **kw)

    def button(self, text, command, kind="secondary") -> None:
        b = self.PillButton(self.footer, text, command, kind=kind, size="md", bg=self.T.root)
        b.pack(side="right", padx=(self.px(8), 0))
        return b

    # -- install pages --
    def page_choose(self) -> None:
        T, px = self.T, self.px
        self.clear()
        have = installed_version()
        if have and parse_version(have) > parse_version(core.VERSION):
            lead = f"SpotiBuild {have} is already installed, which is newer than this setup ({core.VERSION})."
            action = "Install anyway"
        elif have:
            lead = (f"SpotiBuild {have} is installed. This " +
                    ("reinstalls it." if have == core.VERSION else f"updates it to {core.VERSION}."))
            action = "Reinstall" if have == core.VERSION else "Update"
        else:
            lead = "Keep your Spotify playlists in sync on USB drives, SD cards and MP3 players."
            action = "Install"
        self.text(self.page, lead, fg=T.muted, wraplength=px(520)).pack(fill="x", pady=(px(2), px(16)))
        self.desktop = tk.BooleanVar(value=(not have) or desktop_link().exists())
        self.tools = tk.BooleanVar(value=not have)
        self.Toggle(self.page, "Set up the song tools too", self.tools, bg=T.root,
                    sub="spotDL, FFmpeg and Deno find and save the songs. Takes about 2 minutes."
                    ).pack(anchor="w", pady=(0, px(12)))
        self.Toggle(self.page, "Add a desktop shortcut", self.desktop, bg=T.root,
                    sub="SpotiBuild is always in the Start menu.").pack(anchor="w")
        where = tk.Frame(self.footer, bg=T.root)
        where.pack(side="left", fill="x", expand=True)
        self.text(where, "Installs for you only · no admin rights needed", fg=T.faint,
                  font=self.F["small"]).pack(anchor="w")
        self.text(where, str(install_dir()).replace(str(Path.home()), "~"), fg=T.faint,
                  font=self.F["small"]).pack(anchor="w")
        self.primary = self.button(action, self.run_install, "primary")
        self.button("Cancel", self.cancel)
        self.primary.focus_set()
        self.root.bind("<Return>", lambda e: self.run_install())

    def page_working(self, title: str) -> None:
        T, px = self.T, self.px
        self.clear()
        self.root.unbind("<Return>")
        self.text(self.page, title, font=self.F["bold"]).pack(fill="x", pady=(px(14), px(4)))
        self.step_label = self.text(self.page, "Starting…", fg=T.muted, font=self.F["small"])
        self.step_label.pack(fill="x")
        self.bar = self.ProgressLine(self.page, bg=T.root, height=6)
        self.bar.pack(fill="x", pady=(px(14), 0))
        self.bar.configure(value=2, active=True)
        self.text(self.footer, "", fg=T.faint, font=self.F["small"]).pack(side="left")

    def set_step(self, text: str, at: float) -> None:
        def show():
            if self.step_label.winfo_exists():
                self.step_label.configure(text=text + "…")
                self.bar.configure(value=max(2, at * 100))
        self.root.after(0, show)

    def page_done(self, title: str, body: str, ok: bool = True, actions: tuple = ()) -> None:
        T, px = self.T, self.px
        self.clear()
        row = tk.Frame(self.page, bg=T.root)
        row.pack(fill="x", pady=(px(14), 0))
        d = px(40)
        mark = tk.Canvas(row, width=d, height=d, bg=T.root, highlightthickness=0, bd=0)
        mark.pack(side="left", anchor="n", padx=(0, px(14)))
        color = T.ok if ok else T.danger
        self.wg.draw_circle(mark, d / 2, d / 2, d, self.wg.blend(T.root, color, 0.22), T.root)
        self.wg.draw_icon(mark, self.wg.icon_check if ok else self.wg.icon_alert, d / 2, d / 2, d * 0.5, color,
                          self.wg.blend(T.root, color, 0.22))
        texts = tk.Frame(row, bg=T.root)
        texts.pack(side="left", fill="x", expand=True)
        self.text(texts, title, font=self.F["bold"]).pack(fill="x")
        self.text(texts, body, fg=T.muted, font=self.F["small"], wraplength=px(440)).pack(fill="x", pady=(px(3), 0))
        for text, command, kind in actions:
            self.button(text, command, kind)

    # -- actions --
    def run_install(self) -> None:
        if self.busy:
            return
        self.busy = True
        desktop, tools = self.desktop.get(), self.tools.get()
        self.page_working("Installing SpotiBuild")
        self._work(lambda: install(desktop, self.set_step), lambda exe: self.installed(exe, tools))

    def installed(self, exe, tools: bool) -> None:
        self.busy = False
        if isinstance(exe, Exception):
            self.page_done("Setup couldn't finish", str(exe), ok=False,
                           actions=(("Close", self.root.destroy, "secondary"),
                                    ("Try again", self.page_choose, "primary")))
            return
        self.result_exe = exe
        self.bar.configure(value=100, active=False)
        body = ("SpotiBuild is in your Start menu. " +
                ("It opens next and sets up spotDL, FFmpeg and Deno for you." if tools else
                 "Open it whenever you plug in a drive."))
        self.page_done("SpotiBuild is installed", body, actions=(
            ("Open SpotiBuild", lambda: self.finish(tools), "primary"),
            ("Close", self.root.destroy, "secondary")))
        self.root.bind("<Return>", lambda e: self.finish(tools))

    def finish(self, tools: bool) -> None:
        if self.result_exe:
            launch(self.result_exe, tools)
        self.root.destroy()

    # -- uninstall pages --
    def page_confirm_uninstall(self) -> None:
        T, px = self.T, self.px
        self.clear()
        self.text(self.page, "This removes SpotiBuild, its shortcuts and its entry in Settings › Apps. "
                             "Music already on your drives and MP3 players stays where it is.",
                  fg=T.muted, wraplength=px(520)).pack(fill="x", pady=(px(2), px(16)))
        self.remove_settings = tk.BooleanVar(value=False)
        self.Toggle(self.page, "Also remove my settings", self.remove_settings, bg=T.root,
                    sub="Your preferences and any Spotify API keys saved on this PC.").pack(anchor="w")
        self.primary = self.button("Uninstall", self.run_uninstall, "danger")
        self.button("Cancel", self.cancel)
        self.footer.winfo_children()[-1].focus_set()

    def run_uninstall(self) -> None:
        if self.busy:
            return
        self.busy = True
        remove = self.remove_settings.get()
        self.page_working("Uninstalling SpotiBuild")
        self._work(lambda: uninstall(remove, self.set_step), self.uninstalled)

    def uninstalled(self, result) -> None:
        self.busy = False
        if isinstance(result, Exception):
            self.page_done("Couldn't remove everything", str(result), ok=False,
                           actions=(("Close", self.root.destroy, "primary"),))
            return
        self.bar.configure(value=100, active=False)
        self.page_done("SpotiBuild was removed", "Thanks for using it! Your music stays on your drives.",
                       actions=(("Close", self.root.destroy, "primary"),))

    # -- plumbing --
    def _work(self, fn: Callable[[], object], done: Callable[[object], None]) -> None:
        import threading

        def runner():
            try:
                result = fn()
            except Exception as exc:  # shown on the "couldn't finish" page
                result = exc
            self.root.after(0, lambda: done(result))

        threading.Thread(target=runner, daemon=True).start()

    def cancel(self) -> None:
        if not self.busy:
            self.root.destroy()

    def run(self, close_after: Optional[float] = None) -> int:
        if close_after:
            self.root.after(int(close_after * 1000), self.root.destroy)
        self.root.mainloop()
        return 0


# ---------------------------------------------------------------- entry points

def run_install(quiet: bool, desktop: bool = True, smoke: Optional[float] = None) -> int:
    if not IS_WINDOWS and not PREVIEW:
        core.err("This installer is for Windows. On macOS open the .dmg; on Linux install the .deb or .rpm.")
        return 1
    if quiet:
        try:
            exe = install(desktop, lambda text, at: core.info(f"{text}…"))
        except Exception as exc:
            core.err(f"Setup couldn't finish: {exc}")
            return 1
        core.ok(f"Installed SpotiBuild {core.VERSION} in {exe.parent}")
        return 0
    return SetupWindow("install").run(smoke)


def run_uninstall(quiet: bool, smoke: Optional[float] = None) -> int:
    if not IS_WINDOWS and not PREVIEW:
        core.err("Uninstalling this way is for Windows. On macOS drag SpotiBuild to the Trash; "
                 "on Linux remove the spotibuild package.")
        return 1
    if quiet:
        try:
            uninstall(False, lambda text, at: core.info(f"{text}…"))
        except Exception as exc:
            core.err(f"Couldn't uninstall: {exc}")
            return 1
        core.ok("SpotiBuild was removed.")
        return 0
    return SetupWindow("uninstall").run(smoke)
