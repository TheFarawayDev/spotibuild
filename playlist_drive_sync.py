#!/usr/bin/env python3
"""
SpotiBuild - keep Spotify playlists in sync on removable drives.
by TheFarawayDev

Organizes personal music collections on portable MP3 players, USB drives and
SD cards (Windows and Linux). Each drive gets a `.music_drive_sync.json`
config at its root, and every playlist gets its own folder with a spotDL
sync state file (`.sync.spotdl`) so later runs only fetch what changed.

This file holds the sync engine and the terminal interface. The desktop
window lives in `musicdrivesync_gui.py` and drives the same engine.

How syncing works
-----------------
* Safe sync (default): runs `spotdl sync ... --sync-without-deleting`.
  New tracks are downloaded; nothing is ever deleted. Tracks that were
  removed from the playlist are remembered in `.removed_tracks.json`.
* Clean up (prune): after a safe sync the remembered removals are listed
  and you are asked to confirm. Only then are they put back into the state
  file and `spotdl sync` is run once more *with* deletion enabled, so
  spotDL itself works out the exact file names to remove.

Usage
-----
  SpotiBuild                                    opens the window
  SpotiBuild --cli                              terminal menu instead
  SpotiBuild --path E:\\ --sync-all [--prune] [--yes]
  SpotiBuild --path /media/me/MP3 --add <playlist-url> [--folder "Road Trip"]
  SpotiBuild --path E:\\ --watch                 keep syncing on the drive's schedule
  SpotiBuild --path E:\\ --every 15              change the drive's auto-sync interval
  SpotiBuild --list-drives | --check | --version

Requires spotDL (https://github.com/spotDL/spotify-downloader) and FFmpeg.
Only download music you have the right to use.
"""

from __future__ import annotations

import argparse
import glob
import html
import json
import os
import re
import shutil
import signal
import string
import subprocess
import tempfile
import time
import sys
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable, Optional

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

APP_NAME = "SpotiBuild"
APP_AUTHOR = "TheFarawayDev"
AUTHOR_URL = "https://github.com/TheFarawayDev"
AVATAR_URL = "https://github.com/TheFarawayDev.png?size=160"
RELEASES_URL = "https://github.com/TheFarawayDev/spotibuild/releases"

# How SpotiBuild finds a playlist's songs (Settings -> This computer -> Finding songs).
LOOKUP_MODES = {
    "auto": "Automatic (recommended)",
    "spotify": "Spotify's API only (spotDL)",
    "public": "Public page only (no keys)",
}

# Every release gets a name (newest first): shown in Settings -> About.
VERSION_HISTORY = [
    ("1.9.1", "Still Water", "Fullscreen (F11) and maximize fixed on Windows; smoother resizing and progress bar; errors never close the app"),
    ("1.9.0", "Confluence", "YouTube, YouTube Music and SoundCloud links and playlists; make your own playlists on the player"),
    ("1.8.8", "Groundswell", "Syncs always check Spotify for new songs; old formats replaced, one entry per song in the .m3u"),
    ("1.8.7", "Tidepool", "Unfinished syncs still write the MP3 player's playlist file for the songs already copied"),
    ("1.8.6", "Undercurrent", "Linux/Chromebook install replaces an older home-folder SpotiBuild instead of hiding behind it"),
    ("1.8.5", "Backwash", "Chromebooks: one-line install for ChromeOS 145+, drives found on the new Linux (Baguette)"),
    ("1.8.4", "Slack Water", "Handles a day-long Spotify pause: own finder takes over, explained once, one-click switch"),
    ("1.8.3", "Estuary", "Activity explains download problems in plain words and groups repeats; clearer progress"),
    ("1.8.2", "Wellspring", "Smoother animations: every frame is drawn ahead, so windows never glitch while they move"),
    ("1.8.1", "Meniscus", "Liquid animations: windows, menus and notices drop in, fill out and drain away"),
    ("1.8.0", "Tradewind", "Updates itself: new versions download in the background and install on restart"),
    ("1.7.1", "Lagoon", "A new startup animation with a loading bar that follows real progress"),
    ("1.7.0", "Current", "Finds songs without Spotify's API when it is rate-limited (no keys needed)"),
    ("1.6.1", "Seaglass", "MusicDriveSync is now called SpotiBuild"),
    ("1.6.0", "Breakwater", "Playlists that work on MP3 players, a new Activity panel, a better progress bar"),
    ("1.5.0", "Tidal", "New logo, blue and grey look, About page, startup animation"),
    ("1.4.0", "Riptide", "Much faster syncing: unchanged playlists are skipped"),
    ("1.3.1", "Driftwood", "AGPTEK and MP3-player support, Eject button"),
    ("1.3.0", "Swell", "Spotify-style window, automatic sync every few minutes"),
    ("1.2.0", "Undertow", "Separate downloads per system, Chromebook support, cover art, auto-delete"),
    ("1.1.1", "Ripple", "Desktop window for Windows, macOS and Linux, setup of helper tools"),
    ("1.0.0", "Shoreline", "First release: sync Spotify playlists to USB drives"),
]


def version_name(version: str = "") -> str:
    version = version or VERSION
    return next((name for v, name, _ in VERSION_HISTORY if v == version), "")


def build_info() -> tuple[str, str]:
    """(when this copy was compiled, as an ISO UTC time, commit) or ('', '') from source."""
    try:
        import musicdrivesync_build as b

        return b.BUILD_TIME, b.BUILD_COMMIT
    except Exception:
        return "", ""
VERSION = "1.9.1"  # the release workflow stamps this from the git tag

CONFIG_NAME = ".music_drive_sync.json"   # per-drive config (drive root); name kept from MusicDriveSync days
STATE_NAME = ".sync.spotdl"              # per-playlist spotDL sync state
QUICK_NAME = ".mds_state.json"            # per-playlist: track list of the last complete sync
PENDING_NAME = ".removed_tracks.json"    # per-playlist removed-but-kept list
CONFIG_VERSION = 1

IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
# ChromeOS runs Linux apps in a Debian container ("Crostini") or, from ChromeOS 147,
# a Debian virtual machine ("Baguette"), which shares drives under /mnt/shared instead.
IS_CHROMEOS = IS_LINUX and any(Path(p).exists() for p in (
    "/dev/.cros_milestone", "/opt/google/cros-containers", "/etc/apt/sources.list.d/cros.list",
    "/mnt/chromeos", "/mnt/shared/MyFiles", "/mnt/shared/removable"))
FROZEN = getattr(sys, "frozen", False)   # True inside a PyInstaller binary
CHROMEOS_REMOVABLE = Path("/mnt/chromeos/removable")   # USB drives shared with Linux
CHROMEOS_MYFILES = Path("/mnt/chromeos/MyFiles")       # Chromebook "My files" folders shared with Linux
BAGUETTE_REMOVABLE = Path("/mnt/shared/removable")     # the same, on ChromeOS's newer Linux
BAGUETTE_MYFILES = Path("/mnt/shared/MyFiles")

# Hide the console window of child processes when we read their output.
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

AUDIO_EXTS = {".mp3", ".m4a", ".opus", ".flac", ".ogg", ".wav"}
AUDIO_FORMATS = ["mp3", "m4a", "opus", "flac", "ogg", "wav"]
BITRATES = ["auto", "128k", "192k", "256k", "320k"]
NAMING = {  # file-name styles offered in Settings
    "artist-title": ("Artist - Title", "{artists} - {title}.{output-ext}"),
    "title-artist": ("Title - Artist", "{title} - {artists}.{output-ext}"),
    "title": ("Title only", "{title}.{output-ext}"),
}
REMOVED_POLICIES = {
    "keep": "Keep them on the drive",
    "ask": "Ask me before deleting",
    "delete": "Delete them automatically",
}
DEFAULT_TEMPLATE = NAMING["artist-title"][1]
COVER_NAMES = ("folder.jpg", "cover.jpg")  # what Windows, Rockbox and most players look for
SORT_TMP_PREFIX = ".mds-sorting-"          # temporary folder used while re-ordering files
READY_NAME = ".player_ready.json"          # which files already have player-sized album art
ORDER_M3U = ".mds-order.m3u8"              # spotDL's playlist file, only read for the play order

# What the drive is used in. Choosing a device applies the settings that suit it.
DEVICES = {
    "generic": ("USB drive / any device", {}),
    "mp3player": ("AGPTEK or other MP3 player", {
        "audio_format": "mp3", "bitrate": "320k", "lyrics": True, "player_order": True,
        "small_art": True, "save_cover": True, "m3u": True}),
    "car": ("Car stereo", {
        "audio_format": "mp3", "bitrate": "320k", "player_order": True, "small_art": True,
        "simple_names": True, "m3u": True}),
}
PLAYER_FORMATS = {"mp3", "flac", "wav"}    # what basic MP3 players (AGPTEK etc.) can play


