#!/usr/bin/bash
# Packs MC-OS's own programs and settings from root/ into one package, mcos-core, in
# mcos-repo/ (installed on the ISO). The workflow also publishes it as a GitHub release
# of this repository, where MC-OS Update finds it: a fix here reaches every MC-OS.
# Runs in the Fedora build container, after .github/build-muvm.sh.
set -euo pipefail
dnf -y install rpm-build desktop-file-utils python3 gcc kernel-headers >/dev/null

# Nothing broken gets out: every script must at least parse.
fail=0
while IFS= read -r -d '' f; do
    case $(head -c 100 "$f") in
        '#!/usr/bin/python3'*) python3 -m py_compile "$f" 2>&1 || fail=1 ;;
        '#!/usr/bin/bash'* | '#!/bin/bash'* | '#!/bin/sh'*) bash -n "$f" || fail=1 ;;
    esac
done < <(find root/usr/bin root/usr/libexec -maxdepth 1 -type f -print0)
for f in root/usr/share/applications/mcos-*.desktop root/etc/xdg/autostart/mcos-*.desktop; do
    desktop-file-validate "$f" || fail=1
done
python3 -c 'import json, sys; json.load(open(sys.argv[1]))' root/usr/share/mcos/github-apps.json || fail=1
find root -name __pycache__ -prune -exec rm -rf {} +
(( fail == 0 )) || { echo "mcos-core: a file above is broken; not packing it"; exit 1; }

# (the workflow gives the Intel/AMD and the ARM build the same version)
version=${MCOS_CORE_VERSION:-$(date -u +%Y%m%d.%H%M)}
stage=$(mktemp -d)
cp -a root/usr "$stage/"
gcc -O2 -Wall -shared -fPIC -o "$stage/usr/lib/mcos/libmcos-erase.so" packages/mcos-erase/mcos-erase.c
mkdir -p "$stage/etc/xdg/autostart"
cp -a root/etc/xdg/autostart/mcos-*.desktop "$stage/etc/xdg/autostart/"
cp -a root/etc/xdg/mimeapps.list "$stage/etc/xdg/"

files=$(cd "$stage" && find . -type f -o -type l | sed 's|^\.||' | grep -v '^/etc/xdg/mimeapps.list$' | sort)
dirs="/usr/share/mcos
/usr/share/plymouth/themes/mcos
/usr/share/mcos/power-menu
/usr/lib/mcos-sandbox
/usr/libexec/mcos-sandbox"

top=$(mktemp -d)
mkdir -p "$top/SPECS"
cat > "$top/SPECS/mcos-core.spec" <<SPEC
Name:           mcos-core
Version:        $version
Release:        1
Summary:        MC-OS's own programs and settings
License:        GPL-3.0-or-later
URL:            https://github.com/Kinggregv2/MCOS
Requires:       python3-pyqt6
Requires:       python3-pillow
AutoReqProv:    no

%description
MC-OS Update, Sandbox, Apps, Change Password, MC OS Server, the sound settings watcher, the Minecraft
updater, the NVIDIA setup, the sandbox VM launcher, faster-download network settings and MC-OS's default settings. Updated by MC-OS Update.

%global __os_install_post %{nil}
%global debug_package %{nil}

%install
cp -a $stage/. %{buildroot}/

%post
/usr/libexec/mcos-branding >/dev/null 2>&1 || :
update-mime-database /usr/share/mime >/dev/null 2>&1 || :
update-desktop-database /usr/share/applications >/dev/null 2>&1 || :
systemctl daemon-reload >/dev/null 2>&1 || :
systemctl --global enable mcos-minecraft-updater.service >/dev/null 2>&1 || :
systemctl enable mcos-update-recover.service mcos-update-good.service mcos-timezone.service >/dev/null 2>&1 || :
# faster downloads (usr/lib/sysctl.d/60-mcos-network.conf, NetworkManager Wi-Fi setting): now, not at next start
modprobe tcp_bbr >/dev/null 2>&1 || :
sysctl --system >/dev/null 2>&1 || :
nmcli general reload conf >/dev/null 2>&1 || :

# a Fedora update would bring Fedora's logos or name back: put MC OS's back
%triggerin -- fedora-logos, fedora-release-common, fedora-release-kde, fedora-release-identity-kde
/usr/libexec/mcos-branding >/dev/null 2>&1 || :

# new or updated Fedora wallpapers/backgrounds get the placeholder too, and KDE's power menu becomes MC OS's
%filetriggerin -- /usr/share/backgrounds /usr/share/wallpapers /usr/share/icons/hicolor /usr/share/pixmaps /usr/share/cockpit /usr/share/plasma/shells /usr/share/plasma/look-and-feel
/usr/libexec/mcos-branding >/dev/null 2>&1 || :

%files
%config /etc/xdg/mimeapps.list
$(printf '%s\n' "$dirs" | sed 's/^/%dir /')
$files
SPEC
rpmbuild -bb --define "_topdir $top" "$top/SPECS/mcos-core.spec"
mkdir -p mcos-repo
cp "$top"/RPMS/*/mcos-core-*.rpm mcos-repo/
ls -l mcos-repo/mcos-core-*.rpm
