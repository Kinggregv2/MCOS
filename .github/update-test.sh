#!/usr/bin/bash
# After install-test.sh (with KEEP_DISK=DIR): does "Update and restart" work on the installed
# system, and does an update that doesn't start get undone by itself?
#   1. a small update from a test package source, picked in the power menu with the keyboard:
#      installed, and the computer comes back by itself (the drive's password is typed again)
#   2. Debian: an update that breaks the desktop: after two failed starts MC OS goes back by itself
# The test's own parts are put on the virtual drive from outside (its password is "mcos-test").
# With MCOS_CURRENT=1, MC-OS's own files in root/usr replace the installed ones first: tests a
# change on an ISO that's already built.
# Usage: update-test.sh <disk-dir> <out-dir> [debian|fedora]
set -euo pipefail
disk=$(realpath "$1") out=$2
mkdir -p "$out"
work=$(mktemp -d)
. "$(dirname "$0")/qemu-machine.sh"
mnt=$work/mnt; mkdir -p "$mnt"
sudo modprobe nbd max_part=8

system=${3:-debian}  # or fedora
# when to type the drive's password: Debian says so on the serial port, Fedora only on the screen
asking='Please unlock disk' asking_wait=3
[[ $system == debian ]] || asking='BdsDxe: starting Boot' asking_wait=60
open_disk() {
    sudo qemu-nbd -c /dev/nbd0 "$disk/disk.qcow2"; sleep 2; sudo partprobe /dev/nbd0 2>/dev/null || true; sleep 1
    local p
    for p in /dev/nbd0p*; do sudo cryptsetup isLuks "$p" && break; done
    printf mcos-test | sudo cryptsetup open --key-file - "$p" mcos-test-disk
    sudo mount -o subvol=root /dev/mapper/mcos-test-disk "$mnt"
    sudo mount -o subvol=home /dev/mapper/mcos-test-disk "$mnt/home"
}
close_disk() { sudo umount "$mnt/home" "$mnt"; sudo cryptsetup close mcos-test-disk; sudo qemu-nbd -d /dev/nbd0 >/dev/null; sleep 1; }

make_package() {  # make_package VERSION [COMMAND its installation runs]: into $work/repoVERSION
    local d=$work/pkg$1 repo=$work/repo$1
    mkdir -p "$d/usr/share/mcos-test" "$repo"
    echo "$1" >"$d/usr/share/mcos-test/version"
    if [[ $system == debian ]]; then
        mkdir -p "$d/DEBIAN"
        printf 'Package: mcos-test\nVersion: %s\nArchitecture: all\nMaintainer: MC-OS <mcos@users.noreply.github.com>\nDescription: test\n' "$1" >"$d/DEBIAN/control"
        if [[ ${2:-} ]]; then printf '#!/bin/sh\n%s\n' "$2" >"$d/DEBIAN/postinst"; chmod 755 "$d/DEBIAN/postinst"; fi
        dpkg-deb --root-owner-group -b "$d" "$repo/mcos-test_$1_all.deb" >/dev/null
        (cd "$repo" && dpkg-scanpackages -m . >Packages 2>/dev/null)
    else
        printf 'Name: mcos-test\nVersion: %s\nRelease: 1\nSummary: test\nLicense: GPL\nBuildArch: noarch\n%%description\ntest\n%%install\ncp -a %s/usr %%{buildroot}/\n%%files\n/usr/share/mcos-test\n' "$1" "$d" >"$work/test.spec"
        rpmbuild -bb --define "_topdir $work/rpm" --define "_rpmdir $repo" "$work/test.spec" >/dev/null 2>&1
        createrepo_c -q "$repo"
    fi
}
make_package 1; make_package 2; make_package 3 'mv /usr/bin/plasmashell /usr/bin/plasmashell.broken'

