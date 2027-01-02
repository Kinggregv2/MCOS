#!/usr/bin/bash
# After install-test.sh (with KEEP_DISK=DIR): is the installed Secure MC OS really cut off from the
# internet, and do programs run in boxes? The test's part is put on the virtual drive from outside
# (its password is "mcos-test") and reports on a second serial port.
# Usage: MCOS_TEST_IOMMU=1 secure-test.sh <disk-dir> <out-dir>
set -euo pipefail
disk=$(realpath "$1") out=$2
mkdir -p "$out"
work=$(mktemp -d)
. "$(dirname "$0")/qemu-machine.sh"

cat >"$work/step" <<'S'
#!/bin/bash
# runs inside, as root
exec >/dev/ttyS1 2>&1  # its own line out: the login prompt resets the first one
ok() { echo "MCOS-TEST: PASS  $1"; }; bad() { echo "MCOS-TEST: FAIL  $1"; }
check() { local w=$1; shift; if "$@" >/tmp/c 2>&1; then ok "$w"; else bad "$w: $(tail -c 300 /tmp/c | tr '\n' ' ')"; fi; }
refuse() { local w=$1; shift; if "$@" >/tmp/c 2>&1; then bad "$w: $(tail -c 300 /tmp/c | tr '\n' ' ')"; else ok "$w"; fi; }
wait_for() { local n=$1; shift; for _ in $(seq "$n"); do "$@" >/dev/null 2>&1 && return 0; sleep 1; done; "$@"; }
user() { runuser -u mcos -- env XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus WAYLAND_DISPLAY=wayland-0 "$@"; }
check "the desktop is there" wait_for 240 pgrep -x plasmashell
check "MC-OS Boxes' service" wait_for 60 systemctl is-active mcos-boxes
check "the network card belongs to the internet box" wait_for 60 sh -c 'readlink /sys/bus/pci/devices/*/driver | grep -q vfio-pci'
refuse "no network card of its own" sh -c 'ls -d /sys/class/net/e*'
refuse "no way out" sh -c 'ip route get 1.1.1.1'
refuse "no web page" timeout 20 curl -sS http://1.1.1.1
check "boxes have their own part of the drive" sh -c 'findmnt -no OPTIONS /var/lib/mcos-boxes | grep -q subvol=/boxes'
check "the user may use boxes" sh -c 'id -nG mcos | grep -qw mcos-boxes'
check "MC-OS Boxes opens by itself and makes the first boxes" wait_for 240 sh -c 'mcos-boxes list | grep -q "^offline"'
echo "MCOS-TEST: PICTURE first-start"; sleep 15
check "no service failed" sh -c 'systemctl --failed --no-legend --plain | grep -v -e fwupd -e mcos-nvidia; [ -z "$(systemctl --failed --no-legend --plain | grep -v -e fwupd -e mcos-nvidia)" ]'
check "a box starts" user mcos-boxes start personal
check "the system gets its updates through the internet box" sh -c 'for i in $(seq 20); do timeout 300 apt-get -oAPT::Update::Error-Mode=any update && exit 0; sleep 10; done; exit 1'
check "install a program in the box" timeout 900 mcos-boxes install personal galculator
app=$(mcos-boxes apps personal | awk '/galculator/ {print $1; exit}')
check "MC-OS Boxes runs in the desktop" wait_for 60 pgrep -f mcos-boxes/session.py
check "it's in the menu" wait_for 60 sh -c 'grep -l -r galculator /home/mcos/.local/share/applications'
user mcos-boxes launch personal "$app" >/tmp/launch 2>&1 &
windows() { user gdbus call --session --dest org.kde.KWin --object-path /WindowsRunner --method org.kde.krunner1.Match "$1"; }
window_of() { windows "$1" | tee /tmp/w | grep -i "$1"; }
t=$SECONDS; check "its window is on the desktop" wait_for 180 window_of galculator; echo "MCOS-TEST: took $((SECONDS - t)) s: $(cut -c1-300 /tmp/w)"
sleep 10; echo "MCOS-TEST: PICTURE box-window"; sleep 15
gone() { ! window_of galculator >/dev/null; }
echo "MCOS-TEST: PICTURE before-key"; check "Alt+F4 closes the program" wait_for 30 gone
journalctl -b --no-pager -n 8 -u "user@*" | grep -i kill | sed "s/^/MCOS-LOG: /"
check "and the box goes on" timeout 60 mcos-boxes apps personal
check "updates are counted for MC-OS Update" wait_for 420 test -s /run/mcos-boxes/updates
echo "MCOS-TEST: $(cat /run/mcos-boxes/updates) updates; time zone $(readlink /etc/localtime)"
check "memory" free -m; sed 's/^/MCOS-TEST: /' /tmp/c
{ echo "launch: $app"; cat /tmp/launch; ps -eo pid,user,etimes,args | grep -i "mcos-box\|plasma\|kwin" | grep -v grep; ls /home/mcos/.local/share/applications
  user systemctl --user --failed --no-pager --no-legend; user journalctl --user -b --no-pager | grep -i "box\|python\|trace\|error" | tail -n 50; } 2>&1 | cut -c1-250 | sed 's/^/MCOS-LOG: /'
