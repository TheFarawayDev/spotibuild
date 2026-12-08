"""Creates a demo drive folder (config, playlists, dummy songs) for screenshots
and GUI smoke tests.   Usage:  python tests/make_demo_drive.py <folder>"""

import json
from datetime import datetime, timedelta
import sys
from pathlib import Path

PLAYLISTS = [
    ("Road Trip Anthems", "37i9dQZF1DX9wC1KY45plY", 42, 0, "2026-12-07 17:42"),
    ("Lo-fi Study Beats", "37i9dQZF1DWWQRwui0ExPn", 118, 3, "2026-12-06 21:10"),
    ("Gym Hype", "37i9dQZF1DX76Wlfdnj7AP", 57, 0, "2026-12-05 07:15"),
    ("Dad's Classic Rock", "37i9dQZF1DWXRqgorJj26U", 0, 0, ""),
]


COLORS = [((236, 72, 153), (249, 115, 22)), ((99, 102, 241), (34, 211, 238)),
          ((239, 68, 68), (250, 204, 21)), ((22, 163, 74), (13, 148, 136))]


def demo_cover(path: Path, index: int) -> None:
    """A simple gradient 'album cover' (needs Pillow; skipped without it)."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return
    a, b = COLORS[index % len(COLORS)]
    img = Image.new("RGB", (300, 300))
    px = img.load()
    for y in range(300):
        for x in range(300):
            t = (x + y) / 600
            px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
    ImageDraw.Draw(img).ellipse((90, 90, 210, 210), outline=(255, 255, 255), width=14)
    img.save(path)


def main(root: Path) -> None:
    music = root / "Music"
    music.mkdir(parents=True, exist_ok=True)
    playlists = []
    for index, (name, pid, songs, removed, last) in enumerate(PLAYLISTS):
        folder = music / name
        folder.mkdir(exist_ok=True)
        if index < 3:
            demo_cover(folder / "folder.jpg", index)
        for i in range(songs):
            (folder / f"Artist {i % 9} - Track {i + 1}.mp3").write_bytes(b"")
        if removed:
            pending = [{"url": f"https://open.spotify.com/track/{i:022d}", "name": f"Old Song {i}",
                        "artists": ["Someone"]} for i in range(removed)]
            (folder / ".removed_tracks.json").write_text(json.dumps(pending))
        playlists.append({"url": f"https://open.spotify.com/playlist/{pid}", "folder": name,
                          "name": name, "added": "2026-12-01 12:00", "last_synced": last})
    (root / ".music_drive_sync.json").write_text(json.dumps({
        "app": "MusicDriveSync", "config_version": 1, "music_dir": "Music", "audio_format": "mp3",
        "output_template": "{artists} - {title}.{output-ext}", "extra_spotdl_args": [],
        "last_synced": (datetime.now() - timedelta(minutes=2, seconds=13)).strftime("%Y-%m-%dT%H:%M:%S"),
        "last_result": "ok", "sync_every": 5, "device": "mp3player", "player_order": True, "small_art": True,
        "bitrate": "320k", "lyrics": True,
        "playlists": playlists}, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
