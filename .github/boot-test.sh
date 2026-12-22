#!/usr/bin/bash
# Boots an ISO in QEMU with UEFI firmware (OVMF, on ARM AAVMF) and saves screenshots along the way.
# Usage: boot-test.sh <iso> <out-dir>
set -euo pipefail
iso=$1 out=$2
mkdir -p "$out"
. "$(dirname "$0")/qemu-machine.sh"
cp "$uefi_vars" /tmp/vars.fd
cdrom "$iso"
echo "accelerator: $accel"
sudo "${machine[@]}" -drive if=pflash,format=raw,file=/tmp/vars.fd "${cd_args[@]}" \
    -qmp unix:/tmp/qmp.sock,server,nowait -daemonize -pidfile /tmp/qemu.pid
shot() {
    printf '{"execute":"qmp_capabilities"}\n{"execute":"screendump","arguments":{"filename":"/tmp/s.ppm"}}\n' |
        sudo timeout 10 socat - UNIX-CONNECT:/tmp/qmp.sock >/dev/null || true
    sleep 1
    sudo convert /tmp/s.ppm "$out/$1.png" && sudo chown "$USER" "$out/$1.png" && echo "saved $1.png"
}
t=0
for at in 15 45 90 180 300 420; do
    sleep $(((at - t) * slow)); t=$at
    shot "t${at}s"
done
sudo kill "$(sudo cat /tmp/qemu.pid)" || true