def _augment_path() -> None:
    """Apps started from a launcher get a bare PATH. Add the usual places
    where pip, pipx and Homebrew put tools so spotDL/FFmpeg/Deno are found."""
    home = Path.home()
    extra = [home / ".local" / "bin"]
    if IS_MAC:
        extra += [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
        extra += sorted(Path(p) for p in glob.glob(str(home / "Library" / "Python" / "3.*" / "bin")))
        extra += sorted(Path(p) for p in glob.glob("/Library/Frameworks/Python.framework/Versions/3.*/bin"))
    current = os.environ.get("PATH", "").split(os.pathsep)
    added = [str(p) for p in extra if p.is_dir() and str(p) not in current]
    if added:
        os.environ["PATH"] = os.pathsep.join(current + added)


_augment_path()

# A frozen Linux build points LD_LIBRARY_PATH at its own bundled libraries.
# Programs we start (spotDL's Python, FFmpeg, apt...) must use the system's
# libraries instead, or they can crash on some distros (e.g. Ubuntu 22.04).
if FROZEN and IS_LINUX:
    if "LD_LIBRARY_PATH_ORIG" in os.environ:
        os.environ["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH_ORIG"]
    else:
        os.environ.pop("LD_LIBRARY_PATH", None)

# Spotify playlist URLs, including /intl-xx/ and spotify:playlist: URIs.
PLAYLIST_RE = re.compile(
    r"(?:open\.spotify\.com/(?:[a-z-]+/)?playlist/|spotify:playlist:)([A-Za-z0-9]{22})"
)
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

# Environment overrides (handy for unusual installs and for automated tests).
ENV_SPOTDL = "MUSICDRIVESYNC_SPOTDL"   # path, or a JSON list like ["python","-m","spotdl"]
ENV_FFMPEG = "MUSICDRIVESYNC_FFMPEG"   # path to ffmpeg


class UserAbort(Exception):
    """Raised when input ends (Ctrl+D / closed stdin) so we exit cleanly."""


# --------------------------------------------------------------------------
# Console output helpers (terminal mode)
# --------------------------------------------------------------------------

_COLOR = False


def _fix_windowed_streams() -> None:
    """A windowed Windows exe has no stdout. Borrow the parent console when
    started from a terminal with arguments, otherwise write to nowhere."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    attached = False
    if IS_WINDOWS and len(sys.argv) > 1:
        try:
            import ctypes

            attached = bool(ctypes.windll.kernel32.AttachConsole(-1))
        except Exception:
            attached = False
    if attached:
        out = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stdout = sys.stdout or out
        sys.stderr = sys.stderr or out
        print()  # start below the prompt the shell already printed
    else:
        sink = open(os.devnull, "w", encoding="utf-8")
        sys.stdout = sys.stdout or sink
        sys.stderr = sys.stderr or sink


def _enable_windows_ansi() -> bool:
    """Turn on ANSI escape handling in the classic Windows console."""
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


def init_console(no_color: bool) -> None:
    """Make output safe on any console encoding and decide on colors."""
    global _COLOR
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace", line_buffering=True)  # no crashes on odd chars; logs stay live
        except (AttributeError, ValueError):
            pass
    try:
        tty = sys.stdout.isatty()
    except (AttributeError, ValueError):
        tty = False
    if no_color or os.environ.get("NO_COLOR") or not tty:
        _COLOR = False
    else:
        _COLOR = _enable_windows_ansi() if IS_WINDOWS else True


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def now_stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def parse_time(text: str) -> Optional[datetime]:
    """Read the times this app writes ("2026-12-07T21:40:05" or "2026-12-07 21:40")."""
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text.strip(), fmt)
        except (ValueError, AttributeError):
            pass
    return None


def human_ago(when: Optional[datetime], now: Optional[datetime] = None) -> str:
    if not when:
        return "never"
    seconds = ((now or datetime.now()) - when).total_seconds()
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h ago"
    if seconds < 172800:
        return "yesterday"
    return when.strftime("%b %d").replace(" 0", " ")


def human_interval(minutes: int) -> str:
    if minutes <= 0:
        return "Off"
    if minutes < 60:
        return f"Every {minutes} min"
    if minutes == 60:
        return "Every hour"
    if minutes < 1440:
        return f"Every {minutes // 60} hours"
    return "Once a day"


# Choices for automatic syncing (minutes; 0 = off).
SYNC_INTERVALS = [0, 5, 10, 15, 30, 60, 180, 360, 1440]
DEFAULT_SYNC_EVERY = 5


def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        answer = input(f"{_c('35', '?')} {prompt}{suffix}: ").strip()
    except EOFError:
        raise UserAbort()
    return answer or default


def ask_yes_no(prompt: str, default: bool = False) -> bool:
    hint = "Y/n" if default else "y/N"
    answer = ask(f"{prompt} ({hint})").lower()
    if not answer:
        return default
    return answer in ("y", "yes")


def choose_index(prompt: str, count: int) -> Optional[int]:
    """Ask for a 1-based number; return a 0-based index or None if blank."""
    while True:
        answer = ask(f"{prompt} (1-{count}, blank to cancel)")
        if not answer:
            return None
        if answer.isdigit() and 1 <= int(answer) <= count:
            return int(answer) - 1
        print(f"{_c('33', '!')} Please enter one of the listed numbers.")


# --------------------------------------------------------------------------
# UI interface used by the sync engine
# --------------------------------------------------------------------------


class ConsoleUI:
    """Terminal implementation of the small interface the engine talks to.
    The desktop window provides its own class with the same methods."""

    def __init__(self, interactive: bool = True):
        self.interactive = interactive
        # Normally spotDL draws its own progress bars straight to the terminal.
        # A windowed Windows exe has no real terminal, so read its output.
        self.capture = FROZEN and IS_WINDOWS
        self.cancelled = False

    # messages
    def header(self, title: str) -> None:
        line = "─" * max(len(title) + 4, 40)
        print(f"\n{_c('2', line)}\n  {_c('1', title)}\n{_c('2', line)}")

    def info(self, msg: str) -> None:
        print(f"{_c('36', '•')} {msg}")

    def ok(self, msg: str) -> None:
        print(f"{_c('32', '✔')} {msg}")

    def warn(self, msg: str) -> None:
        print(f"{_c('33', '!')} {msg}")

    def err(self, msg: str) -> None:
        print(f"{_c('31', '✖')} {msg}", file=sys.stderr)

    # spotDL output (capture mode only)
    def output(self, line: str, kind: str) -> None:
        if kind not in ("song",):  # per-song "Downloading/Converting" chatter
            print(f"    {line}")

    def progress(self, done: int, total: int) -> None:
        pass

    def playlist_started(self, index: int, count: int, playlist: "Playlist") -> None:
        pass

    def set_process(self, proc: Optional[subprocess.Popen]) -> None:
        pass

    # questions
    def confirm(self, prompt: str, default: bool = False, details: Optional[list[str]] = None,
                danger: bool = False) -> bool:
        for line in (details or [])[:15]:
            print(f"      - {line}")
        if details and len(details) > 15:
            print(f"      … and {len(details) - 15} more")
        if not self.interactive:
            return default
        return ask_yes_no(prompt, default)


# Module-level shortcuts used by the terminal menu.
_console = ConsoleUI()
info, ok, warn, err, header = _console.info, _console.ok, _console.warn, _console.err, _console.header


# --------------------------------------------------------------------------
# App-wide settings (on this computer, not on the drive)
# --------------------------------------------------------------------------


def app_settings_path() -> Path:
    if IS_WINDOWS:
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    folder = base / APP_NAME
    old = base / "MusicDriveSync"  # the app's name before 1.6.1: bring its settings along once
    if not folder.exists() and old.is_dir():
        try:
            shutil.copytree(old, folder)
        except OSError:
            pass
    return folder / "settings.json"


@dataclass
class AppSettings:
    """Kept per computer, so API keys never travel on a removable drive."""

    client_id: str = ""       # optional own Spotify API app (avoids rate limits)
    client_secret: str = ""
    cookie_file: str = ""     # optional YouTube Music cookies.txt
    last_root: str = ""
    auto_sync: bool = False   # sync automatically when a set-up drive is plugged in
    threads: int = 8          # songs looked up / downloaded at the same time
    speed_version: int = 0    # settings migrations (1: threads default raised from 4 to 8)
    splash: bool = True       # play the short startup animation
    animations: bool = True   # liquid open/close animations for windows, menus and notices
    slow_until: str = ""      # after Spotify rate-limits us: look up fewer songs at once until then
    lookup: str = "auto"      # how songs are found: see LOOKUP_MODES
    system_title_bar: bool = False  # Windows: use the standard title bar instead of the app's own
    auto_update: bool = True  # download new versions in the background; they install on restart
    update_checked: str = ""  # when the last update check finished (ISO time)

    @classmethod
    def load(cls) -> "AppSettings":
        data = read_json(app_settings_path())
        out = cls()
        if not isinstance(data, dict):
            return out
        for name, default in asdict(out).items():
            value = data.get(name, default)
            if isinstance(default, bool):
                setattr(out, name, bool(value))
            elif isinstance(default, int):
                try:
                    setattr(out, name, max(0 if name == "speed_version" else 1, min(16, int(value))))
                except (TypeError, ValueError):
                    pass
            else:
                setattr(out, name, str(value))
        if out.lookup not in LOOKUP_MODES:
            out.lookup = "auto"
        if out.speed_version < 1:  # 4 was the old default; 8 is noticeably faster
            if out.threads == 4:
                out.threads = 8
            out.speed_version = 1
        return out

    def save(self) -> None:
        path = app_settings_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json_atomic(path, asdict(self))
        except OSError:
            pass

    @property
    def has_keys(self) -> bool:
        return bool(self.client_id.strip() and self.client_secret.strip())

    def spotdl_args(self) -> list[str]:
        # --use-cache-file: song details already looked up on Spotify are reused instead of
        #   asked for again on every sync (spotDL re-checks every song in the playlist).
        # --preload: find each song's download link while the others are still being looked up.
        threads = self.threads
        until = parse_time(self.slow_until)
        if until and datetime.now() < until:
            threads = min(threads, 2)  # Spotify limited us recently: ease off for a while
        args: list[str] = ["--threads", str(threads), "--use-cache-file", "--preload"]
        if self.client_id.strip() and self.client_secret.strip():
            args += ["--client-id", self.client_id.strip(), "--client-secret", self.client_secret.strip()]
        if self.cookie_file.strip() and Path(self.cookie_file.strip()).is_file():
            args += ["--cookie-file", self.cookie_file.strip()]
        return args


# --------------------------------------------------------------------------
# Prerequisites: spotDL, FFmpeg (and optional Deno)
# --------------------------------------------------------------------------


@dataclass
class Tools:
    spotdl: list[str]          # command prefix, e.g. ["spotdl"] or [py, "-m", "spotdl"]
    spotdl_version: str
    ffmpeg: Optional[str]


def spotdl_home_dirs() -> list[Path]:
    """Folders where spotDL keeps its private FFmpeg/Deno copies."""
    home = Path.home()
    return [home / ".config" / "spotdl", home / ".spotdl"] if not IS_WINDOWS else [home / ".spotdl"]


def _user_python_paths() -> list[str]:
    """Python installs that may not be on PATH yet (e.g. just installed)."""
    found: list[str] = []
    if IS_WINDOWS:
        local = os.environ.get("LOCALAPPDATA", "")
        patterns = [
            os.path.join(local, "Programs", "Python", "Python3*", "python.exe"),
            r"C:\Program Files\Python3*\python.exe",
        ]
        for pattern in patterns:
            found += sorted(glob.glob(pattern), reverse=True)
    return found


def _mac_has_dev_tools() -> bool:
    return (Path("/Library/Developer/CommandLineTools/usr/bin/python3").exists()
            or Path("/Applications/Xcode.app").exists())


def find_python() -> Optional[list[str]]:
    """A real Python interpreter on this computer (not our frozen exe)."""
    names = ["py", "python", "python3"] if IS_WINDOWS else ["python3", "python"]
    candidates: list[list[str]] = []
    if not FROZEN:
        candidates.append([sys.executable])
    for name in names:
        path = shutil.which(name)
        if not path or "WindowsApps" in path:  # skip the Microsoft Store stub
            continue
        if IS_MAC and path == "/usr/bin/python3" and not _mac_has_dev_tools():
            continue  # this one only pops up an "install developer tools" dialog
        candidates.append([path, "-3"] if name == "py" else [path])
    candidates += [[p] for p in _user_python_paths()]
    for cmd in candidates:
        try:
            result = subprocess.run(cmd + ["--version"], capture_output=True, text=True,
                                    timeout=20, creationflags=NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0 and "Python 3" in (result.stdout + result.stderr):
            return cmd
    return None


def _spotdl_candidates() -> Iterable[list[str]]:
    override = os.environ.get(ENV_SPOTDL, "").strip()
    if override:
        try:
            parsed = json.loads(override) if override.startswith("[") else [override]
            yield [str(p) for p in parsed]
        except ValueError:
            pass
    exe = shutil.which("spotdl")
    if exe:
        yield [exe]
    # Common install spots that may be missing from PATH.
    home = Path.home()
    extra = [home / ".local" / "bin" / "spotdl"]
    if IS_WINDOWS:
        appdata = os.environ.get("APPDATA", "")
        local = os.environ.get("LOCALAPPDATA", "")
        extra = [Path(p) for p in glob.glob(os.path.join(appdata, "Python", "Python3*", "Scripts", "spotdl.exe"))]
        extra += [Path(p) for p in glob.glob(os.path.join(local, "Programs", "Python", "Python3*", "Scripts", "spotdl.exe"))]
        extra.append(home / ".local" / "bin" / "spotdl.exe")  # pipx on Windows
    for path in extra:
        if path.is_file():
            yield [str(path)]
    python = find_python()
    if python:
        yield python + ["-m", "spotdl"]


def find_spotdl() -> tuple[Optional[list[str]], str]:
    _augment_path()  # pick up folders created by an install moments ago
    tried: set[str] = set()
    for cmd in _spotdl_candidates():
        key = " ".join(cmd)
        if key in tried:
            continue
        tried.add(key)
        try:
            result = subprocess.run(cmd + ["--version"], capture_output=True, text=True,
                                    timeout=120, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            continue
        lines = (result.stdout or result.stderr).strip().splitlines()
        version = lines[-1].strip() if lines else ""
        if result.returncode == 0 and re.match(r"^v?\d+(\.\d+)+", version):
            return cmd, version
    return None, ""


def find_ffmpeg() -> Optional[str]:
    override = os.environ.get(ENV_FFMPEG, "").strip()
    if override and Path(override).is_file():
        return override
    path = shutil.which("ffmpeg")
    if path:
        return path
    name = "ffmpeg.exe" if IS_WINDOWS else "ffmpeg"
    for folder in spotdl_home_dirs():  # where `spotdl --download-ffmpeg` puts it
        if (folder / name).is_file():
            return str(folder / name)
    return None


def find_deno() -> Optional[str]:
    """Deno is optional; spotDL uses it to get past some YouTube checks."""
    path = shutil.which("deno")
    if path:
        return path
    name = "deno.exe" if IS_WINDOWS else "deno"
    for folder in spotdl_home_dirs():
        if (folder / name).is_file():
            return str(folder / name)
    return None


def can_sudo() -> bool:
    """Root, or sudo without a password (true in a Chromebook's Linux)."""
    if IS_WINDOWS:
        return False
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return True
    if not shutil.which("sudo"):
        return False
    try:
        return subprocess.run(["sudo", "-n", "true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _admin() -> list[str]:
    return [] if (hasattr(os, "geteuid") and os.geteuid() == 0) else ["sudo", "-n"]


def apt_steps(*packages: str) -> Optional[list[list[str]]]:
    """apt commands for Debian/Ubuntu (incl. Chromebooks), if we may run them."""
    if IS_LINUX and shutil.which("apt-get") and can_sudo():
        return [_admin() + ["apt-get", "update", "-q"],
                _admin() + ["apt-get", "install", "-y", "-q", *packages]]
    return None


def spotdl_install_steps() -> Optional[list[list[str]]]:
    """Commands that install (or upgrade) spotDL for this user, run in order."""
    if not IS_WINDOWS:
        pipx = shutil.which("pipx")
        if pipx:
            return [[pipx, "install", "--force", "spotdl"]]
        apt = apt_steps("pipx")
        if apt:  # Debian 12+/Chromebooks block plain `pip install`, so use pipx
            return apt + [["pipx", "install", "--force", "spotdl"]]
        if IS_MAC and shutil.which("brew"):
            return [["brew", "install", "pipx"], ["pipx", "install", "--force", "spotdl"]]
    python = find_python()
    if not python:
        return None
    return [python + ["-m", "pip", "install", "--upgrade"] + ([] if IS_WINDOWS else ["--user"]) + ["spotdl"]]


def spotdl_install_command() -> Optional[list[str]]:
    """Single-command form (kept for older callers): the last install step."""
    steps = spotdl_install_steps()
    return steps[-1] if steps else None


def python_install_command() -> Optional[list[str]]:
    """Windows only: install Python with winget when it's available."""
    if IS_WINDOWS:
        winget = shutil.which("winget")
        if winget:
            return [winget, "install", "-e", "--id", "Python.Python.3.12", "--scope", "user",
                    "--accept-package-agreements", "--accept-source-agreements"]
    return None


def run_steps(steps: list[list[str]], on_line: Callable[[str], None]) -> int:
    """Run several helper commands in order; stop at the first failure."""
    for cmd in steps:
        on_line("$ " + " ".join(cmd))
        code = run_tool(cmd, on_line)
        if code != 0:
            return code
    return 0


def run_tool(cmd: list[str], on_line: Callable[[str], None], answer: str = "n\n") -> int:
    """Run a helper command (installers etc.), streaming its output."""
    _augment_path()
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", NO_COLOR="1",
               PIP_DISABLE_PIP_VERSION_CHECK="1", DEBIAN_FRONTEND="noninteractive")
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.PIPE, text=True, encoding="utf-8",
                                errors="replace", env=env, creationflags=NO_WINDOW)
    except OSError as exc:
        on_line(f"Could not start {cmd[0]}: {exc}")
        return 127
    try:
        proc.stdin.write(answer)  # answers "already installed, overwrite?" style prompts
        proc.stdin.close()
    except OSError:
        pass
    for raw in proc.stdout:
        line = ANSI_RE.sub("", raw).rstrip()
        if line.strip():
            on_line(line)
    return proc.wait()


def spotdl_install_hint(ui: ConsoleUI = _console) -> None:
    print("    Install it with one of:")
    if IS_WINDOWS:
        print("      1. Install Python 3.10+ from python.org (tick 'Add python.exe to PATH')")
        print("      2. In a new terminal:  pip install spotdl")
    elif IS_CHROMEOS or (IS_LINUX and shutil.which("apt-get")):
        print("      sudo apt install pipx && pipx install spotdl")
    elif IS_MAC:
        print("      brew install pipx && pipx install spotdl")
        print("      (or install Python from python.org, then: pip3 install spotdl)")
    else:
        print("      pipx install spotdl        (recommended)")
        print("      pip install --user spotdl")
    print("    Then open a NEW terminal and run SpotiBuild again.")


def ffmpeg_install_hint() -> None:
    print("    Install it with one of:")
    print("      spotdl --download-ffmpeg        (works everywhere)")
    if IS_WINDOWS:
        print("      winget install Gyan.FFmpeg")
    elif IS_MAC:
        print("      brew install ffmpeg")
    else:
        print("      sudo apt install ffmpeg        (Debian/Ubuntu/Mint)")
        print("      sudo dnf install ffmpeg        (Fedora)")
        print("      sudo pacman -S ffmpeg          (Arch)")


def check_prerequisites(interactive: bool) -> Optional[Tools]:
    header("Checking prerequisites")
    spotdl_cmd, version = find_spotdl()
    if spotdl_cmd:
        ok(f"spotDL found ({version})")
    else:
        err("spotDL was not found.")
        spotdl_install_hint()

    ffmpeg = find_ffmpeg()
    if ffmpeg:
        ok(f"FFmpeg found ({ffmpeg})")
    else:
        err("FFmpeg was not found.")
        if spotdl_cmd and interactive and ask_yes_no("Let spotDL download a private copy of FFmpeg now?", True):
            run_tool(spotdl_cmd + ["--download-ffmpeg"], lambda line: print(f"    {line}"))
            ffmpeg = find_ffmpeg()
            if ffmpeg:
                ok(f"FFmpeg installed ({ffmpeg})")
        if not ffmpeg:
            ffmpeg_install_hint()

    deno = find_deno()
    if deno:
        ok(f"Deno found ({deno})")
    elif spotdl_cmd:
        warn("Deno not found. YouTube often refuses downloads without it.")
        if interactive and ask_yes_no("Let spotDL download Deno now? (recommended)", True):
            run_tool(spotdl_cmd + ["--download-deno"], lambda line: print(f"    {line}"))
            if find_deno():
                ok("Deno installed.")
        else:
            info("Install it any time with:  spotdl --download-deno")

    if spotdl_cmd and ffmpeg:
        return Tools(spotdl_cmd, version, ffmpeg)
    return None


# --------------------------------------------------------------------------
# Drive detection
# --------------------------------------------------------------------------


@dataclass
class Drive:
    path: Path
    label: str
    kind: str
    total: int = 0
    free: int = 0

    @property
    def has_config(self) -> bool:
        try:
            return (self.path / CONFIG_NAME).is_file()
        except OSError:
            return False

    def describe(self) -> str:
        space = f"  ·  {human_size(self.free)} free of {human_size(self.total)}" if self.total else ""
        return f"{self.path}  {self.label}  ({self.kind}){space}"


def _windows_drives() -> Iterable[tuple[str, str, str]]:
    """Yield (root, label, kind) for ready drives D: to Z:."""
    import ctypes

    kernel32 = ctypes.windll.kernel32
    kernel32.SetErrorMode(0x0001)  # no "insert a disk" pop-ups for empty readers
    kinds = {2: "removable", 3: "fixed", 4: "network", 6: "ram disk"}
    bitmask = kernel32.GetLogicalDrives()
    for i, letter in enumerate(string.ascii_uppercase):
        if letter < "D" or not bitmask & (1 << i):
            continue
        root = f"{letter}:\\"
        drive_type = kernel32.GetDriveTypeW(ctypes.c_wchar_p(root))
        if drive_type == 5:  # CD/DVD
            continue
        label = ctypes.create_unicode_buffer(261)
        ready = kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root), label, 261, None, None, None, None, 0
        )
        if not ready:  # card reader with no card, etc.
            continue
        yield root, label.value or "No label", kinds.get(drive_type, "other")


