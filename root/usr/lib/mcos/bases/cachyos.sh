# shellcheck shell=bash
# MC-OS on CachyOS (Arch packages). Loaded by /usr/libexec/mcos-base.
BASE_KIND=arch

base_version() { :; }  # always the newest: there are no versions to move between
base_installed() { pacman -Q -- "$1" >/dev/null 2>&1; }
base_package_version() { pacman -Q -- "$1" 2>/dev/null | cut -d' ' -f2; }
base_file_name() { pacman -Qp -- "$1" 2>/dev/null | cut -d' ' -f1; }
base_file_version() { pacman -Qp -- "$1" 2>/dev/null | cut -d' ' -f2; }
base_count() { checkupdates 2>/dev/null | wc -l; }

base_download() { pacman -Syuw --noconfirm; }
base_update() {
    pacman -Sy --noconfirm --needed archlinux-keyring cachyos-keyring
    pacman -Su --noconfirm
}
base_install() { pacman -S --needed --noconfirm "$@"; }
base_install_files() { pacman -U --noconfirm -- "$@"; }
base_available() { pacman -Si -- "$1" >/dev/null 2>&1; }
base_repair() {
    # only left behind if the computer was turned off in the middle: nothing else runs now
    pgrep -x pacman >/dev/null || rm -f /var/lib/pacman/db.lck
    pacman -Syu --noconfirm
}
base_drivers() { :; }
base_needs_restart() { [[ ! -d /usr/lib/modules/$(uname -r) ]]; }
# just this package, whatever else wants it (Setup takes off the launcher not picked)
base_remove() { pacman -Rdd --noconfirm -- "$@"; }

base_upgrade_download() { echo "This edition is always the newest version"; return 1; }
base_upgrade_restart() { return 1; }

# going back when an update doesn't start: not in this system's start-up menu yet
base_fallback_prepare() { return 1; }
base_fallback_arm() { :; }
base_fallback_disarm() { :; }
base_fallback_restore() { return 1; }
