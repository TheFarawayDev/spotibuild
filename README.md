# SpotiBuild

Keep Spotify, YouTube and SoundCloud playlists in sync on USB drives, SD cards and MP3 players, on Windows, macOS, Linux and Chromebooks.
A desktop app (plus an optional command line) that wraps [spotDL](https://github.com/spotDL/spotify-downloader).
By **TheFarawayDev**.

- **Drive detection**: removable drives (`D:`–`Z:`, `/media`, `/run/media`, `/mnt`) show up automatically, or pick any folder.
- **One folder per playlist**, named after the playlist, with the drive's setup saved in `.music_drive_sync.json`.
- **More than Spotify**: paste a YouTube or YouTube Music playlist, a SoundCloud playlist, set or
  artist page, or a single song (YouTube video, SoundCloud track) into **Add music**. Playlists get
  their own folder and stay in sync like Spotify ones; single songs gather in a collection
  ("Singles" unless you name it). Songs come straight from their link through yt-dlp (bundled
  with spotDL), converted to the drive's format and tagged with title, artist and square cover art.
- **Make a playlist on the player**: pick songs that are already on the drive, from any of its
  playlists, put them in order, and SpotiBuild writes the player's playlist file. Nothing is
  copied twice, and the playlist follows its songs if the drive's format changes.
- **Incremental sync** via a per-folder `.sync.spotdl` state file: only new songs download.
- **Works without Spotify's API**: SpotiBuild's own finder reads a playlist from Spotify's public
  embed page (no keys, no API rate limits; first 100 songs), matches each song on YouTube Music
  (title, artists and length) and downloads it with the yt-dlp, ytmusicapi and mutagen that come
  with spotDL. Used automatically after Spotify rate-limits the API, or always if chosen.
- **Fast re-syncs**: an unchanged playlist (up to 100 songs) is confirmed from Spotify's public
  embed page in one request and spotDL isn't run at all; otherwise spotDL runs with its metadata
  cache, link preloading, 8 threads and no lyrics lookups unless lyrics are wanted.
- **Automatic sync** every 5 minutes by default while the app is open. The drive's
  `.music_drive_sync.json` records `last_synced` and `sync_every` (minutes, 0 = off), so the
  schedule follows the drive. `--watch` does the same from the command line.
- **Safe clean-up**: songs removed on Spotify are kept until you confirm a list of exactly what will be deleted.
- **MP3 players (AGPTEK and similar) and car stereos**: a device setting that picks MP3 320k,
  re-orders files after each sync so folder play follows the playlist (these players play in
  FAT copy order, not by name), shrinks embedded album art to a 300 px baseline JPEG (ID3v2.3),
  keeps FLAC at 16-bit / 44.1 kHz, removes macOS `._` files, warns about non-FAT32 drives, and
  an **Eject** button / `--eject` for safe unplugging.
- **Setup & tools** screen installs spotDL, FFmpeg and Deno for the user (**Set up everything**).
- **Updates itself**: new versions download in the background and install on restart.
- **Liquid animations**: dialogs, menus, notices and the Activity panel drop in, fill out and drain away (switch off in Settings).
- **Settings**: auto-delete removed songs, quality, file naming, playlist covers (`folder.jpg` and
  one-album-per-playlist art), `.m3u8` playlist files, lyrics, skip explicit, auto-sync on plug-in.

## Download

Grab the installer for your computer from the [Releases](../../releases) page:

| Computer | Installer | Then |
|---|---|---|
| Windows 10/11 | `SpotiBuild-Setup-Windows.exe` | Open it and click **Install** (per user, no admin rights) |
| Mac (M1–M4) / Mac (Intel) | `SpotiBuild-macOS-AppleSilicon.dmg` / `SpotiBuild-macOS-Intel.dmg` | Drag SpotiBuild into Applications |
| Chromebook | nothing to download | Paste the one-line command below into **Terminal** |
| Ubuntu, Debian, Mint | `SpotiBuild-Linux-x64.deb` | The command below, double-click, or `sudo apt install ./SpotiBuild-Linux-x64.deb` |
| Fedora, openSUSE | `SpotiBuild-Linux-x64.rpm` | `sudo dnf install ./SpotiBuild-Linux-x64.rpm` |
| Raspberry Pi (64-bit) | `SpotiBuild-Linux-arm64.deb` | As above |

**Chromebooks and Linux, one line** (in Terminal; it picks the right package, checks it, and installs
FFmpeg and spotDL too):

```
curl -fsSL https://github.com/TheFarawayDev/spotibuild/releases/latest/download/install-linux.sh | sh
```

Every installer is all-in-one: SpotiBuild then sets up spotDL, FFmpeg and Deno (**Set up everything**
in Setup & tools; the Windows installer starts it for you). To uninstall: Windows → Settings › Apps;
macOS → drag the app to the Trash; Linux and Chromebooks → `sudo apt remove spotibuild`
(Fedora: `sudo dnf remove spotibuild`).

**Updates are automatic** (from 1.8.0): SpotiBuild checks GitHub a few times a day, downloads the new
version in the background, checks its SHA-256 and test-runs it, then offers **Restart** (it also
installs when you close the app, and never in the middle of a sync). Settings › About has
**Check now** and a switch to turn it off. Linux packages update into `~/.local/share/SpotiBuild/app`;
`/usr/bin/spotibuild` starts whichever copy is newer. From a terminal: `--check-update`, `--update`.

Settings from MusicDriveSync (the app's earlier name) are carried over automatically, and drives
set up with it keep working: the per-drive file is still `.music_drive_sync.json`.

**Chromebooks**: turn on Linux in Settings › About ChromeOS › Developers, open the **Terminal** app and
run the one-line command above, then share your USB drive or MP3 player with Linux from the Files app
(right-click it → Share with Linux). ChromeOS 145 and newer no longer installs `.deb` files by
double-clicking them in Files ("Install with Linux" was removed with the move to the new Linux
environment, Baguette), so the terminal is the way in. Drives shared under both the older
`/mnt/chromeos` and the newer `/mnt/shared` locations are found. If an older SpotiBuild (from the pre-1.8 zip) is in your
home folder, the command removes it so the launcher opens the new one; settings are kept.

## Make a release

Bump `VERSION` in `playlist_drive_sync.py` (and add a line to `VERSION_HISTORY`) and push to `main`.
The workflow builds Windows, macOS (Apple Silicon + Intel) and Linux (x64 + arm64), makes the
installers, tests them (install, self-update and uninstall on every platform, clean
Debian/Ubuntu/Fedora installs, simulated Chromebooks, a taskbar-button check on Windows) and
publishes them with `latest.json`, which installed copies read to update themselves. Other pushes
only run the tests; use **Run workflow** to build everything without releasing.

## Run from source

```bash
pip install spotdl pillow mutagen   # plus FFmpeg: spotdl --download-ffmpeg
python playlist_drive_sync.py          # window
python playlist_drive_sync.py --cli    # terminal menu
```

Python 3.10+ with Tk (`sudo apt install python3-tk` on Debian/Ubuntu).

## Project layout

| Path | What it is |
|---|---|
| `playlist_drive_sync.py` | Sync engine, command line, entry point |
| `musicdrivesync_gui.py` | Desktop window (Spotify-style dark layout) |
| `musicdrivesync_widgets.py` | Drawn widgets: rounded buttons, switches, dropdowns, menus, inputs |
| `musicdrivesync_icon.py`, `assets/` | Icon (generated by `tools/make_icon.py`) |
| `tests/` | Engine, command-line and window tests using a fake spotDL; screenshot scripts |
| `musicdrivesync_setup.py` | Windows installer / uninstaller window (the Setup .exe is the app itself) |
| `musicdrivesync_update.py` | Built-in updater: check, download, verify, install on restart |
| `packaging/linux/` | `.deb` / `.rpm` builder, `/usr/bin/spotibuild` launcher, app-menu entry |
| `packaging/macos/dmg_settings.py`, `tools/make_dmg_background.py` | The styled macOS disk image |
| `tools/make_manifest.py` | Writes `latest.json` for the updater |
| `.github/workflows/build-release.yml` | Test, build, screenshot, package, release |

## Tests

```bash
python tests/test_engine.py
python tests/integration_test.py            # or: python tests/integration_test.py dist/SpotiBuild
python tests/update_test.py <app> <installer> <platform key> <updated app>   # built apps only
xvfb-run -a python tests/gui_test.py        # needs a display
```

Only download music you have the right to use.
