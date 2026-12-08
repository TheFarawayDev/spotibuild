"""Writes latest.json for a release: what the built-in updater reads to find,
download and verify the newest version.

  python tools/make_manifest.py <folder with the release files> [tag]

The folder holds the installers; the result is <folder>/latest.json.
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import playlist_drive_sync as core  # noqa: E402

# platform key (see musicdrivesync_update.platform_key) -> release file
FILES = {
    "windows-x64": "SpotiBuild-Setup-Windows.exe",
    "macos-arm64": "SpotiBuild-macOS-AppleSilicon.dmg",
    "macos-x64": "SpotiBuild-macOS-Intel.dmg",
    "linux-x64": "SpotiBuild-Linux-x64.deb",
    "linux-arm64": "SpotiBuild-Linux-arm64.deb",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    folder = Path(sys.argv[1])
    version = core.VERSION
    tag = sys.argv[2] if len(sys.argv) > 2 else f"v{version}"
    name, notes = next(((n, t) for v, n, t in core.VERSION_HISTORY if v == version), ("", ""))
    assets = {}
    for key, file in FILES.items():
        path = folder / file
        if path.is_file():
            assets[key] = {"file": file, "sha256": sha256(path), "size": path.stat().st_size}
        else:
            print(f"warning: {file} is missing", file=sys.stderr)
    manifest = {"app": "SpotiBuild", "version": version, "tag": tag, "name": name, "notes": notes,
                "assets": assets}
    (folder / "latest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))
    return 0 if assets else 1


if __name__ == "__main__":
    sys.exit(main())