def _linux_mounts() -> Iterable[tuple[str, str, str]]:
    """Yield (path, label, kind) for mounts under /media, /mnt, /run/media."""
    seen: set[str] = set()
    for base in (Path("/media"), Path("/run/media"), Path("/mnt")):
        try:
            children = sorted(base.iterdir())
        except OSError:
            continue
        # Mounts live either directly under base or one level down (per user).
        for child in children:
            candidates = [child]
            if not os.path.ismount(child) and child.is_dir():
                try:
                    candidates = sorted(child.iterdir())
                except OSError:
                    continue
            for path in candidates:
                key = str(path)
                if key in seen or not os.path.ismount(path):
                    continue
                seen.add(key)
                kind = "mount" if base == Path("/mnt") else "removable"
                yield key, path.name, kind


def _chromeos_shared() -> Iterable[tuple[str, str, str]]:
    """On a Chromebook, USB drives and folders appear only after you
    right-click them in Files and choose "Share with Linux"."""
    for base in (CHROMEOS_REMOVABLE, BAGUETTE_REMOVABLE):
        try:
            for path in sorted(base.iterdir()):
                if path.is_dir():
                    yield str(path), path.name, "USB drive"
        except OSError:
            pass
    for base in (CHROMEOS_MYFILES, BAGUETTE_MYFILES):
        try:
            for path in sorted(base.iterdir()):
                if path.is_dir():
                    yield str(path), f"My files › {path.name}", "shared folder"
        except OSError:
            pass


def _mac_volumes() -> Iterable[tuple[str, str, str]]:
    try:
        for path in sorted(Path("/Volumes").iterdir()):
            # The startup disk shows up here as a link to "/"; skip it.
            if os.path.realpath(path) == "/" or not os.path.ismount(path):
                continue
            yield str(path), path.name, "volume"
    except OSError:
        pass


def detect_drives() -> list[Drive]:
    try:
        if IS_WINDOWS:
            raw = list(_windows_drives())
        elif IS_MAC:
            raw = list(_mac_volumes())
        elif IS_CHROMEOS:
            raw = list(_chromeos_shared()) + [m for m in _linux_mounts()
                                              if not m[0].startswith(("/mnt/chromeos", "/mnt/shared"))]
        elif IS_LINUX:
            raw = list(_linux_mounts())
        else:
            raw = []
    except Exception:
        raw = []
    drives = []
    for path, label, kind in raw:
        drive = Drive(Path(path), label, kind)
        try:
            usage = shutil.disk_usage(path)
            drive.total, drive.free = usage.total, usage.free
        except OSError:
            pass
        drives.append(drive)
    return drives


def print_drives(drives: list[Drive]) -> None:
    if not drives:
        warn("No drives found. You can still type a folder path.")
        return
    for i, d in enumerate(drives, 1):
        space = f"{human_size(d.free)} free of {human_size(d.total)}" if d.total else ""
        star = _c("32", "  ★ set up") if d.has_config else ""
        print(f"  {i:>2}. {str(d.path):<28} {d.label:<18} {d.kind:<10} {space}{star}")


def is_writable(folder: Path) -> bool:
    probe = folder / f".mds_write_test_{os.getpid()}"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def check_root(raw: str, create: bool = False) -> tuple[Optional[Path], str]:
    """Validate a folder. Returns (path, "") or (None, reason)."""
    root = Path(os.path.expandvars(raw.strip().strip('"').strip("'"))).expanduser()
    if not root.exists():
        if not create:
            return None, f"{root} does not exist."
        try:
            root.mkdir(parents=True)
        except OSError as exc:
            return None, f"Could not create {root}: {exc}"
    if not root.is_dir():
        return None, f"{root} is not a folder."
    if not is_writable(root):
        return None, f"Cannot write to {root}. Is the drive read-only or locked?"
    return root.resolve(), ""


def prepare_root(raw: str, interactive: bool = True) -> Optional[Path]:
    """Terminal version of check_root that offers to create missing folders."""
    root, reason = check_root(raw)
    if root is None and "does not exist" in reason and interactive:
        if ask_yes_no(f"{reason} Create it?", True):
            root, reason = check_root(raw, create=True)
    if root is None:
        err(reason)
    return root


def pick_location() -> Optional[Path]:
    while True:
        header("Choose a drive")
        drives = detect_drives()
        print_drives(drives)
        print("\n  c. Custom folder path   r. Rescan   q. Quit")
        answer = ask("Your choice").lower()
        if answer in ("q", "quit", "exit"):
            return None
        if answer in ("r", ""):
            continue
        if answer == "c":
            raw = ask("Folder path (you can drag a folder here)")
            root = prepare_root(raw) if raw else None
            if root:
                return root
            continue
        if answer.isdigit() and 1 <= int(answer) <= len(drives):
            root = prepare_root(str(drives[int(answer) - 1].path))
            if root:
                return root
            continue
        warn("Pick a number from the list, or c / r / q.")


def auto_root() -> Optional[Path]:
    """For non-interactive runs: the one connected drive that is set up."""
    configured = [d for d in detect_drives() if d.has_config]
    if len(configured) == 1:
        return configured[0].path
    if not configured:
        err("No drive with a SpotiBuild config was found. Use --path.")
    else:
        err("More than one set-up drive is connected. Use --path to pick one.")
    return None


# --------------------------------------------------------------------------
# Config (.music_drive_sync.json on the drive)
# --------------------------------------------------------------------------


@dataclass
class Playlist:
    url: str
    folder: str
    name: str = ""
    added: str = ""
    last_synced: str = ""
    # "" (Spotify), "youtube", "soundcloud", "links" (single songs collected from links)
    # or "custom" (built on the player from songs already on the drive)
    kind: str = ""
    songs: list = field(default_factory=list)  # links: song URLs · custom: paths under the music folder


