#!/bin/sh
# Installs (or updates) SpotiBuild on Chromebooks and Linux. In a Linux terminal:
#
#   curl -fsSL https://github.com/TheFarawayDev/spotibuild/releases/latest/download/install-linux.sh | sh
#
# It picks the right package for this computer (.deb or .rpm, Intel/AMD or ARM),
# checks it against the release's checksums, installs it with apt/dnf/zypper
# (which also brings FFmpeg), then installs spotDL with pipx.
# ChromeOS 145+ no longer installs .deb files by double-clicking them in Files;
# this is the replacement. Uninstall with:  sudo apt remove spotibuild
set -eu

REPO="TheFarawayDev/spotibuild"
BASE="https://github.com/$REPO/releases/latest/download"
FROM="${SPOTIBUILD_INSTALL_FROM:-}"   # tests: a folder with the packages instead of GitHub

say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

case "$(uname -m)" in
  x86_64|amd64) ARCH=x64 ;;
  aarch64|arm64) ARCH=arm64 ;;
  *) fail "SpotiBuild needs a 64-bit Intel/AMD or ARM computer (this one is $(uname -m))." ;;
esac
if command -v apt-get >/dev/null 2>&1; then KIND=deb
elif command -v dnf >/dev/null 2>&1 || command -v zypper >/dev/null 2>&1; then KIND=rpm
else fail "This needs apt (Debian, Ubuntu, Chromebooks), dnf (Fedora) or zypper (openSUSE)."
fi
FILE="SpotiBuild-Linux-$ARCH.$KIND"

SUDO=""
if [ "$(id -u)" -ne 0 ]; then
  command -v sudo >/dev/null 2>&1 || fail "Run this as root, or install sudo first."
  SUDO="sudo"
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT INT TERM
chmod 755 "$TMP"   # apt reads the package as its own user

fetch() {  # fetch <name> <dest>
  if [ -n "$FROM" ]; then
    cp "$FROM/$1" "$2"
  elif command -v curl >/dev/null 2>&1; then
    curl -fL --progress-bar -o "$2" "$BASE/$1"
  elif command -v wget >/dev/null 2>&1; then
    wget -q --show-progress -O "$2" "$BASE/$1"
  else
    say "Installing curl first…"
    if [ "$KIND" = deb ]; then $SUDO apt-get install -y -q curl >/dev/null; else $SUDO dnf install -y -q curl; fi
    curl -fL --progress-bar -o "$2" "$BASE/$1"
  fi
}

say "Downloading $FILE…"
fetch "$FILE" "$TMP/$FILE" || fail "Couldn't download $FILE. Check your connection and try again."
chmod 644 "$TMP/$FILE"
if fetch SHA256SUMS.txt "$TMP/SHA256SUMS.txt" 2>/dev/null; then
  want="$(awk -v f="$FILE" '$2 == f || $2 == "*" f {print $1}' "$TMP/SHA256SUMS.txt")"
  got="$(sha256sum "$TMP/$FILE" | cut -d' ' -f1)"
  [ -n "$want" ] && [ "$want" = "$got" ] || fail "The download didn't match its checksum. Please try again."
  say "Checksum OK."
fi

# SpotiBuild before 1.8 installed into the home folder (~/.local/bin + an app-menu entry with
# the same name as the package's). Left there, the launcher keeps opening that old copy.
USER_HOME="$HOME"
if [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_USER:-}" ]; then
  USER_HOME="$(getent passwd "$SUDO_USER" | cut -d: -f6)"
fi
DATA="${XDG_DATA_HOME:-$USER_HOME/.local/share}"
OLD_BIN="$USER_HOME/.local/bin/SpotiBuild"
OLD_ENTRY="$DATA/applications/spotibuild.desktop"
if [ -e "$OLD_BIN" ] || [ -e "$USER_HOME/.local/bin/MusicDriveSync" ] || \
   { [ -f "$OLD_ENTRY" ] && grep -q "/.local/bin/" "$OLD_ENTRY"; }; then
  say "Removing the older SpotiBuild from your home folder (your settings and music stay)…"
  pkill -f "$OLD_BIN" 2>/dev/null || true   # close it if it's open
  rm -f "$OLD_BIN" "$USER_HOME/.local/bin/MusicDriveSync" \
        "$DATA/applications/musicdrivesync.desktop" \
        "$DATA/icons/hicolor/512x512/apps/spotibuild.png" "$DATA/icons/hicolor/512x512/apps/musicdrivesync.png" \
        "$DATA/SpotiBuild/uninstall.sh"
  if [ -f "$OLD_ENTRY" ] && grep -q "/.local/bin/" "$OLD_ENTRY"; then rm -f "$OLD_ENTRY"; fi
  update-desktop-database "$DATA/applications" >/dev/null 2>&1 || true
fi

say "Installing SpotiBuild (you may be asked for your password)…"
if [ "$KIND" = deb ]; then
  $SUDO apt-get update -q >/dev/null 2>&1 || true
  # --reinstall / --allow-downgrades: always end up with exactly this release
  DEBIAN_FRONTEND=noninteractive $SUDO apt-get install -y -q --reinstall --allow-downgrades "$TMP/$FILE"
elif command -v dnf >/dev/null 2>&1; then
  $SUDO dnf install -y "$TMP/$FILE" || $SUDO dnf reinstall -y "$TMP/$FILE"
else
  $SUDO zypper --non-interactive install --allow-unsigned-rpm "$TMP/$FILE"
fi

# spotDL, which SpotiBuild uses to find and download songs (it can also do this itself)
if ! command -v spotdl >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/spotdl" ]; then
  if command -v pipx >/dev/null 2>&1; then
    say "Installing spotDL…"
    pipx install spotdl >/dev/null 2>&1 && say "spotDL installed." \
      || say "Couldn't install spotDL now; SpotiBuild's Setup & tools can do it later."
  else
    say "SpotiBuild's Setup & tools will install spotDL when you first open it."
  fi
fi

VERSION="$(cat /opt/spotibuild/version 2>/dev/null || echo "")"
say "Done! SpotiBuild ${VERSION} is installed. Open it from your app launcher"
say "(the Linux apps folder on a Chromebook), or type: spotibuild"