# What runs inside: at the desktop, reports what's installed, then does the next part.
cat >"$work/step" <<'S'
#!/bin/bash
export LANG=C.UTF-8
say() { echo "MCOS-TEST: $*" >/dev/console; }
for _ in $(seq 120); do pgrep -x plasmashell >/dev/null && break; sleep 2; done
sleep 45   # (mcos-update-good has looked by now)
v=$(cat /usr/share/mcos-test/version 2>/dev/null || echo none)
say "version=$v desktop=$(pgrep -x plasmashell >/dev/null && echo yes || echo no) try=$(grub-editenv /boot/grub/grubenv list | grep mcos_try || echo off) back=$([ -e /var/lib/mcos/update/went-back ] && echo yes || echo no) fallback=$(grep -c mcos.fallback /proc/cmdline)"
cat /var/log/mcos-update.log 2>/dev/null | tail -n 60 | cut -c1-160 | sed 's/^/MCOS-LOG: /' >/dev/console
next=/var/mcos-test/next
[ -s $next ] || { say idle; exit 0; }
n=$(cat $next); rm -f $next
owners=$(stat -c %u / /etc /usr /var /etc/polkit-1 | sort -u | tr '\n' ' ')
[ "$owners" = "0 " ] || say "owners=not root ($owners)"
journalctl -b --no-pager -g 'ordering cycle' -q | sed 's/^/MCOS-TEST: cycle=/' >/dev/console
if [ "$n" = 1 ]; then  # first: the package that gets updated, and what else has to work
    CHECKS
    echo 2 >$next
    n=1
    ln -sfn repo1 /var/mcos-test/repo
    if [ -e /etc/debian_version ]; then apt-get -qq update; apt-get -y install mcos-test; else dnf -y install mcos-test; fi >/tmp/test-package.log 2>&1 ||
        { say "test package=failed"; tail -n 20 /tmp/test-package.log >/dev/console; }
    n=$(cat $next); rm -f $next
fi
ln -sfn "repo$n" /var/mcos-test/repo
user() { runuser -u mcos -- env XDG_RUNTIME_DIR=/run/user/$(id -u mcos) DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$(id -u mcos)/bus timeout -k 5 60 env "$@"; }
say "power button: $(grep -h -A40 'plugin=org.kde.plasma.kickoff' /home/mcos/.config/plasma-org.kde.plasma.desktop-appletsrc | grep -E '^(systemFavorites|primaryActions)' | sort -u | tr '\n' ' ')"
sync
if [ -e /usr/lib/mcos/libmcos-erase.so ] && [ "$n" = 2 ]; then  # what's deleted is overwritten first
    user systemctl --user is-active --quiet mcos-trim-freed.path || say "erase=no path unit"
    grep -q libmcos-erase "/proc/$(pgrep -x plasmashell | head -n1)/maps" || say "erase=not in the desktop"
    lsattr -d /home/mcos | awk '{exit $1 !~ /C/}' || say "erase=home has copy-on-write"
    user QT_QPA_PLATFORM=offscreen sh -c 'dolphin /home/mcos >/dev/null 2>&1 & sleep 8; grep -q libmcos-erase /proc/$(pgrep -x dolphin | head -n1)/maps' || say "erase=not in Dolphin"
    pkill -x dolphin
    dd if=/dev/urandom of=/home/mcos/secret bs=1M count=3 status=none; chown mcos: /home/mcos/secret
    k=$(command -v kioclient kioclient6 | head -n1)
    rm -f /run/user/$(id -u mcos)/mcos-trim-freed.list
    user QT_QPA_PLATFORM=offscreen LD_PRELOAD=/usr/lib/mcos/libmcos-erase.so "$k" --noninteractive move /home/mcos/secret trash:/ >/tmp/erase.log 2>&1
    ls /home/mcos/.local/share/Trash/files | grep -q secret || { say "erase=not in the Trash"; sed "s/^/MCOS-LOG: /" /tmp/erase.log >/dev/console; }
    user QT_QPA_PLATFORM=offscreen LD_PRELOAD=/usr/lib/mcos/libmcos-erase.so ktrash6 --empty >>/tmp/erase.log 2>&1
    sleep 2; [ -z "$(ls /home/mcos/.local/share/Trash/files)" ] || say "erase=Trash not empty"
    [ -e /run/user/$(id -u mcos)/mcos-trim-freed.list ] || say "erase=nothing overwritten"
    sleep 25; [ ! -e /run/user/$(id -u mcos)/mcos-trim-freed.list ] || say "erase=no TRIM"
    say "erase=checked"
    sed "s/^/MCOS-LOG: /" /tmp/erase.log | tail -n 5 >/dev/console
elif [ "$n" = 2 ]; then
    say "erase=no library"
