#!/usr/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds MC-OS on Debian: out/mc-os-debian-ARCH.iso. Runs as root in a debian:trixie container
# (docker run --privileged), from the repository's folder.
# mcos-repo/*.deb (the MC-OS apps' newest releases, downloaded by the workflow) go on it too.
#   editions/debian/packages.txt   what's installed
#   root/                          MC-OS's own files, the same on every edition (as mcos-core.deb)
#   editions/debian/root/          files only the Debian edition has
#   editions/debian/configure.sh   settings, run inside the new system
# MCOS_EDITION=secure builds Secure MC OS instead (editions/secure/README.md): out/mc-os-secure-ARCH.iso.
# MCOS_STAGE=system stops after making the system in $WORK/system; MCOS_STAGE=iso only packs it.
set -euo pipefail
here=editions/debian
WORK=${WORK:-/tmp/mcos-debian}
arch=$(dpkg --print-architecture)
stage=${MCOS_STAGE:-all}
edition=${MCOS_EDITION:-debian} own=editions/${MCOS_EDITION:-debian}
sys=$WORK/system
mkdir -p "$WORK" out

if [[ $stage != iso ]]; then
    apt-get update -qq
    apt-get install -y -qq mmdebstrap squashfs-tools xorriso mtools dosfstools ca-certificates desktop-file-utils \
        "grub-efi-$arch-bin" "grub-efi-$arch-signed" shim-signed >/dev/null
    $here/build-debs.sh
    rm -rf "$sys"
    without=/dev/null; [[ ! -e $own/without.txt ]] || without=$own/without.txt
    packages=$(sed -E 's/#.*//' $here/packages.txt | awk -v a="$arch" '
        FILENAME != "-" { skip[$1]; next }
        $1 in skip { next }
        NF && (!$2 || $2 == "[" a "]") { gsub("@ARCH@", a, $1); print $1 }' "$without" - | paste -sd,)
    # Debian's packages; the pins and sources are there from the start, so backports' kernel is used
    mmdebstrap --variant=important --architectures="$arch" --include="$packages" \
        --aptopt='APT::Install-Recommends "false"' --aptopt='Acquire::Retries "5"' \
        ${MCOS_APT_CONF:+--aptopt="$MCOS_APT_CONF"} \
        --dpkgopt='path-exclude=/usr/share/doc/*' --dpkgopt='path-include=/usr/share/doc/*/copyright' \
        --dpkgopt='path-exclude=/usr/share/man/*' --dpkgopt=force-unsafe-io \
        --setup-hook='mkdir -p "$1/etc/apt/preferences.d" "$1/etc/default" "$1/usr/share/man/man1"' \
        --setup-hook="cp $here/root/etc/apt/preferences.d/mcos \"\$1/etc/apt/preferences.d/\"" \
        --setup-hook="cp $here/root/etc/default/grub \"\$1/etc/default/grub\"" \
        --skip=cleanup/apt/lists \
        trixie "$sys" $here/root/etc/apt/sources.list.d/debian.sources
    rm -f "$sys/etc/apt/sources.list"
    cp -a $here/root/. "$sys/"
    # (all of it, / and /etc too, would otherwise belong to whoever built it)
    (cd "$here/root" && find . -printf '%P\0') | while IFS= read -r -d '' f; do chown -h 0:0 "$sys/$f"; done
    # MC-OS's own programs and apps
    mkdir -p "$sys/tmp/debs"
    cp mcos-repo/*.deb "$sys/tmp/debs/"
    cp $here/configure.sh "$sys/tmp/"
    [[ $edition == debian ]] || cp "$own/configure.sh" "$sys/tmp/configure-$edition.sh"
    for d in dev proc sys; do mount --rbind "/$d" "$sys/$d"; mount --make-rslave "$sys/$d"; done
    cp -L /etc/resolv.conf "$WORK/resolv.conf"; rm -f "$sys/etc/resolv.conf"; cp "$WORK/resolv.conf" "$sys/etc/resolv.conf"
    trap 'umount -R -l "$sys/dev" "$sys/proc" "$sys/sys" 2>/dev/null || true' EXIT
    [[ -z ${MCOS_APT_CONF:-} ]] || cp "${MCOS_CA:-/dev/null}" "$sys${MCOS_CA:-/tmp/none}"
    [[ -z ${MCOS_APT_CONF:-} ]] || echo "$MCOS_APT_CONF" >"$sys/etc/apt/apt.conf.d/99build"
    chroot "$sys" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 HOME=/root MCOS_EDITION="$edition" bash /tmp/configure.sh
    umount -R -l "$sys/dev" "$sys/proc" "$sys/sys"
    trap - EXIT
    [[ -z ${MCOS_CA:-} ]] || rm -f "$sys$MCOS_CA"
    rm -rf "$sys/tmp/"* "$sys/etc/apt/apt.conf.d/99build" "$sys/var/lib/apt/lists/"* "$sys/var/cache/apt/"*.bin "$sys/root/.cache"
    ln -sf ../run/systemd/resolve/stub-resolv.conf "$sys/etc/resolv.conf"
    echo "Biggest packages (MiB):"
    chroot "$sys" dpkg-query -W -f '${Installed-Size} ${Package} ${Version}\n' | sort -rn | awk 'NR <= 30 {printf "%6.0f %s %s\n", $1/1024, $2, $3}'
fi
[[ $stage != system ]] || exit 0

# --- the ISO: the system as one compressed file, its kernel, and Debian's signed shim + GRUB
iso=$WORK/iso
rm -rf "$iso"; mkdir -p "$iso"/{live,EFI/boot,boot/grub}
kernel=$(ls "$sys"/boot/vmlinuz-* | sort -V | tail -1)
cp "$kernel" "$iso/live/vmlinuz"
cp "$sys/boot/initrd.img-${kernel##*/vmlinuz-}" "$iso/live/initrd.img"
mksquashfs "$sys" "$iso/live/filesystem.squashfs" -noappend -no-progress -quiet \
    -comp zstd -Xcompression-level "${MCOS_ZSTD:-19}" -b 1M -wildcards \
    -e 'proc/*' 'sys/*' 'dev/*' 'run/*' 'tmp/*' 'boot/initrd.img-*'
