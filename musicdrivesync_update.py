"""SpotiBuild's built-in updater.

How it works:
  1. check()     reads latest.json from the newest GitHub release (no API, no sign-in).
  2. download()  fetches the zip for this computer and checks its SHA-256.
  3. stage()     unpacks the new app next to the settings and test-runs it (`--version`).
  4. install()   swaps it in for the running app when SpotiBuild quits or restarts.
                 Windows: the running exe is renamed to .old and removed on the next start.
                 macOS:   the whole SpotiBuild.app bundle is replaced.
                 Linux / Chromebook: the binary is replaced in place.

Only compiled builds update themselves; running from source shows how to update instead.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

if os.name == "nt":  # loaded up front: nothing may be imported after the running app is swapped
    import winreg  # noqa: F401
import io  # noqa: F401
import tarfile  # noqa: F401

REPO = "TheFarawayDev/spotibuild"
LATEST_URL = f"https://github.com/{REPO}/releases/latest/download/"
TAG_URL = f"https://github.com/{REPO}/releases/download/"
MANIFEST = "latest.json"
ENV_FEED = "SPOTIBUILD_UPDATE_FEED"        # tests: a folder URL that holds latest.json and the zips
ENV_PRETEND = "SPOTIBUILD_PRETEND_VERSION"  # tests: act as if this version were running
CHECK_EVERY = 6 * 3600                     # seconds between automatic checks while the app is open

IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
FROZEN = getattr(sys, "frozen", False)
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
VERSION_RE = re.compile(r"^\d+(\.\d+){1,3}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")


class UpdateError(Exception):
    """A readable reason an update couldn't be checked, downloaded or installed."""


@dataclass
class Release:
    version: str
    name: str
    notes: str
    tag: str
    asset: str
    url: str
    sha256: str
    size: int


# ---------------------------------------------------------------- basics

def _core():
    import playlist_drive_sync as core

    return core


def current_version() -> str:
    return os.environ.get(ENV_PRETEND) or _core().VERSION


def parse_version(text: str) -> tuple[int, ...]:
    parts = []
    for piece in str(text).strip().lstrip("v").split("."):
        digits = re.match(r"\d+", piece)
        parts.append(int(digits.group()) if digits else 0)
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts)


def is_newer(candidate: str, than: str) -> bool:
    return parse_version(candidate) > parse_version(than)


def machine() -> str:
    m = platform.machine().lower()
    if m in ("x86_64", "amd64", "x64", "i686", "i386"):
        return "x64"
    if m in ("arm64", "aarch64", "armv8l", "armv8"):
        return "arm64"
    return m


def platform_key() -> Optional[str]:
    """Which download in latest.json belongs to this computer."""
    arch = machine()
    if IS_WINDOWS:
        return "windows-x64"
    if IS_MAC:
        return "macos-arm64" if arch == "arm64" else "macos-x64"
    if IS_LINUX and arch in ("x64", "arm64"):
        return f"linux-{arch}"  # Chromebooks too: same app, same package
    return None


# Linux packages (.deb / .rpm) put the app in /opt/spotibuild, which only root can change.
# Updates then go to a copy in the user's home; /usr/bin/spotibuild starts the newer one.
LINUX_SYSTEM_DIR = Path("/opt/spotibuild")


def linux_user_copy() -> Path:
    return Path.home() / ".local" / "share" / "SpotiBuild" / "app" / "SpotiBuild"


def install_target() -> Optional[Path]:
    """What gets replaced: the .exe / Linux binary, or the whole SpotiBuild.app."""
    if not FROZEN:
        return None
    exe = Path(sys.executable).resolve()
    if IS_MAC:
        app = exe.parents[2] if len(exe.parents) > 2 else exe
        return app if app.suffix == ".app" else None
    if IS_LINUX and exe.parent == LINUX_SYSTEM_DIR:
        return linux_user_copy()
    return exe


def updates_dir() -> Path:
    return _core().app_settings_path().parent / "updates"


