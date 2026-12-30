#!/usr/bin/bash
# After install-test.sh (with KEEP_DISK=DIR): does "Shut down and update" work on the installed
# system, and does an update that doesn't start get undone by itself?
#   1. a small update: installed by "Shut down and update", kept after the next start
#   2. an update that breaks the desktop: after two failed starts MC OS goes back by itself
# The test's own parts are put on the virtual drive from outside (its password is "mcos-test").
# Usage: update-test.sh <disk-dir> <out-dir>
set -euo pipefail
disk=$(realpath "$1") out=$2
mkdir -p "$out"
work=$(mktemp -d)
. "$(dirname "$0")/qemu-machine.sh"
mnt=$work/mnt; mkdir -p "$mnt"
sudo modprobe nbd max_part=8

open_disk() {
    sudo qemu-nbd -c /dev/nbd0 "$disk/disk.qcow2"; sleep 2; sudo partprobe /dev/nbd0 2>/dev/null || true; sleep 1
    local p
    for p in /dev/nbd0p*; do sudo cryptsetup isLuks "$p" && break; done
    printf mcos-test | sudo cryptsetup open --key-file - "$p" mcos-test-disk
    sudo mount -o subvol=root /dev/mapper/mcos-test-disk "$mnt"
}
close_disk() { sudo umount "$mnt"; sudo cryptsetup close mcos-test-disk; sudo qemu-nbd -d /dev/nbd0 >/dev/null; sleep 1; }

make_deb() {  # make_deb VERSION [COMMAND its installation runs]
    local d=$work/deb$1
    mkdir -p "$d/DEBIAN" "$d/usr/share/mcos-test"
    echo "$1" >"$d/usr/share/mcos-test/version"
    printf 'Package: mcos-test\nVersion: %s\nArchitecture: all\nMaintainer: MC-OS <mcos@users.noreply.github.com>\nDescription: test\n' "$1" >"$d/DEBIAN/control"
    if [[ ${2:-} ]]; then printf '#!/bin/sh\n%s\n' "$2" >"$d/DEBIAN/postinst"; chmod 755 "$d/DEBIAN/postinst"; fi
    dpkg-deb --root-owner-group -b "$d" "$work/mcos-test_$1_all.deb" >/dev/null
}
make_deb 1; make_deb 2; make_deb 3 'mv /usr/bin/plasmashell /usr/bin/plasmashell.broken'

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
if [ "$n" = 2 ]; then  # can the package manager put a kernel on the separate /boot?
    { ldd /usr/libexec/mcos-sandbox/muvm; ldd /usr/lib/mcos-sandbox/host/*.so*; ls -l /dev/kvm /usr/lib/mcos-sandbox/host; runuser -u mcos -- /usr/libexec/mcos-sandbox/muvm --help; } >/tmp/muvm.log 2>&1 &&
        ! grep -q 'not found' /tmp/muvm.log && say "sandbox launcher=ok" || { say "sandbox launcher=failed"; sed 's/^/MCOS-LOG: /' /tmp/muvm.log >/dev/console; }
    runuser -u mcos -- env XDG_RUNTIME_DIR=/run/user/$(id -u mcos) podman unshare grep -c . /proc/self/uid_map >/tmp/podman.log 2>&1 && say "containers=ok" || { say "containers=failed"; cat /tmp/podman.log >/dev/console; }
    # (its text is UTF-16 in the program)
    say "secure delete=$(LC_ALL=C grep -laP 's\x00e\x00c\x00u\x00r\x00e\x00-\x00d' /usr/lib/*/libdolphinprivate.so.* /usr/bin/dolphin 2>/dev/null | wc -l) dolphin=$(dpkg-query -W -f '${Version}' dolphin)"
    { apt-get update; apt-get -y install --reinstall "linux-image-$(uname -r)"; } >/tmp/kernel.log 2>&1 && say "kernel=ok" || { say "kernel=failed"; tail -n 20 /tmp/kernel.log >/dev/console; }