case $arch in
    amd64) efi=x64 target=x86_64-efi ;;
    arm64) efi=aa64 target=arm64-efi ;;
esac
cp /usr/lib/shim/shim$efi.efi.signed "$iso/EFI/boot/boot$efi.efi"
cp /usr/lib/shim/mm$efi.efi "$iso/EFI/boot/mm$efi.efi"
cp /usr/lib/grub/$target-signed/gcd$efi.efi.signed "$iso/EFI/boot/grub$efi.efi"
mkdir -p "$iso/boot/grub/$target"
cp /usr/lib/grub/$target/*.mod /usr/lib/grub/$target/*.lst "$iso/boot/grub/$target/"
# straight into MC OS Setup, no menu
cat >"$iso/boot/grub/grub.cfg" <<'GRUB'
set timeout=0
set timeout_style=hidden
menuentry "MC OS" {
    linux /live/vmlinuz boot=live quiet splash
    initrd /live/initrd.img
}
GRUB
echo 'source /boot/grub/grub.cfg' >"$iso/boot/grub/$target/grub.cfg"
# what UEFI starts from a DVD or USB stick: a small FAT image with the same files
img=$iso/boot/grub/efi.img
truncate -s 8M "$img"; mkfs.vfat -n MCOSEFI "$img" >/dev/null
mmd -i "$img" ::/EFI ::/EFI/boot ::/EFI/debian
mcopy -i "$img" "$iso"/EFI/boot/*.efi ::/EFI/boot/
printf 'search --file --set=root /live/filesystem.squashfs\nset prefix=($root)/boot/grub\nconfigfile $prefix/grub.cfg\n' >"$WORK/efi-grub.cfg"
mcopy -i "$img" "$WORK/efi-grub.cfg" ::/EFI/debian/grub.cfg
out=out/mc-os-$edition-$arch.iso
rm -f "$out"
xorriso -as mkisofs -quiet -iso-level 3 -r -J -joliet-long -V MCOS -o "$out" \
    -e boot/grub/efi.img -no-emul-boot -append_partition 2 0xef "$img" -appended_part_as_gpt \
    -partition_offset 16 "$iso"
ls -lh "$out"
