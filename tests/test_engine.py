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

    print("All engine tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
