"""Checks the engine in "capture" mode (what the window uses): spotDL output is
read line by line, sorted, and turned into progress. Standard library only.

Run:  python tests/test_engine.py
"""

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import playlist_drive_sync as core  # noqa: E402


class RecordingUI:
    capture = True
    interactive = True

    def __init__(self, answer=True):
        self.cancelled = False
        self.answer = answer
        self.lines, self.kinds, self.progress_calls, self.questions = [], [], [], []

    def header(self, t): self.lines.append(("header", t))
    def info(self, t): self.lines.append(("info", t))
    def ok(self, t): self.lines.append(("ok", t))
    def warn(self, t): self.lines.append(("warn", t))
    def err(self, t): self.lines.append(("err", t))
    def output(self, line, kind): self.kinds.append((kind, line))
    def progress(self, done, total): self.progress_calls.append((done, total))
    def playlist_started(self, i, n, p): pass
    def set_process(self, proc): pass

    def confirm(self, prompt, default=False, details=None, danger=False):
        self.questions.append((prompt, details))
        return self.answer


def song(n):
    return {"url": f"https://open.spotify.com/track/{n:022d}", "name": f"Song {n}", "artists": ["Artist"]}


def main() -> int:
    # Pure helpers
    assert core.parse_playlist_id("spotify:playlist:37i9dQZF1DXcBWIGoYBM5M") == "37i9dQZF1DXcBWIGoYBM5M"
    assert core.parse_playlist_id("https://open.spotify.com/track/37i9dQZF1DXcBWIGoYBM5M") is None
    assert core.safe_folder_name('AC/DC: "Best" *hits*?. ') == "AC_DC_ _Best_ _hits__"
    assert core.safe_folder_name("con") == "_con"
    assert core.classify_spotdl_line("3/10 complete") == "progress"
    assert core.classify_spotdl_line('Downloaded "A - B": https://x') == "downloaded"
    assert core.classify_spotdl_line("A - B: Converting") == "song"
    assert core.classify_spotdl_line("LookupError: No results found for song: A - B") == "error"
    assert core.classify_spotdl_line("Your application has reached a rate/request limit.") == "ratelimit"
    print("[ok] helpers")

    work = Path(tempfile.mkdtemp(prefix="mds-engine-"))
    plist = work / "playlist.json"
    os.environ["FAKE_PLAYLIST"] = str(plist)
    tools = core.Tools([sys.executable, str(HERE / "fake_spotdl.py")], "4.6.0", sys.executable)

    cfg = core.DriveConfig.load(work)
    assert cfg.is_new
    cfg.initialize("Music", "m4a")
    pl = core.create_playlist(cfg, "37i9dQZF1DXcBWIGoYBM5M", "Chill Mix", "Chill Mix")
    folder = cfg.playlist_dir(pl)

    plist.write_text(json.dumps([song(1), song(2)]))
    ui = RecordingUI()
    assert core.sync_many(tools, cfg, [pl], False, False, ui)
    assert sorted(p.name for p in folder.glob("*.m4a")) == ["Artist - Song 1.m4a", "Artist - Song 2.m4a"]
    assert ui.progress_calls[0] == (0, 2) and ui.progress_calls[-1] == (2, 2), ui.progress_calls
    assert [k for k, _ in ui.kinds].count("downloaded") == 2, ui.kinds
    print("[ok] capture-mode sync, progress and output sorting")

    plist.write_text(json.dumps([song(2)]))
    ui = RecordingUI(answer=False)
    assert core.sync_many(tools, cfg, [pl], True, False, ui)
    assert ui.questions and ui.questions[0][1] == ["Artist - Song 1"], ui.questions
    assert (folder / "Artist - Song 1.m4a").exists()
    print("[ok] clean-up asks first and keeps files when told no")

    ui = RecordingUI(answer=True)
    assert core.sync_many(tools, cfg, [pl], True, False, ui)
    assert sorted(p.name for p in folder.glob("*.m4a")) == ["Artist - Song 2.m4a"]
    assert not (folder / core.PENDING_NAME).exists()
    print("[ok] clean-up deletes after a yes")

    reloaded = core.DriveConfig.load(work)
    assert reloaded.audio_format == "m4a" and reloaded.playlists[0].last_synced
    new = core.rename_folder(reloaded, reloaded.playlists[0], "Chill <Mix>")
    assert new == "Chill _Mix_" and (work / "Music" / "Chill _Mix_" / core.STATE_NAME).exists()
    print("[ok] config reload and folder rename")

    # Drive settings round-trip and map to spotDL options
    reloaded.bitrate, reloaded.naming, reloaded.simple_names = "320k", "title-artist", True
    reloaded.m3u, reloaded.playlist_album, reloaded.lyrics, reloaded.skip_explicit = True, True, True, True
    reloaded.removed_songs = "delete"
    reloaded.save()
    again = core.DriveConfig.load(work)
    assert (again.bitrate, again.naming, again.simple_names, again.removed_songs) == ("320k", "title-artist", True, "delete")
    cmd = core.build_spotdl_command(tools, again, again.playlists[0], work, False,
                                    core.AppSettings(threads=2, client_id="a", client_secret="b"))
    joined = " ".join(cmd)
    for flag in ("--bitrate 320k", "--restrict ascii", "--m3u Chill _Mix_.m3u8", "--playlist-numbering",
                 "--generate-lrc", "--skip-explicit", "--threads 2", "--client-id a",
                 "--output {title} - {artists}.{output-ext}", "--sync-without-deleting"):
        assert flag in joined, (flag, joined)
    print("[ok] drive settings saved on the drive and passed to spotDL")

    # "Delete automatically" cleans up without asking
    plist.write_text(json.dumps([song(2), song(3)]))
    again.naming, again.simple_names = "artist-title", False
    again.save()
    ui = RecordingUI(answer=True)
    assert core.sync_many(tools, again, again.playlists, None, False, ui)
    plist.write_text(json.dumps([song(3)]))
    ui = RecordingUI(answer=False)  # would refuse if asked
    assert core.sync_many(tools, again, again.playlists, None, False, ui)
    folder2 = again.playlist_dir(again.playlists[0])
    assert not ui.questions and not (folder2 / "Artist - Song 2.m4a").exists(), (ui.questions, list(folder2.iterdir()))
    print("[ok] auto-delete setting removes songs without asking")

    # Drive-wide "last synced" + automatic sync schedule (stored in the drive's file)
    from datetime import datetime, timedelta
    on_disk = core.DriveConfig.load(work)
    assert on_disk.last_synced and on_disk.last_result == "ok", (on_disk.last_synced, on_disk.last_result)
    assert on_disk.sync_every == core.DEFAULT_SYNC_EVERY == 5
    raw = json.loads((work / core.CONFIG_NAME).read_text())
    assert raw["last_synced"] == on_disk.last_synced and raw["sync_every"] == 5
    now = on_disk.last_synced_at()
    assert not on_disk.sync_due(now + timedelta(minutes=4))
    assert on_disk.sync_due(now + timedelta(minutes=5))
    on_disk.sync_every = 0
    assert on_disk.next_sync_at() is None and not on_disk.sync_due(now + timedelta(days=9))
    on_disk.sync_every = 60
    on_disk.save()
    assert core.DriveConfig.load(work).sync_every == 60
    assert core.human_interval(5) == "Every 5 min" and core.human_interval(0) == "Off"
    assert core.human_ago(datetime.now() - timedelta(minutes=3)) == "3 min ago"
    assert on_disk.unattended_cleanup() == (True, True)  # drive is set to delete automatically
    print("[ok] last synced time and auto-sync interval saved on the drive")

    # Cover art helpers
    page = ('<meta property="og:title" content="Road &amp; Trip"/>'
            '<meta property="og:image" content="https://i.scdn.co/image/abc"/>')
    assert core.parse_playlist_page(page) == {"title": "Road & Trip", "image": "https://i.scdn.co/image/abc"}
    try:
        import io

        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (1200, 1200), "red").save(buf, format="JPEG", progressive=True)
        small = Image.open(io.BytesIO(core.prepare_cover(buf.getvalue())))
        assert small.size == (500, 500) and not small.info.get("progressive"), (small.size, small.info)
        print("[ok] cover art resized to a player-friendly 500px baseline JPEG")
    except ImportError:
        print("[skip] Pillow not installed: cover resize test")

    # Chromebook: USB drives shared with Linux are listed
    fake = work / "cros"
    (fake / "removable" / "MP3PLAYER").mkdir(parents=True)
    (fake / "MyFiles" / "Downloads").mkdir(parents=True)
    core.CHROMEOS_REMOVABLE, core.CHROMEOS_MYFILES = fake / "removable", fake / "MyFiles"
    core.BAGUETTE_REMOVABLE, core.BAGUETTE_MYFILES = fake / "shared-removable", fake / "shared-MyFiles"
    found = list(core._chromeos_shared())
    assert found[0][1:] == ("MP3PLAYER", "USB drive") and found[1][2] == "shared folder", found
    # ChromeOS 147+ ("Baguette") shares drives under /mnt/shared instead
    (fake / "shared-removable" / "AGP-U5PL").mkdir(parents=True)
    found = list(core._chromeos_shared())
    assert ("AGP-U5PL", "USB drive") in [f[1:] for f in found], found
    print("[ok] Chromebook shared USB drives are detected (Crostini and Baguette)")

    # MP3 players (AGPTEK etc.): device profile, play order, album art
    cfg_p = core.DriveConfig(root=work)
    changed = cfg_p.apply_device("mp3player")
    assert cfg_p.is_player and cfg_p.player_order and cfg_p.small_art and cfg_p.bitrate == "320k", changed
    cfg_p.save()
    again = core.DriveConfig.load(work)
    assert again.device == "mp3player" and again.player_order and again.small_art
    cfg_p.audio_format = "flac"
    pl_p = core.Playlist(url="https://open.spotify.com/playlist/x", folder="Rally", name="Rally")
    cmd = core.build_spotdl_command(core.Tools(["spotdl"], "4.6.0", "ffmpeg"), cfg_p, pl_p, work, False)
    assert "--ffmpeg-args=-sample_fmt s16 -ar 44100" in cmd and "--m3u" in cmd, cmd
    print("[ok] MP3-player profile: settings, CD-quality FLAC, playlist file for the play order")

    folder_p = work / "Rally"
    folder_p.mkdir()
    for name in ("B - Two.mp3", "A - One.mp3", "A - One.lrc", "Z - Gone.mp3", "folder.jpg", ".sync.spotdl",
                 "._A - One.mp3"):
        (folder_p / name).write_bytes(b"x")
    (folder_p / "Rally.m3u8").write_text("B - Two.mp3\nA - One.mp3\n", encoding="utf-8")
    assert core.remove_junk(folder_p) == 1 and not (folder_p / "._A - One.mp3").exists()
    order = core.desired_order(folder_p, pl_p)
    assert order[:4] == ["B - Two.mp3", "A - One.mp3", "A - One.lrc", "Z - Gone.mp3"], order
    assert set(order) == {p.name for p in folder_p.iterdir()}, order
    before = sorted(p.name for p in folder_p.iterdir())
    core.sort_folder_for_player(folder_p, order)
    assert sorted(p.name for p in folder_p.iterdir()) == before
    assert not any(p.name.startswith(core.SORT_TMP_PREFIX) for p in work.iterdir())
    # an interrupted re-order is put back on the next sync
    tmp = work / (core.SORT_TMP_PREFIX + "Rally")
    tmp.mkdir()
    os.replace(folder_p / "B - Two.mp3", tmp / "B - Two.mp3")
    assert core.recover_sorting(work) == 1 and (folder_p / "B - Two.mp3").exists() and not tmp.exists()
    print("[ok] play order: playlist order with lyrics, nothing lost, interrupted re-order recovered")

    try:
        import io

        from mutagen.id3 import APIC, ID3
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (640, 640), "blue").save(buf, format="JPEG", progressive=True)
        mp3 = folder_p / "A - One.mp3"
        mp3.write_bytes(b"")
        tags = ID3()
        tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=buf.getvalue()))
        tags.save(mp3, v2_version=4)
        assert core.make_art_player_friendly(mp3)
        art = Image.open(io.BytesIO(ID3(mp3).getall("APIC")[0].data))
        assert max(art.size) <= 300 and not art.info.get("progressive"), (art.size, art.info)
        assert ID3(mp3).version[:2] == (2, 3)
        assert not core.make_art_player_friendly(mp3)  # already fine: left alone
        print("[ok] album art shrunk to a 300px baseline JPEG in ID3v2.3 for player screens")
    except ImportError:
        print("[skip] mutagen/Pillow not installed: album art test")

    core.is_drive_root = lambda path: True  # pretend `work` is a whole drive
    assert "FAT32" in core.filesystem_advice("NTFS", cfg_p)
    assert core.filesystem_advice("FAT32", cfg_p) == ""
    assert core.filesystem_advice("NTFS", core.DriveConfig(root=work)) == ""
    print("[ok] warns when an MP3 player's drive isn't FAT32")

    # Quick check: an unchanged playlist is confirmed without running spotDL at all
    page = 'x"uri":"spotify:track:AAAAAAAAAAAAAAAAAAAAAA" y spotify:track:BBBBBBBBBBBBBBBBBBBBBB ' \
           'spotify:track:AAAAAAAAAAAAAAAAAAAAAA'
    assert core.parse_embed_tracks(page) == ["A" * 22, "B" * 22]
    qcfg = core.DriveConfig(root=work / "quick")
    qcfg.initialize("Music", "mp3")
    qpl = core.Playlist(url="https://open.spotify.com/playlist/37i9dQZF1DX0XUsuxWHRQd", folder="Q", name="Q")
    qcfg.playlists.append(qpl)
    qdir = qcfg.playlist_dir(qpl)
    qdir.mkdir(parents=True)
    qsongs = [{"url": f"https://open.spotify.com/track/{c * 22}", "name": c} for c in "AB"]
    (qdir / core.STATE_NAME).write_text(json.dumps({"type": "sync", "query": [qpl.url], "songs": qsongs}))
    for c in "AB":
        (qdir / f"Artist - {c}.mp3").write_bytes(b"x")
    core.save_quick_state(qdir, qcfg, qsongs, True)
    real_fetch = core.fetch_track_ids
    try:
        core.fetch_track_ids = lambda pid, cached=True: ["A" * 22, "B" * 22]
        broken = core.Tools(["this-command-does-not-exist"], "4.6.0", "ffmpeg")
        assert core.sync_playlist(broken, qcfg, qpl, None, False, ui), "unchanged playlist should skip spotDL"
        assert qpl.last_synced
        core.fetch_track_ids = lambda pid, cached=True: ["A" * 22, "C" * 22]
        assert core.playlist_unchanged(qcfg, qpl, qdir) is False
        core.fetch_track_ids = lambda pid, cached=True: None
        assert core.playlist_unchanged(qcfg, qpl, qdir) is None  # can't tell: run spotDL
        # a sync started by hand always asks Spotify, however unchanged the public page looks
        assert not core.sync_playlist(broken, qcfg, qpl, None, False, RecordingUI(), quick=False)
        # Spotify's public page lags behind: once the API's last word is old, it can't prove "unchanged"
        qstate = json.loads((qdir / core.QUICK_NAME).read_text())
        qstate["verified"] = "2020-01-01T00:00:00"
        (qdir / core.QUICK_NAME).write_text(json.dumps(qstate))
        assert core.playlist_unchanged(qcfg, qpl, qdir) is None
        core.save_quick_state(qdir, qcfg, qsongs, True)
        qcfg.audio_format = "flac"  # different files wanted: never skip
        core.fetch_track_ids = lambda pid, cached=True: ["A" * 22, "B" * 22]
        assert core.playlist_unchanged(qcfg, qpl, qdir) is None
    finally:
        core.fetch_track_ids = real_fetch
    cmd = core.build_spotdl_command(core.Tools(["spotdl"], "4.6.0", "ffmpeg"), qcfg, qpl, qdir, False,
                                    core.AppSettings())
    assert "--use-cache-file" in cmd and "--preload" in cmd and cmd[cmd.index("--threads") + 1] == "8", cmd
    assert "--lyrics" in cmd and "musixmatch" not in cmd, cmd
    print("[ok] speed: unchanged playlists skip spotDL, metadata cache, preload, 8 at once, no lyrics lookups")

    # Rate limits: the right advice with or without own keys, ease off, give up on long bans
    st = core.AppSettings()
    assert "Adding your own" in core.rate_limit_message(st, 30)
    st.client_id, st.client_secret = "id", "secret"
    msg = core.rate_limit_message(st, 30)
    assert "your keys" in msg and "Adding your own" not in msg, msg
    assert "until tomorrow" in core.rate_limit_message(st, 86400)
    st.slow_until = (core.datetime.now() + core.timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S")
    args = st.spotdl_args()
    assert args[args.index("--threads") + 1] == "2", args
    print("[ok] rate limits: advice fits whether you have your own keys; fewer look-ups at once afterwards")

    # SpotiBuild's own finder: song list from the public embed page, no Spotify API
    page = ('<script id="__NEXT_DATA__" type="application/json">' + json.dumps({"props": {"pageProps": {"state": {
        "data": {"entity": {"trackList": [
            {"uri": "spotify:track:" + "D" * 22, "title": "Song: One?", "subtitle": "Alpha,\u00a0Beta", "duration": 200000},
            {"uri": "spotify:track:" + "E" * 22, "title": "Two", "subtitle": "Gamma", "duration": 180000,
             "isExplicit": True}]}}}}}}) + "</script>")
    tl = core.parse_embed_tracklist(page)
    assert [t["artists"] for t in tl] == [["Alpha", "Beta"], ["Gamma"]] and tl[1]["explicit"], tl
    dcfg = core.DriveConfig(root=work / "direct")
    dcfg.initialize("Music", "mp3")
    dpl = core.Playlist(url="https://open.spotify.com/playlist/" + "P" * 22, folder="Mix", name="Mix")
    dcfg.playlists.append(dpl)
    assert core.direct_file_name(dcfg, tl[0], 1, 2) == "Alpha, Beta - Song- One.mp3"  # like spotDL
    ddir = dcfg.playlist_dir(dpl)
    ddir.mkdir(parents=True)
    (ddir / "Gamma - Two.mp3").write_bytes(b"x")  # already on the drive: not downloaded again
    real_embed = core.fetch_embed
    os.environ[core.ENV_DIRECT] = json.dumps([sys.executable, str(HERE / "fake_direct.py")])
    try:
        core.fetch_embed = lambda pid, cached=True: ([t["id"] for t in tl], [dict(t) for t in tl])
        st = core.AppSettings(lookup="public")
        tools_any = core.Tools(["this-command-does-not-exist"], "4.6.0", "ffmpeg")
        assert core.sync_playlist(tools_any, dcfg, dpl, None, False, ui, st)
        assert sorted(p.name for p in ddir.glob("*.mp3")) == ["Alpha, Beta - Song- One.mp3", "Gamma - Two.mp3"]
        quick = json.loads((ddir / core.QUICK_NAME).read_text())
        assert quick["complete"] and quick["order"][0] == "Alpha, Beta - Song- One.mp3", quick
        # automatic mode uses it after Spotify rate-limited us
        st_auto = core.AppSettings()
        assert not core.use_own_finder(st_auto)
        st_auto.slow_until = (core.datetime.now() + core.timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%S")
        assert core.use_own_finder(st_auto)
    finally:
        core.fetch_embed = real_embed
        os.environ.pop(core.ENV_DIRECT, None)
    print("[ok] own finder: songs from Spotify's public page, spotDL-style names, existing files kept")

    # A day-long Spotify pause in the middle of a sync: said once, no spotDL errors per playlist;
    # "Spotify's API only" skips the rest, Automatic finds the songs itself.
    pcfg = core.DriveConfig(root=work / "paused")
    pcfg.initialize("Music", "mp3")
    for name in ("One", "Two", "Three"):
        pcfg.playlists.append(core.Playlist(url="https://open.spotify.com/playlist/" + name[0] * 22,
                                            folder=name, name=name))
    paused_tools = core.Tools([sys.executable, str(HERE / "fake_spotdl_paused.py")], "4.6.0", "ffmpeg")
    real_prefetch, core.prefetch_track_ids = core.prefetch_track_ids, lambda pls: None
    try:
        ui_p = RecordingUI()
        st_p = core.AppSettings(lookup="spotify")
        st_p.save = lambda: None
        assert not core.sync_many(paused_tools, pcfg, pcfg.playlists, False, True, ui_p, st_p)
        errs = [t for k, t in ui_p.lines if k == "err"]
        warns = [t for k, t in ui_p.lines if k == "warn"]
        assert sum("paused song look-ups" in t for t in errs) == 1, errs
        assert not any("code 75" in t for t in errs), errs
        assert sum("look-ups are paused until" in t for t in warns) == 2, warns
        assert [t for t in errs if t.startswith("Not synced:")] == ["Not synced: One", "Not synced: Two",
                                                                    "Not synced: Three"], errs
        assert core.use_own_finder(core.AppSettings(slow_until=st_p.slow_until))  # Automatic: own finder all day

        ui_a = RecordingUI()
        st_a = core.AppSettings(lookup="auto")
        st_a.save = lambda: None
        os.environ[core.ENV_DIRECT] = json.dumps([sys.executable, str(HERE / "fake_direct.py")])
        core.fetch_embed = lambda pid, cached=True: ([t["id"] for t in tl], [dict(t) for t in tl])
        assert core.sync_many(paused_tools, pcfg, pcfg.playlists, False, True, ui_a, st_a)
        texts = [t for _, t in ui_a.lines]
        assert sum("paused song look-ups" in t for t in texts) == 1, texts
        assert any("finds the songs itself this time" in t for t in texts), texts
        assert [t for k, t in ui_a.lines if k == "ok" and t.startswith("Synced:")] == [
            "Synced: One", "Synced: Two", "Synced: Three"], ui_a.lines
    finally:
        core.prefetch_track_ids = real_prefetch
        core.fetch_embed = real_embed
        os.environ.pop(core.ENV_DIRECT, None)
    print("[ok] Spotify pauses: explained once, API-only skips the rest, Automatic finds songs itself")

    # A sync that doesn't finish still gives the MP3 player a playlist file for what made it
    fcfg = core.DriveConfig(root=work / "partial")
    fcfg.initialize("Music", "mp3")
    fcfg.apply_device("mp3player")
    fpl = core.create_playlist(fcfg, "4" * 22, "Road Trip", "Road Trip")
    plist.write_text(json.dumps([song(n) for n in range(1, 6)]))
    os.environ["FAKE_FAIL_AFTER"] = "3"
    real_prefetch2, core.prefetch_track_ids = core.prefetch_track_ids, lambda pls: None
    try:
        ui_f = RecordingUI()
        assert not core.sync_playlist(tools, fcfg, fpl, None, False, ui_f, core.AppSettings(lookup="spotify"))
    finally:
        os.environ.pop("FAKE_FAIL_AFTER", None)
        core.prefetch_track_ids = real_prefetch2
    m3u = core.player_playlist_path(fcfg, fpl)
    assert m3u.is_file(), [t for _, t in ui_f.lines]
    listed = [ln for ln in m3u.read_bytes().decode("utf-8-sig").split("\r\n") if ln]
    assert len(listed) == 3 and all(ln.startswith("Music\\Road Trip\\") for ln in listed), listed
    assert any("already on the drive" in t for _, t in ui_f.lines), ui_f.lines
    # …and once the next sync finishes, it lists everything
    plist.write_text(json.dumps([song(n) for n in range(1, 6)]))
    assert core.sync_playlist(tools, fcfg, fpl, None, False, RecordingUI(), core.AppSettings(lookup="spotify"))
    listed = [ln for ln in m3u.read_bytes().decode("utf-8-sig").split("\r\n") if ln]
    assert len(listed) == 5, listed
    print("[ok] unfinished syncs: the player's .m3u lists the songs already on the drive")

    # The drive's format changed (M4A → MP3): old copies go once the new ones exist,
    # songs not re-downloaded yet stay, and the player's list has each song once, in order
    xcfg = core.DriveConfig(root=work / "formats")
    xcfg.initialize("Music", "m4a")
    xpl = core.create_playlist(xcfg, "5" * 22, "Mix", "Mix")
    xdir = xcfg.playlist_dir(xpl)
    for name in ("A - One.m4a", "A - Two.m4a", "A - Three.m4a", "A - One.mp3", "A - Three.mp3", "A - One.lrc"):
        (xdir / name).write_bytes(b"x")
    (xdir / core.ORDER_M3U).write_text("A - Three.m4a\nA - One.m4a\nA - Two.m4a\n")
    assert core.count_tracks(xdir) == 3  # each song once, whatever the formats
    xcfg.apply_device("mp3player")  # → MP3
    assert xcfg.audio_format == "mp3"
    ui_x = RecordingUI()
    core.prepare_for_player(xcfg, xpl, xdir, ui_x)
    left = sorted(p.name for p in xdir.iterdir() if p.suffix in (".mp3", ".m4a"))
    assert left == ["A - One.mp3", "A - Three.mp3", "A - Two.m4a"], left
    listed = [ln.split("\\")[-1] for ln in core.player_playlist_path(xcfg, xpl).read_bytes()
              .decode("utf-8-sig").split("\r\n") if ln]
    assert listed == ["A - Three.mp3", "A - One.mp3", "A - Two.m4a"], listed
    assert any("older format" in t for _, t in ui_x.lines), ui_x.lines
    print("[ok] format change: old copies replaced, one entry per song in playlist order")

    # YouTube / SoundCloud playlists, single-song links, and playlists built on the player
    import musicdrivesync_sources as src

    fake_media = json.dumps([sys.executable, str(HERE / "fake_media.py")])
    os.environ[src.ENV_LIST] = fake_media
    os.environ[core.ENV_DIRECT] = fake_media
    yt_url = "https://www.youtube.com/playlist?list=PLtestlist0001"

    def vid(n, title, channel="Some Artist - Topic"):
        return {"id": f"vid{n:08d}", "url": f"https://www.youtube.com/watch?v=vid{n:08d}", "title": title,
                "artist": channel, "duration": 200, "thumbnail": None}

    listing = {yt_url: {"single": False, "title": "Gym Mix", "thumbnail": None, "entries": [
        vid(1, "First Song"), vid(2, "Other Band - Second Song (Official Video)", "OtherBandVEVO"),
        {"id": "gone0000001", "url": "https://www.youtube.com/watch?v=gone0000001", "title": "[Deleted video]",
         "artist": "", "unavailable": True}]},
        "https://soundcloud.com/dj/track-one": {"single": True, "title": "Track One", "entries": [
            {"id": "123", "url": "https://soundcloud.com/dj/track-one", "title": "Track One", "artist": "DJ Foo"}]},
        "https://www.youtube.com/watch?v=single00001": {"single": True, "title": "Lone Song", "entries": [
            vid(9, "Solo Act - Lone Song")]}}
    os.environ["FAKE_MEDIA"] = json.dumps(listing)
    mcfg = core.DriveConfig(root=work / "media")
    mcfg.initialize("Music", "mp3")
    mcfg.apply_device("mp3player")
    mtools = core.Tools(["spotdl"], "4.6.0", "ffmpeg")
    try:
        link = src.parse_link(yt_url + "&si=abc")
        assert link and link.kind == "youtube" and not link.single
        ypl = src.add_from_link(mcfg, link, "Gym Mix", "Gym Mix")
        assert ypl.kind == "youtube" and src.find_existing(mcfg, link) is ypl
        ui_m = RecordingUI()
        assert core.sync_playlist(mtools, mcfg, ypl, None, False, ui_m), ui_m.lines
        ydir = mcfg.playlist_dir(ypl)
        names = sorted(p.name for p in ydir.glob("*.mp3"))
        assert names == ["Other Band - Second Song.mp3", "Some Artist - First Song.mp3"], names
        assert any("private or deleted" in t for _, t in ui_m.lines), ui_m.lines
        m3u_lines = [ln for ln in core.player_playlist_path(mcfg, ypl).read_bytes().decode("utf-8-sig").split("\r\n") if ln]
        assert m3u_lines == ["Music\\Gym Mix\\Some Artist - First Song.mp3",
                             "Music\\Gym Mix\\Other Band - Second Song.mp3"], m3u_lines
        # next time: one song left, one arrived; with "delete removed songs" the old one goes
        listing[yt_url]["entries"] = [vid(2, "Other Band - Second Song (Official Video)", "OtherBandVEVO"),
                                      vid(3, "Third Song")]
        os.environ["FAKE_MEDIA"] = json.dumps(listing)
        mcfg.removed_songs = "delete"
        ui_m2 = RecordingUI()
        assert core.sync_playlist(mtools, mcfg, ypl, None, False, ui_m2), ui_m2.lines
        names = sorted(p.name for p in ydir.glob("*.mp3"))
        assert names == ["Other Band - Second Song.mp3", "Some Artist - Third Song.mp3"], names
        assert any("1 to download" in t for _, t in ui_m2.lines), ui_m2.lines

        # single songs gather in a collection
        sc = src.parse_link("https://soundcloud.com/dj/track-one?utm_source=x")
        assert sc and sc.kind == "soundcloud" and sc.single
        singles = src.add_from_link(mcfg, sc, "Track One", "Singles")
        again = src.add_from_link(mcfg, src.parse_link("https://youtu.be/single00001"), None, "Singles")
        assert again is singles and singles.kind == "links" and len(singles.songs) == 2, singles.songs
        assert core.sync_playlist(mtools, mcfg, singles, None, False, RecordingUI())
        assert sorted(p.name for p in mcfg.playlist_dir(singles).glob("*.mp3")) == [
            "DJ Foo - Track One.mp3", "Solo Act - Lone Song.mp3"]

        # a playlist built on the player from songs on the drive (no copies)
        everything = src.drive_songs(mcfg)
        picks = [rel for rel, _ in everything if "Third" in rel or "Lone" in rel]
        mine = src.create_custom(mcfg, "Favourites", picks)
        assert not mcfg.playlist_dir(mine).exists()  # no folder of its own
        ui_c = RecordingUI()
        assert core.sync_playlist(mtools, mcfg, mine, None, False, ui_c)
        fav = [ln for ln in core.player_playlist_path(mcfg, mine).read_bytes().decode("utf-8-sig").split("\r\n") if ln]
        assert fav == ["Music\\Gym Mix\\Some Artist - Third Song.mp3", "Music\\Singles\\Solo Act - Lone Song.mp3"], fav
        # the drive switches format: the built playlist follows its songs
        (mcfg.playlist_dir(singles) / "Solo Act - Lone Song.mp3").rename(
            mcfg.playlist_dir(singles) / "Solo Act - Lone Song.m4a")
        assert core.sync_many(mtools, mcfg, [ypl], None, True, RecordingUI())
        fav = [ln for ln in core.player_playlist_path(mcfg, mine).read_bytes().decode("utf-8-sig").split("\r\n") if ln]
        assert fav[-1].endswith("Solo Act - Lone Song.m4a"), fav
        # saved and loaded again with its kind and songs
        loaded = core.DriveConfig.load(mcfg.root)
        kinds = {p.name: (p.kind, len(p.songs)) for p in loaded.playlists}
        assert kinds == {"Gym Mix": ("youtube", 0), "Singles": ("links", 2), "Favourites": ("custom", 2)}, kinds
    finally:
        os.environ.pop(src.ENV_LIST, None)
        os.environ.pop(core.ENV_DIRECT, None)
        os.environ.pop("FAKE_MEDIA", None)
    print("[ok] YouTube/SoundCloud playlists, song links and playlists built on the player")

    # Updater: versions, manifest checks, pulling the app out of a .deb
    import io
    import tarfile

    import musicdrivesync_update as upd

    assert upd.is_newer("1.10.0", "1.9.3") and not upd.is_newer("1.8.0", "1.8.0") and upd.is_newer("2.0", "1.99.9")
    sha = "ab" * 32
    rel = upd.parse_manifest({"version": "9.1.0", "name": "N", "assets": {
        "linux-x64": {"file": "SpotiBuild-Linux-x64.deb", "sha256": sha, "size": 5}}}, "linux-x64")
    assert rel.url.endswith("/releases/download/v9.1.0/SpotiBuild-Linux-x64.deb") and rel.sha256 == sha, rel
    for bad in ({"version": "x"}, {"version": "9.1.0", "assets": {}},
                {"version": "9.1.0", "assets": {"linux-x64": {"file": "a", "sha256": "nope"}}}):
        try:
            upd.parse_manifest(bad, "linux-x64")
            raise AssertionError(f"accepted a bad manifest: {bad}")
        except upd.UpdateError:
            pass
    payload = b"#!/bin/sh\necho SpotiBuild 9.1.0\n"
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:xz") as tar:
        info = tarfile.TarInfo("./opt/spotibuild/SpotiBuild")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
    blob = data.getvalue()

    def member(name: str, content: bytes) -> bytes:
        head = f"{name:<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(content):<10}`\n".encode()
        return head + content + (b"\n" if len(content) % 2 else b"")

    deb = work / "test.deb"
    deb.write_bytes(b"!<arch>\n" + member("debian-binary", b"2.0\n") + member("control.tar.xz", b"x")
                    + member("data.tar.xz", blob))
    upd._unpack_deb(deb, "opt/spotibuild/SpotiBuild", work / "unpacked")
    assert (work / "unpacked").read_bytes() == payload
    assert upd.platform_key() in ("windows-x64", "linux-x64", "linux-arm64", "macos-arm64", "macos-x64")
    ok_here, why = upd.can_update()
    assert not ok_here and "source" in why  # tests run from source, which never replaces itself
    # The pre-1.8 home-folder install is cleared away once the package is in
    old_home = work / "oldhome"
    (old_home / ".local" / "bin").mkdir(parents=True)
    (old_home / ".local" / "bin" / "SpotiBuild").write_bytes(b"old")
    apps = old_home / ".local" / "share" / "applications"
    apps.mkdir(parents=True)
    (apps / "spotibuild.desktop").write_text(f"[Desktop Entry]\nExec={old_home}/.local/bin/SpotiBuild\n")
    keep = old_home / ".local" / "share" / "SpotiBuild" / "app"
    keep.mkdir(parents=True)
    (keep / "SpotiBuild").write_bytes(b"self-updated copy")
    saved_xdg = os.environ.pop("XDG_DATA_HOME", None)
    try:
        gone = upd.remove_legacy_home_install(old_home)
    finally:
        if saved_xdg is not None:
            os.environ["XDG_DATA_HOME"] = saved_xdg
    assert not (old_home / ".local" / "bin" / "SpotiBuild").exists() and not (apps / "spotibuild.desktop").exists()
    assert (keep / "SpotiBuild").exists() and len(gone) == 2, gone
    (apps / "spotibuild.desktop").write_text("[Desktop Entry]\nExec=spotibuild\n")  # the package's own: kept
    assert upd.remove_legacy_home_install(old_home) == [] and (apps / "spotibuild.desktop").exists()
    print("[ok] updater: version order, manifest checks, app pulled out of a .deb, old home install cleared")

    # Download problems in plain words, grouped by cause
    key, who, reason, advice = core.friendly_problem(
        "YT-DLP download error: A - B: ERROR: [youtube] x: Sign in to confirm you’re not a bot")
    assert (key, who) == ("bot", "A - B") and "not a bot" in reason, (key, who, reason)
    assert core.friendly_problem("ERROR: [youtube] abc: Video unavailable")[0] == "gone"
    assert core.friendly_problem("LookupError: No results found for song: X - Y")[:2] == ("notfound", "X - Y")
    assert core.friendly_problem("something odd")[0] == ""
    text = core.problem_text(reason, advice, ["A - B", "C - D"], 4)
    assert text.startswith("Skipped 4 songs (“A - B”, “C - D” and 2 more): YouTube asked"), text
    assert core.classify_spotdl_line(
        "YT-DLP download error: A - B: ERROR: [youtube] x: Sign in to confirm you’re not a bot") == "error"
    print("[ok] problems: plain-language reasons, grouped counts")

    print("All engine tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
