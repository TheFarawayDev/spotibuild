"""End-to-end test of the built-in updater with a real built app.

  python tests/update_test.py <program> <package> <platform key> <updated program>

<program>          the installed app to run (it pretends to be version 1.0.0)
<package>          the release file it should update from (Setup .exe, .dmg or .deb)
<platform key>     windows-x64, macos-arm64, macos-x64, linux-x64 or linux-arm64
<updated program>  where the new version must end up (the same file on Windows and
                   macOS; the home-folder copy for Linux packages)

A local web server stands in for GitHub. Checks: a damaged download is refused,
an update is found, downloaded, tested and installed, and the result runs.
"""
import hashlib
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import playlist_drive_sync as core  # noqa: E402


def serve(folder: Path) -> str:
    handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=str(folder), **k)  # noqa: E731
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{httpd.server_address[1]}/"


def run(program: str, *args: str, env: dict, timeout: int = 600) -> tuple[int, str]:
    r = subprocess.run([program, *args, "--no-color"], capture_output=True, text=True, env=env, timeout=timeout,
                       stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    out = (r.stdout or "") + (r.stderr or "")
    print(f"$ {Path(program).name} {' '.join(args)}  -> exit {r.returncode}\n{out.strip()}\n")
    return r.returncode, out


def main() -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    program, package, key, updated = sys.argv[1], Path(sys.argv[2]), sys.argv[3], sys.argv[4]
    version = core.VERSION
    feed = Path(tempfile.mkdtemp(prefix="spotibuild-feed-"))
    shutil.copy2(package, feed / package.name)
    digest = hashlib.sha256(package.read_bytes()).hexdigest()

    def manifest(sha: str) -> None:
        (feed / "latest.json").write_text(json.dumps({
            "version": version, "tag": f"v{version}", "name": "Test", "notes": "Test release",
            "assets": {key: {"file": package.name, "sha256": sha, "size": package.stat().st_size}}}))

    env = dict(os.environ, SPOTIBUILD_UPDATE_FEED=serve(feed), SPOTIBUILD_PRETEND_VERSION="1.0.0")
    env.pop("PYINSTALLER_RESET_ENVIRONMENT", None)
    failures = []

    manifest(digest)
    code, out = run(program, "--check-update", env=env)
    if code != 0 or f"SpotiBuild {version} is out" not in out:
        failures.append("the check didn't find the new version")

    manifest("0" * 64)  # a download that doesn't match its checksum must be thrown away
    code, out = run(program, "--update", env=env)
    if code == 0 or "checksum" not in out:
        failures.append("a damaged download wasn't refused")

    manifest(digest)
    code, out = run(program, "--update", env=env)
    if code != 0 or f"Installed SpotiBuild {version}" not in out:
        failures.append("the update didn't install")

    plain = dict(os.environ)
    plain.pop("SPOTIBUILD_PRETEND_VERSION", None)
    code, out = run(updated, "--version", env=plain)
    if code != 0 or version not in out:
        failures.append(f"the updated app at {updated} doesn't run")

    for f in failures:
        print(f"✖ {f}")
    if not failures:
        print(f"✔ updater: found, verified, installed and ran {version} ({key})")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
