# shellcheck shell=bash
# MC-OS on Fedora. Loaded by /usr/libexec/mcos-base.
BASE_KIND=rpm

base_version() { rpm -E %fedora; }
base_installed() { rpm -q -- "$1" >/dev/null 2>&1; }
base_package_version() { rpm -q --qf '%{VERSION}-%{RELEASE}' -- "$1" 2>/dev/null || return 1; }
base_file_name() { rpm -qp --qf '%{NAME}' -- "$1" 2>/dev/null; }
base_file_version() { rpm -qp --qf '%{VERSION}-%{RELEASE}' -- "$1" 2>/dev/null; }
base_count() { dnf -q check-upgrade --refresh 2>/dev/null | grep -c '^[^ ]'; }

# Dolphin comes from MC-OS's core release instead (patched: Delete erases for good,
# packages/dolphin/); an add-on needing a newer Dolphin waits for it (dnf skips those by itself,
# and its "upgrade" has no --skip-broken)
_dnf_upgrade=(dnf -y upgrade --refresh --exclude=dolphin --exclude=dolphin-libs)
base_download() { "${_dnf_upgrade[@]}" --downloadonly; }
base_update() { "${_dnf_upgrade[@]}"; }
base_install() { dnf -y install "$@"; }
base_install_files() { dnf -y install -- "$@"; }
base_available() { dnf -q repoquery --available "$1" 2>/dev/null | grep -q .; }
base_repair() { dnf -y distro-sync --skip-broken --exclude=dolphin --exclude=dolphin-libs; }

_newest_kernel() { rpm -q --qf '%{VERSION}-%{RELEASE}.%{ARCH}\n' kernel-core | sort -V | tail -1; }
base_drivers() {
    command -v akmods >/dev/null || return 0
    # Build driver modules (NVIDIA) for a new kernel now, not at next boot.
    stage "Preparing drivers for the new kernel…"
    akmods --kernels "$(_newest_kernel)" || echo "akmods: will retry at next boot"
}
base_needs_restart() {
    dnf needs-restarting -r >/dev/null 2>&1
    case $? in
        0) return 1 ;;
        1) return 0 ;;
    esac
    # Fallback: a newer kernel is installed than the one running.
    local newest; newest=$(_newest_kernel)
    [[ -n $newest && $newest != "$(uname -r)" ]]
}
# just this package, whatever else wants it (Setup takes off the launcher not picked)
base_remove() { rpm -e --nodeps -- "$@"; }

# a new MC-OS version: the next Fedora, installed by dnf during a restart
base_upgrade_download() { dnf -y system-upgrade download --releasever="$1"; }
base_upgrade_restart() { dnf -y offline reboot || dnf -y system-upgrade reboot; }

# going back when an update doesn't start: not in this system's start-up menu yet
base_fallback_prepare() { return 1; }
base_fallback_arm() { :; }
base_fallback_disarm() { :; }
base_fallback_restore() { return 1; }

# base_nvidia current|legacy580: the NVIDIA driver from RPM Fusion, ready for the next start
base_nvidia() {
    local fedora pkg=akmod-nvidia
    [[ $1 == legacy580 ]] && pkg=akmod-nvidia-580xx
    fedora=$(rpm -E %fedora)
    if ! rpm -q rpmfusion-nonfree-release >/dev/null; then
        dnf install -y \
            "https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-$fedora.noarch.rpm" \
            "https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-$fedora.noarch.rpm" || return 1
    fi
    # Don't install a driver that may not support this card.
    dnf repoquery -q --available "$pkg" | grep -q . || return 2
    dnf install -y "$pkg" && akmods --force
}
# the key the driver is signed with, for Secure Boot
base_module_key() {
    [[ -f /etc/pki/akmods/certs/public_key.der ]] || kmodgenca -a >&2
    echo /etc/pki/akmods/certs/public_key.der
}