@dataclass
class DriveConfig:
    root: Path
    music_dir: str = "Music"
    audio_format: str = "mp3"
    output_template: str = DEFAULT_TEMPLATE
    extra_spotdl_args: list[str] = field(default_factory=list)
    playlists: list[Playlist] = field(default_factory=list)
    # Drive settings (shown in Settings → This drive)
    bitrate: str = "auto"            # one of BITRATES
    naming: str = "artist-title"     # key of NAMING, or "custom" (uses output_template)
    simple_names: bool = False       # plain ASCII file names for older players
    removed_songs: str = "keep"      # key of REMOVED_POLICIES
    m3u: bool = True                 # write a .m3u8 playlist file per folder
    playlist_album: bool = False     # tag songs as one album per playlist with its cover
    save_cover: bool = True          # save the playlist cover as folder.jpg / cover.jpg
    lyrics: bool = False             # save synced lyrics (.lrc)
    skip_explicit: bool = False
    device: str = "generic"          # key of DEVICES
    player_order: bool = False       # re-order files so simple players play them in playlist order
    small_art: bool = False          # shrink embedded album art to what small player screens show
    # Automatic syncing: recorded on the drive so any computer knows when it was last synced.
    last_synced: str = ""            # when the last full sync finished (ISO time)
    last_result: str = ""            # "ok" or "problems"
    sync_every: int = DEFAULT_SYNC_EVERY   # minutes between automatic syncs; 0 = off
    is_new: bool = False
    load_warning: str = ""

    BOOL_OPTIONS = ("simple_names", "m3u", "playlist_album", "save_cover", "lyrics", "skip_explicit",
                    "player_order", "small_art")

    @property
    def is_player(self) -> bool:
        return self.device in ("mp3player", "car")

    def apply_device(self, device: str) -> list[str]:
        """Switch to a device and apply its recommended settings; returns what changed."""
        self.device = device if device in DEVICES else "generic"
        changed = []
        for name, value in DEVICES[self.device][1].items():
            if getattr(self, name) != value:
                setattr(self, name, value)
                changed.append(name)
        return changed

    def last_synced_at(self) -> Optional[datetime]:
        return parse_time(self.last_synced)

    def next_sync_at(self) -> Optional[datetime]:
        """When the next automatic sync is due (None when it's switched off)."""
        if self.sync_every <= 0:
            return None
        last = self.last_synced_at()
        return (last + timedelta(minutes=self.sync_every)) if last else datetime.now()

    def sync_due(self, now: Optional[datetime] = None) -> bool:
        due = self.next_sync_at()
        return bool(due and self.playlists and (now or datetime.now()) >= due)

    def unattended_cleanup(self) -> tuple[bool, bool]:
        """(prune, assume_yes) for syncs nobody is watching: only delete
        removed songs when the drive is set to delete them automatically."""
        return (True, True) if self.removed_songs == "delete" else (False, False)

    @property
    def template(self) -> str:
        """File-name template passed to spotDL."""
        return NAMING[self.naming][1] if self.naming in NAMING else self.output_template

    @property
    def path(self) -> Path:
        return self.root / CONFIG_NAME

    @property
    def music_root(self) -> Path:
        return self.root / self.music_dir if self.music_dir else self.root

    def playlist_dir(self, pl: Playlist) -> Path:
        return self.music_root / pl.folder

    @classmethod
    def load(cls, root: Path) -> "DriveConfig":
        cfg = cls(root=root)
        if not cfg.path.is_file():
            cfg.is_new = True
            return cfg
        try:
            data = json.loads(cfg.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("config is not a JSON object")
        except (OSError, ValueError) as exc:
            backup = cfg.path.with_name(CONFIG_NAME + ".broken")
            cfg.load_warning = f"Config could not be read ({exc}). A copy was saved as {backup.name}."
            try:
                shutil.copy2(cfg.path, backup)
            except OSError:
                pass
            cfg.is_new = True
            return cfg
        cfg.music_dir = str(data.get("music_dir", cfg.music_dir))
        fmt = str(data.get("audio_format", cfg.audio_format))
        cfg.audio_format = fmt if fmt in AUDIO_FORMATS else "mp3"
        cfg.output_template = str(data.get("output_template", DEFAULT_TEMPLATE))
        naming = str(data.get("naming", ""))
        if naming not in NAMING:  # older configs: work it out from the template
            naming = next((k for k, (_, t) in NAMING.items() if t == cfg.output_template), "custom")
        cfg.naming = naming
        bitrate = str(data.get("bitrate", "auto"))
        cfg.bitrate = bitrate if bitrate in BITRATES else "auto"
        removed = str(data.get("removed_songs", "keep"))
        cfg.removed_songs = removed if removed in REMOVED_POLICIES else "keep"
        device = str(data.get("device", "generic"))
        cfg.device = device if device in DEVICES else "generic"
        for name in cls.BOOL_OPTIONS:
            if isinstance(data.get(name), bool):
                setattr(cfg, name, data[name])
        cfg.last_synced = str(data.get("last_synced", ""))
        cfg.last_result = str(data.get("last_result", ""))
        try:
            cfg.sync_every = max(0, int(data.get("sync_every", DEFAULT_SYNC_EVERY)))
        except (TypeError, ValueError):
            cfg.sync_every = DEFAULT_SYNC_EVERY
        extra = data.get("extra_spotdl_args", [])
        cfg.extra_spotdl_args = [str(a) for a in extra] if isinstance(extra, list) else []
        known = set(Playlist.__dataclass_fields__) - {"songs"}
        for item in data.get("playlists", []):
            if isinstance(item, dict) and item.get("url") and item.get("folder"):
                pl = Playlist(**{k: str(v) for k, v in item.items() if k in known})
                if isinstance(item.get("songs"), list):
                    pl.songs = [str(x) for x in item["songs"]]
                cfg.playlists.append(pl)
        return cfg

    def save(self) -> None:
        data = {
            "app": APP_NAME,
            "config_version": CONFIG_VERSION,
            "music_dir": self.music_dir,
            "audio_format": self.audio_format,
            "output_template": self.template,
            "naming": self.naming,
            "bitrate": self.bitrate,
            "removed_songs": self.removed_songs,
            "device": self.device,
            "last_synced": self.last_synced,
            "last_result": self.last_result,
            "sync_every": self.sync_every,
            **{name: getattr(self, name) for name in self.BOOL_OPTIONS},
            "extra_spotdl_args": self.extra_spotdl_args,
            "playlists": [asdict(p) for p in self.playlists],
        }
        write_json_atomic(self.path, data)
        self.is_new = False

    def initialize(self, music_dir: str, audio_format: str, device: str = "generic") -> None:
        """First-time setup of a drive."""
        self.music_dir = safe_folder_name(music_dir) if music_dir.strip() else ""
        self.apply_device(device)
        self.audio_format = audio_format if audio_format in AUDIO_FORMATS else "mp3"
        self.music_root.mkdir(parents=True, exist_ok=True)
        self.save()


def write_json_atomic(path: Path, data: object) -> None:
    """Write JSON via a temp file so a yanked drive can't leave half a file."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> Optional[object]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def first_time_setup(cfg: DriveConfig, interactive: bool) -> None:
    if cfg.load_warning:
        warn(cfg.load_warning)
    if not cfg.is_new:
        return
    header("New drive setup")
    info(f"No SpotiBuild config on {cfg.root} yet; creating one.")
    music_dir, fmt = "Music", "mp3"
    if interactive:
        music_dir = ask("Folder on the drive for your playlists (blank = drive root)", "Music")
        fmt = ask(f"Audio format ({'/'.join(AUDIO_FORMATS)})", "mp3").lower()
    cfg.initialize(music_dir, fmt)
    ok(f"Saved {CONFIG_NAME} (music goes in {cfg.music_root})")


# --------------------------------------------------------------------------
# Playlists: URL parsing, names, folders
# --------------------------------------------------------------------------

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}


def safe_folder_name(name: str) -> str:
    """A folder name that works on FAT32/exFAT/NTFS and Linux alike."""
    name = _INVALID_CHARS.sub("_", name)
    name = re.sub(r"\s+", " ", name).strip()[:80].rstrip(". ")
    if not name:
        return "Playlist"
    if name.upper() in _RESERVED:
        name = f"_{name}"
    return name


def parse_playlist_id(text: str) -> Optional[str]:
    match = PLAYLIST_RE.search(text.strip())
    return match.group(1) if match else None


def canonical_url(playlist_id: str) -> str:
    return f"https://open.spotify.com/playlist/{playlist_id}"


def _meta(page: str, prop: str) -> Optional[str]:
    for pattern in (rf'<meta[^>]+property="{prop}"[^>]+content="([^"]*)"',
                    rf'<meta[^>]+content="([^"]*)"[^>]+property="{prop}"'):
        match = re.search(pattern, page)
        if match:
            return html.unescape(match.group(1)).strip()
    return None


def parse_playlist_page(page: str) -> dict:
    """Name and cover image URL from a public Spotify playlist page."""
    title = _meta(page, "og:title")
    if not title:
        match = re.search(r"<title>(.*?)</title>", page, re.S)
        title = html.unescape(match.group(1)).strip() if match else None
    if title:
        title = re.sub(r"\s*\|\s*Spotify\s*$", "", title)
        title = re.sub(r"\s*-\s*playlist by .*$", "", title, flags=re.I) or None
    image = _meta(page, "og:image")
    return {"title": title or None, "image": image if image and image.startswith("https://") else None}


def _http_get(url: str, limit: int = 2_000_000, timeout: int = 15) -> Optional[bytes]:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (SpotiBuild)",
                                                   "Accept-Language": "en"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read(limit)
    except Exception:
        return None


def fetch_playlist_info(playlist_id: str) -> dict:
    """Best-effort name and cover URL for a playlist (no login needed)."""
    data = _http_get(canonical_url(playlist_id), limit=600_000, timeout=10)
    if not data:
        return {"title": None, "image": None}
    return parse_playlist_page(data.decode("utf-8", "replace"))


def fetch_playlist_title(playlist_id: str) -> Optional[str]:
    return fetch_playlist_info(playlist_id)["title"]


def prepare_cover(jpeg: bytes, size: int = 500) -> bytes:
    """Make cover art that small MP3 players can show: square, at most 500 px,
    baseline (non-progressive) JPEG. Without Pillow the original is kept."""
    try:
        import io

        from PIL import Image

        img = Image.open(io.BytesIO(jpeg)).convert("RGB")
        img.thumbnail((size, size))
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=88, progressive=False, optimize=True)
        return out.getvalue()
    except Exception:
        return jpeg


def save_playlist_cover(playlist: "Playlist", folder: Path, max_age_days: int = 7) -> Optional[Path]:
    """Save the playlist cover as folder.jpg + cover.jpg (refreshed weekly)."""
    target = folder / COVER_NAMES[0]
    try:
        if target.is_file() and (datetime.now().timestamp() - target.stat().st_mtime) < max_age_days * 86400:
            return target
    except OSError:
        pass
    pid = parse_playlist_id(playlist.url)
    info = fetch_playlist_info(pid) if pid else {}
    image = _http_get(info["image"]) if info.get("image") else None
    if not image:
        return None
    image = prepare_cover(image)
    try:
        for name in COVER_NAMES:
            (folder / name).write_bytes(image)
    except OSError:
        return None
    return target


def unique_folder(cfg: DriveConfig, wanted: str, ignore: Optional[Playlist] = None) -> str:
    taken = {p.folder.lower() for p in cfg.playlists if p is not ignore}
    name, n = wanted, 2
    while name.lower() in taken:
        name = f"{wanted} ({n})"
        n += 1
    return name


def count_tracks(folder: Path) -> int:
    """Songs in the folder. A song kept in two formats (after the drive's format
    changed) counts once."""
    try:
        return len({f.stem.lower() for f in folder.iterdir() if f.suffix.lower() in AUDIO_EXTS})
    except OSError:
        return 0


def replace_old_formats(folder: Path, fmt: str) -> list[str]:
    """After the drive's format changes (say M4A → MP3 for an MP3 player), remove a song's
    old-format copy once the same song exists in the new format. Songs that haven't been
    re-downloaded yet keep their old copy, so nothing disappears. Returns removed names."""
    want = "." + fmt.lower().lstrip(".")
    groups: dict[str, list[Path]] = {}
    try:
        for f in folder.iterdir():
            if f.is_file() and f.suffix.lower() in AUDIO_EXTS:
                groups.setdefault(f.stem.lower(), []).append(f)
    except OSError:
        return []
    removed = []
    for files in groups.values():
        if len(files) < 2 or not any(f.suffix.lower() == want for f in files):
            continue
        for f in files:
            if f.suffix.lower() != want:
                try:
                    f.unlink()
                    removed.append(f.name)
                except OSError:
                    pass
    return removed


def find_existing(cfg: DriveConfig, playlist_id: str) -> Optional[Playlist]:
    for existing in cfg.playlists:
        if parse_playlist_id(existing.url) == playlist_id:
            return existing
    return None


def create_playlist(cfg: DriveConfig, playlist_id: str, title: Optional[str], folder: str) -> Playlist:
    """Register a playlist, make its folder and save the drive config."""
    chosen = unique_folder(cfg, safe_folder_name(folder))
    playlist = Playlist(url=canonical_url(playlist_id), folder=chosen, name=title or chosen,
                        added=now_stamp())
    cfg.playlists.append(playlist)
    cfg.playlist_dir(playlist).mkdir(parents=True, exist_ok=True)
    cfg.save()
    return playlist


def delete_playlist_folder(cfg: DriveConfig, playlist: Playlist) -> bool:
    """Delete a playlist folder, but only inside this drive's music folder."""
    folder = cfg.playlist_dir(playlist)
    if folder.is_dir() and cfg.music_root.resolve() in folder.resolve().parents:
        shutil.rmtree(folder, ignore_errors=True)
        try:  # its playlist file for MP3 players, if any
            player_playlist_path(cfg, playlist).unlink()
        except OSError:
            pass
        return True
    return False


def rename_folder(cfg: DriveConfig, playlist: Playlist, wanted: str) -> str:
    """Rename a playlist folder; returns the final name. Raises OSError."""
    new_name = unique_folder(cfg, safe_folder_name(wanted), ignore=playlist)
    if new_name != playlist.folder:
        try:  # the MP3-player playlist file is named after the folder; rewritten next sync
            player_playlist_path(cfg, playlist).unlink()
        except OSError:
            pass
        old_dir = cfg.playlist_dir(playlist)
        if old_dir.exists():
            old_dir.rename(cfg.music_root / new_name)  # the .spotdl state moves with it
        playlist.folder = new_name
        cfg.save()
    return new_name


# --------------------------------------------------------------------------
# Syncing (wraps `spotdl sync`)
# --------------------------------------------------------------------------


def state_songs(state: Path) -> list[dict]:
    data = read_json(state)
    songs = data.get("songs") if isinstance(data, dict) else None
    return [s for s in songs if isinstance(s, dict) and s.get("url")] if isinstance(songs, list) else []


def load_pending(folder: Path) -> list[dict]:
    data = read_json(folder / PENDING_NAME)
    return [s for s in data if isinstance(s, dict) and s.get("url")] if isinstance(data, list) else []


def save_pending(folder: Path, songs: list[dict]) -> None:
    path = folder / PENDING_NAME
    if songs:
        write_json_atomic(path, songs)
    elif path.exists():
        path.unlink()


def song_label(song: dict) -> str:
    artists = song.get("artists") or [song.get("artist", "Unknown artist")]
    return f"{', '.join(map(str, artists))} - {song.get('name', 'Unknown title')}"


_PROGRESS_RE = re.compile(r"\b(\d+)/(\d+) complete\b")
_RETRY_RE = re.compile(r"retry will occur after:?\s*(\d+)", re.I)
RATE_LIMIT_GIVE_UP = 15 * 60   # Spotify asks us to wait longer than this: stop instead of hanging
EXIT_RATE_LIMITED = 75


def clock_time(when: datetime) -> str:
    """'8:02 PM', 'tomorrow 8:02 PM' or 'Dec 10, 8:02 PM'."""
    t = when.strftime("%I:%M %p").lstrip("0")
    days = (when.date() - datetime.now().date()).days
    if days == 0:
        return t
    if days == 1:
        return f"tomorrow {t}"
    return f"{when.strftime('%b')} {when.day}, {t}"


def rate_limit_message(settings: Optional["AppSettings"], wait: Optional[int]) -> str:
    """What to tell the user when Spotify rate-limits look-ups."""
    own = bool(settings and settings.has_keys)
    if wait and wait > RATE_LIMIT_GIVE_UP:
        who = "your Spotify keys" if own else "the shared spotDL key"
        when = clock_time(datetime.now() + timedelta(seconds=wait))
        if settings is not None and settings.lookup in ("auto", "public"):
            return (f"Spotify has paused song look-ups on {who} until {when}. Until then SpotiBuild finds "
                    "the songs itself (Spotify's public page + YouTube Music).")
        tip = ("" if own else " Your own free Spotify keys (Settings) also avoid the shared limit.")
        return (f"Spotify has paused song look-ups on {who} until {when}, so playlists with changes can't "
                "sync until then. Set Finding songs to Automatic in Settings › This computer to sync "
                f"without Spotify's API in the meantime.{tip}")
    if own:
        return ("Spotify is slowing down look-ups on your keys (too many in a short time). spotDL waits and "
                "carries on; SpotiBuild will look up fewer songs at once for the next hour.")
    return ("Spotify is rate-limiting the shared spotDL key. Adding your own free Spotify API keys in "
            "Settings avoids this.")
_FOUND_RE = re.compile(r"\bFound (\d+) songs in\b")
_SONG_STATUS_RE = re.compile(r": (Searching|Downloading|Converting|Embedding metadata|Processing|Done)$")


# Download problems in plain words: (pattern, group key, reason, advice). Problems with
# the same key in one sync are shown once with a count instead of a red line per song.
_PROBLEMS = [
    (r"confirm your age|age[- ]restricted|inappropriate for some users", "age",
     "it's age-restricted on YouTube",
     "A YouTube Music cookies file (Settings › This computer) lets these download."),
    (r"not a bot|sign in to confirm", "bot", "YouTube asked to check you're not a bot",
     "Sync again later, or add a YouTube Music cookies file in Settings › This computer."),
    (r"http error 429|too many requests", "429", "YouTube is limiting downloads right now", "Try again in a while."),
    (r"http error 403|403: forbidden", "403", "YouTube refused the download (error 403)",
     "Syncing again usually works."),
    (r"video unavailable|is not available|private video|removed by the uploader|has been terminated", "gone",
     "its YouTube video isn't available any more", ""),
    (r"requested format is not available|no video formats", "format", "YouTube offered no audio for it", ""),
    (r"timed out|connection (?:reset|refused|aborted)|network is unreachable|name resolution|urlopen error", "net",
     "the connection dropped", "Syncing again picks it up."),
    (r"ffmpeg|conversion failed|postprocess", "ffmpeg", "FFmpeg couldn't convert it", ""),
    (r"yt-dlp download error|audioprovidererror|downloaderror|^error: \[youtube\]", "dl",
     "YouTube wouldn't let it download", "Syncing again often works; Deno (Setup & tools) fixes most of these."),
]


def friendly_problem(line: str) -> tuple[str, str, str, str]:
    """(group key, song, reason, advice) for a problem line from spotDL or yt-dlp.
    Lines that aren't recognised come back as ("", "", line, "")."""
    text = ANSI_RE.sub("", line).strip()
    m = re.search(r"no results found for song:\s*(.+)$", text, re.I)
    if m:
        return "notfound", m.group(1).strip(), "it isn't on YouTube Music", ""
    song = ""
    m = re.match(r"YT-DLP download error:\s*(.+?):\s+(?:ERROR|\w*Error)\b", text)
    if m:
        song = m.group(1).strip()
    lower = text.lower()
    for pattern, key, reason, advice in _PROBLEMS:
        if re.search(pattern, lower):
            return key, song, reason, advice
    return "", "", text, ""


def problem_text(reason: str, advice: str, songs: list[str], count: int) -> str:
    """'Skipped “A - B”: reason. Advice' / 'Skipped 3 songs (A, B and 1 more): reason. Advice'."""
    if count <= 1:
        who = f"“{songs[0]}”" if songs else "a song"
    else:
        named = [f"“{x}”" for x in songs[:2]]
        rest = count - len(named)
        who = f"{count} songs" + (f" ({', '.join(named)}{f' and {rest} more' if rest > 0 else ''})" if named else "")
    return f"Skipped {who}: {reason}." + (f" {advice}" if advice else "")


def _lag_note(ui) -> None:
    """Once per sync: what the own finder can't know while Spotify's API is unavailable."""
    if not getattr(ui, "lag_noted", False):
        ui.lag_noted = True
        ui.info("Spotify's public page can be a few hours behind the playlist, so songs added very "
                "recently may not show up yet; they sync once Spotify's look-ups work again "
                "(your own Spotify keys in Settings avoid the wait).")


def classify_spotdl_line(line: str) -> str:
    """Sort a line of spotDL output so each interface can show it nicely."""
    lower = line.lower()
    if "rate/request limit" in lower or "rate limit" in lower:
        return "ratelimit"
    if _PROGRESS_RE.search(line):
        return "progress"
    if _FOUND_RE.search(line):
        return "found"
    if line.startswith('Downloaded "'):
        return "downloaded"
    if line.startswith("Skipping") or "(file already exists)" in line:
        return "skipped"
    if line.startswith("Deleting") or "old songs were deleted" in line:
        return "deleted"
    if _SONG_STATUS_RE.search(line):
        return "song"
    if (re.search(r"\b\w*(Error|Exception)\b", line) or lower.startswith(("error", "traceback"))
            or "download error" in lower or re.search(r"\berror: \[", lower)):
        return "error"
    return "info"


def kill_tree(proc: Optional[subprocess.Popen]) -> None:
    """Stop spotDL and anything it started (yt-dlp, ffmpeg)."""
    if proc is None or proc.poll() is not None:
        return
    try:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, creationflags=NO_WINDOW)
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def build_spotdl_command(tools: Tools, cfg: DriveConfig, playlist: Playlist, folder: Path,
                         delete: bool, settings: Optional[AppSettings] = None,
                         simple: bool = False) -> list[str]:
    if (folder / STATE_NAME).is_file():
        query = [STATE_NAME]                                  # incremental run
    else:
        query = [playlist.url, "--save-file", STATE_NAME]     # first run creates state
    cmd = [*tools.spotdl, "sync", *query,
           "--output", cfg.template,
           "--format", cfg.audio_format]
    if tools.ffmpeg:
        cmd += ["--ffmpeg", tools.ffmpeg]
    if cfg.bitrate != "auto":
        cmd += ["--bitrate", cfg.bitrate]
    if cfg.simple_names:
        cmd += ["--restrict", "ascii"]
    if cfg.m3u and not cfg.is_player:
        cmd += ["--m3u", f"{playlist.folder}.m3u8"]
    elif cfg.m3u or cfg.player_order:
        # MP3 players can't read spotDL's .m3u8 ("no data"): it is only used for the song
        # order, and a playlist file the player understands is written separately.
        cmd += ["--m3u", ORDER_M3U]
    if cfg.is_player and cfg.audio_format in ("flac", "wav"):
        # Basic players handle CD-quality audio; 24-bit / 48 kHz files can stutter or be skipped.
        cmd.append("--ffmpeg-args=-sample_fmt s16 -ar 44100")
    if cfg.playlist_album:
        cmd.append("--playlist-numbering")
    if cfg.lyrics:
        cmd += ["--lyrics", "synced", "musixmatch", "genius", "--generate-lrc", "--sync-remove-lrc"]
    else:
        cmd += ["--lyrics"]  # no lyrics providers: skips a slow web lookup for every song
    if cfg.skip_explicit:
        cmd.append("--skip-explicit")
    if not delete:
        cmd.append("--sync-without-deleting")
    if simple:
        cmd.append("--simple-tui")  # plain text lines instead of live bars
    if settings:
        cmd += settings.spotdl_args()
    cmd += cfg.extra_spotdl_args
    return cmd