def _writable(folder: Path) -> bool:
    try:
        probe = folder / f".spotibuild-write-test-{os.getpid()}"
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def can_update() -> tuple[bool, str]:
    """Whether this copy can update itself, and if not, a sentence saying why."""
    if not FROZEN:
        return False, "Running from source: update with git pull."
    if not platform_key():
        return False, f"No ready-made download for this computer ({platform.machine()})."
    target = install_target()
    if target is None:
        return False, "Couldn't find where SpotiBuild is installed."
    if IS_LINUX and target == linux_user_copy():
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    if IS_MAC and "/AppTranslocation/" in str(target):
        return False, "Move SpotiBuild to your Applications folder to get automatic updates."
    if not _writable(target.parent):
        return False, f"SpotiBuild can't write to {target.parent}. Download updates from the Releases page."
    return True, ""


# ---------------------------------------------------------------- network

def _feed() -> str:
    feed = os.environ.get(ENV_FEED, "").strip()
    return (feed.rstrip("/") + "/") if feed else LATEST_URL


def _open(url: str, timeout: float):
    req = urllib.request.Request(url, headers={
        "User-Agent": f"SpotiBuild/{current_version()} (+https://github.com/{REPO})",
        "Accept": "application/json, application/octet-stream, */*",
    })
    return urllib.request.urlopen(req, timeout=timeout)


