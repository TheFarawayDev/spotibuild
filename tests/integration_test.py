"""End-to-end test of add / sync / keep removed / clean up, using fake_spotdl.

Usage:
  python tests/integration_test.py                       # tests playlist_drive_sync.py
  python tests/integration_test.py dist/SpotiBuild   # tests a built binary

Exits non-zero on the first failure. Only uses the standard library.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
PLAYLIST_URL = "https://open.spotify.com/intl-de/playlist/37i9dQZF1DXcBWIGoYBM5M?si=abc"


def song(n):
    return {"url": f"https://open.spotify.com/track/{n:022d}", "name": f"Song {n}", "artists": ["Artist"]}


def main() -> int:
    target = sys.argv[1] if len(sys.argv) > 1 else None
    base = [str(Path(target).resolve())] if target else [sys.executable, str(REPO / "playlist_drive_sync.py")]

    work = Path(tempfile.mkdtemp(prefix="mds-test-"))
    drive = work / "drive"
    drive.mkdir()
    playlist_file = work / "playlist.json"
    env = dict(os.environ)
    env["MUSICDRIVESYNC_SPOTDL"] = json.dumps([sys.executable, str(HERE / "fake_spotdl.py")])
    env["MUSICDRIVESYNC_FFMPEG"] = sys.executable  # any existing file will do
    env["FAKE_PLAYLIST"] = str(playlist_file)
    env.pop("DISPLAY", None)  # never open a window during this test

    def run(*args, expect=0):
        result = subprocess.run(base + list(args) + ["--no-color"], env=env, capture_output=True, stdin=subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace", timeout=300)
        out = (result.stdout or "") + (result.stderr or "")
        if result.returncode != expect:
            print(out)
            raise SystemExit(f"FAIL: {args} exited {result.returncode}, expected {expect}")
        return out

    def files():
        return sorted(p.name for p in (drive / "Music" / "Road_ Trip").glob("*.mp3"))

    def step(name):
        print(f"[ok] {name}")

    try:
        out = run("--version")
        assert "SpotiBuild" in out or target, out  # windowed exe may print nowhere
        step("version")

        run("--check")
        step("prerequisite check finds the (fake) tools")

        playlist_file.write_text(json.dumps([song(1), song(2), song(3)]))
        run("--path", str(drive), "--add", PLAYLIST_URL, "--folder", "Road: Trip")
        cfg = json.loads((drive / ".music_drive_sync.json").read_text(encoding="utf-8"))
        assert cfg["playlists"][0]["url"] == "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M", cfg
        assert cfg["playlists"][0]["folder"] == "Road_ Trip", cfg
        step("add playlist + config saved on the drive")

        run("--path", str(drive), "--add", PLAYLIST_URL, expect=1)
        step("duplicate playlist rejected")

        run("--path", str(drive), "--sync-all")
        assert files() == ["Artist - Song 1.mp3", "Artist - Song 2.mp3", "Artist - Song 3.mp3"], files()
        assert (drive / "Music" / "Road_ Trip" / ".sync.spotdl").is_file()
        step("first sync downloads everything and creates state")

        playlist_file.write_text(json.dumps([song(1), song(4)]))
        run("--path", str(drive), "--sync-all")
        assert files() == ["Artist - Song 1.mp3", "Artist - Song 2.mp3", "Artist - Song 3.mp3",
                           "Artist - Song 4.mp3"], files()
        pending = json.loads((drive / "Music" / "Road_ Trip" / ".removed_tracks.json").read_text())
        assert sorted(s["name"] for s in pending) == ["Song 2", "Song 3"], pending
        step("safe sync adds new songs and keeps removed ones")

        run("--path", str(drive), "--sync-all", "--prune")
        assert len(files()) == 4, files()
        step("--prune without --yes deletes nothing")

        run("--path", str(drive), "--sync-all", "--prune", "--yes")
        assert files() == ["Artist - Song 1.mp3", "Artist - Song 4.mp3"], files()
        assert not (drive / "Music" / "Road_ Trip" / ".removed_tracks.json").exists()
        step("--prune --yes deletes exactly the removed songs")

        out = run("--path", str(drive), "--sync-all")
        assert files() == ["Artist - Song 1.mp3", "Artist - Song 4.mp3"], files()
        step("re-sync is a no-op")

        out = run("--path", str(drive), "--device", "mp3player")
        cfg = json.loads((drive / ".music_drive_sync.json").read_text(encoding="utf-8"))
        assert cfg["device"] == "mp3player" and cfg["player_order"] and cfg["small_art"], cfg
        playlist_file.write_text(json.dumps([song(4), song(5), song(1)]))
        run("--path", str(drive), "--sync-all")
        assert files() == ["Artist - Song 1.mp3", "Artist - Song 4.mp3", "Artist - Song 5.mp3"], files()
        assert not any(p.name.startswith(".mds-sorting") for p in (drive / "Music").iterdir())
        # a playlist file the player's Playlists menu can open: top of the drive, backslashes, CRLF
        raw = (drive / "Road_ Trip.m3u").read_bytes()
        assert raw.split(b"\r\n")[:3] == [b"Music\\Road_ Trip\\Artist - Song 4.mp3",
                                          b"Music\\Road_ Trip\\Artist - Song 5.mp3",
                                          b"Music\\Road_ Trip\\Artist - Song 1.mp3"], raw
        assert not list((drive / "Music" / "Road_ Trip").glob("*.m3u8")), "spotDL's .m3u8 shows 'no data'"
        step("--device mp3player: player settings, playlist file the player can open, files kept")

        # A YouTube playlist from the terminal, through the same helper (faked here)
        yt = "https://www.youtube.com/playlist?list=PLintegration01"
        env["MUSICDRIVESYNC_LIST"] = env["MUSICDRIVESYNC_DIRECT"] = json.dumps([sys.executable, str(HERE / "fake_media.py")])
        env["FAKE_MEDIA"] = json.dumps({yt: {"single": False, "title": "Tube Mix", "entries": [
            {"id": "aaaaaaaaaaa", "url": "https://www.youtube.com/watch?v=aaaaaaaaaaa", "title": "Song A",
             "artist": "Band - Topic"},
            {"id": "bbbbbbbbbbb", "url": "https://www.youtube.com/watch?v=bbbbbbbbbbb",
             "title": "Other - Song B (Official Video)", "artist": "OtherVEVO"}]}})
        run("--path", str(drive), "--add", yt + "&si=x", "--folder", "Tube Mix")
        run("--path", str(drive), "--sync-all")
        tube = sorted(p.name for p in (drive / "Music" / "Tube Mix").glob("*.mp3"))
        assert tube == ["Band - Song A.mp3", "Other - Song B.mp3"], tube
        assert (drive / "Tube Mix.m3u").is_file()
        step("YouTube playlist added and synced from the terminal")
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print("All integration tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