fi
ls /tmp/.X11-unix 2>/dev/null | grep -q X && say "x11=ok" || { say "x11=missing"; { ls -ld /tmp /tmp/.X11-unix; findmnt /tmp; systemctl --no-pager status systemd-tmpfiles-setup sddm | head -40; } 2>&1 | sed 's/^/MCOS-LOG: /' >/dev/console; }
if [ "$n" = 2 ] && [ -e /usr/libexec/mcos-kill-program ]; then  # Alt+F4: gone at once, without being asked
    printf 'import sys\nfrom PyQt6.QtWidgets import QApplication, QLabel\na = QApplication(sys.argv)\nw = QLabel("Alt+F4 test")\nw.closeEvent = lambda e: (print("asked", flush=True), e.ignore())\nw.show()\na.exec()\n' >/tmp/alt-f4.py
    screen=$(user systemctl --user show-environment | grep '^WAYLAND_DISPLAY=')
    (user QT_QPA_PLATFORM=wayland QT_FORCE_STDERR_LOGGING=1 "${screen:-WAYLAND_DISPLAY=wayland-0}" python3 /tmp/alt-f4.py >/tmp/alt-f4.log 2>&1) &
    sleep 8
    desktop=$(pgrep -x plasmashell | head -n1)
    say "press Alt+F4 now"
    for _ in $(seq 20); do sleep 1; pgrep -f '^python3 /tmp/alt-f4.py' >/dev/null || break; done
    if pgrep -f '^python3 /tmp/alt-f4.py' >/dev/null; then say "alt+f4=still running"; elif grep -q "^asked" /tmp/alt-f4.log; then say "alt+f4=asked it to close"; elif grep -q "^Killed" /tmp/alt-f4.log; then say "alt+f4=killed"; else say "alt+f4=ended by itself"; fi
    { echo "$screen"; cat /tmp/alt-f4.log; user journalctl --user -b --no-pager -n 8 -u 'mcos-kill@*'; grep -h "MC-OS Kill\|^Window Close" /home/mcos/.config/kglobalshortcutsrc; } 2>&1 | sed 's/^/MCOS-LOG: /' >/dev/console
    [ "$(pgrep -x plasmashell | head -n1)" = "$desktop" ] || say "alt+f4=ended the desktop"
fi
say "taskbar: $(grep -h '^launchers=' /home/mcos/.config/plasma-org.kde.plasma.desktop-appletsrc | head -n1)  browser: $(user xdg-mime query default x-scheme-handler/https) video: $(user xdg-mime query default video/mp4)"
user gdbus call --session --dest org.kde.LogoutPrompt --object-path /LogoutPrompt --method org.kde.LogoutPrompt.promptAll >/dev/console 2>&1 || say "power menu=failed"
sleep 6
say "power menu open for $n"
for _ in $(seq 60); do
    sleep 5
    user systemctl --user is-active --quiet mcos-update-restart.service && { say "update and restart=started"; break; }
    pgrep -f 'mcos-update-helper (prepare|restart)' >/dev/null && { say "update and restart=started"; break; }
done
user journalctl --user -b --no-pager -n 40 -u mcos-update-restart.service 2>/dev/null | sed 's/^/MCOS-LOG: /' >/dev/console
S
python3 - "$work/step" <<'P'
import sys
p = sys.argv[1]
checks = """if [ -e /etc/debian_version ]; then  # can the package manager put a kernel on the separate /boot?
    { ldd /usr/libexec/mcos-sandbox/muvm; ldd /usr/lib/mcos-sandbox/host/*.so*; runuser -u mcos -- /usr/libexec/mcos-sandbox/muvm --help; } >/tmp/muvm.log 2>&1 &&
        ! grep -q 'not found' /tmp/muvm.log && say "sandbox launcher=ok" || { say "sandbox launcher=failed"; sed 's/^/MCOS-LOG: /' /tmp/muvm.log >/dev/console; }
    { ls /usr/share/alsa/ucm2/ucm.conf /usr/lib/firmware/cirrus /usr/libexec/fwupd/efi/fwupd*.efi.signed && systemctl is-active rtkit-daemon; } >/tmp/hardware.log 2>&1 && say "hardware files=ok" || { say "hardware files=missing"; sed 's/^/MCOS-LOG: /' /tmp/hardware.log | tail -n 20 >/dev/console; }
    /usr/libexec/mcos-apps-helper install discord >/tmp/discord.log 2>&1 && dpkg -s discord >/dev/null 2>&1 && say "discord=ok" || { say "discord=failed"; tail -n 15 /tmp/discord.log | sed 's/^/MCOS-LOG: /' >/dev/console; }
    { apt-get update; apt-get -y install --reinstall "linux-image-$(uname -r)"; } >/tmp/kernel.log 2>&1 && say "kernel=ok" || { say "kernel=failed"; tail -n 20 /tmp/kernel.log >/dev/console; }
    fi"""
