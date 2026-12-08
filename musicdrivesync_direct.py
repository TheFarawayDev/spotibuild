"""SpotiBuild's own song finder/downloader: no Spotify API (and so no Spotify keys or
rate limits) needed.

SpotiBuild reads a playlist's songs (title, artists, length) from Spotify's public
embed page, then this helper finds each song on YouTube Music and downloads it.
It runs with the Python that spotDL is installed in, because that environment
already has (and keeps up to date) everything it needs: yt-dlp, ytmusicapi and
mutagen. SpotiBuild writes HELPER_SOURCE to a temporary file and runs it.

Input (JSON on stdin):
  {"folder": ..., "format": "mp3", "bitrate": "320k", "ffmpeg": ..., "deno": ...,
   "cookie_file": ..., "threads": 4, "album": "Playlist name or null",
   "tracks": [{"id": ..., "title": ..., "artists": [...], "duration": ms,
               "file": "Artist - Title.mp3", "position": 1}, ...]}
Output: lines in spotDL's style ("Artist - Title: Downloading",
'Downloaded "Artist - Title": url', "3/10 complete", "LookupError: ..."), so the
window and the terminal show progress exactly as they do for spotDL.
"""

HELPER_SOURCE = r'''
import concurrent.futures
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request

job = json.load(sys.stdin)
try:
    from ytmusicapi import YTMusic
    import yt_dlp
except ImportError as exc:
    print(f"ERROR: SpotiBuild's own finder needs spotDL's helpers: {exc}", flush=True)
    sys.exit(3)

lock = threading.Lock()
done = 0
total = len(job["tracks"])
_yt = threading.local()


def say(line):
    with lock:
        print(line, flush=True)


def ytm():
    if not hasattr(_yt, "client"):
        _yt.client = YTMusic()
    return _yt.client


def norm(text):
    text = re.sub(r"\(.*?\)|\[.*?\]", " ", (text or "").lower())   # (feat. ...), [Remastered]
    return re.sub(r"[^a-z0-9 ]+", "", text).strip()


def score(track, result):
    title = difflib.SequenceMatcher(None, norm(track["title"]), norm(result.get("title"))).ratio()
    their = " ".join(a.get("name", "") for a in (result.get("artists") or []))
    artist = max((difflib.SequenceMatcher(None, norm(a), norm(their)).ratio() for a in track["artists"]),
                 default=0.0)
    if any(norm(a) and norm(a) in norm(their) for a in track["artists"]):
        artist = max(artist, 0.95)
    length = 0.6
    if track.get("duration") and result.get("duration_seconds"):
        diff = abs(result["duration_seconds"] - track["duration"] / 1000)
        length = max(0.0, 1 - diff / 25)
    return 0.45 * title + 0.3 * artist + 0.25 * length


def find(track):
    query = f'{", ".join(track["artists"])} - {track["title"]}'
    best, best_score = None, 0.0
    for kind, penalty in (("songs", 0.0), ("videos", 0.06)):
        try:
            results = ytm().search(query, filter=kind, limit=6)
        except Exception:
            results = []
        for result in results[:6]:
            if not result.get("videoId"):
                continue
            value = score(track, result) - penalty
            if value > best_score:
                best, best_score = result, value
        if best_score >= 0.78:
            break
    return best if best_score >= 0.62 else None


def spotify_details(track_id):
    """(cover jpeg bytes, album, year) from the song's public Spotify page."""
    try:
        req = urllib.request.Request(f"https://open.spotify.com/track/{track_id}",
                                     headers={"User-Agent": "Mozilla/5.0 (SpotiBuild)"})
        page = urllib.request.urlopen(req, timeout=12).read(800_000).decode("utf-8", "replace")
    except Exception:
        return None, None, None
    album = year = cover = None
    m = re.search(r'<meta property="og:description" content="([^"]*)"', page)
    if m:
        parts = [p.strip() for p in m.group(1).replace("&#x27;", "'").replace("&amp;", "&").split("·")]
        if "Song" in parts:
            i = parts.index("Song")
            album = parts[i - 1] if i >= 2 else None
            year = parts[i + 1] if i + 1 < len(parts) else None
    m = re.search(r'<meta property="og:image" content="([^"]+)"', page)
    if m:
        try:
            req = urllib.request.Request(m.group(1), headers={"User-Agent": "Mozilla/5.0 (SpotiBuild)"})
            cover = urllib.request.urlopen(req, timeout=12).read(3_000_000)
        except Exception:
            cover = None
    return cover, album, year


def ffmpeg_args(src):
    fmt, rate = job["format"], job.get("bitrate") or "auto"
    fixed = rate not in ("auto", "disable")
    src_ext = os.path.splitext(src)[1].lower()
    if fmt == "mp3":
        return ["-c:a", "libmp3lame"] + (["-b:a", rate] if fixed else ["-q:a", "0"])
    if fmt == "flac":
        return ["-c:a", "flac", "-sample_fmt", "s16", "-ar", "44100"]
    if fmt == "wav":
        return ["-c:a", "pcm_s16le", "-ar", "44100"]
    if fmt == "m4a":
        return ["-c:a", "copy"] if (src_ext == ".m4a" and not fixed) else ["-c:a", "aac", "-b:a", rate if fixed else "256k"]
    if fmt == "opus":
        return ["-c:a", "copy"] if (src_ext == ".webm" and not fixed) else ["-c:a", "libopus", "-b:a", rate if fixed else "160k"]
    return ["-c:a", "libvorbis", "-q:a", "6"]  # ogg


def tag(path, track, cover, album, year):
    from mutagen.flac import FLAC, Picture
    artists, title = track["artists"], track["title"]
    album = job.get("album") or album
    pos = str(track.get("position") or "")
    ext = os.path.splitext(path)[1].lower()
    if ext == ".mp3":
        from mutagen.id3 import APIC, ID3, TALB, TDRC, TIT2, TPE1, TPE2, TRCK
        tags = ID3()
        tags.add(TIT2(encoding=3, text=title))
        tags.add(TPE1(encoding=3, text=artists))
        if album:
            tags.add(TALB(encoding=3, text=album))
            tags.add(TPE2(encoding=3, text="Various Artists" if job.get("album") else artists[0]))
        if year:
            tags.add(TDRC(encoding=3, text=year))
        if job.get("album") and pos:
            tags.add(TRCK(encoding=3, text=pos))
        if cover:
            tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover))
        tags.save(path, v2_version=3)
    elif ext == ".flac":
        f = FLAC(path)
        f["title"], f["artist"] = title, artists
        if album:
            f["album"] = album
        if year:
            f["date"] = year
        if cover:
            pic = Picture()
            pic.type, pic.mime, pic.data = 3, "image/jpeg", cover
            f.add_picture(pic)
        f.save()
    elif ext == ".m4a":
        from mutagen.mp4 import MP4, MP4Cover
        f = MP4(path)
        f["\xa9nam"], f["\xa9ART"] = [title], [", ".join(artists)]
        if album:
            f["\xa9alb"] = [album]
        if year:
            f["\xa9day"] = [year]
        if cover:
            f["covr"] = [MP4Cover(cover, imageformat=MP4Cover.FORMAT_JPEG)]
        f.save()
    elif ext in (".opus", ".ogg"):
        import base64
        from mutagen import File
        f = File(path)
        if f is not None:
            f["title"], f["artist"] = [title], artists
            if album:
                f["album"] = [album]
            if cover:
                pic = Picture()
                pic.type, pic.mime, pic.data = 3, "image/jpeg", cover
                f["metadata_block_picture"] = [base64.b64encode(pic.write()).decode("ascii")]
            f.save()


def work(track):
    global done
    label = f'{", ".join(track["artists"])} - {track["title"]}'
    tmp = tempfile.mkdtemp(prefix="spotibuild-")
    try:
        say(f"{label}: Searching")
        hit = find(track)
        if hit is None:
            say(f"LookupError: No results found for song: {label}")
            return
        url = f"https://music.youtube.com/watch?v={hit['videoId']}"
        say(f"{label}: Downloading")
        opts = {"format": "bestaudio/best", "outtmpl": os.path.join(tmp, "%(id)s.%(ext)s"), "quiet": True,
                "no_warnings": True, "noplaylist": True, "noprogress": True, "retries": 3}
        if job.get("cookie_file"):
            opts["cookiefile"] = job["cookie_file"]
        if job.get("deno"):
            opts["js_runtimes"] = {"deno": {"path": job["deno"]}}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                src = ydl.prepare_filename(info)
        except Exception as exc:
            if "js_runtimes" in opts and "js_runtimes" in str(exc):  # older yt-dlp
                opts.pop("js_runtimes")
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=True)
                    src = ydl.prepare_filename(info)
            else:
                raise
        if not os.path.isfile(src):
            found = [os.path.join(tmp, n) for n in os.listdir(tmp)]
            src = found[0] if found else src
        say(f"{label}: Converting")
        ext = "." + job["format"]
        out = os.path.join(tmp, "out" + ext)
        cmd = [job["ffmpeg"], "-y", "-hide_banner", "-loglevel", "error", "-i", src, "-vn",
               "-map_metadata", "-1"] + ffmpeg_args(src) + [out]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError("FFmpeg: " + (result.stderr or "").strip()[-300:])
        say(f"{label}: Embedding metadata")
        cover, album, year = spotify_details(track["id"])
        try:
            tag(out, track, cover, album, year)
        except Exception as exc:
            say(f"Couldn't add song details to {label}: {exc}")
        shutil.move(out, os.path.join(job["folder"], track["file"]))
        say(f'Downloaded "{label}": {url}')
    except Exception as exc:
        say(f"YT-DLP download error: {label}: {str(exc).splitlines()[0][:300]}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        with lock:
            done += 1
            print(f"{done}/{total} complete", flush=True)


with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(job.get("threads") or 4))) as pool:
    list(pool.map(work, job["tracks"]))
'''
