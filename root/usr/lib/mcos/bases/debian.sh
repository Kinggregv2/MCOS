# shellcheck shell=bash
# MC-OS on Debian. Loaded by /usr/libexec/mcos-base.
BASE_KIND=deb

base_version() { cut -d. -f1 /etc/debian_version | grep -E '^[0-9]+$'; }
base_installed() { [[ $(dpkg-query -W -f '${db:Status-Status}' -- "$1" 2>/dev/null) == installed ]]; }
base_package_version() { base_installed "$1" && dpkg-query -W -f '${Version}' -- "$1"; }
base_file_name() { dpkg-deb -f "$1" Package 2>/dev/null; }
base_file_version() { dpkg-deb -f "$1" Version 2>/dev/null; }
# (a private copy of the package lists, so checking needs no admin rights)
base_count() {
    local dir=${XDG_CACHE_HOME:-$HOME/.cache}/mcos-update/apt
    mkdir -p "$dir/lists/partial" "$dir/cache/archives/partial"
    local own=(-o Dir::State::Lists="$dir/lists" -o Dir::Cache="$dir/cache" -o Debug::NoLocking=1)
    apt-get "${own[@]}" -qq update >/dev/null 2>&1
    apt-get "${own[@]}" -s dist-upgrade 2>/dev/null | grep -c '^Inst '
}

export DEBIAN_FRONTEND=noninteractive APT_LISTCHANGES_FRONTEND=none NEEDRESTART_SUSPEND=1
# keeps settings files people changed, waits for another installer to finish
_apt=(apt-get -y -o DPkg::Lock::Timeout=600 -o Acquire::Retries=3
    -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)

# While mcos-update-offline shows "Updating MC OS", apt tells it how far it is.
_apt() {
    if [[ -p ${MCOS_PROGRESS:-} ]]; then
        local rc
        exec 8> >(while IFS=: read -r kind _ percent _; do
            [[ $kind == pmstatus ]] && echo "${percent%.*}" >"$MCOS_PROGRESS"; done)
        "${_apt[@]}" -o APT::Status-Fd=8 "$@"
        rc=$?
        exec 8>&-
        return $rc
    fi
    "${_apt[@]}" "$@"
}

# A copy of Debian's package list that's out of date (some networks keep handing out an old
# one) lists files that are gone. When a download fails, forget the lists and get them again,
# past any copy on the way.
_fresh_lists() {
    rm -rf /var/lib/apt/lists/*
    _apt -o Acquire::http::No-Cache=true -o Acquire::https::No-Cache=true update
}
_apt_retry() {
    _apt "$@" && return 0
    echo "That didn't work; repairing and trying once more."
    base_repair_dpkg
    _fresh_lists
    _apt "$@"
}
base_repair_dpkg() {
    dpkg --force-confdef --force-confold --configure -a
    _apt --fix-broken install
}
base_repair() { base_repair_dpkg; }

base_refresh() { _apt update; }
base_download() { base_refresh; _apt_retry --download-only dist-upgrade; }
base_update() {
    base_refresh
    # finish anything that was interrupted before
    dpkg --audit 2>/dev/null | grep -q . && base_repair_dpkg
    _apt_retry dist-upgrade || return 1
    _keep_kernels
    apt-get clean
}
base_install() { base_refresh; _apt_retry install "$@"; }
# (full paths: apt takes anything without a / for a package name)
base_install_files() { _apt_retry --allow-downgrades install "$@"; }
base_available() { apt-cache show "$1" 2>/dev/null | grep -q '^Package:'; }

# Keeps the running kernel and the newest one, takes older ones off (/boot is small).
_keep_kernels() {
    local newest k keep
    newest=$(dpkg-query -W -f '${db:Status-Status} ${Package}\n' 'linux-image-[0-9]*' 2>/dev/null |
        awk '$1 == "installed" { print $2 }' | sort -V)
    keep=$( (tail -n2 <<<"$newest"; echo "linux-image-$(uname -r)") | sort -u)
    for k in $newest; do
        grep -qx -- "$k" <<<"$keep" || _apt purge "$k"
    done
    _apt autoremove --purge
}
# (dkms builds the NVIDIA modules while the kernel is installed)
base_drivers() { _nvidia_move; }
base_needs_restart() {
    [[ -e /run/reboot-required ]] && return 0
    local newest
    newest=$(dpkg-query -W -f '${db:Status-Status} ${Package}\n' 'linux-image-[0-9]*' 2>/dev/null |
        awk '$1 == "installed" { print $2 }' | sort -V | tail -1)
    [[ -n $newest && $newest != "linux-image-$(uname -r)" ]]
}
# just this package, whatever else wants it (Setup takes off the launcher not picked)
base_remove() { dpkg --purge --force-depends -- "$@"; }

# A new MC-OS version: the next Debian. The package sources move to it and everything is
# downloaded; mcos-update-offline installs it with the desktop closed.
_debian_names=([13]=trixie [14]=forky [15]=duke)
base_upgrade_download() {
    local new=${_debian_names[$1]:-} old f
    old=${_debian_names[$(base_version)]:-}
    [[ -n $new && -n $old && $new != "$old" ]] || { echo "Debian $1 isn't a version MC-OS can move to"; return 1; }
    for f in /etc/apt/sources.list.d/debian.sources /etc/apt/preferences.d/mcos; do
        cp "$f" "$f.before-upgrade"
        sed -i "s/\b$old\b/$new/g" "$f"
    done
    if base_refresh && _apt --download-only dist-upgrade; then
        touch "$STATE/ready"
        return 0
    fi
    for f in /etc/apt/sources.list.d/debian.sources /etc/apt/preferences.d/mcos; do
        mv "$f.before-upgrade" "$f"
    done
    base_refresh
    return 1
}
base_upgrade_restart() { systemctl start --no-block mcos-update-offline@reboot.service; }

# Going back when an update doesn't start. grubenv's mcos_try counts the starts since the
# update: /etc/grub.d/06_mcos picks the copy of the system from the third one on, and
# mcos-update-good takes the count away once the desktop is up. /etc/grub.d/45_mcos has the
# menu entry: the copy, with the kernel that worked.
base_fallback_prepare() {
    [[ -e /boot/vmlinuz-$(uname -r) ]] || return 1
    uname -r >/var/lib/mcos/update/good-kernel
    update-grub || return 1
    grep -q mcos-before-update /boot/grub/grub.cfg && base_fallback_arm
}
base_fallback_arm() { _grubenv set mcos_try=1; }
base_fallback_disarm() { _grubenv unset mcos_try; }
# GRUB writes its count straight into the file's place on the drive, and doesn't know what the
# file system still had to finish after the plug was pulled. So the file must never move:
# grub-editenv works on a copy, which then goes over the same place.
_grubenv() {
    local env=/boot/grub/grubenv copy
    [[ $(stat -c %s $env 2>/dev/null) == 1024 ]] || { grub-editenv $env create && sync; }
    copy=$(mktemp) && cp $env "$copy" && grub-editenv "$copy" "$@" &&
        dd if="$copy" of=$env conv=notrunc,fsync status=none
    local rc=$?
    rm -f "${copy:?}"
    return $rc
}
# base_fallback_restore NEWROOT: the start-up files fit the system in NEWROOT again
base_fallback_restore() {
    local new=$1 k d rc=0
    for k in /boot/vmlinuz-*; do
        k=${k#/boot/vmlinuz-}
        [[ -d $new/usr/lib/modules/$k/kernel ]] ||
            rm -f "/boot/vmlinuz-${k:?}" "/boot/initrd.img-${k:?}" "/boot/config-${k:?}" "/boot/System.map-${k:?}"
    done
    # (its own mount: update-grub looks up which drive "/" is on)
    local at=/run/mcos-new
    mkdir -p "$at"
    mount -o "subvol=/$(basename "$new")" "$(findmnt -no SOURCE / | sed 's/\[.*//')" "$at" || return 1
    for d in dev proc sys run boot; do mount --rbind "/$d" "$at/$d" && mount --make-rslave "$at/$d"; done
    chroot "$at" update-grub || rc=1
    for d in boot run sys proc dev; do umount -R -l "$at/$d"; done
    umount "$at"; rmdir "$at"
    base_fallback_disarm
    return $rc
}

