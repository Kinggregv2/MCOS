#!/usr/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds mcos-boxes-sound, the version of Audio Nodes for the main system, into the folder $1. Needs git, python3 and
# the .NET 10 SDK. AUDIO_NODES can name a checkout to use instead of downloading one.
set -euo pipefail
start=2f22694097b2c96a6e5468eb5e272b72075b652b  # the version of Audio Nodes it's made from
here=$(dirname "$(realpath "$0")") out=$(realpath -m "$1") work=$(mktemp -d)
version=${VERSION_OVERRIDE:-$(cat "$here/../VERSION")}
mkdir -p "$out"
git init -q "$work/src"
git -C "$work/src" fetch -q --depth 1 "${AUDIO_NODES:-https://github.com/MCOperatingSystem/Audio-nodes}" $start
git -C "$work/src" checkout -q FETCH_HEAD
python3 "$here/apply.py" "$work/src"
root=$work/root app=$work/root/opt/mcos-boxes-sound
mkdir -p "$app" "$root/DEBIAN" "$root/usr/bin" "$root/usr/share/applications" "$root/usr/share/doc/mcos-boxes-sound"
(cd "$work/src/linux" && dotnet publish -c Release -r linux-x64 --self-contained true -p:DebugType=none -o "$app" >"$work/log") || { tail -40 "$work/log"; exit 1; }
rm -rf "$app/engine" "$app/modules"
for s in 16 24 32 48 64 128 256 512; do install -Dm644 "$work/src/icon/linux/$s.png" "$root/usr/share/icons/hicolor/${s}x$s/apps/mcos-boxes-sound.png"; done
cp "$work/src/LICENSE" "$root/usr/share/doc/mcos-boxes-sound/copyright"
printf '#!/bin/sh\nexec /opt/mcos-boxes-sound/AudioNodes "$@"\n' >"$root/usr/bin/mcos-boxes-sound"
cat >"$root/usr/share/applications/mcos-boxes-sound.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=Box sound and cameras
Comment=Which boxes may hear and see you
Exec=mcos-boxes-sound
Icon=mcos-boxes-sound
Categories=AudioVideo;Audio;
D
cat >"$root/DEBIAN/control" <<C
Package: mcos-boxes-sound
Version: $version
Architecture: amd64
Maintainer: MC-OS <mcos@users.noreply.github.com>
Section: sound
Priority: optional
Installed-Size: $(du -sk "$root" | cut -f1)
Homepage: https://github.com/Kinggregv2/MCOS
Depends: libc6, libgcc-s1, libstdc++6, libicu76, libfontconfig1, libfreetype6, libx11-6, libice6, libsm6, libxrandr2, libxi6, libxcursor1, libxext6, libpulse0, pulseaudio-utils, pipewire-bin, ffmpeg
Recommends: gstreamer1.0-tools, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good, gstreamer1.0-pipewire, xdg-desktop-portal
Description: Which boxes may hear and see you
 Audio Nodes, made for MC-OS Boxes: wire your microphone, camera or screen to a box.
C
find "$root" -type d -exec chmod 755 {} +; find "$root" -type f -exec chmod 644 {} +
chmod 755 "$app/AudioNodes" "$root/usr/bin/mcos-boxes-sound"; [ ! -f "$app/createdump" ] || chmod 755 "$app/createdump"
dpkg-deb --root-owner-group -Zxz --build "$root" "$out/mcos-boxes-sound_${version}_amd64.deb"
rm -rf "$work"