s = open(p).read().replace("CHECKS", checks)
open(p, "w").write(s)
P
cat >"$work/unit" <<'U'
[Unit]
After=multi-user.target
[Service]
ExecStart=/usr/local/sbin/mcos-test-step
[Install]
WantedBy=graphical.target
U
label() { sudo setfattr -n security.selinux -v "system_u:object_r:$1:s0" "$2" 2>/dev/null || true; }
prepare_step() {  # prepare_step VERSION: the next start updates to it
    open_disk
    sudo mkdir -p "$mnt/var/mcos-test" "$mnt/usr/local/sbin"
    sudo cp -r "$work"/repo[123] "$mnt/var/mcos-test/"
    echo "$1" | sudo tee "$mnt/var/mcos-test/next" >/dev/null
    sudo install -m755 "$work/step" "$mnt/usr/local/sbin/mcos-test-step"; label bin_t "$mnt/usr/local/sbin/mcos-test-step"
    sudo install -m644 "$work/unit" "$mnt/etc/systemd/system/mcos-test.service"; label systemd_unit_file_t "$mnt/etc/systemd/system/mcos-test.service"
    sudo mkdir -p "$mnt/etc/systemd/system/graphical.target.wants"
    sudo ln -sf /etc/systemd/system/mcos-test.service "$mnt/etc/systemd/system/graphical.target.wants/mcos-test.service"
    if [[ $system == debian ]]; then
        echo 'deb [trusted=yes] file:/var/mcos-test/repo ./' | sudo tee "$mnt/etc/apt/sources.list.d/mcos-test.list" >/dev/null
    else
        printf '[mcos-test]\nname=test\nbaseurl=file:///var/mcos-test/repo\ngpgcheck=0\nmetadata_expire=0\n' | sudo tee "$mnt/etc/yum.repos.d/mcos-test.repo" >/dev/null
        label system_conf_t "$mnt/etc/yum.repos.d/mcos-test.repo"
    fi
    if [[ ${MCOS_CURRENT:-} ]]; then  # (written into the files there, which keeps their SELinux labels)
        (cd "$(dirname "$0")/../root" && find usr etc/xdg/autostart -type f -print0) | while IFS= read -r -d '' f; do
            new=0; sudo test -e "$mnt/$f" || new=1
            sudo mkdir -p "$(dirname "$mnt/$f")"
            sudo cp "$(dirname "$0")/../root/$f" "$mnt/$f"
            (( ! new )) || label "$([[ $f == */bin/* || $f == */libexec/* ]] && echo bin_t || { [[ $f == etc/* ]] && echo etc_t || echo usr_t; })" "$mnt/$f"
        done
    fi
    # the released MC-OS programs would replace the ones being tested
    grep -q api.github.com "$mnt/etc/hosts" || echo '0.0.0.0 api.github.com' | sudo tee -a "$mnt/etc/hosts" >/dev/null
    # as after the first login: no first update, no app picker in the way
    local own; own=$(sudo stat -c %u:%g "$mnt/home/mcos")
    sudo mkdir -p "$mnt/home/mcos/.local/state/mcos" "$mnt/home/mcos/.config/mcos"
    sudo touch "$mnt/home/mcos/.local/state/mcos/first-update-done" "$mnt/home/mcos/.config/mcos/apps-picked"
    sudo chown -R "$own" "$mnt/home/mcos/.local" "$mnt/home/mcos/.config"
    close_disk
}

qmp() { printf '{"execute":"qmp_capabilities"}\n%b' "$2" | sudo timeout 20 socat - "UNIX-CONNECT:$1" >/dev/null 2>&1 || true; }
key() { printf '{"execute":"human-monitor-command","arguments":{"command-line":"sendkey %s"}}\\n' "$1"; }
type_password() {
    local c keys=""
    for c in m c o s minus t e s t ret; do keys+=$(key $c); done
    qmp "$1" "$keys"
}
shot() {
    qmp "$1" "{\"execute\":\"screendump\",\"arguments\":{\"filename\":\"$work/s.ppm\"}}\\n"; sleep 1
    sudo convert "$work/s.ppm" "$out/$2.png" 2>/dev/null && echo "saved $2.png" || true
}
plain() { sudo sed -E 's/\x1b\[[0-9;:?]*[a-zA-Z]//g; s/\r//g' "$out/$1.log" >"$work/plain" 2>/dev/null || true; cat "$work/plain"; }
has() { plain "$1" >/dev/null; grep -a -q -E "$2" "$work/plain"; }  # (no pipe: grep -q would break it)

