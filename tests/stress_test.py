"""Puts the real window through maximize / restore, Windows' own maximize and
minimize, fullscreen, rapid resizes and a running sync, and fails if anything
is slow, raises an error, or the app dies.

Run from source:     python tests/stress_test.py
Run the built app:   python tests/stress_test.py dist/SpotiBuild.exe
(On Linux CI run it under Xvfb.)
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def main() -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles: don't trip over ✓ / ✖
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    exe = sys.argv[1] if len(sys.argv) > 1 else None
    work = Path(tempfile.mkdtemp(prefix="mds-stress-"))
    demo = work / "drive"
    subprocess.run([sys.executable, str(HERE / "make_demo_drive.py"), str(demo)], check=True)
    log = work / "stress.json"
    env = dict(os.environ)
    env.update({
        "MDS_STRESS": "1", "MDS_STRESS_LOG": str(log), "MDS_NO_SPLASH": "1",
        "MUSICDRIVESYNC_SPOTDL": json.dumps([sys.executable, str(HERE / "fake_spotdl.py")]),
        "MUSICDRIVESYNC_FFMPEG": sys.executable,
        "APPDATA": str(work / "appdata"), "XDG_CONFIG_HOME": str(work / "appdata"),
    })
    cmd = [exe] if exe else [sys.executable, str(ROOT / "playlist_drive_sync.py")]
    cmd += ["--path", str(demo), "--smoke-test", "30"]
    print("running:", " ".join(cmd), flush=True)
    try:
        proc = subprocess.run(cmd, env=env, timeout=120, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        print("✖ The app stopped responding (no exit after 120 s)")
        return 1
    out = (proc.stdout or "") + (proc.stderr or "")
    if not log.is_file():
        print(out[-4000:])
        print(f"✖ The app ended before the stress test finished (exit {proc.returncode})")
        return 1
    summary = json.loads(log.read_text(encoding="utf-8"))
    for step in summary["steps"]:
        print("  ", *step)
    print("alive:", summary["alive"], " errors:", summary["errors"])
    for m in summary.get("messages", []):
        print("   ✖", m)
    for text in summary.get("profile", []):
        print(text)
    failed = proc.returncode != 0 or not summary["alive"] or summary["errors"] \
        or any(s[1] == -1 for s in summary["steps"])
    if failed:
        print(out[-4000:])
        print(f"✖ Stress test failed (exit {proc.returncode})")
        return 1
    print("✓ Window survived the stress test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
