MusicDriveSync  -  by TheFarawayDev
====================================

Keeps your Spotify playlists synced onto USB drives, SD cards and MP3
players. Each playlist gets its own folder; later syncs only download
what's new. Nothing is ever deleted unless you confirm it.

Please only download music you have the right to use.


WHAT'S IN THIS ZIP
------------------
  Windows/MusicDriveSync.exe   the app for Windows 10/11
  Linux/MusicDriveSync         the app for Linux
  Linux/install.sh             adds it to your Linux app menu (optional)
  README.txt                   this file


1. START THE APP
----------------
Windows:  double-click MusicDriveSync.exe.
          If SmartScreen says "Windows protected your PC", click
          "More info" -> "Run anyway" (the app isn't code-signed).

Linux:    run  ./install.sh  once to add MusicDriveSync to your app menu,
          or just double-click / run  ./MusicDriveSync  directly.
          (If it won't start: chmod +x MusicDriveSync)


2. INSTALL THE HELPER TOOLS (first time only)
---------------------------------------------
MusicDriveSync uses two free tools: spotDL (finds and downloads songs)
and FFmpeg (converts the audio). If either is missing, the app opens
"Setup & tools" for you:

  * spotDL  -> click Install. On Windows this needs Python; if Python is
               missing, the button installs it first (or links to
               python.org; tick "Add python.exe to PATH" when installing).
  * FFmpeg  -> click Download.
  * Deno    -> click Download. Strongly recommended: without it YouTube
               often refuses downloads ("YT-DLP download error").

The dots at the top right turn green when everything is ready.

Prefer doing it by hand?
  Windows:  pip install spotdl
            spotdl --download-ffmpeg
            spotdl --download-deno
  Linux:    pipx install spotdl
            spotdl --download-ffmpeg     (or: sudo apt install ffmpeg)
            spotdl --download-deno


3. SYNC A DRIVE
---------------
  1. Plug in the drive. It appears under DRIVE within a few seconds
     (or use "Choose folder..." for any folder).
  2. The first time, pick a music folder and format (MP3 works everywhere).
  3. Click "+ Add playlist" and paste a Spotify playlist link
     (in Spotify: ... -> Share -> Copy link to playlist).
  4. Click "Sync all". Progress shows at the bottom; "Stop" is safe and
     the next sync picks up where it left off.
  5. When it says "All done", eject the drive safely.

Removed a song from the playlist on Spotify? Its file stays on the drive
(shown as "kept" in the table). Tick "Also remove songs deleted from the
playlist" before syncing; you'll see the list and confirm before anything
is deleted.

Right-click a playlist for more: sync just that one, open its folder,
open it in Spotify, rename or remove it.


4. SETTINGS (optional)
----------------------
  * Spotify API keys: if syncs stall with a "rate/request limit" message,
    create free keys at developer.spotify.com/dashboard and paste them in
    Settings.
  * YouTube Music cookies file: only if many songs fail with "sign in to
    confirm you're not a bot".
Settings stay on this computer. Each drive keeps its own playlist list in
.music_drive_sync.json, so it works on any computer with the app.


5. COMMAND LINE (optional, for scripts and scheduled tasks)
-----------------------------------------------------------
  MusicDriveSync --path E:\ --sync-all            sync everything, then exit
  MusicDriveSync --path E:\ --sync-all --prune --yes   also delete removed songs
  MusicDriveSync --path /media/me/MP3 --add <link> [--folder "Name"]
  MusicDriveSync --cli                            terminal menu (Linux)
  MusicDriveSync --list-drives | --check | --version


6. TROUBLESHOOTING
------------------
* Drive not listed: click Rescan, or use "Choose folder..." and pick it.
  Some MP3 players only appear as a "device" (MTP) without a drive letter;
  those can't be written to directly. Set the player to "USB storage" /
  "MSC" mode, or copy from a folder on your computer.
* "YT-DLP download error": install Deno (Setup & tools), and update
  spotDL there too. If it persists, add a YouTube Music cookies file in
  Settings.
* Syncs stall on "rate/request limit": add your own Spotify keys in Settings.
* Each playlist folder holds .sync.spotdl (sync state) and maybe
  .removed_tracks.json. Leave them there; deleting them makes that
  playlist start over.
