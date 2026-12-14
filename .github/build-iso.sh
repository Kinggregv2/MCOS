#!/usr/bin/bash
# Runs inside a Fedora container: builds the MC-OS live ISO into ./out
set -euo pipefail
dnf -y install kiwi kiwi-systemdeps distribution-gpg-keys rpm-build createrepo_c 'dnf-command(builddep)' 'dnf-command(download)'

# Rebuild Fedora's plasma-setup with the MC-OS patch (packages/plasma-setup/)
# and offer it to kiwi through a local repository (mcos-repo/, see teams/mcos.xml).
build_plasma_setup() {
    local top=/tmp/rpmbuild spec
    mkdir -p "$top"/SOURCES /tmp/srpm
    dnf download --source --destdir=/tmp/srpm plasma-setup
    rpm -i --define "_topdir $top" /tmp/srpm/plasma-setup-*.src.rpm
    spec=$top/SPECS/plasma-setup.spec
    cp packages/plasma-setup/mcos-encryption.patch "$top"/SOURCES/
    # add the patch and mark the build as MC-OS's (newer than Fedora's same version)
    sed -i '/^Source0\?:/a Patch9001: mcos-encryption.patch' "$spec"
    sed -i -E 's/^(Release:\s*\S+)/\1.mcos1/' "$spec"
    grep -q '%autosetup' "$spec" || sed -i '/^%setup/a %patch -P9001 -p1' "$spec"
    dnf -y builddep "$spec"
    rpmbuild -bb --define "_topdir $top" "$spec"
    mkdir -p mcos-repo
    cp "$top"/RPMS/*/plasma-setup*.rpm mcos-repo/
}
build_plasma_setup

# MC-OS Sandbox's VM launcher (patched muvm)
.github/build-muvm.sh

# MC-OS's own programs and settings as one package (also published for MC-OS Update)
.github/build-mcos-core.sh

# (mcos-repo/ also holds Audio Nodes, MC-Browser, the MC OS launcher, MC OS Server and the MCOS Store, downloaded from their latest
# GitHub releases by the workflow; MC-OS Update keeps them up to date from there)
if compgen -G 'mcos-repo/mcbrowser-*.rpm' >/dev/null; then
    sed -i 's|^\(\s*\)<!-- MCBROWSER:.*-->$|\1<package name="mcbrowser"/>  <!-- MC-Browser, the web browser -->|' teams/mcos.xml
fi
if compgen -G 'mcos-repo/mcos-launcher-*.rpm' >/dev/null; then
    sed -i 's|^\(\s*\)<!-- MCOSLAUNCHER:.*-->$|\1<package name="mcos-launcher"/>  <!-- the MC OS launcher -->|' teams/mcos.xml
fi
if compgen -G 'mcos-repo/mcos-server-*.rpm' >/dev/null; then
    sed -i 's|^\(\s*\)<!-- MCOSSERVER:.*-->$|\1<package name="mcos-server"/>  <!-- MC OS Server: Run Minecraft server -->|' teams/mcos.xml
fi
if compgen -G 'mcos-repo/mcos-store-*.rpm' >/dev/null; then
    sed -i 's|^\(\s*\)<!-- MCOSSTORE:.*-->$|\1<package name="mcos-store"/>  <!-- the MCOS Store -->|' teams/mcos.xml
fi
if compgen -G 'mcos-repo/mc-share-*.rpm' >/dev/null; then
    sed -i 's|^\(\s*\)<!-- MCSHARE:.*-->$|\1<package name="mc-share"/>  <!-- MC Share: torrents + Backup buddies -->|' teams/mcos.xml
fi
createrepo_c mcos-repo
# Prism Launcher's Copr key, which kiwi checks its packages against (teams/mcos.xml)
curl -fsSL -o /tmp/prismlauncher-copr.gpg \
    https://download.copr.fedorainfracloud.org/results/g3tchoo/prismlauncher/pubkey.gpg
# RPMs from local-rpms/ go onto the system for MC-OS Apps to install on request
install -Dm644 -t root/usr/share/mcos/packages local-rpms/*.rpm
# kiwi 11 dropped --color-output, which Fedora's wrapper still passes
sed -i 's/ --color-output//' kiwi-build
./kiwi-build --kiwi-file=Fedora.kiwi --image-type=iso \
    --image-profile=KDE-Desktop-Live --output-dir=/src/out

# Show what takes the most space, to help keep the ISO small
root=$PWD/out-build/build/image-root
if [[ -d $root ]]; then
    echo "Largest packages (installed size, MiB):"
    { rpm --root "$root" -qa --qf '%{SIZE} %{NAME}\n' | sort -rn | head -40 |
        awk '{printf "%8.1f  %s\n", $1/1048576, $2}'; } || true
fi
