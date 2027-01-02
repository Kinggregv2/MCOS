#!/usr/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Packs what fetch.py downloaded as one Debian package. NVIDIA's files stay exactly as they are
# (its license asks for that), they only go where Debian looks for them.
# Runs as root in Debian: build-deb.sh FAMILY DIR OUT
#   FAMILY  nvidia or nvidia-580; the package is mcos-FAMILY
#   DIR     what fetch.py made
# KERNEL=7.3 is the newest kernel series it was tested with (see "preferences" below).
set -euo pipefail
family=$1 dir=$(realpath "$2") out=$(realpath "$3") here=$(dirname "$(realpath "$0")")
: "${KERNEL:?}"
name=mcos-$family
other=$([[ $family == nvidia ]] && echo mcos-nvidia-580 || echo mcos-nvidia)
full=$(awk '$1 ~ /^nvidia(-580xx)?-utils$/ { print $2 }' "$dir/versions")
driver=${full%-*}
# the time in it: a new build is always newer, also when only a part of it changed
version=$full.${BUILD_TIME:-$(date -u +%Y%m%d%H%M)}

top=$(mktemp -d); chmod 755 "$top"; trap 'rm -rf "$top"' EXIT
for p in "$dir"/*/; do
    (cd "$p" && find . -mindepth 1 -maxdepth 1 -name '.*' -prune -o -mindepth 1 -maxdepth 1 -print0 |
        xargs -0 -I{} cp -a {} "$top/")
done

# 64 and 32 bit libraries: Arch's folders -> Debian's
l64=$top/usr/lib/x86_64-linux-gnu l32=$top/usr/lib/i386-linux-gnu
mkdir -p "$l64" "$l32/vdpau" "$l64/nvidia"
find "$top/usr/lib" -maxdepth 1 -name '*.so*' -exec mv -t "$l64" {} +
mv "$top/usr/lib/"{gbm,vdpau} "$l64/"
# DLSS for Windows games: Proton looks for it next to the driver's libraries
[[ ! -d $top/usr/lib/nvidia/wine ]] || mv "$top/usr/lib/nvidia/wine" "$l64/nvidia/"
rmdir "$l32/vdpau"; mv "$top"/usr/lib32/* "$l32/"; rmdir "$top/usr/lib32"
# only for compiling other programs
rm -rf "$top"/usr/{lib,share}/pkgconfig "$top/usr/share/wayland-eglstream"
# Debian keeps licenses with the documentation
mkdir -p "$top/usr/share/doc/$name"
for l in "$top"/usr/share/licenses/*; do
    [[ -d $l && ! -L $l ]] || continue
    mkdir -p "$top/usr/share/doc/$name/licenses/${l##*/}"; cp -a "$l"/* "$top/usr/share/doc/$name/licenses/${l##*/}/"
done
rm -rf "$top/usr/share/licenses"
cp "$dir/versions" "$top/usr/share/doc/$name/cachyos-versions"
cat >"$top/usr/share/doc/$name/copyright" <<C
NVIDIA's driver, as packed by CachyOS (https://github.com/CachyOS/CachyOS-PKGBUILDS) and by
Arch Linux. Put into a Debian package by MC OS (https://github.com/Kinggregv2/MCOS,
packages/nvidia); NVIDIA's programs and libraries are unchanged.
The licenses, NVIDIA's first, are in /usr/share/doc/$name/licenses.
C
install -Dm644 "$here/71-mcos-nvidia-power.rules" "$top/usr/lib/udev/rules.d/71-mcos-nvidia-power.rules"

# MC OS waits with the next kernel series (7.3 -> 7.4) until the driver was built for it here;
# without a driver the next start would have no picture. Fixes within a series come right away.
mkdir -p "$top/etc/apt/preferences.d"
cat >"$top/etc/apt/preferences.d/00mcos-nvidia-kernel" <<P
Explanation: MC OS: the NVIDIA driver is tested with kernel $KERNEL. A newer one comes with the
Explanation: next version of $name.
Package: linux-image-amd64 linux-headers-amd64
Pin: version $KERNEL.*
Pin-Priority: 990
P

mkdir "$top/DEBIAN"
(cd "$top" && find etc -type f | sed 's|^|/|') >"$top/DEBIAN/conffiles"
echo 'activate-noawait ldconfig' >"$top/DEBIAN/triggers"
size=$(du -sk --exclude=DEBIAN "$top" | cut -f1)
# what Debian and NVIDIA call the same files
theirs="nvidia-driver, nvidia-driver-libs, nvidia-driver-cuda, nvidia-driver-bin, nvidia-driver-full, nvidia-driver-common, nvidia-open, \
nvidia-alternative, nvidia-kernel-common, nvidia-kernel-support, nvidia-modprobe, nvidia-persistenced, nvidia-powerd, nvidia-settings, nvidia-smi, \
nvidia-xconfig, nvidia-vdpau-driver, nvidia-opencl-icd, nvidia-egl-icd, nvidia-vulkan-icd, nvidia-egl-common, nvidia-vulkan-common, \
nvidia-suspend-common, xserver-xorg-video-nvidia, libegl-nvidia0, libgles-nvidia1, libgles-nvidia2, libglx-nvidia0, libnvcuvid1, libcuda1, \
libcudadebugger1, libnvidia-allocator1, libnvidia-api1, libnvidia-cfg1, libnvidia-egl-gbm1, libnvidia-egl-wayland1, libnvidia-egl-wayland21, \
libnvidia-egl-xcb1, libnvidia-egl-xlib1, libnvidia-eglcore, libnvidia-encode1, libnvidia-fbc1, libnvidia-glcore, libnvidia-glvkspirv, \
libnvidia-gpucomp, libnvidia-ml1, libnvidia-ngx1, libnvidia-nvvm4, libnvidia-opticalflow1, libnvidia-present, libnvidia-ptxjitcompiler1, \
libnvidia-rtcore, libnvidia-sandboxutils, libnvidia-vksc-core1, libnvidia-tileiras, libnvoptix1, libxnvctrl0"
modules="nvidia-kernel-dkms, nvidia-open-kernel-dkms, nvidia-kernel-open-dkms, nvidia-dkms, nvidia-open-dkms"
provides="nvidia-driver (= $driver), nvidia-smi (= $driver), nvidia-settings (= $driver), nvidia-opencl-icd (= $driver), \
libcuda1 (= $driver), libnvcuvid1 (= $driver), libnvidia-encode1 (= $driver), libnvidia-ml1 (= $driver), libnvidia-fbc1 (= $driver), \
libnvoptix1 (= $driver), opencl-icd, vulkan-icd"
cat >"$top/DEBIAN/control" <<C
Package: $name
Version: $version
Architecture: amd64
Maintainer: MC-OS <mcos@users.noreply.github.com>
Installed-Size: $size
Section: non-free/graphics
Priority: optional
Homepage: https://github.com/Kinggregv2/MCOS
Depends: dkms, gcc, g++, make, xz-utils, linux-headers-amd64, kmod, initramfs-tools | dracut, libc6 (>= 2.38), zlib1g,
 libgl1, libglx0, libegl1, libgles1, libgles2, libopengl0, libglvnd0, libgbm1, libdrm2, libvulkan1, libvdpau1,
 libwayland-client0, libwayland-server0, libx11-6, libx11-xcb1, libxext6, libxv1, libxcb1, libxcb-dri3-0,
 libxcb-present0, libxcb-sync1, libgtk-3-0t64, libjansson4, libdbus-1-3, ocl-icd-libopencl1 | libopencl1
Recommends: nvidia-vaapi-driver
Provides: $provides
Conflicts: $other, $theirs,
 $modules
Replaces: $other, $theirs,
 $modules
Description: NVIDIA driver $driver, from CachyOS
 The driver, its kernel modules (built for your kernel while installing), 32-bit libraries for
 games, CUDA and NVIDIA Settings.
C

cat >"$top/DEBIAN/postinst" <<P
#!/bin/sh
set -e
[ "\$1" = configure ] || exit 0
systemd-sysusers >/dev/null 2>&1 || :
# builds it for the running kernel and the newest one, and says so (exit code) if it can't
/usr/lib/dkms/common.postinst nvidia $driver "" x86_64 "\$2"
# the blacklist of the open driver has to be in the start-up files too
if command -v update-initramfs >/dev/null; then update-initramfs -u -k all
elif command -v dracut >/dev/null; then dracut --force --regenerate-all; fi
SERVICES
# the old driver keeps running until the next start, and doesn't fit the new files
if [ -d /run/systemd/system ]; then
    systemctl daemon-reload || :
    touch /run/reboot-required
fi
exit 0
P
services=
if [[ $family == nvidia-580 ]]; then  # (as CachyOS's package does; newer drivers do this themselves)
    services='[ -n "$2" ] || systemctl enable nvidia-suspend.service nvidia-hibernate.service nvidia-resume.service || :'
fi
SERVICES=$services perl -pi -e 's/^SERVICES$/$ENV{SERVICES}/' "$top/DEBIAN/postinst"
cat >"$top/DEBIAN/prerm" <<P
#!/bin/sh
dkms remove -m nvidia -v $driver --all >/dev/null 2>&1 || :
if [ "\$1" = remove ]; then
    systemctl disable nvidia-suspend.service nvidia-hibernate.service nvidia-resume.service nvidia-powerd.service \\
        nvidia-persistenced.service >/dev/null 2>&1 || :
fi
exit 0
P
cat >"$top/DEBIAN/postrm" <<'P'
#!/bin/sh
if [ "$1" = remove ] && command -v update-initramfs >/dev/null; then update-initramfs -u -k all || :; fi
exit 0
P
chmod 755 "$top/DEBIAN/"{postinst,prerm,postrm}
mkdir -p "$out"
dpkg-deb --root-owner-group -Zzstd "-z${LEVEL:-19}" --build "$top" "$out/${name}_${version}_amd64.deb"