# base_nvidia current|legacy580: the NVIDIA driver CachyOS has, packed for Debian by MC OS
# (packages/nvidia, a GitHub workflow builds and tests each new one). Updated like everything else.
_nvidia_list=/etc/apt/sources.list.d/mcos-nvidia.list
base_nvidia() {
    [[ $(uname -m) == x86_64 ]] || return 2
    local pkg=mcos-nvidia newest headers
    [[ $1 == legacy580 ]] && pkg=mcos-nvidia-580
    # (https: from GitHub, like MC OS's other programs)
    echo 'deb [arch=amd64 trusted=yes] https://github.com/Kinggregv2/MCOS/releases/download/nvidia /' >$_nvidia_list
    _apt update
    base_available $pkg || { _nvidia_undo; return 1; }
    # the newest kernel too: Debian only has the files to build a driver for that one
    headers=linux-headers-$(uname -r)
    base_available "$headers" || headers=
    _apt_retry --download-only install linux-image-amd64 linux-headers-amd64 $headers $pkg || return 1
    # NVIDIA's own packages, from before MC OS used CachyOS's
    _nvidia_theirs
    _apt_retry install linux-image-amd64 linux-headers-amd64 $headers $pkg || { _nvidia_undo; return 1; }
    # no driver for the kernel that starts next: no picture then, so back to the open driver
    newest=$(dpkg-query -W -f '${db:Status-Status} ${Package}\n' 'linux-image-[0-9]*' | awk '$1 == "installed" { print $2 }' | sort -V | tail -n1)
    if ! dkms status -m nvidia -k "${newest#linux-image-}" | grep -q installed; then
        _nvidia_undo; return 2
    fi
}
_nvidia_theirs() {
    rm -f /etc/apt/preferences.d/mcos-nvidia /etc/modprobe.d/mcos-nvidia.conf /usr/share/keyrings/mcos-nvidia.gpg
    local version
    version=$(dpkg-query -W -f '${source:Upstream-Version}' nvidia-driver 2>/dev/null)
    [[ -n $version ]] || return 0
    dpkg-query -W -f '${db:Status-Status} ${source:Upstream-Version} ${binary:Package}\n' |
        awk -v v="$version" '$1 == "installed" && $2 == v && /nvidia|cuda|nvcuvid|nvoptix|xnvctrl/ { print $3 }' |
        xargs -r dpkg --purge --force-depends
}
_nvidia_undo() {
    _apt purge mcos-nvidia mcos-nvidia-580
    rm -f $_nvidia_list
    _apt autoremove --purge
    _apt update
}
# Computers set up with NVIDIA's own packages move to CachyOS's with their next update.
_nvidia_move() {
    grep -qs developer.download.nvidia.com $_nvidia_list || return 0
    local which=current
    [[ -e /etc/apt/preferences.d/mcos-nvidia ]] && which=legacy580
    curl -fsSL --retry 2 -o /dev/null https://github.com/Kinggregv2/MCOS/releases/download/nvidia/Release || return 0
    base_nvidia $which
}
# the key dkms signed the driver with, for Secure Boot
base_module_key() { echo /var/lib/dkms/mok.pub; }
