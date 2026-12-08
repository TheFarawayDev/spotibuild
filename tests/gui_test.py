"""Drives the real window through a full sync + clean-up with fake_spotdl.

Needs a display (on Linux CI: run under Xvfb). Run:  python tests/gui_test.py
"""

import json
import os
import sys
import tempfile
import tkinter as tk
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

os.environ["MUSICDRIVESYNC_SPOTDL"] = json.dumps([sys.executable, str(HERE / "fake_spotdl.py")])
os.environ["MUSICDRIVESYNC_FFMPEG"] = sys.executable
os.environ["APPDATA"] = os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()  # don't touch real settings

import musicdrivesync_gui as gui  # noqa: E402
import playlist_drive_sync as core  # noqa: E402

answers = []


def fake_show(self):  # auto-answer "yes" to confirmation dialogs, but record them
    answers.append(self.title())
    self.destroy()
    return True


gui.ConfirmDialog.show = fake_show


def song(n):
    return {"url": f"https://open.spotify.com/track/{n:022d}", "name": f"Song {n}", "artists": ["Artist"]}


def main() -> int:
    drive = Path(tempfile.mkdtemp(prefix="mds-gui-"))
    plist = drive.parent / f"{drive.name}-playlist.json"
    os.environ["FAKE_PLAYLIST"] = str(plist)
    cfg = core.DriveConfig.load(drive)
    cfg.initialize("Music", "mp3")
    cfg.sync_every = 0  # manual steps first; auto-sync is tested at the end
    pl = core.create_playlist(cfg, "37i9dQZF1DXcBWIGoYBM5M", "Test Mix", "Test Mix")
    folder = cfg.playlist_dir(pl)

    root = tk.Tk()
    app = gui.App(root, path=str(drive))
    state = {"step": 0, "failed": None}

    def check(cond, msg):
        if not cond and not state["failed"]:
            state["failed"] = msg
            root.destroy()

    def step():
        if state["failed"] or not root.winfo_exists():
            return
        if app.busy or app.tools is None or app.cfg is None:
            root.after(200, step)
            return
        s = state["step"]
        if s == 0:
            if app.chrome:  # Windows: the app's own title bar can maximise and restore
                before = root.winfo_width()
                app.chrome.toggle_maximize()
                root.update()
                check(app.chrome.maximized and root.winfo_width() >= before, "maximise should grow the window")
                app.chrome.toggle_maximize()
                root.update()
                check(not app.chrome.maximized, "second click should restore the window")
            app.fit_columns(400)  # narrow window: the "removed" column steps aside
            check("removed" not in app.tree.cget("displaycolumns"), "narrow table should hide a column")
            app.fit_columns(1200)
            plist.write_text(json.dumps([song(1), song(2), song(3)]))
            app.start_sync(None)
        elif s == 1:
            check(len(list(folder.glob("*.mp3"))) == 3, "first sync should create 3 files")
            check(app.tree.set("0", "tracks") == "3", "table should show 3 songs")
            plist.write_text(json.dumps([song(3)]))
            app.start_sync(None)  # safe: keeps removed songs
        elif s == 2:
            check(len(list(folder.glob("*.mp3"))) == 3, "safe sync must not delete")
            check(app.tree.set("0", "removed") == "2 kept", "table should show 2 removed")
            app.prune_var.set(True)
            app.start_sync([app.cfg.playlists[0]])
        elif s == 3:
            check([p.name for p in folder.glob("*.mp3")] == ["Artist - Song 3.mp3"], "clean-up should delete 2")
            check(answers == ["Clean up removed songs"], f"should ask once before deleting, got {answers}")
            # Settings → "Delete them automatically": no question asked
            app.cfg.removed_songs = "delete"
            app.cfg.save()
            app.update_prune_option()
            check(app.prune_var.get(), "auto-delete should tick the clean-up box")
            plist.write_text(json.dumps([song(4)]))
            app.start_sync(None)
        elif s == 4:
            check([p.name for p in folder.glob("*.mp3")] == ["Artist - Song 4.mp3"], "auto-delete should remove song 3")
            check(answers == ["Clean up removed songs"], f"auto-delete must not ask, got {answers}")
            # Auto-sync: last synced 10 minutes ago, every 5 minutes -> the app syncs by itself
            plist.write_text(json.dumps([song(4), song(5)]))
            from datetime import datetime, timedelta
            app.cfg.last_synced = (datetime.now() - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%S")
            app.set_interval(5)
            state["auto_from"] = app.cfg.last_synced
        elif s == 5:
            if not (folder / "Artist - Song 5.mp3").exists():
                state["step"] -= 1  # wait for the scheduler (checks every second)
            else:
                on_disk = core.DriveConfig.load(drive)
                check(on_disk.last_synced > state["auto_from"], "auto-sync should update last_synced on the drive")
                check(on_disk.sync_every == 5, "interval should be saved on the drive")
                check(app.auto_chip._text.startswith("Next sync in"), f"countdown should restart, got {app.auto_chip._text}")
                check(not app.errors, f"window errors: {app.errors}")
                root.destroy()
                return
        state["step"] += 1
        root.after(300, step)

    root.after(500, step)
    root.after(60000, lambda: check(False, "timed out"))
    root.mainloop()
    if state["failed"]:
        print("FAIL:", state["failed"])
        return 1
    print("[ok] window: sync, keep removed, clean up after confirmation, auto-delete, auto-sync every 5 min")
    print("GUI test passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