journalctl -b -u mcos-boxes --no-pager | tail -n 30 | cut -c1-250 | sed 's/^/MCOS-LOG: /'
echo "MCOS-TEST: ALL-DONE"; sync; systemctl poweroff
S
cat >"$work/unit" <<'U'
[Unit]
After=multi-user.target
[Service]
ExecStart=/usr/local/sbin/mcos-test-step
[Install]
WantedBy=graphical.target
U
mnt=$work/mnt; mkdir "$mnt"
sudo modprobe nbd max_part=8
sudo qemu-nbd -c /dev/nbd0 "$disk/disk.qcow2"; sleep 2; sudo partprobe /dev/nbd0 2>/dev/null || true; sleep 1
for p in /dev/nbd0p*; do sudo cryptsetup isLuks "$p" && break; done
printf mcos-test | sudo cryptsetup open --key-file - "$p" mcos-test-disk
sudo mount -o subvol=root /dev/mapper/mcos-test-disk "$mnt"
sudo install -D -m755 "$work/step" "$mnt/usr/local/sbin/mcos-test-step"
sudo install -m644 "$work/unit" "$mnt/etc/systemd/system/mcos-test.service"
sudo mkdir -p "$mnt/etc/systemd/system/graphical.target.wants"
sudo ln -sf /etc/systemd/system/mcos-test.service "$mnt/etc/systemd/system/graphical.target.wants/"
sudo umount "$mnt"; sudo cryptsetup close mcos-test-disk; sudo qemu-nbd -d /dev/nbd0 >/dev/null; sleep 1

log=$out/secure-serial.log report=$out/secure-report.log
sudo "${machine[@]}" -drive if=pflash,format=raw,file="$disk/vars.fd" -drive file="$disk/disk.qcow2",if=virtio,format=qcow2 \
    "${nic[@]}" -serial "file:$log" -serial "file:$report" -qmp "unix:$work/qmp.sock,server,nowait" -pidfile "$work/qemu.pid" &
qpid=$!
qmp() { { echo '{"execute":"qmp_capabilities"}'; cat; } | sudo timeout 20 socat - "UNIX-CONNECT:$work/qmp.sock" >/dev/null 2>&1 || true; }
shot() {
    echo "{\"execute\":\"screendump\",\"arguments\":{\"filename\":\"$work/s.ppm\"}}" | qmp; sleep 1
    sudo convert "$work/s.ppm" "$out/$1.png" && sudo chown "$USER" "$out/$1.png" && echo "saved $1.png"
}
unlocked= t=0 shown=
while kill -0 $qpid 2>/dev/null; do
    sleep 3; t=$((t + 3))
    sudo cat "$log" "$report" 2>/dev/null | tr -d '\r' >"$work/plain" || true
    if [[ ! $unlocked ]] && grep -a -q 'Please unlock disk' "$work/plain"; then
        sleep 3; unlocked=1
        for c in m c o s minus t e s t ret; do echo "{\"execute\":\"human-monitor-command\",\"arguments\":{\"command-line\":\"sendkey $c\"}}"; done | qmp
    fi
    for p in $(grep -a -oE 'MCOS-TEST: PICTURE [a-z-]+' "$work/plain" | awk '{print $3}'); do
        [[ " $shown " == *" $p "* ]] || { shown+=" $p"; shot "$p"; [[ $p != before-key ]] || echo '{"execute":"human-monitor-command","arguments":{"command-line":"sendkey alt-f4"}}' | qmp; }
    done
    (( t < 2400 * slow )) || { shot too-long; echo "::error::It didn't finish"; sudo kill "$(sudo cat "$work/qemu.pid")"; break; }
done
sudo chown "$USER" "$log" "$report"
grep -a -q ALL-DONE "$report" || { echo "--- the end of its start"; tail -n 60 "$log" | cut -c1-300; }
tr -d '\r' <"$report" | grep -a -oE 'MCOS-(TEST|LOG): .*' | cut -c1-420 || true
for p in "$out"/{desktop,first-start,box-window,too-long}.png; do
    [[ ! -e $p ]] || { convert "$p" -quality 55 "$work/p.jpg"; echo "PICTURE $(basename "$p") $(base64 -w0 "$work/p.jpg")"; }
done
grep -a -q 'MCOS-TEST: ALL-DONE' "$report" && ! grep -a -q 'MCOS-TEST: FAIL' "$report"