def run_spotdl(tools: Tools, cfg: DriveConfig, playlist: Playlist, folder: Path, delete: bool,
               ui: ConsoleUI, settings: Optional[AppSettings] = None) -> int:
    """Run `spotdl sync` inside the playlist folder; return its exit code."""
    cmd = build_spotdl_command(tools, cfg, playlist, folder, delete, settings, simple=ui.capture)
    if not ui.capture:
        try:
            # Inherit the terminal so spotDL's own progress bars show as normal.
            return subprocess.run(cmd, cwd=folder).returncode
        except KeyboardInterrupt:
            warn("Sync interrupted.")
            return 130
        except OSError as exc:
            err(f"Could not start spotDL: {exc}")
            return 127

    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1",
               NO_COLOR="1", TERM="dumb", COLUMNS="400")
    try:
        proc = subprocess.Popen(
            cmd, cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
            env=env, creationflags=NO_WINDOW, start_new_session=not IS_WINDOWS,
        )
    except OSError as exc:
        ui.err(f"Could not start spotDL: {exc}")
        return 127
    ui.set_process(proc)
    warned_rate_limit = False
    try:
        for raw in proc.stdout:  # universal newlines: \r updates arrive as lines too
            line = ANSI_RE.sub("", raw).rstrip()
            if not line.strip():
                continue
            kind = classify_spotdl_line(line)
            if kind == "progress":
                match = _PROGRESS_RE.search(line)
                ui.progress(int(match.group(1)), int(match.group(2)))
            elif kind == "found":
                ui.progress(0, int(_FOUND_RE.search(line).group(1)))
            elif kind == "ratelimit":
                m = _RETRY_RE.search(line)
                wait = int(m.group(1)) if m else None
                if settings is not None and not warned_rate_limit:
                    # ease off for the next hour, or for as long as Spotify says it has paused us
                    # (asking again during a pause only makes it longer)
                    until = datetime.now() + timedelta(seconds=max(3600, wait or 0))
                    old = parse_time(settings.slow_until)
                    if not old or old < until:
                        settings.slow_until = until.strftime("%Y-%m-%dT%H:%M:%S")
                    try:
                        settings.save()
                    except OSError:
                        pass
                if wait and wait > RATE_LIMIT_GIVE_UP:
                    ui.output(line, kind)
                    if not getattr(ui, "spotify_paused", None):  # said once per sync
                        ui.err(rate_limit_message(settings, wait))
                    ui.spotify_paused = datetime.now() + timedelta(seconds=wait)
                    kill_tree(proc)
                    proc.wait()
                    return EXIT_RATE_LIMITED
                if not warned_rate_limit:
                    warned_rate_limit = True
                    ui.warn(rate_limit_message(settings, wait))
            ui.output(line, kind)
        code = proc.wait()
    finally:
        ui.set_process(None)
    if ui.cancelled:
        return 130
    return code


def prune_removed(tools: Tools, cfg: DriveConfig, playlist: Playlist, folder: Path,
                  pending: list[dict], assume_yes: bool, ui: ConsoleUI,
                  settings: Optional[AppSettings] = None) -> bool:
    ui.warn(f"{len(pending)} track(s) were removed from '{playlist.name}' on Spotify.")
    labels = [song_label(s) for s in pending]
    question = f"Delete these {len(pending)} track(s) from the drive? This can't be undone."
    if not assume_yes and not ui.confirm(question, False, details=labels, danger=True):
        ui.info("Nothing deleted. They stay on the drive until you clean up.")
        if not ui.interactive:
            ui.info("Run again with --yes to delete them without asking.")
        return True

    # Put the removed songs back into the state file so spotDL sees them as
    # "no longer in the playlist" and deletes exactly the right files.
    state = folder / STATE_NAME
    data = read_json(state)
    if not isinstance(data, dict) or not isinstance(data.get("songs"), list):
        ui.err("The sync state file is missing or damaged; skipping cleanup.")
        return False
    known = {s.get("url") for s in data["songs"] if isinstance(s, dict)}
    data["songs"] += [s for s in pending if s.get("url") not in known]
    write_json_atomic(state, data)

    ui.info("Removing tracks…")
    if run_spotdl(tools, cfg, playlist, folder, True, ui, settings) != 0:
        ui.err("spotDL reported an error. The removal list is kept; try again later.")
        return False
    save_pending(folder, [])
    ui.ok(f"Cleaned up {len(pending)} track(s).")
    return True


# --------------------------------------------------------------------------
# Quick check: skip spotDL when a playlist hasn't changed
# --------------------------------------------------------------------------

EMBED_LIMIT = 100  # Spotify's embed page lists at most this many songs


def parse_embed_tracks(page: str) -> list[str]:
    """Track IDs, in playlist order, from a Spotify embed page."""
    seen, out = set(), []
    for track_id in re.findall(r"spotify:track:([A-Za-z0-9]{22})", page):
        if track_id not in seen:
            seen.add(track_id)
            out.append(track_id)
    return out


_track_cache: dict[str, tuple[float, Optional[tuple[list[str], list[dict]]]]] = {}


def prefetch_track_ids(playlists: list[Playlist]) -> None:
    """Look up all playlists at once (in parallel) before syncing them one by one."""
    import concurrent.futures

    ids = [pid for pid in (parse_playlist_id(p.url) for p in playlists) if pid]
    if len(ids) < 2:
        return
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(ids))) as pool:
        list(pool.map(lambda i: fetch_embed(i, cached=False), ids))


