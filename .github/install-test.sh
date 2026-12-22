#!/usr/bin/bash
# Installs MC OS from the ISO onto an empty virtual drive with MC OS Setup (kernel option
# mcos.autoinstall makes Setup press through its pages with the password "mcos-test"),
# then starts the installed system, types the password at the unlock screen and keeps
# screenshots of every stage. Fails if the install fails or the drive doesn't start.
# Usage: install-test.sh <iso> <out-dir>
set -euo pipefail
iso=$(realpath "$1") out=$2
mkdir -p "$out"
work=$(mktemp -d)
accel=tcg; [ -e /dev/kvm ] && accel=kvm
echo "accelerator: $accel"

# the ISO's kernel, start-up image and boot options (from its GRUB menu)
xorriso -osirrox on -indev "$iso" -find / -type f -name 'grub.cfg' 2>/dev/null | tr -d "'" | head -n5
cfg=$(xorriso -osirrox on -indev "$iso" -find / -type f -name 'grub.cfg' 2>/dev/null | tr -d "'" | grep -v -i efi | head -n1)
cfg=${cfg:-/boot/grub2/grub.cfg}
xorriso -osirrox on -indev "$iso" -extract "$cfg" "$work/grub.cfg" >/dev/null 2>&1
line=$(grep -m1 -E '^\s*linux(efi)?\s' "$work/grub.cfg")
kernel=$(awk '{print $2}' <<<"$line" | sed 's/^([^)]*)//')
opts=$(cut -d' ' -f3- <<<"$(sed 's/^\s*//' <<<"$line")")
initrd=$(grep -m1 -E '^\s*initrd(efi)?\s' "$work/grub.cfg" | awk '{print $2}' | sed 's/^([^)]*)//')
echo "kernel: $kernel  initrd: $initrd  options: $opts"
xorriso -osirrox on -indev "$iso" -extract "$kernel" "$work/vmlinuz" -extract "$initrd" "$work/initrd" >/dev/null 2>&1
chmod 644 "$work/vmlinuz" "$work/initrd"

cp /usr/share/OVMF/OVMF_VARS_4M.fd "$work/vars.fd"
qemu-img create -f qcow2 "$work/disk.qcow2" 64G >/dev/null
qemu_base=(qemu-system-x86_64 -machine q35,accel=$accel -cpu max -smp 4 -m 6144
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd
    -drive if=pflash,format=raw,file="$work/vars.fd"
    -drive file="$work/disk.qcow2",if=virtio,format=qcow2
    -vga virtio -display none -nic user,model=virtio-net-pci)

