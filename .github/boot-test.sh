#!/usr/bin/bash
# Boots an ISO in QEMU with UEFI firmware (OVMF) and saves screenshots along the way.
# Usage: boot-test.sh <iso> <out-dir>
set -euo pipefail
iso=$1 out=$2
mkdir -p "$out"
cp /usr/share/OVMF/OVMF_VARS_4M.fd /tmp/vars.fd
accel=tcg; [ -e /dev/kvm ] && accel=kvm
echo "accelerator: $accel"
sudo qemu-system-x86_64 -machine q35,accel=$accel -cpu max -smp 4 -m 6144 \
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
    -drive if=pflash,format=raw,file=/tmp/vars.fd \
    -cdrom "$iso" -boot d -vga virtio -display none \
    -qmp unix:/tmp/qmp.sock,server,nowait -daemonize -pidfile /tmp/qemu.pid
shot() {
    printf '{"execute":"qmp_capabilities"}\n{"execute":"screendump","arguments":{"filename":"/tmp/s.ppm"}}\n' |
        sudo timeout 10 socat - UNIX-CONNECT:/tmp/qmp.sock >/dev/null || true
    sleep 1
    sudo convert /tmp/s.ppm "$out/$1.png" && sudo chown "$USER" "$out/$1.png" && echo "saved $1.png"
}
t=0
for at in 15 45 90 180 300 420; do
    sleep $((at - t)); t=$at
    shot "t${at}s"
done
sudo kill "$(sudo cat /tmp/qemu.pid)" || true