def parse_embed_tracklist(page: str) -> list[dict]:
    """Songs (id, title, artists, duration in ms) from a Spotify embed page's data."""
    m = re.search(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return []

    def find_list(node):
        if isinstance(node, dict):
            if isinstance(node.get("trackList"), list):
                return node["trackList"]
            for value in node.values():
                found = find_list(value)
                if found is not None:
                    return found
        elif isinstance(node, list):
            for value in node:
                found = find_list(value)
                if found is not None:
                    return found
        return None

    out, seen = [], set()
    for item in find_list(data) or []:
        if not isinstance(item, dict):
            continue
        tm = re.match(r"spotify:track:([A-Za-z0-9]{22})$", str(item.get("uri", "")))
        title = str(item.get("title") or item.get("name") or "").strip()
        if not tm or not title or tm.group(1) in seen:
            continue
        seen.add(tm.group(1))
        artists = [a.strip(" \u00a0") for a in re.split(r",\s*", str(item.get("subtitle") or "")) if a.strip(" \u00a0")]
        duration = item.get("duration")
        out.append({"id": tm.group(1), "title": title, "artists": artists or ["Unknown Artist"],
                    "duration": int(duration) if isinstance(duration, (int, float)) else 0,
                    "explicit": bool(item.get("isExplicit"))})
    return out


def fetch_embed(playlist_id: str, cached: bool = True) -> Optional[tuple[list[str], list[dict]]]:
    """(song IDs, song details) from the playlist's public embed page: one quick
    request, no login and no Spotify API. None when offline or the page changed."""
    hit = _track_cache.get(playlist_id) if cached else None
    if hit and time.monotonic() - hit[0] < 60:
        return hit[1]
    data = _http_get(f"https://open.spotify.com/embed/playlist/{playlist_id}", limit=3_000_000, timeout=10)
    result = None
    if data:
        page = data.decode("utf-8", "replace")
        details = parse_embed_tracklist(page)
        ids = [t["id"] for t in details] or parse_embed_tracks(page)
        result = (ids, details) if ids else None
    _track_cache[playlist_id] = (time.monotonic(), result)
    return result


def fetch_track_ids(playlist_id: str, cached: bool = True) -> Optional[list[str]]:
    """The playlist's song IDs, or None when unknown (offline, page changed, or too
    long for the embed page to list in full)."""
    got = fetch_embed(playlist_id, cached)
    if not got or len(got[0]) >= EMBED_LIMIT:
        return None
    return got[0]


def song_fingerprint(cfg: DriveConfig) -> str:
    """Settings that change which files a sync produces; a change means a full sync."""
    return "|".join([cfg.audio_format, cfg.bitrate, cfg.template, str(cfg.simple_names),
                     str(cfg.lyrics), str(cfg.skip_explicit), str(cfg.playlist_album), str(cfg.m3u),
                     str(cfg.player_order)])


def track_ids_of(songs: list[dict]) -> list[str]:
    out = []
    for song in songs:
        m = re.search(r"track/([A-Za-z0-9]{22})", str(song.get("url", "")))
        if m:
            out.append(m.group(1))
    return out


QUICK_TRUST_HOURS = 6  # Spotify's public page can lag hours behind; only lean on it briefly


def save_quick_state(folder: Path, cfg: DriveConfig, songs: list[dict], complete: bool) -> None:
    """Called after spotDL has listed the playlist through Spotify's API ('verified')."""
    old = read_json(folder / QUICK_NAME)
    state = {"tracks": track_ids_of(songs), "complete": complete,
             "settings": song_fingerprint(cfg), "checked": now_stamp(), "verified": now_stamp()}
    if isinstance(old, dict) and isinstance(old.get("order"), list):
        state["order"] = old["order"]  # song order for MP3 players (see tidy_order_file)
    try:
        write_json_atomic(folder / QUICK_NAME, state)
    except OSError:
        pass


def playlist_unchanged(cfg: DriveConfig, playlist: Playlist, folder: Path) -> Optional[bool]:
    """True when the playlist on Spotify still matches the last complete sync, so
    there is nothing to download. None when that can't be told quickly."""
    state = read_json(folder / QUICK_NAME)
    if not isinstance(state, dict) or not state.get("complete") or state.get("settings") != song_fingerprint(cfg):
        return None
    if not (folder / STATE_NAME).is_file() and not (folder / DIRECT_NAME).is_file():
        return None
    # Spotify's public page can show an old version of a playlist for hours after songs
    # are added, so it can't prove "nothing changed" for long after Spotify's API last did.
    verified = parse_time(str(state.get("verified", "")))
    if not verified or (datetime.now() - verified).total_seconds() > QUICK_TRUST_HOURS * 3600:
        return None
    pid = parse_playlist_id(playlist.url)
    ids = fetch_track_ids(pid) if pid else None
    if ids is None:
        return None
    if ids != state.get("tracks"):
        return False
    return count_tracks(folder) >= len(ids)  # songs deleted by hand? then sync properly


# --------------------------------------------------------------------------
# SpotiBuild's own finder: songs from Spotify's public page, audio from YouTube
# Music; no Spotify API, so no keys and no Spotify rate limits.
# --------------------------------------------------------------------------

ENV_DIRECT = "MUSICDRIVESYNC_DIRECT"   # tests: a command (JSON list) to run instead of the helper
DIRECT_NAME = ".mds_direct.json"       # per-playlist: songs fetched by the own finder
_tool_python_cache: dict[str, Optional[str]] = {}


def tool_python(tools: Tools) -> Optional[str]:
    """The Python that spotDL is installed in (it has yt-dlp, ytmusicapi and mutagen)."""
    key = " ".join(tools.spotdl)
    if key in _tool_python_cache:
        return _tool_python_cache[key]
    candidates: list[str] = []
    cmd = tools.spotdl
    if len(cmd) >= 3 and cmd[1] == "-m":
        candidates.append(cmd[0])
    exe = shutil.which(cmd[0]) or cmd[0]
    if IS_WINDOWS:
        here = Path(exe).resolve().parent
        candidates += [str(here / "python.exe"), str(here.parent / "python.exe")]
    else:
        try:
            first = Path(exe).read_bytes()[:300].split(b"\n")[0].decode("utf-8", "replace")
            if first.startswith("#!"):
                parts = first[2:].strip().split()
                if parts and parts[0].endswith("/env") and len(parts) > 1:
                    found = shutil.which(parts[1])
                    if found:
                        candidates.append(found)
                elif parts:
                    candidates.append(parts[0])
        except OSError:
            pass
    candidates += [c[0] for c in [find_python() or []] if c]
    result = None
    for py in candidates:
        if not py or not (Path(py).is_file() or shutil.which(py)):
            continue
        try:
            ok = subprocess.run([py, "-c", "import yt_dlp, ytmusicapi, mutagen"], capture_output=True,
                                timeout=60, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        if ok:
            result = py
            break
    _tool_python_cache[key] = result
    return result


def direct_file_name(cfg: DriveConfig, song: dict, position: int, total: int) -> str:
    """The same file name spotDL would give the song, so both ways share files."""
    artists = ", ".join(song["artists"])
    values = {"{artists}": artists, "{artist}": song["artists"][0], "{title}": song["title"],
              "{album}": "", "{album-artist}": song["artists"][0], "{output-ext}": cfg.audio_format,
              "{list-position}": str(position).zfill(len(str(total))), "{list-length}": str(total),
              "{track-number}": str(position).zfill(2), "{year}": "", "{date}": "", "{genre}": ""}
    name = cfg.template
    for key, value in values.items():
        if key != "{output-ext}":
            value = "".join(ch for ch in value if ch not in '/?\\*|<>')
            value = re.sub(r"\s{2,}", " ", value).replace('"', "'").replace(":", "-")
        name = name.replace(key, value)
    name = re.sub(r"\{[a-z-]+\}", "", name).strip()
    if cfg.simple_names:  # like spotDL --restrict ascii
        import unicodedata

        name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return Path(name).name or f"Track {position}.{cfg.audio_format}"


def finder_job(tools: Tools, cfg: DriveConfig, playlist: Playlist, folder: Path,
               settings: Optional[AppSettings], tracks: list[dict]) -> dict:
    """The download job for SpotiBuild's helper (see musicdrivesync_direct)."""
    cookie = settings.cookie_file.strip() if settings and settings.cookie_file.strip() else ""
    return {"folder": str(folder), "format": cfg.audio_format, "bitrate": cfg.bitrate,
            "ffmpeg": tools.ffmpeg, "deno": find_deno(), "threads": settings.threads if settings else 4,
            "cookie_file": cookie if cookie and Path(cookie).is_file() else None,
            "album": playlist.name if cfg.playlist_album else None, "tracks": tracks}


def finder_command(tools: Tools, workdir: Path) -> Optional[list[str]]:
    """How to start the helper: tests set ENV_DIRECT; otherwise spotDL's own Python."""
    override = os.environ.get(ENV_DIRECT, "").strip()
    if override:
        return json.loads(override)
    py = tool_python(tools)
    if not py:
        return None
    from musicdrivesync_direct import HELPER_SOURCE

    helper = workdir / "spotibuild_finder.py"
    helper.write_text(HELPER_SOURCE, encoding="utf-8")
    return [py, "-u", str(helper)]


def run_finder(tools: Tools, folder: Path, ui: ConsoleUI, job: dict) -> int:
    helper_dir = Path(tempfile.mkdtemp(prefix="spotibuild-"))
    try:
        cmd = finder_command(tools, helper_dir)
        if not cmd:
            ui.err("SpotiBuild's downloader needs the Python that spotDL is installed in; it wasn't found.")
            return 127
        return run_capture(cmd, folder, ui, json.dumps(job))
    finally:
        shutil.rmtree(helper_dir, ignore_errors=True)


def direct_sync(tools: Tools, cfg: DriveConfig, playlist: Playlist, folder: Path, ui: ConsoleUI,
                settings: Optional[AppSettings]) -> Optional[bool]:
    """Sync a playlist without the Spotify API. Returns None when it can't be used here
    (offline, page changed, spotDL's Python missing), so the caller can fall back."""
    pid = parse_playlist_id(playlist.url)
    got = fetch_embed(pid) if pid else None
    if not got or not got[1]:
        ui.warn("Couldn't read the song list from Spotify's public page.")
        return None
    songs = got[1]
    partial = len(songs) >= EMBED_LIMIT
    if cfg.skip_explicit:
        songs = [s for s in songs if not s.get("explicit")]
    override = os.environ.get(ENV_DIRECT, "").strip()
    py = None if override else tool_python(tools)
    if not override and not py:
        ui.warn("SpotiBuild's own finder needs the Python that spotDL is installed in; it wasn't found.")
        return None

    total = len(songs)
    for i, song in enumerate(songs, 1):
        song["position"] = i
        song["file"] = direct_file_name(cfg, song, i, total)
    try:
        present = {p.name.lower() for p in folder.iterdir() if p.is_file()}
    except OSError:
        present = set()
    missing = [s for s in songs if s["file"].lower() not in present]
    ui.info(f"Found {total} songs on Spotify's public page (no Spotify API needed); "
            f"{len(missing)} to download.")
    _lag_note(ui)
    if partial:
        ui.warn(f"Spotify's public page lists only the first {EMBED_LIMIT} songs of a playlist; the rest sync "
                "when Spotify's API is available again.")

    code = 0
    if missing:
        job = finder_job(tools, cfg, playlist, folder, settings, missing)
        code = run_finder(tools, folder, ui, job)

    # Remember what is on the drive, and the playlist order for MP3 players
    try:
        present = {p.name.lower() for p in folder.iterdir() if p.is_file()}
    except OSError:
        present = set()
    have = [s for s in songs if s["file"].lower() in present]
    old = read_json(folder / DIRECT_NAME)
    gone = [t for t in (old.get("tracks", []) if isinstance(old, dict) else [])
            if t.get("id") not in {s["id"] for s in songs}]
    try:
        write_json_atomic(folder / DIRECT_NAME, {"tracks": [{k: s[k] for k in ("id", "title", "artists", "file")}
                                                            for s in songs], "checked": now_stamp()})
    except OSError:
        pass
    if gone:
        ui.info(f"{len(gone)} song(s) left the playlist on Spotify; they stay on the drive.")
    state = read_json(folder / QUICK_NAME)
    state = state if isinstance(state, dict) else {}
    state.update({"tracks": [s["id"] for s in songs], "complete": len(have) == total and not partial,
                  "settings": song_fingerprint(cfg), "checked": now_stamp(),
                  "order": [s["file"] for s in songs]})
    try:
        write_json_atomic(folder / QUICK_NAME, state)
    except OSError:
        pass
    new_files = len([s for s in missing if s["file"].lower() in present])
    ui.ok(f"{total} songs in playlist, {new_files} new file(s) on the drive (SpotiBuild's own finder).")
    if ui.cancelled:
        return False
    return code == 0 and len(have) == total


def run_capture(cmd: list[str], folder: Path, ui: ConsoleUI, stdin_text: Optional[str] = None) -> int:
    """Run a helper that prints spotDL-style lines and show them like spotDL's."""
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    try:
        proc = subprocess.Popen(cmd, cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace", env=env,
                                creationflags=NO_WINDOW, start_new_session=not IS_WINDOWS)
    except OSError as exc:
        ui.err(f"Could not start SpotiBuild's finder: {exc}")
        return 127
    ui.set_process(proc)
    try:
        if stdin_text is not None:
            try:
                proc.stdin.write(stdin_text)
                proc.stdin.close()
            except OSError:
                pass
        for raw in proc.stdout:
            line = ANSI_RE.sub("", raw).rstrip()
            if not line.strip():
                continue
            kind = classify_spotdl_line(line)
            if kind == "progress":
                match = _PROGRESS_RE.search(line)
                ui.progress(int(match.group(1)), int(match.group(2)))
            ui.output(line, kind)
        code = proc.wait()
    finally:
        ui.set_process(None)
    return 130 if ui.cancelled else code


def use_own_finder(settings: Optional[AppSettings]) -> bool:
    """Should this sync find songs without Spotify's API?"""
    if not settings:
        return False
    if settings.lookup == "public":
        return True
    if settings.lookup == "auto":
        until = parse_time(settings.slow_until)
        return bool(until and datetime.now() < until)  # Spotify limited us recently
    return False


def finish_direct(cfg: DriveConfig, playlist: Playlist, folder: Path, ui: ConsoleUI, result: bool) -> bool:
    playlist.last_synced = now_stamp()
    cfg.save()
    if cfg.save_cover and not ui.cancelled and save_playlist_cover(playlist, folder):
        ui.info("Playlist cover saved as folder.jpg.")
    if not ui.cancelled:
        prepare_for_player(cfg, playlist, folder, ui)
    return result


def sync_playlist(tools: Tools, cfg: DriveConfig, playlist: Playlist, prune: Optional[bool],
                  assume_yes: bool, ui: ConsoleUI = _console,
                  settings: Optional[AppSettings] = None, full: bool = False, quick: bool = True) -> bool:
    """quick=False: always ask Spotify for the playlist (a sync someone started by hand)."""
    if playlist.kind == "custom":  # built on the player: just its playlist file
        import musicdrivesync_sources as sources

        return sources.sync_custom(cfg, playlist, ui)
    if playlist.kind in ("youtube", "soundcloud", "links"):
        import musicdrivesync_sources as sources

        result = sources.media_sync(tools, cfg, playlist, ui, settings)
    else:
        result = _sync_playlist(tools, cfg, playlist, prune, assume_yes, ui, settings, full or not quick)
    if not result:
        # Didn't finish (stopped, Spotify paused, download errors): the songs that did make it
        # onto the drive still get the player's playlist file, so they show up on the player.
        try:
            folder = cfg.playlist_dir(playlist)
            songs = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS]
        except OSError:
            songs = []
        if songs:
            prepare_for_player(cfg, playlist, folder, ui, quick=ui.cancelled)
            if cfg.is_player and cfg.m3u and player_playlist_path(cfg, playlist).is_file():
                ui.info(f"The player's playlist file lists the {len(songs)} song{'s' if len(songs) != 1 else ''} "
                        "already on the drive; the rest are added next sync.")
    return result


def _sync_playlist(tools: Tools, cfg: DriveConfig, playlist: Playlist, prune: Optional[bool],
                   assume_yes: bool, ui: ConsoleUI, settings: Optional[AppSettings], full: bool) -> bool:
    folder = cfg.playlist_dir(playlist)
    folder.mkdir(parents=True, exist_ok=True)
    ui.header(f"Syncing: {playlist.name}")
    ui.info(f"Folder: {folder}")

    state = folder / STATE_NAME
    first_run = not state.is_file() and not (folder / DIRECT_NAME).is_file()
    before_files = count_tracks(folder)
    old_songs = state_songs(state)

    if prune is None:
        prune = cfg.removed_songs in ("ask", "delete")
    if not first_run and not (prune and load_pending(folder)) and not full:
        started = time.monotonic()
        if playlist_unchanged(cfg, playlist, folder):
            playlist.last_synced = now_stamp()
            cfg.save()
            ui.ok(f"No changes on Spotify ({len(old_songs)} songs, checked in "
                  f"{time.monotonic() - started:.1f} s).")
            if not ui.cancelled:
                prepare_for_player(cfg, playlist, folder, ui)
            return True

    paused = getattr(ui, "spotify_paused", None)
    if paused and not use_own_finder(settings):
        # Spotify's API is paused and this computer is set to use only that: don't ask again
        ui.warn(f"Not synced: Spotify's look-ups are paused until {clock_time(paused)}.")
        return False

    if use_own_finder(settings):
        if settings and settings.lookup == "auto":
            ui.info("Spotify limited look-ups recently, so SpotiBuild finds the songs itself this time.")
        result = direct_sync(tools, cfg, playlist, folder, ui, settings)
        if result is not None:
            return finish_direct(cfg, playlist, folder, ui, result)
        if settings and settings.lookup == "public":
            return False

    ui.info("First sync for this playlist; this can take a while." if first_run else "Checking for changes…")
    code = run_spotdl(tools, cfg, playlist, folder, False, ui, settings)  # never deletes
    if code == EXIT_RATE_LIMITED and settings and settings.lookup == "auto" and not ui.cancelled:
        ui.info("Switching to SpotiBuild's own finder (Spotify's public page + YouTube Music)…")
        result = direct_sync(tools, cfg, playlist, folder, ui, settings)
        if result is not None:
            return finish_direct(cfg, playlist, folder, ui, result)
        ui.err(f"Not synced: '{playlist.name}' (Spotify is paused and SpotiBuild's own finder couldn't run).")
        return False
    if code != 0:
        if not ui.cancelled and code != EXIT_RATE_LIMITED:  # a pause was already explained
            ui.err(f"spotDL stopped with an error (code {code}) for '{playlist.name}'.")
        return False

    # Work out which songs left the playlist and remember them (files are kept).
    new_songs = state_songs(state)
    new_urls = {s["url"] for s in new_songs}
    pending = {s["url"]: s for s in load_pending(folder) if s["url"] not in new_urls}
    for song in old_songs:
        if song["url"] not in new_urls:
            pending[song["url"]] = song
    pending_list = list(pending.values())
    save_pending(folder, pending_list)

    playlist.last_synced = now_stamp()
    cfg.save()
    added = count_tracks(folder) - before_files
    ui.ok(f"{len(new_songs)} tracks in playlist, {max(added, 0)} new file(s) on the drive.")
    # Every song has a file? Then next time an unchanged playlist can be skipped quickly.
    complete = count_tracks(folder) >= len(new_songs) + len(pending_list)
    save_quick_state(folder, cfg, new_songs, complete)

    if cfg.save_cover and not ui.cancelled:
        if save_playlist_cover(playlist, folder):
            ui.info("Playlist cover saved as folder.jpg.")

    if prune and cfg.removed_songs == "delete":
        assume_yes = True
    result = True
    if pending_list:
        if prune:
            result = prune_removed(tools, cfg, playlist, folder, pending_list, assume_yes, ui, settings)
        else:
            ui.info(f"{len(pending_list)} track(s) removed on Spotify are still on the drive (kept).")
    if not ui.cancelled:
        prepare_for_player(cfg, playlist, folder, ui)
    return result


# --------------------------------------------------------------------------
# MP3 players (AGPTEK and similar): play order, album art, junk files
# --------------------------------------------------------------------------


def read_m3u_names(m3u: Path) -> Optional[list[str]]:
    try:
        lines = m3u.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return None
    return [Path(line.strip().replace("\\", "/")).name for line in lines
            if line.strip() and not line.startswith("#")]


def playlist_order(folder: Path, playlist: Playlist) -> list[str]:
    """File names in playlist order: from the playlist file spotDL writes, or the copy
    of that order kept after the file was tidied away."""
    for m3u in (folder / ORDER_M3U, folder / f"{playlist.folder}.m3u8"):
        names = read_m3u_names(m3u)
        if names is not None:
            return names
    state = read_json(folder / QUICK_NAME)
    order = state.get("order") if isinstance(state, dict) else None
    return [str(n) for n in order] if isinstance(order, list) else []


def player_playlist_path(cfg: DriveConfig, playlist: Playlist) -> Path:
    return cfg.root / f"{playlist.folder}.m3u"


def write_player_playlist(cfg: DriveConfig, playlist: Playlist, folder: Path, order: list[str]) -> bool:
    """A playlist file basic MP3 players (AGPTEK and others) can open.

    Their firmware wants Windows conventions: the file at the top of the drive,
    paths from the top of the drive with backslashes, CRLF line endings and
    no Unicode marker unless a name needs one. Returns True if the file changed."""
    try:
        rel = folder.resolve().relative_to(cfg.root.resolve())
    except (OSError, ValueError):
        return False
    songs = [n for n in order if Path(n).suffix.lower() in AUDIO_EXTS and (folder / n).is_file()]
    if not songs:
        return False
    prefix = "\\".join(rel.parts)
    lines = [(prefix + "\\" + n) if prefix else n for n in songs]
    text = "\r\n".join(lines) + "\r\n"
    try:
        data = text.encode("cp1252")
    except UnicodeEncodeError:
        data = text.encode("utf-8-sig")  # names beyond Western letters: mark it as UTF-8
    target = player_playlist_path(cfg, playlist)
    try:
        if target.is_file() and target.read_bytes() == data:
            return False
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
        return True
    except OSError:
        return False


def tidy_order_file(folder: Path, playlist: Playlist) -> None:
    """Keep spotDL's song order in our state file and remove its .m3u8 from the player
    (the player lists it as a playlist that shows "no data")."""
    stored = False
    for m3u in (folder / ORDER_M3U, folder / f"{playlist.folder}.m3u8"):  # newest first
        names = read_m3u_names(m3u)
        if names is None:
            continue
        state = read_json(folder / QUICK_NAME)
        state = state if isinstance(state, dict) else {}
        if names and not stored:  # an older .m3u8 never overrides the fresh order
            stored = True
            state["order"] = names
            try:
                write_json_atomic(folder / QUICK_NAME, state)
            except OSError:
                pass
        try:
            m3u.unlink()
        except OSError:
            pass


def desired_order(folder: Path, playlist: Playlist, fmt: str = "") -> list[str]:
    """Every file in the folder in the order a player should find it: songs in playlist
    order (each followed by its lyrics), songs no longer in the playlist, then the rest."""
    try:
        files = [p.name for p in folder.iterdir() if p.is_file()]
    except OSError:
        return []
    present, seen, out = set(files), set(), []
    songs_seen: set[str] = set()
    # the file for each song (by name without extension), preferring the drive's format
    by_stem: dict[str, str] = {}
    for f in sorted(files, key=lambda n: (Path(n).suffix.lower() != "." + (fmt or "").lower(), n.lower())):
        if Path(f).suffix.lower() in AUDIO_EXTS:
            by_stem.setdefault(Path(f).stem.lower(), f)

    def add(name: str) -> None:
        if name in present and name not in seen:
            seen.add(name)
            out.append(name)

    audio = [f for f in files if Path(f).suffix.lower() in AUDIO_EXTS]
    for name in playlist_order(folder, playlist) + sorted(audio, key=str.lower):
        stem = Path(name).stem.lower()
        if Path(name).suffix.lower() not in AUDIO_EXTS or stem in songs_seen or stem not in by_stem:
            continue  # spotDL's order may name an older format: use the copy that's there
        songs_seen.add(stem)
        add(by_stem[stem])
        add(str(Path(by_stem[stem]).with_suffix(".lrc")))
    for name in sorted(files, key=str.lower):
        if Path(name).suffix.lower() in AUDIO_EXTS and Path(name).stem.lower() in songs_seen:
            if name not in seen:  # an older-format twin: keep it out of the player's list
                continue
        add(name)
    return out


def sort_folder_for_player(folder: Path, order: list[str]) -> bool:
    """Make the folder's directory order match `order`.

    MP3 players such as AGPTEK, and most car stereos, play a folder in the order its
    files were copied (the FAT directory order), not by name. Moving every file out
    and back in the wanted order rewrites that order. The files never leave the drive
    (they are only renamed), and an interrupted run is undone by recover_sorting().
    Returns True when the folder was re-ordered.
    """
    try:
        current = [n for n in os.listdir(folder) if (folder / n).is_file()]
    except OSError:
        return False
    def songs(names):  # only the songs' order matters to a player
        return [n for n in names if Path(n).suffix.lower() in AUDIO_EXTS]

    if songs(current) == songs(order) or len(songs(order)) < 2:
        return False
    tmp = folder.parent / (SORT_TMP_PREFIX + folder.name)
    tmp.mkdir(exist_ok=True)
    try:
        for name in current:
            os.replace(folder / name, tmp / name)
        for name in order:
            if (tmp / name).exists():
                os.replace(tmp / name, folder / name)
    finally:
        for left in list(tmp.iterdir()):  # anything not in `order`, or after an error
            os.replace(left, folder / left.name)
        tmp.rmdir()
    return True


def recover_sorting(music_root: Path) -> int:
    """Put back files left in a sorting folder by an interrupted re-order."""
    moved = 0
    try:
        tmps = [p for p in music_root.iterdir() if p.is_dir() and p.name.startswith(SORT_TMP_PREFIX)]
    except OSError:
        return 0
    for tmp in tmps:
        target = music_root / tmp.name[len(SORT_TMP_PREFIX):]
        target.mkdir(exist_ok=True)
        for item in tmp.iterdir():
            if not (target / item.name).exists():
                os.replace(item, target / item.name)
                moved += 1
        try:
            tmp.rmdir()
        except OSError:
            pass
    return moved


def remove_junk(folder: Path) -> int:
    """Delete macOS "._name.mp3" / .DS_Store helper files: basic players list them as
    songs that won't play."""
    removed = 0
    try:
        for p in folder.iterdir():
            if p.is_file() and (p.name.startswith("._") or p.name == ".DS_Store"):
                p.unlink()
                removed += 1
    except OSError:
        pass
    return removed


def shrink_cover(data: bytes, size: int = 300) -> Optional[bytes]:
    """A small baseline JPEG for players that can't show large or progressive art.
    None when the picture is already fine (or Pillow is missing)."""
    try:
        import io

        from PIL import Image
    except ImportError:
        return None
    try:
        img = Image.open(io.BytesIO(data))
        if img.format == "JPEG" and max(img.size) <= size and not img.info.get("progressive") \
                and not img.info.get("progression"):
            return None
        img = img.convert("RGB")
        img.thumbnail((size, size), Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, "JPEG", quality=88, optimize=True, progressive=False)
        return out.getvalue()
    except Exception:
        return None


def make_art_player_friendly(path: Path) -> bool:
    """Shrink the album art inside one MP3 or FLAC file. True if the file changed."""
    try:
        if path.suffix.lower() == ".mp3":
            from mutagen.id3 import APIC, ID3, ID3NoHeaderError

            try:
                tags = ID3(path)
            except ID3NoHeaderError:
                return False
            changed = False
            for key in [k for k in tags.keys() if k.startswith("APIC")]:
                frame = tags[key]
                small = shrink_cover(frame.data)
                if small:
                    tags.delall(key)
                    tags.add(APIC(encoding=frame.encoding, mime="image/jpeg", type=frame.type,
                                  desc=frame.desc, data=small))
                    changed = True
            if changed:
                tags.save(path, v2_version=3)  # ID3v2.3: what basic players read
            return changed
        if path.suffix.lower() == ".flac":
            from mutagen.flac import FLAC, Picture

            audio = FLAC(path)
            pictures, changed = list(audio.pictures), False
            for i, pic in enumerate(pictures):
                small = shrink_cover(pic.data)
                if small:
                    new = Picture()
                    new.type, new.mime, new.desc, new.data = pic.type, "image/jpeg", pic.desc, small
                    new.width = new.height = 300
                    new.depth = 24
                    pictures[i], changed = new, True
            if changed:
                audio.clear_pictures()
                for pic in pictures:
                    audio.add_picture(pic)
                audio.save()
            return changed
    except ImportError:
        raise
    except Exception:
        return False
    return False


def shrink_folder_art(folder: Path, ui: ConsoleUI) -> int:
    """Shrink album art in files not handled before (remembered in .player_ready.json)."""
    try:
        import mutagen  # noqa: F401  (only checking it's installed)
    except ImportError:
        ui.warn("Player-sized album art needs the 'mutagen' package (pip install mutagen).")
        return 0
    record_path = folder / READY_NAME
    record = read_json(record_path)
    record = record if isinstance(record, dict) else {}
    changed, seen = 0, {}
    for p in sorted(folder.iterdir()):
        if p.suffix.lower() not in (".mp3", ".flac") or not p.is_file():
            continue
        try:
            stamp = p.stat().st_size
        except OSError:
            continue
        if record.get(p.name) == stamp:
            seen[p.name] = stamp
            continue
        if make_art_player_friendly(p):
            changed += 1
        try:
            seen[p.name] = p.stat().st_size
        except OSError:
            pass
    if seen != record:
        try:
            write_json_atomic(record_path, seen)
        except OSError:
            pass
    return changed


def prepare_for_player(cfg: DriveConfig, playlist: Playlist, folder: Path, ui: ConsoleUI,
                       quick: bool = False) -> None:
    """After a sync: tidy the folder for MP3 players / car stereos. quick=True (a sync that
    was stopped) only writes the playlist file and skips the slower art and re-order steps."""
    try:
        old = replace_old_formats(folder, cfg.audio_format)
        if old:
            ui.info(f"Replaced {len(old)} song(s) left in an older format with their "
                    f"{cfg.audio_format.upper()} copies.")
        if cfg.is_player or cfg.player_order:
            junk = remove_junk(folder)
            if junk:
                ui.info(f"Removed {junk} hidden macOS file(s) players would list as songs.")
        if cfg.small_art and not quick:
            shrunk = shrink_folder_art(folder, ui)
            if shrunk:
                ui.info(f"Album art made player-sized in {shrunk} song(s).")
        if cfg.is_player:
            tidy_order_file(folder, playlist)
        order = desired_order(folder, playlist, cfg.audio_format)
        if cfg.is_player:
            if cfg.m3u and write_player_playlist(cfg, playlist, folder, order):
                ui.info(f"Playlist file for the player's Playlists menu: {player_playlist_path(cfg, playlist).name}")
        if cfg.player_order and not quick:
            if sort_folder_for_player(folder, order):
                ui.info("Songs re-ordered so the player plays them in playlist order.")
    except OSError as exc:
        ui.warn(f"Couldn't finish preparing the folder for your player: {exc}")


# --------------------------------------------------------------------------
# Drive details: file system, ejecting
# --------------------------------------------------------------------------


def filesystem_type(path: Path) -> str:
    """'FAT32', 'exFAT', 'NTFS', 'APFS'… for the drive holding `path` ('' if unknown)."""
    try:
        if IS_WINDOWS:
            import ctypes

            root = os.path.splitdrive(str(Path(path).resolve()))[0] + "\\"
            name = ctypes.create_unicode_buffer(64)
            if ctypes.windll.kernel32.GetVolumeInformationW(root, None, 0, None, None, None, name, 64):
                return name.value
            return ""
        path = Path(path).resolve()
        if IS_LINUX:
            best, fstype = "", ""
            with open("/proc/self/mounts", encoding="utf-8", errors="replace") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) < 3:
                        continue
                    mnt = parts[1].replace("\\040", " ")
                    if (str(path) == mnt or str(path).startswith(mnt.rstrip("/") + "/")) and len(mnt) >= len(best):
                        best, fstype = mnt, parts[2]
            return {"vfat": "FAT32", "msdos": "FAT", "exfat": "exFAT", "ntfs": "NTFS", "ntfs3": "NTFS",
                    "fuseblk": "NTFS/exFAT", "ext4": "ext4", "btrfs": "Btrfs", "xfs": "XFS",
                    "9p": "", "virtiofs": "", "fuse.sshfs": ""}.get(fstype, fstype)
        if IS_MAC:
            out = subprocess.run(["mount"], capture_output=True, text=True, timeout=5).stdout
            best, fstype = "", ""
            for line in out.splitlines():
                m = re.match(r"^.+? on (.+?) \(([^,)]+)", line)
                if m and (str(path) == m.group(1) or str(path).startswith(m.group(1).rstrip("/") + "/")) \
                        and len(m.group(1)) >= len(best):
                    best, fstype = m.group(1), m.group(2)
            return {"msdos": "FAT32", "exfat": "exFAT", "ntfs": "NTFS", "apfs": "APFS", "hfs": "Mac OS"}.get(
                fstype, fstype)
    except Exception:
        return ""
    return ""


