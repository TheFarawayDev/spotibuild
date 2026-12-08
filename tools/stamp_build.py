"""Records when (and from which commit) this copy of the app was built.
CI runs it just before PyInstaller:  python tools/stamp_build.py"""

import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
commit = os.environ.get("GITHUB_SHA", "")
if not commit:
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except OSError:
        commit = ""
stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
(ROOT / "musicdrivesync_build.py").write_text(
    '"""Build details, written by tools/stamp_build.py when the app is compiled."""\n\n'
    f'BUILD_TIME = "{stamp}"\nBUILD_COMMIT = "{commit[:12]}"\n', encoding="utf-8")
print(f"Build stamped {stamp} {commit[:12]}")
