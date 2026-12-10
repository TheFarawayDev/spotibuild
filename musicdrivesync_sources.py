"""Music from more places than Spotify, and playlists built on the player.

  * YouTube and YouTube Music playlists, and SoundCloud playlists ("sets") and
    artist pages: listed with yt-dlp, then each song is downloaded straight from
    its link, converted to the drive's format and tagged (title, artist, cover).
  * Single songs from YouTube / SoundCloud links: kept together in a collection
    playlist ("Singles" unless you name it), one folder, one player playlist.
  * Playlists built on the player: pick songs already on the drive, from any of
    its playlists; SpotiBuild writes the player's playlist file (.m3u) for them.
    No song is copied twice.

yt-dlp comes with spotDL, so this runs with spotDL's Python, through the same
helper as SpotiBuild's own finder (musicdrivesync_direct).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import playlist_drive_sync as core

KIND_NAMES = {"": "Spotify", "spotify": "Spotify", "youtube": "YouTube", "soundcloud": "SoundCloud",
              "links": "Song links", "custom": "Made on the player"}
MEDIA_NAME = ".mds_media.json"  # per folder: the songs a YouTube/SoundCloud playlist had last time
ENV_LIST = "MUSICDRIVESYNC_LIST"  # tests: a command (JSON list) that answers list jobs

_YT_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")
_YT_LIST = re.compile(r"[?&]list=([A-Za-z0-9_-]{10,})")
_YT_VIDEO = re.compile(r"(?:youtube(?:-nocookie)?\.com/(?:watch\?(?:[^#\s]*&)?v=|shorts/|live/|embed/|v/)"
                       r"|youtu\.be/)([A-Za-z0-9_-]{11})")
_SC = re.compile(r"(?:https?://)?(?:www\.|m\.)?((?:on\.)?soundcloud\.com/[^\s?#]+)", re.I)
_SC_PAGES = {"tracks", "likes", "reposts", "albums", "sets", "popular-tracks", "toptracks"}


def kind_name(playlist: core.Playlist) -> str:
    return KIND_NAMES.get(playlist.kind, "Spotify")


# --------------------------------------------------------------------------- links

@dataclass
class Link:
    kind: str              # "spotify", "youtube" or "soundcloud"
    single: Optional[bool]  # one song (True), a playlist (False), or not known until looked up
    url: str               # tidy form of the link
    key: str               # what makes it the same playlist / song
    song_url: str = ""     # a song opened inside a playlist: the song on its own

    @property
    def source(self) -> str:
        return KIND_NAMES.get(self.kind, self.kind)


def parse_link(text: str) -> Optional[Link]:
    """Spotify, YouTube (Music) or SoundCloud link → Link, or None."""
    text = (text or "").strip()
    pid = core.parse_playlist_id(text)
    if pid:
        return Link("spotify", False, core.canonical_url(pid), pid)
    lower = text.lower()
    if any(h in lower for h in _YT_HOSTS):
        music = "music.youtube.com" in lower
        lst, vid = _YT_LIST.search(text), _YT_VIDEO.search(text)
        # RD… lists are endless "mixes" YouTube makes up as you listen: not a playlist to keep
        host = "music.youtube.com" if music else "www.youtube.com"
        if lst and not lst.group(1).startswith("RD"):
            song = f"https://{host}/watch?v={vid.group(1)}" if vid else ""
            return Link("youtube", False, f"https://{host}/playlist?list={lst.group(1)}", lst.group(1), song)
        if vid:
            return Link("youtube", True, f"https://{host}/watch?v={vid.group(1)}", vid.group(1))
        return None
    m = _SC.search(text)
    if m:
        path = m.group(1).rstrip("/")
        url = "https://" + path
        if path.lower().startswith("on.soundcloud.com"):
            return Link("soundcloud", None, url, path.lower())  # short link: looked up to tell
        parts = path.split("/")[1:]
        if not parts or not parts[0]:
            return None
        if len(parts) >= 3 and parts[1] == "sets":
            return Link("soundcloud", False, url, "/".join(parts[:3]).lower())
        if len(parts) == 2 and parts[1] not in _SC_PAGES:
            return Link("soundcloud", True, url, "/".join(parts).lower())
        return Link("soundcloud", False, url, "/".join(parts).lower())  # an artist's tracks, likes…
    return None


def link_key(playlist: core.Playlist) -> str:
    link = parse_link(playlist.url)
    return f"{link.kind}:{link.key}" if link else ""


def find_existing(cfg: core.DriveConfig, link: Link) -> Optional[core.Playlist]:
    key = f"{link.kind}:{link.key}"
    for p in cfg.playlists:
        if p.kind in ("youtube", "soundcloud", "") and link_key(p) == key:
            return p
        if p.kind == "links" and link.single and any(
                (parse_link(u) and f"{parse_link(u).kind}:{parse_link(u).key}" == key) for u in p.songs):
            return p
    return None


def collections(cfg: core.DriveConfig) -> list[core.Playlist]:
    return [p for p in cfg.playlists if p.kind == "links"]


# --------------------------------------------------------------------------- looking links up

def lookup(tools: Optional[core.Tools], urls: list[str], timeout: int = 180) -> list[dict]:
    """Read YouTube / SoundCloud links without downloading (see the helper's list mode).
    One dict per link: title, single, thumbnail, entries[] or error."""
    if not urls:
        return []
    job = {"mode": "list", "urls": urls, "deno": core.find_deno()}
    override = os.environ.get(ENV_LIST, "").strip()
    workdir = Path(tempfile.mkdtemp(prefix="spotibuild-"))
    try:
        if override:
            cmd = json.loads(override)
        else:
            if tools is None:
                return [{"url": u, "error": "spotDL isn't set up yet (Setup & tools)."} for u in urls]
            cmd = core.finder_command(tools, workdir)
            if not cmd:
                return [{"url": u, "error": "spotDL's Python wasn't found."} for u in urls]
        try:
            r = subprocess.run(cmd, input=json.dumps(job), capture_output=True, text=True, timeout=timeout,
                               encoding="utf-8", errors="replace", creationflags=core.NO_WINDOW,
                               env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"))
        except (OSError, subprocess.SubprocessError) as exc:
            return [{"url": u, "error": str(exc)} for u in urls]
        for line in (r.stdout or "").splitlines():
            if line.startswith("SPOTIBUILD_JSON "):
                try:
                    data = json.loads(line[len("SPOTIBUILD_JSON "):])
                    if isinstance(data, list):
                        return data
                except ValueError:
                    break
        why = ((r.stderr or "") + (r.stdout or "")).strip().splitlines()
        return [{"url": u, "error": why[-1][:200] if why else "Couldn't read the link."} for u in urls]
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


_NOISE = re.compile(
    r"\s*[\(\[](?:official\s*(?:music\s*)?(?:video|audio|lyric(?:s)?\s*video|visuali[sz]er)|"
    r"(?:lyric|lyrics)(?:\s*video)?|audio(?:\s*only)?|visuali[sz]er|music\s*video|mv|hd|hq|4k|"
    r"free\s*download)[\)\]]", re.I)


def clean_song(title: str, artist: str) -> tuple[str, list[str]]:
    """Title and artists from a video / track title: drops "(Official Video)" and the like,
    " - Topic" channel names, and splits "Artist - Song" titles."""
    title = _NOISE.sub("", (title or "").strip())
    title = re.sub(r"\s*\|\s*[^|]*$", "", title) if "|" in title else title  # "Song | Channel extras"
    artist = re.sub(r"\s*-\s*Topic$", "", (artist or "").strip())
    artist = re.sub(r"(?i)vevo$", "", artist).strip() or artist
    if " - " in title:
        left, right = [x.strip() for x in title.split(" - ", 1)]
        if left and right:
            artist, title = left, right
    title = re.sub(r"\s{2,}", " ", title).strip(" -") or "Untitled"
    artists = [a.strip() for a in re.split(r"\s*,\s*|\s+(?:feat\.?|ft\.?)\s+", artist) if a.strip()]
    return title, artists or ["Unknown Artist"]


def _covers(entry: dict, kind: str) -> list[str]:
    out = []
    vid = entry.get("id") or ""
    if kind == "youtube" and re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
        out += [f"https://i.ytimg.com/vi/{vid}/maxresdefault.jpg", f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"]
    thumb = entry.get("thumbnail") or ""
    if thumb.startswith("http"):
        if "sndcdn.com" in thumb:  # SoundCloud: ask for the big square version
            thumb = re.sub(r"-(?:large|t\d+x\d+|crop|small|badge|tiny|mini)\.", "-t500x500.", thumb)
        out.append(thumb)
    return out


# --------------------------------------------------------------------------- adding

def add_from_link(cfg: core.DriveConfig, link: Link, title: Optional[str], folder: str,
                  single: Optional[bool] = None) -> core.Playlist:
    """Put a link on the drive: a playlist gets its own folder; a single song joins the
    collection named `folder` (made if needed)."""
    single = link.single if single is None else single
    if link.kind == "spotify":
        return core.create_playlist(cfg, link.key, title, folder)
    if single:
        name = (folder or "Singles").strip() or "Singles"
        for p in collections(cfg):
            if p.folder.lower() == core.safe_folder_name(name).lower() or p.name.lower() == name.lower():
                if link.url not in p.songs:
                    p.songs.append(link.url)
                    cfg.save()
                return p
        chosen = core.unique_folder(cfg, core.safe_folder_name(name))
        playlist = core.Playlist(url=f"links:{chosen}", folder=chosen, name=name, added=core.now_stamp(),
                                 kind="links", songs=[link.url])
    else:
        chosen = core.unique_folder(cfg, core.safe_folder_name(folder or title or link.source))
        playlist = core.Playlist(url=link.url, folder=chosen, name=title or chosen, added=core.now_stamp(),
                                 kind=link.kind)
    cfg.playlists.append(playlist)
    cfg.playlist_dir(playlist).mkdir(parents=True, exist_ok=True)
    cfg.save()
    return playlist


# --------------------------------------------------------------------------- syncing YouTube / SoundCloud

def media_sync(tools: core.Tools, cfg: core.DriveConfig, playlist: core.Playlist, ui: core.ConsoleUI,
               settings: Optional[core.AppSettings]) -> bool:
    """Download what's new in a YouTube / SoundCloud playlist (or a collection of song
    links), keep the playlist order for players, and handle songs that left it."""
    folder = cfg.playlist_dir(playlist)
    folder.mkdir(parents=True, exist_ok=True)
    ui.header(f"Syncing: {playlist.name}")
    ui.info(f"Folder: {folder}")
    old = core.read_json(folder / MEDIA_NAME)
    old_tracks = old.get("tracks", []) if isinstance(old, dict) else []
    by_id = {t.get("id"): t for t in old_tracks if isinstance(t, dict) and t.get("id")}
    by_source = {t.get("source"): t for t in old_tracks if isinstance(t, dict) and t.get("source")}

    # 1. What's in it now
    entries: list[dict] = []
    if playlist.kind == "links":
        unknown = [u for u in playlist.songs if u not in by_source]
        found = {r.get("url"): r for r in lookup(tools, unknown)} if unknown else {}
        for url in playlist.songs:
            if url in by_source:
                entries.append(dict(by_source[url]))
                continue
            info = found.get(url) or {"error": "not looked up"}
            if info.get("error") or not info.get("entries"):
                ui.warn(f"Couldn't read the song link {url}: {info.get('error') or 'no song found'}")
                continue
            e = dict(info["entries"][0])
            e["source"] = url
            entries.append(e)
        what = "song link" + ("s" if len(playlist.songs) != 1 else "")
    else:
        listing = lookup(tools, [playlist.url])
        info = listing[0] if listing else {"error": "no answer"}
        if info.get("error"):
            ui.err(f"Couldn't read the {kind_name(playlist)} playlist: {info['error']}")
            return False
        entries = [e for e in info.get("entries", []) if isinstance(e, dict)]
        what = f"{kind_name(playlist)} playlist"
        if cfg.save_cover and info.get("thumbnail") and not ui.cancelled:
            _save_cover(folder, info["thumbnail"], playlist.kind)
    gone_now = [e for e in entries if e.get("unavailable")]
    entries = [e for e in entries if not e.get("unavailable") and e.get("url")]
    if gone_now:
        ui.warn(f"{len(gone_now)} song(s) in it are private or deleted, so they're skipped.")

    # 2. File names: a song keeps the name it had; new songs are named like Spotify songs
    total = len(entries)
    used: set[str] = set()
    for i, e in enumerate(entries, 1):
        e["position"] = i
        prev = by_id.get(e.get("id")) or {}
        if prev.get("file") and (folder / prev["file"]).is_file() and \
                Path(prev["file"]).suffix.lower() == "." + cfg.audio_format:
            e["file"], e["title"], e["artists"] = prev["file"], prev.get("title", e.get("title")), \
                prev.get("artists") or [e.get("artist") or "Unknown Artist"]
        else:
            title, artists = clean_song(e.get("title", ""), e.get("artist", ""))
            e["title"], e["artists"] = title, artists
            name = core.direct_file_name(cfg, {"title": title, "artists": artists}, i, total)
            stem, ext = Path(name).stem, Path(name).suffix
            n = 2
            while name.lower() in used:  # two different videos with the same name
                name = f"{stem} ({n}){ext}"
                n += 1
            e["file"] = name
        used.add(e["file"].lower())
    try:
        present = {p.name.lower() for p in folder.iterdir() if p.is_file()}
    except OSError:
        present = set()
    missing = [e for e in entries if e["file"].lower() not in present]
    ui.info(f"Found {total} songs in the {what}; {len(missing)} to download.")

    # 3. Download what's missing
    code = 0
    if missing and not ui.cancelled:
        tracks = [{"id": e.get("id") or e["url"], "url": e["url"], "title": e["title"], "artists": e["artists"],
                   "file": e["file"], "position": e["position"], "covers": _covers(e, _kind_of(e, playlist)),
                   "crop": "youtube" if _kind_of(e, playlist) == "youtube" else ""} for e in missing]
        job = core.finder_job(tools, cfg, playlist, folder, settings, tracks)
        code = core.run_finder(tools, folder, ui, job)

    # 4. Remember it, keep the order, and deal with songs that left
    try:
        present = {p.name.lower() for p in folder.iterdir() if p.is_file()}
    except OSError:
        present = set()
    have = [e for e in entries if e["file"].lower() in present]
    keep = ("id", "url", "title", "artists", "file", "source")
    try:
        core.write_json_atomic(folder / MEDIA_NAME, {"url": playlist.url, "kind": playlist.kind,
                                                     "tracks": [{k: e.get(k) for k in keep} for e in entries],
                                                     "checked": core.now_stamp()})
    except OSError:
        pass
    _save_order(folder, [e["file"] for e in have])
    still = {e.get("id") for e in entries}
    left = [t for t in old_tracks if t.get("id") not in still and t.get("file")]
    if left and playlist.kind != "links":
        if cfg.removed_songs == "delete":
            removed = 0
            for t in left:
                try:
                    (folder / t["file"]).unlink()
                    removed += 1
                except OSError:
                    pass
            if removed:
                ui.info(f"Removed {removed} song(s) that left the {kind_name(playlist)} playlist.")
        else:
            ui.info(f"{len(left)} song(s) left the {kind_name(playlist)} playlist; they stay on the drive "
                    "(Settings › This drive › Removed songs).")
    playlist.last_synced = core.now_stamp()
    cfg.save()
    done = len(have) == total and code == 0 and not ui.cancelled
    if not ui.cancelled:
        if done:
            ui.ok(f"{total} songs in the {what}, all on the drive.")
        core.prepare_for_player(cfg, playlist, folder, ui)
    return done


def _kind_of(entry: dict, playlist: core.Playlist) -> str:
    if playlist.kind != "links":
        return playlist.kind
    link = parse_link(entry.get("source") or entry.get("url") or "")
    return link.kind if link else ""


def _save_order(folder: Path, files: list[str]) -> None:
    """The playlist order, where the MP3-player tidy-up looks for it."""
    state = core.read_json(folder / core.QUICK_NAME)
    state = state if isinstance(state, dict) else {}
    state["order"] = files
    try:
        core.write_json_atomic(folder / core.QUICK_NAME, state)
    except OSError:
        pass


def _save_cover(folder: Path, url: str, kind: str) -> None:
    target = folder / core.COVER_NAMES[0]
    try:
        import time

        if target.is_file() and time.time() - target.stat().st_mtime < 7 * 86400:
            return
    except OSError:
        pass
    data = core._http_get(url, limit=4_000_000)
    if not data:
        return
    try:
        from PIL import Image
        import io

        img = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = img.size
        if kind == "youtube" and h > w * 9 / 16:  # letterboxed frame: the 16:9 middle
            ch = int(w * 9 / 16)
            img = img.crop((0, (h - ch) // 2, w, (h - ch) // 2 + ch))
            w, h = img.size
        side = min(w, h)
        img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88)
        data = buf.getvalue()
    except Exception:
        pass
    try:
        for name in core.COVER_NAMES:
            (folder / name).write_bytes(data)
    except OSError:
        pass


# --------------------------------------------------------------------------- built on the player

def drive_songs(cfg: core.DriveConfig) -> list[tuple[str, str]]:
    """Every song on the drive as (path under the music folder, playlist/folder name),
    for picking songs for a playlist built on the player."""
    names = {p.folder.lower(): p.name for p in cfg.playlists if p.kind != "custom"}
    out = []
    try:
        folders = sorted((d for d in cfg.music_root.iterdir() if d.is_dir() and not d.name.startswith(".")),
                         key=lambda d: d.name.lower())
    except OSError:
        return []
    for d in folders:
        try:
            files = sorted((f for f in d.iterdir() if f.is_file() and f.suffix.lower() in core.AUDIO_EXTS),
                           key=lambda f: f.name.lower())
        except OSError:
            continue
        seen = set()
        for f in files:
            if f.stem.lower() in seen:  # the same song in two formats: show it once
                continue
            seen.add(f.stem.lower())
            out.append((f"{d.name}/{f.name}", names.get(d.name.lower(), d.name)))
    return out


def resolve_song(cfg: core.DriveConfig, rel: str) -> Optional[Path]:
    """A saved song path, or the same song in another format if the drive's format changed."""
    path = cfg.music_root / rel
    if path.is_file():
        return path
    try:
        for f in path.parent.iterdir():
            if f.stem.lower() == path.stem.lower() and f.suffix.lower() in core.AUDIO_EXTS:
                return f
    except OSError:
        pass
    return None


