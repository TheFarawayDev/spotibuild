"""Stands in for SpotiBuild's helper for YouTube / SoundCloud in tests.

List jobs ({"mode": "list"}) answer from $FAKE_MEDIA (JSON: url -> listing).
Download jobs write a small file per song and print spotDL-style lines; songs whose
title contains "Blocked" fail like a YouTube bot check."""
import json
import os
import sys

job = json.load(sys.stdin)
if job.get("mode") == "list":
    known = json.loads(os.environ.get("FAKE_MEDIA", "{}"))
    out = []
    for url in job["urls"]:
        out.append(dict(known[url], url=url) if url in known else {"url": url, "error": "Video unavailable"})
    print("SPOTIBUILD_JSON " + json.dumps(out), flush=True)
    sys.exit(0)
total = len(job["tracks"])
for i, track in enumerate(job["tracks"], 1):
    label = f'{", ".join(track["artists"])} - {track["title"]}'
    print(f"{label}: Downloading", flush=True)
    if "Blocked" in track["title"]:
        print(f"YT-DLP download error: {label}: ERROR: [youtube] x: Sign in to confirm you’re not a bot", flush=True)
    else:
        assert track.get("url"), track  # linked songs are downloaded from their link, no search
        with open(os.path.join(job["folder"], track["file"]), "wb") as f:
            f.write(b"audio")
        print(f'Downloaded "{label}": {track["url"]}', flush=True)
    print(f"{i}/{total} complete", flush=True)
