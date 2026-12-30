#!/usr/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Packs MC-OS's own files (root/) as mcos-core.deb, and ATLauncher (its official .jar, in
# atlauncher/) as a .deb, into mcos-repo/. MC-OS Update brings mcos-core's new versions.
set -euo pipefail
here=editions/debian
mkdir -p mcos-repo
arch=$(dpkg --print-architecture)

# Nothing broken gets out: every script must at least parse.
fail=0
while IFS= read -r -d '' f; do
    case $(head -c 100 "$f" | head -n1) in
        '#!/usr/bin/python3'*) python3 -c 'import ast, sys; ast.parse(open(sys.argv[1]).read())' "$f" || fail=1 ;;
        '#!/usr/bin/bash'* | '#!/bin/bash'* | '#!/bin/sh'*) bash -n "$f" || fail=1 ;;
    esac
done < <(find root/usr/bin root/usr/libexec root/usr/lib/mcos $here/root -type f -print0)
(( fail == 0 )) || { echo "mcos-core: a file above is broken; not packing it"; exit 1; }

version=${MCOS_CORE_VERSION:-$(date -u +%Y%m%d.%H%M)}-1
top=$(mktemp -d)
cp -a root/usr "$top/"
mkdir -p "$top/etc/xdg/autostart" "$top/DEBIAN"
cp -a root/etc/xdg/autostart/mcos-*.desktop "$top/etc/xdg/autostart/"
cp -a root/etc/xdg/mimeapps.list "$top/etc/xdg/"
# Fedora's package manager only
rm -rf "$top/usr/share/dnf5" "$top/usr/share/mcos/packages"
find "$top" -name __pycache__ -prune -exec rm -rf {} +
chmod -R u+rwX,go+rX,go-w "$top"
cat >"$top/DEBIAN/control" <<CONTROL
Package: mcos-core
Version: $version
Architecture: $arch
Maintainer: MC-OS <mcos@users.noreply.github.com>
Section: metapackages
Priority: optional
Homepage: https://github.com/Kinggregv2/MCOS
Depends: python3-pyqt6, python3-pil, polkitd, pkexec
Description: MC-OS's own programs and settings
 MC-OS Update, Setup, Sandbox, Apps, Change Password, the sound settings watcher, the
 Minecraft updater, the NVIDIA setup and MC-OS's default settings.
CONTROL
(cd "$top" && find etc -type f | sed 's|^|/|') >"$top/DEBIAN/conffiles"
# Debian's packages that would bring Debian's logos or name back: mcos-branding runs again
cat >"$top/DEBIAN/triggers" <<'TRIGGERS'
interest-noawait /usr/lib/os-release
interest-noawait /usr/share/desktop-base
interest-noawait /usr/share/wallpapers
interest-noawait /usr/share/plasma/look-and-feel
interest-noawait /usr/share/plasma/shells
TRIGGERS
cat >"$top/DEBIAN/postinst" <<'POST'
#!/bin/sh
/usr/libexec/mcos-branding >/dev/null 2>&1 || :
[ "$1" = triggered ] && exit 0
update-mime-database /usr/share/mime >/dev/null 2>&1 || :
update-desktop-database /usr/share/applications >/dev/null 2>&1 || :
systemctl --global enable mcos-minecraft-updater.service >/dev/null 2>&1 || :
systemctl enable mcos-update-recover.service mcos-update-good.service >/dev/null 2>&1 || :
if [ -d /run/systemd/system ]; then
    systemctl daemon-reload >/dev/null 2>&1 || :
    # faster downloads: now, not at next start
    modprobe tcp_bbr >/dev/null 2>&1 || :
    sysctl --system >/dev/null 2>&1 || :
    nmcli general reload conf >/dev/null 2>&1 || :
fi
exit 0
POST
chmod 755 "$top/DEBIAN/postinst"
rm -f mcos-repo/mcos-core_*.deb
dpkg-deb --root-owner-group -Zxz --build "$top" "mcos-repo/mcos-core_${version}_$arch.deb"

jar=$(ls atlauncher/*.jar 2>/dev/null | head -n1 || true)
if [[ -z $jar ]]; then
    echo "ATLauncher: no .jar downloaded; MC OS Setup will only offer the MC OS launcher"
    exit 0
fi
v=$(basename "$jar" .jar); v=${v#ATLauncher-}; v=${v//-/.}
[[ $v =~ ^[0-9.]+$ ]] || v=0
top=$(mktemp -d)
install -Dm644 "$jar" "$top/usr/share/atlauncher/ATLauncher.jar"
install -Dm755 packages/atlauncher/atlauncher "$top/usr/bin/atlauncher"
install -Dm644 packages/atlauncher/atlauncher.desktop "$top/usr/share/applications/atlauncher.desktop"
[[ -f atlauncher/atlauncher.png ]] && install -Dm644 atlauncher/atlauncher.png "$top/usr/share/icons/hicolor/256x256/apps/atlauncher.png"
[[ -f atlauncher/atlauncher.svg ]] && install -Dm644 atlauncher/atlauncher.svg "$top/usr/share/icons/hicolor/scalable/apps/atlauncher.svg"
mkdir -p "$top/DEBIAN"
cat >"$top/DEBIAN/control" <<CONTROL
Package: atlauncher
Version: $v-1mcos
Architecture: all
Maintainer: MC-OS <mcos@users.noreply.github.com>
Section: games
Priority: optional
Homepage: https://github.com/ATLauncher/ATLauncher
Depends: openjdk-25-jre | java21-runtime | java17-runtime
Description: Minecraft launcher with ready-made modpacks
 ATLauncher's official build, as offered by MC OS Setup.
CONTROL
rm -f mcos-repo/atlauncher_*.deb
dpkg-deb --root-owner-group --build "$top" "mcos-repo/atlauncher_$v-1mcos_all.deb"
