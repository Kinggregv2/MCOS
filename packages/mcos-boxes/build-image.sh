#!/usr/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Makes the Debian every box starts from: $1 (a .qcow2). Run as root in a privileged debian:trixie container.
set -euo pipefail
cd "$(dirname "$0")"
out=$(realpath -m "$1") work=${WORK:-/tmp/mcos-box-image}
apt-get install -y -qq --no-install-recommends mmdebstrap extlinux syslinux-common qemu-utils e2fsprogs ca-certificates python3 curl libwayland-dev wayland-protocols >/dev/null
rm -rf "$work"; mkdir -p "$work"
packages="linux-image-amd64 systemd-sysv systemd-timesyncd udev dbus dbus-user-session libpam-systemd sudo apt-utils
 ca-certificates debian-archive-keyring unattended-upgrades locales iproute2 procps less socat
 xwayland wayland-utils openbox foot thunar mousepad zenity firefox-esr xdg-utils xdg-desktop-portal-gtk desktop-file-utils
 shared-mime-info libgtk-3-bin libglib2.0-bin x11-utils python3 python3-gi gir1.2-gtk-3.0 librsvg2-common adwaita-icon-theme dconf-gsettings-backend
 pipewire pipewire-pulse wireplumber pulseaudio-utils fonts-noto-core fonts-noto-color-emoji fonts-dejavu-core
 xarchiver thunar-archive-plugin zip unzip webp-pixbuf-loader libavif-gdk-pixbuf heif-gdk-pixbuf
 v4l2loopback-dkms linux-headers-amd64
 gvfs gvfs-backends udisks2 polkitd ntfs-3g exfatprogs dosfstools
 network-manager wpasupplicant wireless-regdb nftables dnsmasq tor wireguard-tools
 firmware-iwlwifi firmware-realtek firmware-atheros firmware-mediatek firmware-brcm80211 firmware-misc-nonfree"
python3 guest/update.py download "$work/mcbrowser.deb"
# (Debian's servers sometimes hang up in the middle of 600 files, and apt doesn't try those again)
for try in 1 2 3; do
    rm -rf "$work/system"
    mmdebstrap --variant=important --include="$(echo $packages | tr ' ' ,)" \
        --aptopt='APT::Install-Recommends "false"' --aptopt='Acquire::Retries "5"' --aptopt='Acquire::https::Pipeline-Depth "0"' ${MCOS_APT_CONF:+--aptopt="$MCOS_APT_CONF"} \
        --dpkgopt='path-exclude=/usr/share/doc/*' --dpkgopt='path-include=/usr/share/doc/*/copyright' \
        --dpkgopt='path-exclude=/usr/share/man/*' --dpkgopt=force-unsafe-io \
        --customize-hook="copy-in $work/mcbrowser.deb /var/tmp" \
        --customize-hook='chroot "$1" sh -c "apt-get install -y /var/tmp/mcbrowser.deb && rm /var/tmp/mcbrowser.deb"' \
        trixie "$work/system" guest/root/etc/apt/sources.list.d/debian.sources && break
    [ $try != 3 ]; sleep 20