shot() {  # shot <qmp socket> <name>
    printf '{"execute":"qmp_capabilities"}\n{"execute":"screendump","arguments":{"filename":"%s/s.ppm"}}\n' "$work" |
        sudo timeout 10 socat - "UNIX-CONNECT:$1" >/dev/null 2>&1 || return 0
    sleep 1
    sudo convert "$work/s.ppm" "$out/$2.png" 2>/dev/null && sudo chown "$USER" "$out/$2.png" && echo "saved $2.png"
}
type_text() {  # type_text <qmp socket> <text>: types letters, digits and '-', then Enter
    local keys="" c
    for ((i = 0; i < ${#2}; i++)); do
        c=${2:i:1}
        [[ $c == - ]] && c=minus
        keys+="{\"execute\":\"human-monitor-command\",\"arguments\":{\"command-line\":\"sendkey $c\"}}\n"
    done
    keys+='{"execute":"human-monitor-command","arguments":{"command-line":"sendkey ret"}}\n'
    printf '{"execute":"qmp_capabilities"}\n'"$keys" | sudo timeout 20 socat - "UNIX-CONNECT:$1" >/dev/null 2>&1 || true
}

# ---- 1. install (Setup powers the machine off when it's done)
sudo "${qemu_base[@]}" -cdrom "$iso" \
    -kernel "$work/vmlinuz" -initrd "$work/initrd" \
    -append "$opts mcos.autoinstall systemd.show_status=1 systemd.journald.forward_to_console=1 console=tty0 console=ttyS0,115200" \
    -serial "file:$out/install-serial.log" \
    -qmp "unix:$work/qmp1.sock,server,nowait" -pidfile "$work/qemu1.pid" &
qpid=$!
t=0
while kill -0 $qpid 2>/dev/null; do
    sleep 30; t=$((t + 30))
    if (( t % 60 == 0 )); then shot "$work/qmp1.sock" "install-$(printf %04d $t)s"; fi
    fails=$(sudo grep -a -c "cage ended with code [^04]" "$out/install-serial.log" 2>/dev/null || true)
    if (( ${fails:-0} >= 20 )); then
        echo "::error::MC OS Setup's screen (cage) keeps failing to start"
        sudo chown "$USER" "$out/install-serial.log" 2>/dev/null || true
        echo "--- MC OS Setup lines (first 120) ---"
        grep -a "MC OS Setup:" "$out/install-serial.log" | head -n 120 | cut -c1-300
        echo "--- plymouth / logind / seat lines ---"
        grep -a -i -E "plymouth|logind|seat|drm" "$out/install-serial.log" | head -n 60 | cut -c1-300
        sudo kill "$(sudo cat "$work/qemu1.pid")" || true
        exit 1
    fi
    if (( t >= 2700 )); then
        echo "::error::The install didn't finish within 45 minutes"
        sudo chown "$USER" "$out/install-serial.log" 2>/dev/null || true
        echo "--- serial: MC OS Setup, cage, the installer service ---"
        grep -a -i -E "mcos|cage|Setup|qt\.|wayland|seat" "$out/install-serial.log" | cut -c1-300 | tail -n 120 || true
        echo "--- serial (last 80 lines) ---"
        tail -n 80 "$out/install-serial.log" | cut -c1-300 || true
        sudo kill "$(sudo cat "$work/qemu1.pid")" || true
        exit 1
    fi
done
sudo chown "$USER" "$out/install-serial.log" 2>/dev/null || true
echo "install finished after ${t}s"
grep -a "MC OS Setup:" "$out/install-serial.log" | awk '!seen[$0]++' | tail -n 40 || true
if grep -q "MC OS autoinstall FAILED" "$out/install-serial.log" 2>/dev/null; then
    grep -a -A200 "MC OS autoinstall FAILED" "$out/install-serial.log" | tail -n 120
    echo "::error::MC OS Setup reported a failed install"
    exit 1
fi
echo "disk: $(sudo qemu-img info "$work/disk.qcow2" | grep 'disk size')"

# ---- 2. start the installed MC OS (no ISO), unlock it, see the desktop
sudo "${qemu_base[@]}" -boot c \
    -serial "file:$out/firstboot-serial.log" \
    -qmp "unix:$work/qmp2.sock,server,nowait" -pidfile "$work/qemu2.pid" &
qpid=$!
for at in 20 45 75; do sleep $(( at - ${prev:-0} )); prev=$at; shot "$work/qmp2.sock" "firstboot-${at}s"; done
type_text "$work/qmp2.sock" mcos-test
log=$out/firstboot-serial.log
seen() {  # seen <regex>: in the installed system's messages, without their colours
    sudo cat "$log" | sed -E 's/\x1b\[[0-9;:?]*[a-zA-Z]//g' | tr -d '\r' >"$work/plain.log"
    grep -a -q -E "$1" "$work/plain.log"
}
unlocked='Finished systemd-cryptsetup|Reached target cryptsetup'
desktop='Reached target graphical'
login='New session .* of user .?mcos|session opened for user mcos'
# the first start takes a while; stop waiting once the desktop session has started
prev=0
for at in 30 60 120 180 240 300 420 540; do
    sleep $(( at - prev )); prev=$at; shot "$work/qmp2.sock" "unlocked-${at}s"
    if seen "$login" && seen "$desktop"; then
        sleep 30; shot "$work/qmp2.sock" "desktop"
        break
    fi
done
sudo kill "$(sudo cat "$work/qemu2.pid")" 2>/dev/null || true
wait $qpid 2>/dev/null || true
ok=1
seen "$unlocked" || { echo "::error::The drive wasn't unlocked"; ok=0; }
seen "$desktop" || { echo "::error::The installed system didn't reach its desktop target"; ok=0; }
seen "$login" || { echo "::error::Nobody was logged in (no autologin)"; ok=0; }
seen 'Started .*plasma-plasmashell|plasmashell\[[0-9]+\]' || { echo "::error::The desktop (plasmashell) didn't start"; ok=0; }
sudo chown "$USER" "$log" 2>/dev/null || true
sed -E 's/\x1b\[[0-9;:?]*[a-zA-Z]//g' "$log" | tr -d '\r' >"$log.txt"
echo "--- installed system's start (serial) ---"
grep -a -i -E "cryptsetup|Reached target (multi-user|graphical)|plasmalogin|sddm|plasmashell|kwin|user .?mcos|Failed|denied" "$log.txt" | cut -c1-300 | head -n 120 || true
if (( ! ok )); then
    echo "--- its last 80 lines ---"
    tail -n 80 "$log.txt" | cut -c1-300 || true
fi
(( ok )) && echo "install test passed: unlocked, booted, logged in, desktop running"
(( ok ))