# start NAME WAIT-FOR SECONDS: starts the computer, unlocks it every time it asks, until the
# messages have WAIT-FOR ("off": until it turns itself off), then pulls the plug
start() {
    local pressed='' killed='' name=$1 want=$2 limit=$(($3 * slow)) t=0 unlocks=0 asks sock=$work/$1.sock pid rc=1
    sudo "${machine[@]}" -drive if=pflash,format=raw,file="$disk/vars.fd" \
        -drive file="$disk/disk.qcow2",if=virtio,format=qcow2 -nic user,model=virtio-net-pci \
        -serial "file:$out/$name.log" -qmp "unix:$sock,server,nowait" -pidfile "$work/$name.pid" &
    pid=$!
    while (( t < limit )); do
        sleep 5; t=$((t + 5))
        kill -0 $pid 2>/dev/null || { [[ $want == off ]] && rc=0; break; }
        # (it asks again when it restarted by itself)
        asks=$(plain "$name" | grep -a -c -E "$asking" || true)
        if (( asks > unlocks )); then sleep $((asking_wait * slow)); type_password "$sock"; unlocks=$asks; fi
        if [[ ! $killed ]] && has "$name" 'MCOS-TEST: press Alt\+F4'; then
            shot "$sock" "$name-alt-f4"; qmp "$sock" "$(key alt-f4)"; killed=1
        fi
        # Shut down has the focus: two to the right is "Update and restart"
        if [[ ! ${pressed:-} ]] && has "$name" 'MCOS-TEST: power menu open'; then
            shot "$sock" "$name-power-menu"
            qmp "$sock" "$(key right)"; sleep 1; qmp "$sock" "$(key right)"; sleep 1
            shot "$sock" "$name-power-menu-update"
            qmp "$sock" "$(key ret)"; pressed=1
        fi
        (( t % 30 )) || shot "$sock" "$name-$(printf %03d $t)s"
        if [[ $want != off ]] && has "$name" "$want"; then rc=0; break; fi
    done
    sudo kill "$(sudo cat "$work/$name.pid" 2>/dev/null)" 2>/dev/null || true
    wait $pid 2>/dev/null || true
    sudo chown "$USER" "$out/$name.log"
    plain "$name" | grep -a -E 'MCOS-(TEST|LOG)' | cut -c1-250 || true
    if (( rc )); then
        echo "::error::$name: didn't get to \"$want\""
        echo "--- MC-OS Update's own lines"
        plain "$name" | grep -a -E 'mcos-test|ordering cycle|deleted to break|mcos-update|python3\[|pkexec|polkit|dnf5?\[|avc:|denied' | tail -n 120 | cut -c1-250
        echo "--- last lines"
        plain "$name" | tail -n 25 | cut -c1-250
        exit 1
    fi
}
expect() { plain "$1" | grep -a -E 'MCOS-TEST: version' | tail -n1 | grep -q -E "$2" || { echo "::error::$1: expected $2"; exit 1; }; }

echo "--- a small update with \"Update and restart\""
prepare_step 1
start update 'MCOS-TEST: idle' 1500
has update 'MCOS-TEST: power button: primaryActions=3 systemFavorites=shutdown' || { echo "::error::the start menu's power button isn't MC OS's"; exit 1; }
{ [[ ${MCOS_CURRENT:-} ]] || has update 'MCOS-TEST: erase=checked'; } &&
    ! has update 'MCOS-TEST: erase=(home|Trash|not .*)|MCOS-TEST: erase=no (path|TRIM)' || { echo "::error::deleted files aren't overwritten"; exit 1; }
[[ ${MCOS_CURRENT:-} ]] || has update 'browser: mcbrowser.desktop video: .*(vlc|VLC)' || { echo "::error::MC-Browser or VLC isn't the default"; exit 1; }
has update 'MCOS-TEST: x11=ok' || { echo "::error::programs made for X11 don't start"; exit 1; }
! has update 'MCOS-TEST: (owners=|cycle=)' || { echo "::error::system folders with the wrong owner, or services that wait for each other"; exit 1; }
has update 'MCOS-TEST: alt\+f4=killed' && ! has update 'alt\+f4=ended the desktop' || { echo "::error::Alt+F4 doesn't kill the program in front"; exit 1; }
expect update 'version=2 desktop=yes try=off back=no'
if [[ $system == debian ]]; then
    has update 'MCOS-TEST: kernel=ok' || { echo "::error::a kernel couldn't be installed"; exit 1; }
    has update 'MCOS-TEST: hardware files=ok' || { echo "::error::sound, BIOS update or firmware files are missing"; exit 1; }
    has update 'MCOS-TEST: discord=ok' || echo "::warning::Discord couldn't be installed from MC-OS Apps (or its site doesn't answer)"
    echo "--- an update that breaks the desktop"
    prepare_step 3
    start broken-update 'Restarting system' 900
    start broken-1 'Reached target graphical' 240
    start broken-2 'Reached target graphical' 240
    start undone 'MCOS-TEST: idle|MCOS-TEST: version=2.*back=yes' 700
    expect undone 'version=2 desktop=yes try=off back=yes fallback=0'
fi
echo "update test passed"
