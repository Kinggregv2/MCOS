#!/usr/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Installs a package made by build-deb.sh in a fresh Debian (a container, as root) with MC OS's
# package sources, and checks it: test-deb.sh PACKAGE.deb
# No NVIDIA card is needed, and none is tested: what's checked is that the driver builds for
# Debian's newest kernel and that every library finds everything it needs.
set -euo pipefail
deb=$(realpath "$1")
export DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
name=$(dpkg-deb -f "$deb" Package)
driver=$(dpkg-deb -f "$deb" Version); driver=${driver%-*}
bad=0; fail() { echo "FAILED: $*"; bad=1; }

dpkg --add-architecture i386
apt-get -qq update
apt-get -y -qq install initramfs-tools linux-image-amd64 linux-headers-amd64 >/dev/null
# a computer with Debian's own parts of the driver: they have to make room
apt-get -y -qq --no-install-recommends install libnvidia-egl-wayland1 >/dev/null
kernel=$(dpkg-query -W -f '${Package}\n' 'linux-image-[0-9]*' | sort -V | tail -n1); kernel=${kernel#linux-image-}
apt-get -y -qq install "$deb" >/tmp/install.log 2>&1 || { tail -n 60 /tmp/install.log /var/lib/dkms/nvidia/"$driver"/build/make.log || true; fail "installing it"; exit 1; }
! base=$(dpkg-query -W -f '${db:Status-Status}' libnvidia-egl-wayland1 2>/dev/null) || [[ $base != installed ]] || fail "Debian's package is still there"

dkms status
dkms status -m nvidia -v "$driver" -k "$kernel" | grep -q installed || fail "no driver for kernel $kernel"
for m in nvidia nvidia-modeset nvidia-drm nvidia-uvm; do
    [[ $(modinfo -k "$kernel" -F version "$m") == "$driver" ]] || fail "$m isn't version $driver"
    [[ $(modinfo -k "$kernel" -F vermagic "$m") == "$kernel "* ]] || fail "$m is for another kernel"
done
lsinitramfs "/boot/initrd.img-$kernel" >/tmp/initrd
grep -q 'modprobe.d/nvidia.*-utils.conf' /tmp/initrd || fail "the open driver isn't switched off in the start-up files"

# every library finds the others, 64 and 32 bit
apt-get -y -qq install libc6:i386 libgcc-s1:i386 zlib1g:i386 libx11-6:i386 libxext6:i386 libgl1:i386 libegl1:i386 \
    libdrm2:i386 libgbm1:i386 >/dev/null
n=0
while read -r f; do
    [[ -f $f && ! -L $f ]] || continue
    case $f in
        *xorg*) continue ;;  # the X server has the rest
        */libnvidia-pkcs11.so*) continue ;;  # for OpenSSL 1.1; the one for OpenSSL 3 is next to it
        /usr/lib/x86_64-linux-gnu/*.so* | /usr/bin/nvidia-*) ;;
        /usr/lib/i386-linux-gnu/*.so*) ;;
        *) continue ;;
    esac
    [[ $(head -c4 "$f" | tail -c3) == ELF ]] || continue
    n=$((n + 1))
    missing=$(ldd "$f" 2>&1 | grep -E 'not found' || true)
    [[ -z $missing ]] || fail "$f: $missing"
done < <(dpkg -L "$name")
echo "$n programs and libraries checked"
(( n > 60 )) || fail "too few libraries"
ldconfig -p | grep -c "libcuda.so.1 \|libGLX_nvidia.so.0 " | grep -qx 4 || fail "libraries aren't found (64 and 32 bit)"
# without a card it has to say just that
smi=$(nvidia-smi 2>&1 || true); echo "$smi"
grep -qi "couldn't communicate\|No devices\|not found" <<<"$smi" || fail "nvidia-smi doesn't start"

# nothing of it is left after removing it
apt-get -y -qq purge "$name" >/dev/null
[[ -z $(dkms status -m nvidia) ]] || fail "the driver is still there after removing it"
(( bad == 0 )) && echo "All good: $name $driver, kernel $kernel"
exit $bad