def is_drive_root(path: Path) -> bool:
    """True for the top of a drive (E:\\, /media/me/PLAYER), where a player's own format matters."""
    try:
        p = Path(path).resolve()
        if IS_WINDOWS:
            return str(p) == p.anchor
        return os.path.ismount(p) and str(p) != "/"
    except OSError:
        return False


def filesystem_advice(fs: str, cfg: Optional[DriveConfig] = None) -> str:
    """A warning when an MP3 player probably can't read this drive's format."""
    if not fs or not (cfg and cfg.is_player) or not is_drive_root(cfg.root):
        return ""  # folders on the computer's own disk are fine whatever their format
    if fs.upper().startswith("NTFS") or fs in ("APFS", "Mac OS", "ext4", "Btrfs", "XFS"):
        return (f"This drive uses {fs}. MP3 players like AGPTEK need FAT32: back up the music, "
                "then format the player from its own Settings menu.")
    if fs == "exFAT":
        return "This drive uses exFAT. Many MP3 players (and AGPTEK memory cards) need FAT32."
    return ""


def eject_drive(root: Path) -> tuple[bool, str]:
    """Safely eject a USB drive / MP3 player. Returns (ok, message)."""
    root = Path(root)
    try:
        if IS_CHROMEOS:
            return False, "On a Chromebook, eject the drive from the Files app."
        if IS_WINDOWS:
            letter = os.path.splitdrive(str(root.resolve()))[0]
            if not letter:
                return False, "Only whole drives (like E:) can be ejected."
            script = ("$s = New-Object -ComObject Shell.Application; "
                      f"$d = $s.Namespace(17).ParseName('{letter}'); "
                      "if ($d) { $d.InvokeVerb('Eject') } else { exit 2 }")
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, timeout=30, creationflags=NO_WINDOW)
            for _ in range(20):
                if not Path(letter + "\\").exists():
                    return True, f"{letter} can be unplugged."
                time.sleep(0.5)
            return False, f"{letter} is still in use. Close anything using it and try again."
        os.sync()
        mount = root.resolve()
        if IS_MAC:
            r = subprocess.run(["diskutil", "eject", str(mount)], capture_output=True, text=True, timeout=60)
            return (r.returncode == 0,
                    "Safe to unplug." if r.returncode == 0 else (r.stderr or r.stdout).strip() or "Couldn't eject.")
        # Linux: find the mount point and its device
        best, device = "", ""
        with open("/proc/self/mounts", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split()
                mnt = parts[1].replace("\\040", " ") if len(parts) > 1 else ""
                if mnt and (str(mount) == mnt or str(mount).startswith(mnt.rstrip("/") + "/")) and len(mnt) > len(best):
                    best, device = mnt, parts[0]
        if not best or best == "/":
            return False, "This folder isn't on a removable drive."
        attempts = []
        if shutil.which("udisksctl") and device.startswith("/dev/"):
            attempts.append(["udisksctl", "unmount", "-b", device])
        if shutil.which("gio"):
            attempts.append(["gio", "mount", "-u", best])
        attempts.append(["umount", best])
        last = ""
        for cmd in attempts:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if r.returncode == 0:
                if shutil.which("udisksctl") and device.startswith("/dev/"):
                    disk = re.sub(r"p?\d+$", "", device) if re.search(r"\d$", device) else device
                    subprocess.run(["udisksctl", "power-off", "-b", disk], capture_output=True, timeout=30)
                return True, "Safe to unplug."
            last = (r.stderr or r.stdout).strip()
        return False, last or "Couldn't eject the drive."
    except Exception as exc:
        return False, f"Couldn't eject: {exc}"


def sync_many(tools: Tools, cfg: DriveConfig, playlists: list[Playlist], prune: Optional[bool],
              assume_yes: bool, ui: ConsoleUI = _console,
              settings: Optional[AppSettings] = None, full: bool = False, quick: bool = True) -> bool:
    """full=True checks every song with spotDL even when a playlist looks unchanged.
    quick=False (a sync started by hand) always asks Spotify for each playlist; automatic
    syncs may skip a playlist that Spotify's API confirmed unchanged in the last few hours."""
    if not playlists:
        ui.info("No playlists to sync. Add one first.")
        return True
    paused = getattr(ui, "spotify_paused", None)
    if paused and paused <= datetime.now():  # a pause from an earlier sync is over
        ui.spotify_paused = None
    if recover_sorting(cfg.music_root):
        ui.warn("Put back files from an interrupted re-order.")
    try:
        free = shutil.disk_usage(cfg.root).free
        if free < 300 * 2**20:
            ui.warn(f"Only {human_size(free)} free on the drive; new songs may not fit.")
    except OSError:
        pass
    if cfg.is_player and cfg.audio_format not in PLAYER_FORMATS:
        ui.warn(f"{cfg.audio_format.upper()} files may not play on your MP3 player; MP3 is the safe choice.")
    results: list[tuple[Playlist, bool]] = []
    # playlists built on the player use songs from the others, so they go last
    playlists = [p for p in playlists if p.kind != "custom"] + [p for p in playlists if p.kind == "custom"]
    if not full and quick:
        prefetch_track_ids([p for p in playlists if not p.kind])
    for index, playlist in enumerate(playlists):
        if ui.cancelled:
            break
        ui.playlist_started(index, len(playlists), playlist)
        try:
            success = sync_playlist(tools, cfg, playlist, prune, assume_yes, ui, settings, full=full, quick=quick)
        except OSError as exc:  # drive unplugged, disk full, permissions…
            ui.err(f"File error while syncing '{playlist.name}': {exc}")
            success = False
        results.append((playlist, success))
        # In the terminal, ask before carrying on after a failure (the window just continues).
        if (not success and not ui.cancelled and type(ui) is ConsoleUI
                and ui.interactive and not assume_yes and index < len(playlists) - 1):
            if not ui.confirm("Continue with the remaining playlists?", True):
                break
    if not ui.cancelled and any(p.kind == "custom" for p in cfg.playlists):
        # playlists built on the player follow the songs they use (renamed, re-formatted…)
        import musicdrivesync_sources as sources

        for p in cfg.playlists:
            if p.kind == "custom" and p not in playlists:
                sources.sync_custom(cfg, p, ui, quiet=True)
    ui.header("Cancelled" if ui.cancelled else "Summary")
    for playlist, success in results:
        if success:
            ui.ok(f"Synced: {playlist.name}")
        else:
            ui.err(f"Not synced: {playlist.name}")
    everything_ok = not ui.cancelled and all(success for _, success in results)
    # Record the drive-wide "last synced" time; automatic syncing counts from it.
    if not ui.cancelled and results and len(playlists) == len(cfg.playlists):
        cfg.last_synced = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        cfg.last_result = "ok" if everything_ok else "problems"
        try:
            cfg.save()
        except OSError:
            pass
    try:
        ui.info(f"{human_size(shutil.disk_usage(cfg.root).free)} free on {cfg.root}")
    except OSError:
        pass
    return everything_ok


# --------------------------------------------------------------------------
# Terminal menu
# --------------------------------------------------------------------------


def add_playlist_cli(cfg: DriveConfig, url: Optional[str] = None, folder: Optional[str] = None,
                     interactive: bool = True) -> Optional[Playlist]:
    import musicdrivesync_sources as sources

    header("Add music")
    while True:
        text = url if url is not None else ask("Playlist or song link: Spotify, YouTube or SoundCloud (blank to cancel)")
        if not text:
            return None
        link = sources.parse_link(text)
        if link:
            break
        err("That isn't a link SpotiBuild can use.")
        info("Examples: https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M  ·  "
             "https://youtube.com/playlist?list=…  ·  https://soundcloud.com/artist/sets/…")
        if not interactive:
            return None
        url = None
    if link.kind != "spotify":
        existing = sources.find_existing(cfg, link)
        if existing:
            warn(f"Already on this drive, in '{existing.name}'.")
            return None
        info(f"Looking it up on {link.source}…")
        got = sources.lookup(check_prerequisites(False), [link.url], timeout=90)
        found = got[0] if got else {}
        single = bool(found.get("single")) if "single" in found else bool(link.single)
        if found.get("error"):
            warn(f"Couldn't read it now ({found['error'][:120]}); adding it anyway.")
        title = found.get("title") or None
        if single:
            name = folder or (sources.collections(cfg)[0].name if sources.collections(cfg) else "Singles")
            playlist = sources.add_from_link(cfg, link, title, name, single=True)
            ok(f"Added {title or 'the song'} to '{playlist.name}' → {cfg.playlist_dir(playlist)}")
            return playlist
        suggested = safe_folder_name(title or link.source)
        if folder is None and interactive:
            folder = ask("Folder name", suggested)
        playlist = sources.add_from_link(cfg, link, title, folder or suggested)
        ok(f"Added '{playlist.name}' ({link.source}) → {cfg.playlist_dir(playlist)}")
        return playlist
    playlist_id = link.key

    existing = find_existing(cfg, playlist_id)
    if existing:
        warn(f"Already added as folder '{existing.folder}'.")
        return None

    info("Looking up the playlist name…")
    title = fetch_playlist_title(playlist_id)
    if title:
        ok(f"Found: {title}")
    else:
        warn("Couldn't read the name (private playlist or offline). Using a placeholder.")
    suggested = safe_folder_name(title or f"Playlist {playlist_id[:8]}")
    if folder is None and interactive:
        folder = ask("Folder name", suggested)
    playlist = create_playlist(cfg, playlist_id, title, folder or suggested)
    ok(f"Added '{playlist.name}' → {cfg.playlist_dir(playlist)}")
    return playlist


def list_playlists(cfg: DriveConfig) -> None:
    header(f"Playlists on {cfg.root}")
    if not cfg.playlists:
        info("No playlists yet. Choose 'Add a playlist' to get started.")
        return
    for i, p in enumerate(cfg.playlists, 1):
        tracks = count_tracks(cfg.playlist_dir(p))
        pending = len(load_pending(cfg.playlist_dir(p)))
        extra = _c("33", f"  ({pending} removed, kept)") if pending else ""
        print(f"  {i:>2}. {p.name}")
        print(f"      folder: {p.folder}   tracks: {tracks}   last sync: {p.last_synced or 'never'}{extra}")


def pick_playlist(cfg: DriveConfig, action: str) -> Optional[Playlist]:
    if not cfg.playlists:
        info("No playlists yet.")
        return None
    list_playlists(cfg)
    index = choose_index(f"Which playlist to {action}", len(cfg.playlists))
    return None if index is None else cfg.playlists[index]


def remove_playlist_cli(cfg: DriveConfig) -> None:
    playlist = pick_playlist(cfg, "remove")
    if not playlist or not ask_yes_no(f"Stop syncing '{playlist.name}'?", False):
        return
    folder = cfg.playlist_dir(playlist)
    cfg.playlists.remove(playlist)
    cfg.save()
    ok("Removed from the sync list.")
    if folder.is_dir() and ask_yes_no(
        f"Also DELETE the folder '{playlist.folder}' and all {count_tracks(folder)} tracks in it?", False
    ):
        ok("Folder deleted.") if delete_playlist_folder(cfg, playlist) else err("Refusing to delete that folder.")
    else:
        info(f"Files kept in {folder}")


def rename_playlist_cli(cfg: DriveConfig) -> None:
    playlist = pick_playlist(cfg, "rename")
    if not playlist:
        return
    try:
        ok(f"Folder is now '{rename_folder(cfg, playlist, ask('New folder name', playlist.folder))}'.")
    except OSError as exc:
        err(f"Could not rename: {exc}")


def change_format_cli(cfg: DriveConfig) -> None:
    header("Audio format")
    info(f"Current format: {cfg.audio_format}. Changing it re-downloads tracks in the new format.")
    fmt = ask(f"New format ({'/'.join(AUDIO_FORMATS)})", cfg.audio_format).lower()
    if fmt not in AUDIO_FORMATS:
        warn("Unknown format; nothing changed.")
        return
    cfg.audio_format = fmt
    cfg.save()
    ok(f"Format set to {fmt}.")


def menu(tools: Tools, cfg: DriveConfig, settings: AppSettings) -> str:
    """Terminal menu loop. Returns 'change' to pick another drive or 'quit'."""
    ui = ConsoleUI()
    while True:
        header(f"{APP_NAME} — {cfg.root}  ({len(cfg.playlists)} playlist(s), {cfg.audio_format})")
        print("  1. Sync all playlists (safe: never deletes)")
        print("  2. Sync all + clean up tracks removed from Spotify")
        print("  3. Sync one playlist")
        print("  4. Show playlists")
        print("  5. Add a playlist")
        print("  6. Remove a playlist")
        print("  7. Rename a playlist folder")
        print("  8. Change audio format")
        print("  9. Choose a different drive")
        print("  0. Exit")
        choice = ask("Choose")
        if choice in ("1", "2"):
            sync_many(tools, cfg, cfg.playlists, choice == "2", False, ui, settings)
        elif choice == "3":
            playlist = pick_playlist(cfg, "sync")
            if playlist:
                prune = ask_yes_no("Also clean up tracks removed from Spotify?", False)
                sync_many(tools, cfg, [playlist], prune, False, ui, settings)
        elif choice == "4":
            list_playlists(cfg)
        elif choice == "5":
            playlist = add_playlist_cli(cfg)
            if playlist and ask_yes_no("Sync it now?", True):
                sync_many(tools, cfg, [playlist], False, False, ui, settings)
        elif choice == "6":
            remove_playlist_cli(cfg)
        elif choice == "7":
            rename_playlist_cli(cfg)
        elif choice == "8":
            change_format_cli(cfg)
        elif choice == "9":
            return "change"
        elif choice in ("0", "q", "quit", "exit"):
            return "quit"
        else:
            warn("Pick a number from the menu.")


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------


def parse_args(argv: Optional[list[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog=APP_NAME,
        description="Keep Spotify playlists in sync on USB drives, SD cards and MP3 players. "
                    "With no options, the app window opens.",
    )
    parser.add_argument("--path", help="drive or folder to use")
    parser.add_argument("--cli", action="store_true", help="use the terminal menu instead of the window")
    parser.add_argument("--add", metavar="URL", help="add a Spotify playlist link, then exit")
    parser.add_argument("--folder", help="folder name for --add (default: playlist name)")
    parser.add_argument("--sync-all", action="store_true", help="sync every playlist, then exit")
    parser.add_argument("--watch", action="store_true",
                        help="keep running and sync whenever the drive's interval has passed")
    parser.add_argument("--every", type=int, metavar="MIN",
                        help="set the drive's automatic sync interval in minutes (0 = off) and save it")
    parser.add_argument("--device", choices=list(DEVICES),
                        help="what the drive is for (mp3player = AGPTEK and similar); applies its settings")
    parser.add_argument("--eject", action="store_true", help="safely eject the drive at the end")
    parser.add_argument("--full", action="store_true",
                        help="check every song with spotDL, even in playlists that look unchanged")
    parser.add_argument("--prune", action="store_true", help="with --sync-all: delete tracks removed on Spotify")
    parser.add_argument("--yes", "-y", action="store_true", help="with --prune: delete without asking")
    parser.add_argument("--list-drives", action="store_true", help="show detected drives and exit")
    parser.add_argument("--check", action="store_true", help="check for spotDL and FFmpeg, then exit")
    parser.add_argument("--no-color", action="store_true", help="plain output without colors")
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    parser.add_argument("--check-update", action="store_true", help="see whether a newer SpotiBuild is out")
    parser.add_argument("--update", action="store_true",
                        help="download and install the newest SpotiBuild (used the next time it opens)")
    parser.add_argument("--install", action="store_true", help="Windows: install SpotiBuild for this user")
    parser.add_argument("--uninstall", action="store_true", help="Windows: remove SpotiBuild")
    parser.add_argument("--quiet", action="store_true", help="with --install/--uninstall: no window, no questions")
    parser.add_argument("--no-desktop", action="store_true", help="with --install: no desktop shortcut")
    parser.add_argument("--setup-tools", action="store_true", help=argparse.SUPPRESS)  # after Setup
    parser.add_argument("--smoke-test", type=float, metavar="SECONDS", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def argv_has_work(args: argparse.Namespace) -> bool:
    return bool(args.cli or args.sync_all or args.add or args.list_drives or args.check or args.watch
                or args.every is not None or args.device or args.eject or args.version or args.path
                or args.check_update or args.update)


def _is_setup_program() -> bool:
    """The Windows download is the app named SpotiBuild-Setup…exe: it opens the installer."""
    return FROZEN and IS_WINDOWS and "setup" in Path(sys.executable).stem.lower()


def gui_available() -> bool:
    if IS_LINUX and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        import tkinter  # noqa: F401
    except Exception:
        return False
    return True


def banner() -> None:
    print(_c("1;36", f"\n  {APP_NAME} {VERSION}") + _c("2", f"  by {APP_AUTHOR}"))
    print(_c("2", "  Spotify playlists → your music drives\n"))


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    init_console(args.no_color)

    if args.version:
        print(f"{APP_NAME} {VERSION}")
        return 0
    if args.install or args.uninstall or (not argv_has_work(args) and _is_setup_program()):
        import musicdrivesync_setup as setup

        if args.uninstall:
            return setup.run_uninstall(args.quiet, args.smoke_test)
        return setup.run_install(args.quiet, desktop=not args.no_desktop, smoke=args.smoke_test)
    if args.check_update or args.update:
        import musicdrivesync_update as updater

        return updater.run_cli(args.update, ok, err, info)
    if FROZEN:
        try:
            import musicdrivesync_update as updater

            updater.cleanup()  # remove what the last update left behind
        except Exception:
            pass

    terminal = (args.cli or args.sync_all or args.add or args.list_drives or args.check
                or args.watch or args.every is not None or args.device or args.eject)
    if not terminal and gui_available():
        from musicdrivesync_gui import run_gui

        return run_gui(path=args.path, smoke_test=args.smoke_test, setup_tools=args.setup_tools)
    if args.smoke_test is not None:
        err("The app window can't open here (no display or Tk missing).")
        return 1

    banner()
    if args.list_drives:
        print_drives(detect_drives())
        return 0

    batch = bool(args.sync_all or args.add or args.watch or args.every is not None
                 or args.device or args.eject)  # no menu
    tools = check_prerequisites(interactive=not (batch or args.check))
    if args.check:
        return 0 if tools else 1
    if not tools:
        err("Install the missing tools above, then run SpotiBuild again.")
        return 1

    settings = AppSettings.load()
    if args.path:
        root = prepare_root(args.path, interactive=not batch)
    elif batch:
        root = auto_root()
    else:
        root = pick_location()
    if not root:
        return 1 if batch else 0

    while True:
        cfg = DriveConfig.load(root)
        first_time_setup(cfg, interactive=not batch)
        ok(f"Using {root} ({len(cfg.playlists)} playlist(s))")

        if batch:
            success = True
            if args.every is not None:
                cfg.sync_every = max(0, args.every)
                cfg.save()
                ok(f"Automatic sync: {human_interval(cfg.sync_every)} (saved on the drive).")
            if args.device:
                changed = cfg.apply_device(args.device)
                cfg.save()
                ok(f"Device: {DEVICES[cfg.device][0]}" + (f" (changed: {', '.join(changed)})" if changed else ""))
                advice = filesystem_advice(filesystem_type(cfg.root), cfg)
                if advice:
                    warn(advice)
            if args.add:
                success = add_playlist_cli(cfg, url=args.add, folder=args.folder, interactive=False) is not None
            if args.sync_all:
                ui = ConsoleUI(interactive=False)
                prune = True if args.prune else None  # None: use the drive's setting
                success = sync_many(tools, cfg, cfg.playlists, prune, args.yes, ui, settings, full=args.full) and success
            if args.watch:
                return watch(tools, cfg, settings)
            if args.eject:
                ejected, message = eject_drive(cfg.root)
                (ok if ejected else err)(message)
                success = success and ejected
            return 0 if success else 1

        if menu(tools, cfg, settings) == "quit":
            return 0
        root = pick_location()
        if not root:
            return 0


def watch(tools: Tools, cfg: DriveConfig, settings: AppSettings) -> int:
    """Keep syncing on the drive's schedule until Ctrl+C or the drive is gone."""
    import time

    if cfg.sync_every <= 0:
        cfg.sync_every = DEFAULT_SYNC_EVERY
        warn(f"Automatic sync was off for this drive; using {human_interval(cfg.sync_every).lower()}.")
    info(f"Watching {cfg.root}: {human_interval(cfg.sync_every).lower()}. Press Ctrl+C to stop.")
    while True:
        if not cfg.root.exists():
            warn("The drive was removed. Stopping.")
            return 0
        fresh = DriveConfig.load(cfg.root)  # pick up changes made on another computer
        fresh.sync_every = fresh.sync_every or cfg.sync_every
        if fresh.sync_due():
            prune, yes = fresh.unattended_cleanup()
            sync_many(tools, fresh, fresh.playlists, prune, yes, ConsoleUI(interactive=False), settings)
            due = fresh.next_sync_at()
            info(f"Next sync at {due:%H:%M}." if due else "Automatic sync is off.")
        time.sleep(20)


def _launched_by_double_click() -> bool:
    """Linux/Python fallback: keep a terminal open long enough to read it."""
    return FROZEN and IS_WINDOWS and len(sys.argv) == 1 and not gui_available()


def entry() -> None:
    _fix_windowed_streams()
    try:
        exit_code = main()
    except (KeyboardInterrupt, UserAbort):
        print()
        warn("Cancelled.")
        exit_code = 130
    except Exception as exc:  # last-resort message instead of a raw traceback
        err(f"Unexpected error: {exc}")
        if os.environ.get("MDS_DEBUG"):
            raise
        exit_code = 1
    if _launched_by_double_click():
        try:
            input("\nPress Enter to close…")
        except (EOFError, KeyboardInterrupt, RuntimeError):
            pass
    sys.exit(exit_code)


if __name__ == "__main__":
    entry()
