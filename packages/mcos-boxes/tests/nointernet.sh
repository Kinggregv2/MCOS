#!/usr/bin/bash
# "The main system has no internet": installs MC-OS Boxes in a virtual computer with its own
# network card and IOMMU, takes the internet away, restarts it, and checks from both sides.
# Runs in the test container. Usage: nointernet.sh <folder with debs and base.qcow2> <out>
set -euo pipefail
debs=$1 out=$2 work=$(mktemp -d)
cat >"$work/run.sh" <<'IN'
#!/usr/bin/bash
# runs inside the virtual computer, at every start
exec >/dev/ttyS1 2>&1  # its own line out: the login prompt resets the first one
ok() { echo "PASS  $1"; }; bad() { echo "FAIL  $1"; }
check() { local w=$1; shift; if "$@" >/tmp/c 2>&1; then ok "$w"; else bad "$w: $(tail -c 500 /tmp/c)"; fi; }
refuse() { local w=$1; shift; if "$@" >/tmp/c 2>&1; then bad "$w: $(tail -c 300 /tmp/c)"; else ok "$w"; fi; }
if [ ! -e /root/second ]; then
    systemctl disable --now mcos-box-agent
    for _ in $(seq 60); do getent hosts deb.debian.org >/dev/null && break; sleep 1; done
    apt-get update -qq
    mkdir -p /etc/systemd/system/mcos-boxes.service.d
    printf '[Service]\nEnvironment=MCOS_BOXES_SLOW=1\n' >/etc/systemd/system/mcos-boxes.service.d/t.conf
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends /mnt/*.deb >/tmp/i 2>&1 || { tail -20 /tmp/i; bad "installs"; systemctl poweroff; exit; }
    ok "installs"
    check "make a box" mcos-boxes create Work blue
    check "take the internet away" mcos-boxes no-internet on
    touch /root/second; systemctl reboot; exit
fi
sleep 5
[ -e /dev/kvm ] && echo "      (virtual machines run at full speed)" || echo "      (virtual machines run slowly, without KVM)"
for _ in $(seq 60); do mcos-boxes list 2>/dev/null | grep -q '^internet *on' && break; sleep 5; done
echo "--- network cards and their drivers"; for d in /sys/bus/pci/devices/*; do grep -q ^0x02 $d/class && echo "$(basename $d) $(cat $d/vendor):$(cat $d/device) driver $(basename $(readlink $d/driver))"; done
ip -br addr
check "the network card belongs to the internet box" sh -c 'readlink /sys/bus/pci/devices/*/driver | grep -q vfio-pci'
refuse "the main system has no network card of its own" sh -c 'ls -d /sys/class/net/e*'
refuse "the main system has no address besides itself" sh -c 'ip -4 -o addr; ip -4 -o addr | grep -v " lo "'
refuse "no route out" sh -c 'ip route get 1.1.1.1'
refuse "no names looked up" timeout 20 getent hosts debian.org
refuse "no web page" timeout 20 python3 -c 'import urllib.request as u; u.urlopen("http://1.1.1.1", timeout=10)'
refuse "a normal program can't use the updates' way out" runuser -u user -- timeout 10 python3 -c 'import socket; socket.create_connection(("127.0.0.1", 3142), 5)'
t=$SECONDS; check "a box still starts" mcos-boxes start work; echo "      took $((SECONDS - t)) s"
cat >/tmp/in.py <<'P'
import sys; sys.path.insert(0, "/usr/lib/mcos-boxes"); import service
r = service.call(service.load("work"), {"do": "test", "script": sys.argv[1]}, timeout=600); print(r["out"]); sys.exit(r["code"])
P
check "and has internet" python3 /tmp/in.py 'for i in $(seq 60); do getent hosts deb.debian.org && exit 0; sleep 2; done; exit 1'
check "the main system can still get its updates" timeout 600 apt-get -oAPT::Update::Error-Mode=any -oAcquire::Retries=5 update
refuse "but nothing that isn't Debian's" python3 - <<'P'
import socket
s = socket.create_connection(("127.0.0.1", 3142), 60); s.settimeout(60); s.sendall(b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
a = s.recv(100); print(a); assert b"200" in a
P
journalctl -b -u mcos-boxes --no-pager | tail -n 25
echo "ALL-DONE"; systemctl poweroff
IN
mkdir "$work/d"; cp "$debs"/*.deb "$work/d/"; cp "$work/run.sh" "$work/d/run.sh"
size=$(( $(du -sm "$work/d" | cut -f1) + 200 ))
truncate -s ${size}M "$work/debs.img"; mkfs.ext4 -q -F -L NESTED -d "$work/d" "$work/debs.img"
qemu-img create -q -f qcow2 -b "$(realpath "$debs/base.qcow2")" -F qcow2 "$work/pc.qcow2"
timeout "${LIMIT:-1500}" qemu-system-x86_64 -nodefaults -display none -vga none -machine q35,accel=kvm:tcg,kernel-irqchip=split \
    -cpu "$([ -e /dev/kvm ] && echo host || echo max)" -smp 4 -m 7000 -device intel-iommu,intremap=on,caching-mode=on,device-iotlb=on \
    -device virtio-rng-pci -drive "file=$work/pc.qcow2,if=virtio,format=qcow2" -drive "file=$work/debs.img,if=virtio,format=raw,readonly=on" \
    -netdev user,id=n -device pcie-root-port,id=rp1,slot=1 -device e1000e,netdev=n,bus=rp1,romfile= \
    -serial "file:$out/no-internet-screen.log" \
    -chardev "file,id=o,path=$out/no-internet.log,append=on" -device isa-serial,chardev=o || true
tr -d '\r' <"$out/no-internet.log" | grep -aE '^(PASS|FAIL|---|     |ALL-DONE|[0-9a-f]{4}:|[a-z0-9-]+ +(UP|DOWN|UNKNOWN))|mcos-boxes|python3' | tail -n 80 || true
grep -aq ALL-DONE "$out/no-internet.log" || { echo "--- the end of its screen"; tr -cd '\n\040-\176' <"$out/no-internet.log" | tail -n 40; }
grep -aq ALL-DONE "$out/no-internet.log" && ! grep -aq '^FAIL' "$out/no-internet.log"