def custom_songs(cfg: core.DriveConfig, playlist: core.Playlist) -> tuple[list[Path], int]:
    """(songs that are on the drive, in order; how many are missing)."""
    found, missing = [], 0
    for rel in playlist.songs:
        path = resolve_song(cfg, rel)
        if path:
            found.append(path)
        else:
            missing += 1
    return found, missing


def create_custom(cfg: core.DriveConfig, name: str, songs: list[str]) -> core.Playlist:
    chosen = core.unique_folder(cfg, core.safe_folder_name(name or "My playlist"))
    playlist = core.Playlist(url=f"custom:{chosen}", folder=chosen, name=name or chosen, added=core.now_stamp(),
                             kind="custom", songs=list(songs))
    cfg.playlists.append(playlist)
    cfg.save()
    return playlist


def sync_custom(cfg: core.DriveConfig, playlist: core.Playlist, ui: core.ConsoleUI, quiet: bool = False) -> bool:
    """Write the player's playlist file for a playlist built on the player."""
    found, missing = custom_songs(cfg, playlist)
    # follow songs that changed format, so the saved list stays right
    rels = []
    for path in found:
        try:
            rels.append(path.relative_to(cfg.music_root).as_posix())
        except ValueError:
            pass
    if missing == 0 and rels != playlist.songs:
        playlist.songs = rels
    if not quiet:
        ui.header(f"Updating: {playlist.name}")
    target = core.player_playlist_path(cfg, playlist)
    if not found:
        try:
            target.unlink()
        except OSError:
            pass
        if not quiet:
            ui.warn(f"“{playlist.name}” has no songs on the drive yet.")
        return not missing
    written = write_paths_playlist(cfg, target, found)
    playlist.last_synced = core.now_stamp()
    cfg.save()
    if not quiet:
        ui.ok(f"{len(found)} songs in “{playlist.name}” · playlist file {target.name}"
              + (" (updated)" if written else ""))
    if missing:
        ui.warn(f"{missing} song(s) in “{playlist.name}” aren't on the drive any more; "
                "they come back if their playlist downloads them again.")
    return True


def write_paths_playlist(cfg: core.DriveConfig, target: Path, songs: list[Path]) -> bool:
    """A player playlist file listing songs anywhere on the drive (paths from the top of
    the drive, backslashes, CRLF: what basic MP3 players and car stereos read)."""
    lines = []
    root = cfg.root.resolve()
    for path in songs:
        try:
            lines.append("\\".join(path.resolve().relative_to(root).parts))
        except (OSError, ValueError):
            continue
    if not lines:
        return False
    text = "\r\n".join(lines) + "\r\n"
    try:
        data = text.encode("cp1252")
    except UnicodeEncodeError:
        data = text.encode("utf-8-sig")
    try:
        if target.is_file() and target.read_bytes() == data:
            return False
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
        return True
    except OSError:
        return False
