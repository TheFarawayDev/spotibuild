"""A stand-in for spotDL used by the automated tests (no network needed).

It reads the "current playlist" from the JSON file named in $FAKE_PLAYLIST
(a list of {"url", "name", "artists"}), and mimics `spotdl sync`:
creating/reading the .spotdl state file, writing one file per song,
honoring --sync-without-deleting, and printing --simple-tui style lines.
$FAKE_FAIL_AFTER=N makes it stop with an error after N songs.
"""

import json
import os
import sys


def main() -> int:
    args = sys.argv[1:]
    if args[:1] == ["--version"]:
        print("4.6.0")
        return 0
    if not args or args[0] != "sync":
        print(f"fake spotdl: unsupported {args}", file=sys.stderr)
        return 2

    playlist = json.load(open(os.environ["FAKE_PLAYLIST"], encoding="utf-8"))
    fmt = args[args.index("--format") + 1] if "--format" in args else "mp3"
    delete = "--sync-without-deleting" not in args
    query = args[1]

    def file_for(song):
        return f"{song['artists'][0]} - {song['name']}.{fmt}"

    if query.endswith(".spotdl") and "--save-file" not in args:
        state_path = query
        data = json.load(open(state_path, encoding="utf-8"))
        new_urls = {s["url"] for s in playlist}
        removed = [s for s in data["songs"] if s["url"] not in new_urls]
        if delete:
            for song in removed:
                if os.path.exists(file_for(song)):
                    print(f"Deleting {file_for(song)}")
                    os.remove(file_for(song))
            print(f"{len(removed)} old songs were deleted." if removed else "Nothing to delete...")
    else:
        state_path = args[args.index("--save-file") + 1]

    print(f"Found {len(playlist)} songs in Test Playlist (Playlist)")
    for i, song in enumerate(playlist, 1):
        name = file_for(song)
        if os.path.exists(name):
            print(f"Skipping {song['artists'][0]} - {song['name']} (file already exists) (duplicate)")
        else:
            print(f"{song['artists'][0]} - {song['name']}: Downloading")
            with open(name, "w", encoding="utf-8") as f:
                f.write("audio")
            print(f'Downloaded "{song["artists"][0]} - {song["name"]}": https://music.youtube.com/watch?v=x{i}')
        print(f"{i}/{len(playlist)} complete")
        if os.environ.get("FAKE_FAIL_AFTER") and i >= int(os.environ["FAKE_FAIL_AFTER"]):
            # like spotDL crashing part-way: no playlist file, no saved state
            print("AudioProviderError: YT-DLP download error - https://music.youtube.com/watch?v=x", flush=True)
            return 1

    if "--m3u" in args:  # like spotDL: a playlist file listing the songs in playlist order
        with open(args[args.index("--m3u") + 1], "w", encoding="utf-8") as f:
            f.write("".join(file_for(song) + "\n" for song in playlist))

    with open(state_path, "w", encoding="utf-8") as f:
        json.dump({"type": "sync", "query": ["https://open.spotify.com/playlist/x"], "songs": playlist}, f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
