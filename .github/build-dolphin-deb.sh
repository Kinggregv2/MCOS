#!/usr/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Debian edition: Debian's own Dolphin with "Delete" erasing files for good
# (packages/dolphin/), into mcos-repo/. Runs as root in a Debian 13 container with deb-src on.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive DEBFULLNAME=MC-OS DEBEMAIL=mcos@users.noreply.github.com
src=$PWD
work=${DOLPHIN_WORK:-$(mktemp -d)}
apt-get -y -qq install dpkg-dev devscripts >/dev/null
apt-get -y -qq --no-install-recommends build-dep dolphin >/dev/null
cd "$work"
apt-get -qq source dolphin/trixie
cd dolphin-*/
patch -p1 <"$src/packages/dolphin/mcos-secure-delete.patch"
mkdir -p debian/patches
EDITOR=true dpkg-source --commit . mcos-secure-delete.patch
# (the number goes up when our patch changes; sorts after Debian's version, before its next one)
dch --local +mcos2. --distribution trixie "Delete erases files for good (MC-OS)"
DEB_BUILD_OPTIONS="nocheck noddebs parallel=$(nproc)" dpkg-buildpackage -b -uc -us >"$work/build.log" 2>&1 ||
    { tail -n 60 "$work/build.log"; exit 1; }
mkdir -p "$src/mcos-repo"
cp ../dolphin_*.deb ../libdolphinvcs6_*.deb ../dolphin-data_*.deb "$src/mcos-repo/" 2>/dev/null || true
ls "$src"/mcos-repo/dolphin_*.deb