def check(timeout: float = 20) -> Optional[Release]:
    """The newest release if it's newer than this one, otherwise None."""
    asset = platform_key()
    if not asset:
        raise UpdateError("No ready-made download for this computer.")
    try:
        with _open(_feed() + MANIFEST, timeout) as resp:
            data = json.loads(resp.read(1_000_000).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError("Couldn't find SpotiBuild's releases (is the repository public?).") from None
        raise UpdateError(f"GitHub answered {exc.code}. Try again later.") from None
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        reason = getattr(exc, "reason", exc)
        raise UpdateError(f"Couldn't reach GitHub ({reason}).") from None
    except ValueError:
        raise UpdateError("The update information was damaged. Try again later.") from None
    release = parse_manifest(data, asset)
    return release if is_newer(release.version, current_version()) else None


def parse_manifest(data: object, key: str) -> Release:
    """latest.json: {"version", "name", "notes", "tag",
                     "assets": {"windows-x64": {"file", "sha256", "size"}, ...}}"""
    if not isinstance(data, dict):
        raise UpdateError("The update information was damaged.")
    version = str(data.get("version", ""))
    if not VERSION_RE.match(version):
        raise UpdateError("The update information has no valid version.")
    info = (data.get("assets") or {}).get(key)
    if not isinstance(info, dict) or not SHA_RE.match(str(info.get("sha256", "")).lower()):
        raise UpdateError(f"Version {version} has no download for this computer yet.")
    asset = os.path.basename(str(info.get("file", "")))
    if not asset:
        raise UpdateError("The update information was damaged.")
    tag = str(data.get("tag") or f"v{version}")
    feed = os.environ.get(ENV_FEED, "").strip()
    url = (feed.rstrip("/") + "/" + asset) if feed else f"{TAG_URL}{tag}/{asset}"
    return Release(version=version, name=str(data.get("name", "")), notes=str(data.get("notes", "")),
                   tag=tag, asset=asset, url=url, sha256=str(info["sha256"]).lower(),
                   size=int(info.get("size") or 0))


def download(release: Release, progress: Optional[Callable[[int, int], None]] = None,
             cancelled: Optional[Callable[[], bool]] = None, timeout: float = 60) -> Path:
    """Download the zip into the updates folder and check its SHA-256."""
    folder = updates_dir()
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / release.asset
    if dest.is_file() and _sha256(dest) == release.sha256:
        return dest  # already downloaded earlier
    part = dest.with_suffix(".part")
    digest, got = hashlib.sha256(), 0
    try:
        with _open(release.url, timeout) as resp, open(part, "wb") as out:
            total = int(resp.headers.get("Content-Length") or release.size or 0)
            while True:
                if cancelled and cancelled():
                    raise UpdateError("Download stopped.")
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                got += len(chunk)
                if progress:
                    progress(got, total)
    except UpdateError:
        part.unlink(missing_ok=True)
        raise
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        part.unlink(missing_ok=True)
        raise UpdateError(f"The download failed ({getattr(exc, 'reason', exc)}).") from None
    if digest.hexdigest() != release.sha256:
        part.unlink(missing_ok=True)
        raise UpdateError("The download didn't match its checksum, so it was thrown away.")
    os.replace(part, dest)
    return dest


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------- staging

def _child_env() -> dict:
    env = dict(os.environ)
    env.pop(ENV_PRETEND, None)
    here = getattr(sys, "_MEIPASS", None)
    for name in ("TCL_LIBRARY", "TK_LIBRARY", "TKPATH", "SSL_CERT_FILE", "_PYI_APPLICATION_HOME_DIR"):
        if here and str(env.get(name, "")).startswith(str(here)):
            env.pop(name, None)  # points into this copy's temporary folder, gone once it exits
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # start a fresh copy, not a child of this one
    return env


def staged_program(app: Path) -> Path:
    """The file to run for a staged or installed app."""
    return app / "Contents" / "MacOS" / "SpotiBuild" if app.suffix == ".app" else app


def stage(release: Release, package: Path) -> Path:
    """Unpack the new app and make sure it starts and reports the expected version."""
    root = updates_dir() / f"v{release.version}"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    try:
        if IS_MAC:
            app = _unpack_dmg(package, root)
        elif IS_WINDOWS:
            app = root / "SpotiBuild.exe"
            shutil.copy2(package, app)  # the setup program is the app itself
        else:
            app = root / "SpotiBuild"
            _unpack_deb(package, "opt/spotibuild/SpotiBuild", app)
            app.chmod(0o755)
    except UpdateError:
        raise
    except Exception as exc:
        raise UpdateError(f"Couldn't unpack the update ({exc}).") from None
    program = staged_program(app)
    if not program.exists():
        raise UpdateError("The update is missing the app.")
    try:
        r = subprocess.run([str(program), "--version", "--no-color"], capture_output=True, text=True,
                           timeout=120, env=_child_env(), creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
        said = (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError(f"The new version wouldn't start here ({exc}).") from None
    if release.version not in said:
        raise UpdateError(f"The new version didn't start correctly (it said: {said.strip()[:120] or 'nothing'}).")
    write_pending({"version": release.version, "name": release.name, "notes": release.notes,
                   "app": str(app), "target": str(install_target() or "")})
    package.unlink(missing_ok=True)
    return app


def _unpack_dmg(dmg: Path, root: Path) -> Path:
    mount = Path(tempfile.mkdtemp(prefix="spotibuild-dmg-"))
    r = subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint",
                        str(mount), str(dmg)], capture_output=True, text=True)
    if r.returncode != 0:
        raise UpdateError(f"Couldn't open the update: {r.stderr.strip() or 'hdiutil failed'}")
    try:
        app = root / "SpotiBuild.app"
        r = subprocess.run(["ditto", str(mount / "SpotiBuild.app"), str(app)], capture_output=True, text=True)
        if r.returncode != 0:
            raise UpdateError(f"Couldn't copy the update: {r.stderr.strip() or 'ditto failed'}")
    finally:
        subprocess.run(["hdiutil", "detach", "-quiet", "-force", str(mount)], capture_output=True)
        shutil.rmtree(mount, ignore_errors=True)
    return app


def _unpack_deb(deb: Path, member: str, dest: Path) -> None:
    """Pull one file out of a .deb (an ar archive holding data.tar.xz) without dpkg."""
    import tarfile

    with open(deb, "rb") as f:
        if f.read(8) != b"!<arch>\n":
            raise UpdateError("The update package is damaged.")
        while True:
            head = f.read(60)
            if len(head) < 60:
                raise UpdateError("The update package has no app inside.")
            name = head[:16].decode("ascii", "replace").strip().rstrip("/")
            size = int(head[48:58].decode("ascii").strip())
            if name.startswith("data.tar"):
                data = f.read(size)
                break
            f.seek(size + (size & 1), 1)
    import io

    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tar:
        for entry in tar:
            if entry.isfile() and entry.name.lstrip("./") == member:
                src = tar.extractfile(entry)
                with open(dest, "wb") as out:
                    shutil.copyfileobj(src, out, 1024 * 1024)
                return
    raise UpdateError("The update package has no app inside.")


def _pending_path() -> Path:
    return updates_dir() / "pending.json"


def write_pending(data: dict) -> None:
    path = _pending_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def pending() -> Optional[dict]:
    """A downloaded, tested update that's waiting to be installed, if any."""
    try:
        data = json.loads(_pending_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not is_newer(str(data.get("version", "")), current_version()):
        return None
    if not Path(str(data.get("app", ""))).exists():
        return None
    target = install_target()
    if target is None or str(target) != data.get("target"):
        return None  # staged for a copy of SpotiBuild somewhere else
    return data


# ---------------------------------------------------------------- installing

def install(info: dict) -> Path:
    """Swap the staged app in for this one. Call it as the last thing before exiting."""
    target = install_target()
    staged = Path(str(info.get("app", "")))
    if target is None or not staged.exists():
        raise UpdateError("The downloaded update is gone. It will download again.")
    if IS_WINDOWS:
        old = target.with_name(target.name + ".old")
        _remove(old)
        new = target.with_name(target.name + ".new")
        _remove(new)
        shutil.copy2(staged, new)
        os.replace(target, old)  # a running exe can be renamed, just not overwritten
        try:
            os.replace(new, target)
        except OSError:
            os.replace(old, target)
            raise
        _update_windows_entry(target, str(info.get("version", "")))
    elif IS_MAC:
        new = target.with_name("." + target.name + ".new")
        old = target.with_name("." + target.name + ".old")
        _remove(new)
        _remove(old)
        shutil.copytree(staged, new, symlinks=True)
        os.rename(target, old)
        try:
            os.rename(new, target)
        except OSError:
            os.rename(old, target)
            raise
        subprocess.run(["xattr", "-dr", "com.apple.quarantine", str(target)], capture_output=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        new = target.with_name("." + target.name + ".new")
        shutil.copy2(staged, new)
        new.chmod(0o755)
        os.replace(new, target)  # the running copy keeps its old file until it exits
        if target == linux_user_copy():  # tells /usr/bin/spotibuild which copy is newer
            (target.parent / "version").write_text(str(info.get("version", "")) + "\n", encoding="utf-8")
    shutil.rmtree(staged.parent, ignore_errors=True)
    _pending_path().unlink(missing_ok=True)
    return target


def relaunch(target: Optional[Path] = None) -> None:
    """Start the (new) app in the background; the caller then exits."""
    target = target or install_target()
    if target is None:
        return
    if IS_MAC:
        subprocess.Popen(["open", "-n", str(target)], env=_child_env())
        return
    kwargs: dict = {"env": _child_env(), "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL, "close_fds": True}
    if IS_WINDOWS:
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen([str(target)], **kwargs)


def cleanup() -> None:
    """At start-up: remove what the last update left behind."""
    target = install_target()
    if target is not None:
        for leftover in (target.with_name(target.name + ".old"), target.with_name(target.name + ".new"),
                         target.with_name("." + target.name + ".old"), target.with_name("." + target.name + ".new")):
            if leftover.exists():
                _remove(leftover)
    if IS_LINUX and FROZEN and Path(sys.executable).resolve().parent == LINUX_SYSTEM_DIR:
        remove_legacy_home_install()
        # The package itself was upgraded past the self-updated copy: that copy is stale.
        copy = linux_user_copy()
        try:
            have = (copy.parent / "version").read_text(encoding="utf-8").strip()
        except OSError:
            have = ""
        if copy.exists() and have and not is_newer(have, current_version()):
            _remove(copy.parent)
    folder = updates_dir()
    if folder.is_dir() and pending() is None:
        for item in folder.iterdir():
            if item.name.startswith("v") and not is_newer(item.name[1:], current_version()):
                _remove(item)
        _pending_path().unlink(missing_ok=True)


def remove_legacy_home_install(home: Optional[Path] = None) -> list[Path]:
    """SpotiBuild before 1.8 installed into the home folder: ~/.local/bin/SpotiBuild and an
    app-menu entry with the same name as the package's, which the launcher prefers. Once the
    package is installed, those old files only open the old version, so they go.
    Settings, the self-updated copy and music are left alone. Returns what was removed."""
    home = home or Path.home()
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    entry = data / "applications" / "spotibuild.desktop"
    removed = []
    try:
        old_entry = entry.is_file() and "/.local/bin/" in entry.read_text(encoding="utf-8", errors="replace")
    except OSError:
        old_entry = False
    candidates = [home / ".local" / "bin" / "SpotiBuild", home / ".local" / "bin" / "MusicDriveSync",
                  data / "applications" / "musicdrivesync.desktop",
                  data / "icons" / "hicolor" / "512x512" / "apps" / "spotibuild.png",
                  data / "icons" / "hicolor" / "512x512" / "apps" / "musicdrivesync.png",
                  data / "SpotiBuild" / "uninstall.sh"]
    if old_entry:
        candidates.append(entry)
    for path in candidates:
        if path.is_file() or path.is_symlink():
            try:
                path.unlink()
                removed.append(path)
            except OSError:
                pass
    if removed:
        try:
            subprocess.run(["update-desktop-database", str(data / "applications")], capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            pass
    return removed


def _remove(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()
    except OSError:
        pass


def _update_windows_entry(target: Path, version: str) -> None:
    """Keep the version shown in Settings → Apps current when the installer set it up."""
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\SpotiBuild"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            location, _ = winreg.QueryValueEx(key, "InstallLocation")
            if Path(location).resolve() == target.parent.resolve() and version:
                winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, version)
    except Exception:
        pass


# ---------------------------------------------------------------- one call for the window / terminal

def fetch_and_stage(progress: Optional[Callable[[int, int], None]] = None,
                    cancelled: Optional[Callable[[], bool]] = None) -> Optional[dict]:
    """Check, download and stage. Returns the pending update, or None when up to date."""
    ok, why = can_update()
    if not ok:
        raise UpdateError(why)
    release = check()
    if release is None:
        return None
    ready = pending()
    if ready and ready.get("version") == release.version:
        return ready
    package = download(release, progress, cancelled)
    stage(release, package)
    return pending()


def describe(info: dict) -> str:
    name = info.get("name") or ""
    return f"Version {info.get('version')}" + (f" “{name}”" if name else "")


def run_cli(install_now: bool, say: Callable[[str], None], warn: Callable[[str], None],
            note: Optional[Callable[[str], None]] = None) -> int:
    """--check-update / --update in the terminal."""
    ok, why = can_update()
    try:
        if not ok:
            release = check()
            if release:
                say(f"SpotiBuild {release.version} is out (you have {current_version()}).")
            else:
                say(f"SpotiBuild {current_version()} is the newest version.")
            if install_now:
                warn(why)
                return 1
            return 0
        if not install_now:
            release = check()
            if release:
                say(f"SpotiBuild {release.version} is out (you have {current_version()}). "
                    f"Run with --update to install it.")
            else:
                say(f"SpotiBuild {current_version()} is the newest version.")
            return 0
        shown = [-1]

        def progress(got: int, total: int) -> None:
            step = int(got * 10 / total) if total else -1
            if step != shown[0] and step >= 0:
                shown[0] = step
                (note or say)(f"Downloading… {step * 10}%")

        info = fetch_and_stage(progress)
        if info is None:
            say(f"SpotiBuild {current_version()} is the newest version.")
            return 0
        target = install(info)
        say(f"Installed SpotiBuild {info['version']} at {target}. It runs the next time you open SpotiBuild.")
        return 0
    except UpdateError as exc:
        warn(str(exc))
        return 1
