"""Stands in for SpotiBuild's own finder in tests: reads the job from stdin, "downloads"
each song by writing a small file, and prints spotDL-style progress lines."""
import json
import os
import sys

job = json.load(sys.stdin)
total = len(job["tracks"])
for i, track in enumerate(job["tracks"], 1):
    label = f'{", ".join(track["artists"])} - {track["title"]}'
    print(f"{label}: Downloading", flush=True)
    if "Missing" in track["title"]:
        print(f"LookupError: No results found for song: {label}", flush=True)
    else:
        with open(os.path.join(job["folder"], track["file"]), "wb") as f:
            f.write(b"audio")
        print(f'Downloaded "{label}": https://music.youtube.com/watch?v=x{i}', flush=True)
    print(f"{i}/{total} complete", flush=True)
