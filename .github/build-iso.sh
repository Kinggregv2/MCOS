#!/usr/bin/bash
# Runs inside a Fedora container: builds the MC-OS live ISO into ./out
set -euo pipefail
dnf -y install kiwi kiwi-systemdeps distribution-gpg-keys rpm-build createrepo_c 'dnf-command(builddep)' 'dnf-command(download)'

# Rebuild a Fedora package with an MC-OS patch (packages/NAME/PATCH) and offer it to kiwi
# through a local repository (mcos-repo/, see teams/mcos.xml).
rebuild_with_patch() {
    local name=$1 patch=$2 top=/tmp/rpmbuild-$1 spec
    mkdir -p "$top"/SOURCES /tmp/srpm-$name
    dnf download --source --destdir=/tmp/srpm-$name "$name"
    rpm -i --define "_topdir $top" /tmp/srpm-$name/"$name"-*.src.rpm
    spec=$top/SPECS/$name.spec
    cp "packages/$name/$patch" "$top"/SOURCES/
    # add the patch and mark the build as MC-OS's (newer than Fedora's same version)
    sed -i "0,/^Source0\?:/{/^Source0\?:/a Patch9001: $patch
}" "$spec"
    sed -i -E 's/^(Release:\s*\S+)/\1.mcos1/' "$spec"
    grep -qE '%autosetup|%autopatch' "$spec" || sed -i '/^%setup/a %patch -P9001 -p1' "$spec"
    dnf -y builddep "$spec"
    rpmbuild -bb --nocheck --define "_topdir $top" "$spec"
    mkdir -p mcos-repo
    cp "$top"/RPMS/*/*.rpm mcos-repo/
    rm -f mcos-repo/*-debuginfo-*.rpm mcos-repo/*-debugsource-*.rpm
}
# Dolphin: "Delete" (Shift+Delete, right-click > Delete) erases files for good
# through /usr/bin/mcos-secure-delete; also published for MC-OS Update (packages/dolphin/)
rebuild_with_patch dolphin mcos-secure-delete.patch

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
# ATLauncher, the other launcher MC OS Setup offers
.github/build-atlauncher.sh
createrepo_c mcos-repo
# Prism Launcher's Copr key, which kiwi checks its packages against (teams/mcos.xml)
curl -fsSL -o /tmp/prismlauncher-copr.gpg \
    https://download.copr.fedorainfracloud.org/results/g3tchoo/prismlauncher/pubkey.gpg
# RPMs from local-rpms/ go onto the system for MC-OS Apps to install on request
mkdir -p root/usr/share/mcos/packages
find local-rpms \( -name "*.$(uname -m).rpm" -o -name '*.noarch.rpm' \) -exec install -m644 -t root/usr/share/mcos/packages {} +
# kiwi 11 dropped --color-output, which Fedora's wrapper still passes
sed -i 's/ --color-output//' kiwi-build
./kiwi-build --kiwi-file=Fedora.kiwi --image-type=iso \
    --image-profile=KDE-Desktop-Live --output-dir=/src/out

# Show what takes the most space, to help keep the ISO small
root=$PWD/out-build/build/image-root
if [[ -d $root ]]; then
    echo "Kernel files:"; ls -l "$root"/usr/lib/modules/*/ "$root"/boot "$root"/boot/efi/EFI/* || true
    rpm --root "$root" -qa 'kernel*' 'shim*' 'grub2-efi*' || true
    echo "Largest packages (installed size, MiB):"
    { rpm --root "$root" -qa --qf '%{SIZE} %{NAME}\n' | sort -rn | head -40 |
        awk '{printf "%8.1f  %s\n", $1/1048576, $2}'; } || true
fi
