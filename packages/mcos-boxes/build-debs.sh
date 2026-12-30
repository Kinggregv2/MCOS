#!/usr/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Packs mcos-boxes (programs) and, when $1/base.qcow2 exists, mcos-boxes-image into the folder $1.
set -euo pipefail
cd "$(dirname "$0")"
out=$(realpath -m "$1") version=${VERSION_OVERRIDE:-$(cat VERSION)}
mkdir -p "$out"
top=$(mktemp -d)
cp -a files/. "$top/"
install -d "$top/usr/lib/mcos-boxes" "$top/usr/share/mcos-boxes" "$top/DEBIAN"
install -m 644 host/*.py "$top/usr/lib/mcos-boxes/"
python3 make-protocol.py >"$top/usr/lib/mcos-boxes/protocol.py"
python3 -m py_compile "$top"/usr/lib/mcos-boxes/*.py; rm -rf "$top/usr/lib/mcos-boxes/__pycache__"
cat >"$top/DEBIAN/control" <<C
Package: mcos-boxes
Version: $version
Architecture: amd64
Maintainer: MC-OS <mcos@users.noreply.github.com>
Section: admin
Priority: optional
Homepage: https://github.com/Kinggregv2/MCOS
Depends: mcos-boxes-image, python3, python3-pyqt6, python3-gi, gir1.2-appstream, appstream, apt-config-icons, qt6-wayland,
 qemu-system-x86, qemu-utils, seabios, waypipe, bubblewrap, nftables, iproute2, kmod, pulseaudio-utils, dbus-bin, adduser
Recommends: kwin-wayland
Description: Programs in their own virtual machines, with normal windows
 Every box is a separate virtual machine. Its programs are in the menu and their windows on
 the desktop like any other, with a title bar in the box's colour.
C
echo /etc/xdg/autostart/mcos-boxes-session.desktop >"$top/DEBIAN/conffiles"
cat >"$top/DEBIAN/postinst" <<'P'
#!/bin/sh
set -e
[ "$1" = configure ] || exit 0
getent passwd mcos-box >/dev/null || adduser --system --group --no-create-home --home /var/lib/mcos-boxes mcos-box
getent group mcos-boxes >/dev/null || addgroup --system mcos-boxes
# whoever may use sudo on this computer may use the boxes
for u in $(getent passwd | awk -F: '$3 >= 1000 && $3 < 60000 { print $1 }'); do
    adduser --quiet "$u" mcos-boxes || true
done
if [ -d /run/systemd/system ]; then
    systemctl daemon-reload
    systemctl enable mcos-boxes.service
    systemctl restart mcos-boxes.service || echo "MC-OS Boxes will start after a restart."
else
    systemctl enable mcos-boxes.service || true
fi
P
cat >"$top/DEBIAN/prerm" <<'P'
#!/bin/sh
[ "$1" = remove ] || exit 0
[ ! -e /etc/mcos-boxes/no-internet ] || mcos-boxes no-internet off || true
systemctl disable --now mcos-boxes.service 2>/dev/null || true
systemctl stop 'mcos-box-*' 2>/dev/null || true
P
chmod 755 "$top"/DEBIAN/p*; chmod -R u+rwX,go+rX,go-w "$top"
dpkg-deb --root-owner-group -Zxz --build "$top" "$out/mcos-boxes_${version}_amd64.deb"
rm -rf "$top"
[ -f "$out/base.qcow2" ] || exit 0
top=$(mktemp -d -p "$out")
install -d "$top/usr/share/mcos-boxes" "$top/DEBIAN"
iv=${IMAGE_VERSION:-$(date -u +%Y%m%d)}
ln "$out/base.qcow2" "$top/usr/share/mcos-boxes/base-$iv.qcow2"
chmod 644 "$out/base.qcow2"; chmod 755 "$top"
cat >"$top/DEBIAN/control" <<C
Package: mcos-boxes-image
Version: $iv
Architecture: amd64
Maintainer: MC-OS <mcos@users.noreply.github.com>
Section: admin
Priority: optional
Homepage: https://github.com/Kinggregv2/MCOS
Description: The Debian that MC-OS Boxes' virtual machines start from
C
dpkg-deb --root-owner-group -Znone --build "$top" "$out/mcos-boxes-image_${iv}_amd64.deb"
rm -rf "$top"