done
s=$work/system
rm -f "$s/etc/apt/sources.list" "$s"/etc/apt/sources.list.d/0000*
cp -a --no-preserve=ownership guest/root/. "$s/"
chmod 440 "$s/etc/sudoers.d/mcos"
install -m 644 guest/*.py host/wire.py "$s/usr/lib/mcos-box/"
languages=../../root/usr/libexec/mcos-update-languages
[ ! -f $languages ] || install -m 755 $languages "$s/usr/lib/mcos-box/"
python3 make-protocol.py >"$s/usr/lib/mcos-box/protocol.py"
chroot "$s" bash -euc '
useradd -m -u 1000 -s /bin/bash -G audio,video,plugdev,dialout user
passwd -l root >/dev/null
mkdir -p /var/lib/systemd/linger; touch /var/lib/systemd/linger/user
systemctl -q enable mcos-box-agent mcos-box-home NetworkManager
systemctl -q disable dnsmasq tor nftables apparmor 2>/dev/null || true
systemctl -q disable getty@tty1 || true
systemctl -q mask NetworkManager-wait-online systemd-networkd
systemctl -q --global enable mcos-windows mcos-sound mcos-devices mcos-x11.socket pipewire.socket pipewire-pulse.socket wireplumber
echo "en_US.UTF-8 UTF-8" >/etc/locale.gen; locale-gen >/dev/null; echo LANG=en_US.UTF-8 >/etc/default/locale
sed -i "s/^MODULES=.*/MODULES=list/" /etc/initramfs-tools/initramfs.conf
printf "virtio_pci\nvirtio_blk\next4\n" >>/etc/initramfs-tools/modules
ls /lib/modules/*/updates/dkms/v4l2loopback.ko*
update-initramfs -u -k all >/dev/null 2>&1
update-desktop-database
: >/etc/machine-id; rm -f /var/lib/dbus/machine-id /var/lib/systemd/random-seed
apt-get clean; rm -rf /var/lib/apt/lists/*
'
# getty and login programs the user never sees in the menu
for f in openbox foot-server footclient thunar-settings thunar-bulk-rename xfce4-about org.xfce.mousepad-settings; do
    [ ! -f "$s/usr/share/applications/$f.desktop" ] || echo "NoDisplay=true" >>"$s/usr/share/applications/$f.desktop"
done
if [ -n "${MCOS_BOX_TEST:-}" ]; then  # only for tests/: lets them look inside, and use this image as a whole computer
    touch "$s/etc/mcos-box-test"
    printf '%s\n' '[Unit]' 'ConditionPathExists=/dev/disk/by-label/NESTED' 'After=dbus.service NetworkManager.service' '[Service]' \
        'ExecStartPre=/bin/mount /dev/disk/by-label/NESTED /mnt' 'ExecStart=/bin/bash /mnt/run.sh' \
        '[Install]' 'WantedBy=multi-user.target' >"$s/etc/systemd/system/mcos-test.service"
    chroot "$s" systemctl -q enable mcos-test
fi
echo '/dev/vda / ext4 rw,noatime,discard,errors=remount-ro 0 1' >"$s/etc/fstab"
echo box >"$s/etc/hostname"; printf '127.0.0.1 localhost\n127.0.1.1 box\n::1 localhost ip6-localhost\n' >"$s/etc/hosts"
rm -f "$s/etc/resolv.conf"
mkdir -p "$s/boot/extlinux"
cat >"$s/boot/extlinux/extlinux.conf" <<'C'
DEFAULT box
PROMPT 0
TIMEOUT 0
LABEL box
  KERNEL /vmlinuz
  INITRD /initrd.img
  APPEND root=/dev/vda rw console=ttyS0 quiet systemd.show_status=0 panic=5
C
[ -z "${MCOS_BOX_TEST:-}" ] || sed -i 's/APPEND/& intel_iommu=on/' "$s/boot/extlinux/extlinux.conf"
cp /usr/lib/syslinux/modules/bios/ldlinux.c32 "$s/boot/extlinux/"
# the whole disk is one file system, so there are no partitions to look after; 200 GB, but only
# what's used takes up space
truncate -s 200G "$work/disk.raw"
mkfs.ext4 -q -F -O ^64bit,^metadata_csum -m 1 -L box -d "$s" "$work/disk.raw"
mkdir -p "$work/mnt"; mount -o loop "$work/disk.raw" "$work/mnt"
extlinux --install "$work/mnt/boot/extlinux"
umount "$work/mnt"
mkdir -p "$(dirname "$out")"; rm -f "$out"
qemu-img convert -c -O qcow2 -o compression_type=zstd "$work/disk.raw" "$out"
du -sh "$s"; ls -lh "$out"
rm -rf "$work"
