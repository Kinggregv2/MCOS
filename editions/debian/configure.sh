#!/usr/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Runs inside the new system while the ISO is built (editions/debian/build-iso.sh): installs
# MC-OS's own packages (/tmp/debs) and sets up everything that isn't a file in root/.
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive
# nothing starts while the system is being made
printf '#!/bin/sh\nexit 101\n' >/usr/sbin/policy-rc.d; chmod 755 /usr/sbin/policy-rc.d

# the build's own copy of the package sources (debian.sources has them)
rm -f /etc/apt/sources.list.d/0000debian.sources

# --- MC-OS's programs and apps
apt-get -qq update
apt-get -y -qq --no-install-recommends install /tmp/debs/*.deb

# --- languages MC OS Setup offers
langs=$(python3 - <<'PY'
import re
text = open("/usr/bin/mcos-install").read()
block = re.search(r"^LANGUAGES = \[(.*?)^\]", text, re.S | re.M).group(1)
print("\n".join(re.findall(r'\("([a-z]{2}_[A-Z]{2}\.UTF-8)"', block)))
PY
)
for l in $langs; do echo "$l UTF-8"; done >/etc/locale.gen
locale-gen
printf 'LANG=en_US.UTF-8\n' >/etc/default/locale

# --- GRUB updates: keep the signed files in EFI/debian and the copy every computer finds
# (EFI/boot); the start-up list entry "MC OS" is made by MC OS Setup
debconf-set-selections <<'D'
grub-efi-amd64 grub2/force_efi_extra_removable boolean true
grub-efi-amd64 grub2/update_nvram boolean false
grub-efi-arm64 grub2/force_efi_extra_removable boolean true
grub-efi-arm64 grub2/update_nvram boolean false
D

# --- KDE's look: MC OS green, MC OS's wallpaper, one place to change the password
cat >>/etc/xdg/kdeglobals <<'K'

[General]
AccentColor=74,158,47
accentColorFromWallpaper=false

[KDE Control Module Restrictions]
kcm_users=false
K
for d in /usr/share/plasma/look-and-feel/*/contents/defaults; do
    [ -f "$d" ] || continue
    if grep -q '^\[Wallpaper\]' "$d"; then
        sed -i '/^\[Wallpaper\]/,/^\[/{s/^Image=.*/Image=MCOS/}' "$d"
        grep -A3 '^\[Wallpaper\]' "$d" | grep -q '^Image=' || sed -i '/^\[Wallpaper\]/a Image=MCOS' "$d"
    else
        printf '\n[Wallpaper]\nImage=MCOS\n' >>"$d"
    fi
done
printf '\n[Greeter][Wallpaper][org.kde.image][General]\nImage=file:///usr/share/wallpapers/MCOS/\n' >>/etc/xdg/kscreenlockerrc

# --- the start/unlock screen
theme=/usr/share/plymouth/themes/mcos
wall=$(ls /usr/share/wallpapers/MCOS/contents/images/*.png 2>/dev/null | sort -V | tail -n1 || true)
[ -f $theme/background.png ] || cp "${wall:-/usr/share/mcos/temporary-asset.png}" $theme/background.png
plymouth-set-default-theme mcos

/usr/libexec/mcos-branding
printf 'MC OS \\n \\l\n\n' >/etc/issue; echo 'MC OS' >/etc/issue.net; rm -f /etc/motd
echo "Pictures named after Debian (mcos-branding put MC OS's logo in them):"
find /usr/share/icons /usr/share/pixmaps /usr/share/images /usr/share/plymouth /usr/share/wallpapers /usr/share/sddm /usr/share/plasma \
    /usr/share/desktop-base -iregex '.*\(debian\|swirl\|distributor\|vendor\|ceratopsian\).*' \( -type f -o -type l \) 2>/dev/null || true  # (not all of these folders are there)

. /usr/lib/mcos/new-system.sh

# --- services
for unit in NetworkManager.service bluetooth.service cups.socket fstrim.timer mcos-nvidia-setup.service \
    mcos-update-recover.service mcos-update-good.service mcos-timezone.service; do
    # (other editions leave some out)
    [[ $MCOS_EDITION != debian && ! -e /usr/lib/systemd/system/$unit ]] || systemctl enable $unit
done
# NetworkManager looks after the network; tor only runs for sandboxed apps that ask for it
systemctl disable systemd-networkd.service systemd-networkd-wait-online.service networking.service 2>/dev/null || true
# (rewrites GRUB's file at every start; the count of starts after an update lives there)
systemctl mask grub-common.service
systemctl --global enable mcos-minecraft-updater.service

# --- the USB stick starts straight into MC OS Setup (/usr/bin/mcos-install) instead of a
# login screen; mcos-install-backend undoes this on the installed system
mkdir -p /etc/systemd/system-preset
printf 'enable mcos-installer.service\ndisable sddm.service\n' >/etc/systemd/system-preset/00-mcos-live.preset
systemctl disable sddm.service || true
rm -f /etc/systemd/system/display-manager.service
systemctl mask sddm.service
systemctl enable mcos-installer.service
systemctl set-default graphical.target

[[ $MCOS_EDITION == debian ]] || . "/tmp/configure-$MCOS_EDITION.sh"

passwd -d root; passwd -l root
echo mcos >/etc/hostname
printf '127.0.0.1 localhost mcos\n::1 localhost ip6-localhost ip6-loopback mcos\n' >/etc/hosts

# --- start-up image for the USB stick (every driver, live-boot, the MC OS start screen)
sed -i 's/^MODULES=.*/MODULES=most/' /etc/initramfs-tools/initramfs.conf
update-initramfs -u -k all

# the kernel's files in /boot are hard links into /usr here; on a computer /boot is its own
# partition, so they can't be
for f in /boot/*; do
    [ -f "$f" ] && [ "$(stat -c %h "$f")" -gt 1 ] || continue
    cp -p "$f" "$f.copy" && mv "$f.copy" "$f"
done

rm -f /usr/sbin/policy-rc.d
apt-get clean
: >/etc/machine-id
rm -f /var/lib/dbus/machine-id /var/lib/systemd/random-seed
rm -f /etc/ssh/ssh_host_*