fi
cp /var/mcos-test/mcos-test_"$n"_all.deb /tmp/
/usr/libexec/mcos-update-helper prepare --files /tmp/mcos-test_"$n"_all.deb >/dev/console 2>&1 || say "prepare failed"
say "updating to $n"
/usr/libexec/mcos-update-helper shut-down
S
cat >"$work/unit" <<'U'
[Unit]
After=multi-user.target
[Service]
ExecStart=/usr/local/sbin/mcos-test-step
[Install]
WantedBy=graphical.target
U
prepare_step() {  # prepare_step VERSION: the next start installs it
    open_disk
    sudo mkdir -p "$mnt/var/mcos-test"
    sudo cp "$work"/mcos-test_*.deb "$mnt/var/mcos-test/"
    echo "$1" | sudo tee "$mnt/var/mcos-test/next" >/dev/null
    sudo install -Dm755 "$work/step" "$mnt/usr/local/sbin/mcos-test-step"
    sudo install -Dm644 "$work/unit" "$mnt/etc/systemd/system/mcos-test.service"
    sudo mkdir -p "$mnt/etc/systemd/system/graphical.target.wants"
    sudo ln -sf /etc/systemd/system/mcos-test.service "$mnt/etc/systemd/system/graphical.target.wants/"
    [[ -e $mnt/usr/share/mcos-test/version ]] || sudo dpkg --root="$mnt" -i "$work/mcos-test_1_all.deb" >/dev/null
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
    local name=$1 want=$2 limit=$(($3 * slow)) t=0 unlocks=0 asks sock=$work/$1.sock pid rc=1
    sudo "${machine[@]}" -drive if=pflash,format=raw,file="$disk/vars.fd" \
        -drive file="$disk/disk.qcow2",if=virtio,format=qcow2 -nic user,model=virtio-net-pci \
        -serial "file:$out/$name.log" -qmp "unix:$sock,server,nowait" -pidfile "$work/$name.pid" &
    pid=$!
    while (( t < limit )); do
        sleep 5; t=$((t + 5))
        kill -0 $pid 2>/dev/null || { [[ $want == off ]] && rc=0; break; }
        # (it asks again when it restarted by itself)
        asks=$(plain "$name" | grep -a -c 'Please unlock disk' || true)
        if (( asks > unlocks )); then sleep $((3 * slow)); type_password "$sock"; unlocks=$asks; fi
        (( t % 30 )) || shot "$sock" "$name-$(printf %03d $t)s"
        if [[ $want != off ]] && has "$name" "$want"; then rc=0; break; fi
    done
    sudo kill "$(sudo cat "$work/$name.pid" 2>/dev/null)" 2>/dev/null || true
    wait $pid 2>/dev/null || true
    sudo chown "$USER" "$out/$name.log"
    plain "$name" | grep -a -E 'MCOS-(TEST|LOG)' | cut -c1-250 || true
    if (( rc )); then
        echo "::error::$name: didn't get to \"$want\""
        plain "$name" | tail -n 60 | cut -c1-250
        exit 1
    fi
}
expect() { plain "$1" | grep -a -E 'MCOS-TEST: version' | tail -n1 | grep -q -E "$2" || { echo "::error::$1: expected $2"; exit 1; }; }

echo "--- a small update with \"Shut down and update\""
prepare_step 2
start update off 900
has update 'MCOS-TEST: kernel=ok' || { echo "::error::a kernel couldn't be installed"; exit 1; }
start updated 'MCOS-TEST: idle' 420
expect updated 'version=2 desktop=yes try=off back=no'

echo "--- an update that breaks the desktop"
prepare_step 3
start broken-update off 900
start broken-1 'Reached target graphical' 240
start broken-2 'Reached target graphical' 240
start undone 'MCOS-TEST: idle|MCOS-TEST: version=2.*back=yes' 700
expect undone 'version=2 desktop=yes try=off back=yes fallback=0'
echo "update test passed"
