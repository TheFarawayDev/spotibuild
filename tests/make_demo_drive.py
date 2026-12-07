"""Creates a demo drive folder (config, playlists, dummy songs) for screenshots
and GUI smoke tests.   Usage:  python tests/make_demo_drive.py <folder>"""

import json
import sys
from pathlib import Path

PLAYLISTS = [
    ("Road Trip Anthems", "37i9dQZF1DX9wC1KY45plY", 42, 0, "2026-12-07 17:42"),
    ("Lo-fi Study Beats", "37i9dQZF1DWWQRwui0ExPn", 118, 3, "2026-12-06 21:10"),
    ("Gym Hype", "37i9dQZF1DX76Wlfdnj7AP", 57, 0, "2026-12-05 07:15"),
    ("Dad's Classic Rock", "37i9dQZF1DWXRqgorJj26U", 0, 0, ""),
]


def main(root: Path) -> None:
    music = root / "Music"
    music.mkdir(parents=True, exist_ok=True)
    playlists = []
    for name, pid, songs, removed, last in PLAYLISTS:
        folder = music / name
        folder.mkdir(exist_ok=True)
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
        "playlists": playlists}, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
