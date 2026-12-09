#!/usr/bin/env bash
# Makes the Linux installers from a built SpotiBuild binary:
#   SpotiBuild-Linux-<arch>.deb   Debian, Ubuntu, Mint, Chromebooks (via install.sh: ChromeOS 145+ has no double-click install)
#   SpotiBuild-Linux-<arch>.rpm   Fedora, openSUSE (only when fpm is available)
# Usage: packaging/linux/build_packages.sh <binary> <version> <x64|arm64> <out dir>
set -euo pipefail
BIN="$1"; VERSION="$2"; ARCH="$3"; OUT="$4"
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$HERE/../.." && pwd)"
case "$ARCH" in x64) DEB_ARCH=amd64; RPM_ARCH=x86_64 ;; arm64) DEB_ARCH=arm64; RPM_ARCH=aarch64 ;;
  *) echo "unknown arch $ARCH" >&2; exit 1 ;; esac
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"
STAGE="$(mktemp -d)"; trap 'rm -rf "$STAGE"' EXIT
T="$STAGE/root"
install -Dm755 "$BIN" "$T/opt/spotibuild/SpotiBuild"
echo "$VERSION" > "$T/opt/spotibuild/version"
install -Dm755 "$HERE/spotibuild" "$T/usr/bin/spotibuild"
install -Dm644 "$HERE/spotibuild.desktop" "$T/usr/share/applications/spotibuild.desktop"
install -Dm644 "$ROOT/assets/icon.png" "$T/usr/share/icons/hicolor/512x512/apps/spotibuild.png"
DESC="Keep Spotify playlists in sync on USB drives and MP3 players"
LONG=" SpotiBuild copies your Spotify playlists onto USB drives, SD cards and MP3
 players (AGPTEK and others) as audio files, and keeps them in sync. It uses
 spotDL, FFmpeg and Deno, which it sets up for you on first launch."

# .deb
mkdir -p "$T/DEBIAN"
SIZE=$(du -sk "$T" | cut -f1)
cat > "$T/DEBIAN/control" <<CTRL
Package: spotibuild
Version: $VERSION
Architecture: $DEB_ARCH
Maintainer: TheFarawayDev <142858715+TheFarawayDev@users.noreply.github.com>
Installed-Size: $SIZE
Depends: libc6 (>= 2.31)
Recommends: ffmpeg, pipx
Section: sound
Priority: optional
Homepage: https://github.com/TheFarawayDev/spotibuild
Description: $DESC
$LONG
CTRL
cat > "$T/DEBIAN/postinst" <<'POST'
#!/bin/sh
set -e
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t /usr/share/icons/hicolor || true
exit 0
POST
chmod 755 "$T/DEBIAN/postinst"
find "$T" -type d -exec chmod 755 {} +
dpkg-deb --root-owner-group -Zxz --build "$T" "$OUT/SpotiBuild-Linux-$ARCH.deb" >/dev/null
echo "made $OUT/SpotiBuild-Linux-$ARCH.deb"

# .rpm (fpm builds it from the same files)
rm -rf "$T/DEBIAN"
if command -v fpm >/dev/null 2>&1; then
  fpm -s dir -t rpm -C "$T" -n spotibuild -v "$VERSION" -a "$RPM_ARCH" \
      --description "$DESC" --url https://github.com/TheFarawayDev/spotibuild \
      --maintainer "TheFarawayDev" --vendor TheFarawayDev --category Applications/Multimedia \
      --rpm-tag "Recommends: ffmpeg-free" --rpm-tag "Recommends: pipx" --rpm-os linux \
      -p "$OUT/SpotiBuild-Linux-$ARCH.rpm" opt usr >/dev/null
  echo "made $OUT/SpotiBuild-Linux-$ARCH.rpm"
else
  echo "fpm not found: skipped the .rpm"
fi
