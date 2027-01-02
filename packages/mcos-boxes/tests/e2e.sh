#!/usr/bin/bash
# Runs in the test container (Dockerfile) with systemd as PID 1: installs the packages, makes
# real boxes and checks what a user, and an attacker inside a box, would run into.
# /debs has the packages, /out gets screenshots and logs.
set -uo pipefail
fails=0
ok() { echo "PASS  $1"; }
bad() { echo "FAIL  $1"; fails=$((fails + 1)); }
check() { local what=$1; shift; if "$@" >/tmp/check.log 2>&1; then ok "$what"; else bad "$what: $(tail -c 600 /tmp/check.log)"; fi; }
refuse() { local what=$1; shift; if "$@" >/tmp/check.log 2>&1; then bad "$what: $(tail -c 300 /tmp/check.log)"; else ok "$what"; fi; }
export XDG_RUNTIME_DIR=/run/user/1000
user() { runuser -u tester -- env HOME=/home/tester XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus \
    WAYLAND_DISPLAY=kw0 XDG_CURRENT_DESKTOP=KDE LANG=C.UTF-8 QT_QPA_PLATFORM=wayland "$@"; }
shot() { DISPLAY=:9 import -window root "/out/$1.png" || true; }
# a command inside a box, as an attacker with full control of it: through its own agent's box
inside() {  # inside BOX COMMAND...
    python3 - "$@" <<'P'
import json, sys, time, uuid
sys.path.insert(0, "/usr/lib/mcos-boxes")
import service
conf = service.load(sys.argv[1])
name = "t" + uuid.uuid4().hex[:8]
script = f"#!/bin/sh\n{' '.join(sys.argv[2:])}\n"
r = service.call(conf, {"do": "test", "script": script}, timeout=240)
print(r["out"]); sys.exit(r["code"])
P
}
trap 'journalctl -b --no-pager >/out/journal.log 2>&1; cp /var/lib/mcos-boxes/boxes/*/console.log /out/ 2>/dev/null; for b in /var/lib/mcos-boxes/boxes/*; do cp $b/console.log /out/console-$(basename $b).log; done; echo "$fails failed"; echo $fails >/out/result; chmod -R a+rX /out' EXIT

DEBIAN_FRONTEND=noninteractive apt-get install -y -qq /debs/*.deb >/tmp/install.log 2>&1 || { tail -30 /tmp/install.log; bad "packages install"; exit; }
ok "packages install"
chgrp kvm /dev/kvm /dev/vhost-vsock; chmod 666 /dev/net/tun; chmod 660 /dev/kvm /dev/vhost-vsock  # udev does this on a real computer
systemctl is-active -q mcos-boxes || { systemctl status mcos-boxes --no-pager | tail -30; bad "service runs"; exit; }
ok "service runs"
loginctl enable-linger tester; for _ in $(seq 50); do [ -S /run/user/1000/bus ] && break; sleep .2; done
Xvfb :9 -screen 0 1400x900x24 >/dev/null 2>&1 & sleep 1
DISPLAY=:9 KWIN_COMPOSE=Q user env DISPLAY=:9 KWIN_COMPOSE=Q kwin_wayland --x11-display :9 --width 1400 --height 900 --socket kw0 --no-lockscreen >/out/kwin.log 2>&1 &
sleep 4
user python3 /usr/lib/mcos-boxes/session.py >/out/session.log 2>&1 &
sleep 3
B="user timeout 240 mcos-boxes"

t=$SECONDS
check "make a box" $B create Work red normal
check "make a second box" $B create Bank green normal
check "make a box without internet" $B create Vault grey none
check "start a box ($((SECONDS - t)) s so far)" $B start work
echo "      first start, with the internet box: $((SECONDS - t)) s"
check "boxes run as their own user, not root" sh -c 'ps -o user= -C qemu-system-x86_64 | sort -u | grep -qx mcos-box && ! ps -o user= -C qemu-system-x86_64 | grep -qx root'
$B list
check "internet works in a box" inside work 'for i in $(seq 20); do getent hosts deb.debian.org && exit 0; sleep 1; done; exit 1'
check "open its text editor" $B launch work org.xfce.mousepad
sleep 6; shot 1-one-window
check "and it stays open" inside work 'pgrep -x mousepad'
refuse "in its own window, not the one for older programs" inside work 'pgrep -x Xwayland'
t=$SECONDS
check "install a program (galculator)" $B install work galculator
echo "      took $((SECONDS - t)) s"
sleep 8
check "it's in the main system's menu" grep -qx "Name=Galculator (Work)" /home/tester/.local/share/applications/mcos.box.work.galculator.desktop
check "with its picture" test -s /home/tester/.local/share/icons/mcos-boxes/mcos.box.work.galculator.png
check "open it" $B launch work galculator
check "start the second box" $B start bank
check "open a program in it" $B launch bank thunar
sleep 8; shot 2-two-boxes
check "the title bar has the box's colour (green)" sh -c 'convert /out/2-two-boxes.png -fill black +opaque "rgb(38,124,52)" -format "%[fx:mean>0.002?1:0]" info: | grep -qx 1'
check "galculator runs" inside work 'pgrep -x galculator'
check "thunar runs" inside bank 'pgrep -ix thunar'
check "install in a box without internet" $B install vault gnome-mines
refuse "that box still has no internet" inside vault 'timeout 10 getent hosts deb.debian.org'
refuse "and can't use the installer's way out" inside vault 'timeout 20 apt-get -oAPT::Update::Error-Mode=any -oAcquire::http::Proxy=http://127.0.0.1:3142 -oAcquire::https::Proxy=http://127.0.0.1:3142 -oAcquire::Retries=0 update'

bank=$(inside bank "ip -4 -o addr show scope global | awk '{print \$4}' | cut -d/ -f1")
echo "      Bank's address: $bank"
refuse "a box can't reach another box over the network" inside work "ping -c2 -W2 $bank"
refuse "a box can't reach another box's agent" inside work "timeout 10 socat -u OPEN:/dev/null VSOCK-CONNECT:$(python3 -c 'import json;print(json.load(open("/var/lib/mcos-boxes/boxes/bank/box.json"))["cid"])'):5000"
refuse "a box can't use the main system's apt way out" inside work 'timeout 10 sh -c "echo | socat - VSOCK-CONNECT:2:3142"'
check "a box isn't told about screenshots or window lists" inside work 'python3 - <<Q
import os, socket, struct
s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect("/run/user/1000/mcos-0")
s.sendall(struct.pack("=III", 1, 12 << 16 | 1, 2) + struct.pack("=III", 1, 12 << 16, 3))
d = b""
while struct.pack("=II", 3, 12 << 16) not in d: d += s.recv(65536)
for bad in (b"screencopy", b"screencast", b"window_management", b"foreign_toplevel", b"virtual_keyboard", b"data_control", b"layer_shell", b"fake_input"):
    assert bad not in d, bad
assert b"xdg_wm_base" in d and b"zxdg_decoration" in d
Q'

echo secret-file >/tmp/f; python3 - <<'P' && ok "a file goes into a box" || bad "a file goes into a box"
import json, socket
s = socket.socket(socket.AF_UNIX); s.connect("/run/mcos-boxes/service.sock")
s.sendall(json.dumps({"do": "put", "box": "bank", "name": "../../etc/x.txt", "size": 12}).encode() + b"\nsecret-file\n")
a = json.loads(s.makefile().readline()); print(a); assert a["ok"] == "x.txt"
P
check "in its Downloads folder, whatever its name says" inside bank 'grep -qx secret-file /home/user/Downloads/x.txt'
check "reset the box" $B reset bank
check "start it again" $B start bank
check "the user's files are still there" inside bank 'grep -qx secret-file /home/user/Downloads/x.txt'

check "throwaway browser" $B throwaway
sleep 20; shot 3-throwaway
refuse "the browser has its own window too" inside throwaway-1 'pgrep -x Xwayland'
check "the browser runs in it" inside throwaway-1 'pgrep -x mcbrowser'
inside throwaway-1 'pkill -x mcbrowser'; sleep 25
refuse "closing it deletes everything in it" test -e /var/lib/mcos-boxes/boxes/throwaway-1
refuse "also what its windows showed" test -e /run/mcos-boxes-screens/throwaway-1
check "Tor box is made" $B create Private purple tor
check "Tor box starts" $B start private
check "Tor box gets an address from the internet box" inside private 'for i in $(seq 20); do ip -4 -o addr show scope global | grep -q " 10.138" && exit 0; sleep 1; done; exit 1'
refuse "Tor box can't go around Tor (ping)" inside private 'ping -c2 -W3 1.1.1.1'
# two more Tor bridges and another normal one, while the internet box is running
check "make a Tor bridge" $B bridge add "Tor two" tor
check "make another" $B bridge add "Tor three" tor
check "make a normal bridge" $B bridge add Games normal
refuse "no two bridges with one name" $B bridge add tor tor
refuse "a box can't have a bridge that isn't there" $B create Nowhere red b99
check "boxes on them" sh -c "$(declare -f user); $B create Shop orange b3 && $B create Mail teal b3 && $B create Third pink b4 && $B create Play blue b5"
for b in shop mail third play; do check "$b starts" $B start $b; done
$B bridges
check "the normal bridge has internet" inside play 'for i in $(seq 40); do getent hosts deb.debian.org && exit 0; sleep 1; done; exit 1'
addr() { inside "$1" 'ip -4 -o addr show scope global' | grep -oE '10\.13[78]\.[0-9.]+' | head -1; }
S=$(addr shop) M=$(addr mail) T=$(addr third) P=$(addr private)
echo "      shop $S, mail $M, third $T, private $P"
case "$S $M $T $P" in 10.138.3.*\ 10.138.3.*\ 10.138.4.*\ 10.138.2.*) ok "every bridge is its own network";; *) bad "every bridge is its own network";; esac
refuse "boxes on one bridge can't reach each other" inside shop "ping -c2 -W2 $M"
refuse "nor boxes on another bridge" inside shop "ping -c2 -W2 $T"
refuse "not even with forged network tags" inside shop "modprobe 8021q; d=\$(ip -o route show default | sed 's/.* dev //; s/ .*//'); ip link add link \$d name x4 type vlan id 4 && ip addr add 10.138.4.77/24 dev x4 && ip link set x4 up || exit 0; ping -c2 -W2 -I x4 10.138.4.1; ip neigh show dev x4 | grep lladdr"
refuse "a Tor box can't reach a normal bridge" inside shop "ping -c2 -W2 $(addr play)"
ips() { inside "$1" 'python3 -c "
import urllib.request, time, sys
for n in range(24):
    try:
        print(urllib.request.urlopen(\"https://check.torproject.org/api/ip\", timeout=40).read().decode()); sys.exit()
    except OSError as e: last = e; time.sleep(8)
print(last); sys.exit(1)"'; }
for b in private shop third; do ips $b >/tmp/ip-$b; echo "      $b comes out at $(tr -d '\n' </tmp/ip-$b)"; done
check "all of them come out of Tor" sh -c 'for b in private shop third; do grep -q "\"IsTor\": *true" /tmp/ip-$b || exit 1; done'
[ "$(cat /tmp/ip-private /tmp/ip-shop /tmp/ip-third | grep -oE '"IP":"[^"]+"' | sort -u | wc -l)" = 3 ] && ok "at three different addresses" || bad "at three different addresses"
check "Tor exits belong to one bridge only" inside internet 'python3 -c "
import json; d = json.load(open(\"/var/lib/mcos-tor/shares\"))[\"for\"]; l = [x for v in d.values() for x in v]
print({k: len(v) for k, v in d.items()}); assert len(d) == 3 and len(l) == len(set(l)) > 200"'; cat /tmp/check.log
[ -z "$(grep -h '"IsTor": *true' /tmp/ip-*)" ] && inside internet 'journalctl -b --no-pager -o cat -u "tor@*" -u mcos-box-agent | tail -40; systemctl list-units --no-pager "tor@*"'
refuse "a bridge that's used can't be deleted" $B bridge remove b3
check "a bridge nobody uses can" sh -c "$(declare -f user); $B remove third && $B bridge remove b4"
check "the others go on" inside shop 'for i in 1 2 3 4 5; do python3 -c "import urllib.request; urllib.request.urlopen(\"https://check.torproject.org/api/ip\", timeout=40)" && exit 0; sleep 5; done; exit 1'
# a VPN: a WireGuard server on this computer, with a web page and names that only exist behind it
cp /usr/bin/wg /usr/local/bin/wgt  # GitHub's computers don't let a program at wg's own path read these files
key() { wg genkey | tee "/tmp/$1.key" | wg pubkey >"/tmp/$1.pub"; }; key server; key client
ip link add wg0 type wireguard; ip netns add vs; ip link set wg0 netns vs
v() { ip netns exec vs "$@"; }
v wgt set wg0 listen-port 51820 private-key /tmp/server.key peer "$(cat /tmp/client.pub)" allowed-ips 10.66.0.2/32
v ip link set lo up; v ip addr add 10.66.0.1/24 dev wg0; v ip addr add 203.0.113.7/32 dev lo; v ip link set wg0 up
cat >/tmp/vs.py <<'P'
import http.server, socket, threading
def dns():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("10.66.0.1", 53))
    while True:
        q, who = s.recvfrom(512)
        end = q.index(b"\0", 12) + 5
        a = q[end - 4:end] == b"\0\1\0\1"
        s.sendto(q[:2] + b"\x81\x80\0\1" + (b"\0\1" if a else b"\0\0") + bytes(4) + q[12:end]
                 + (b"\xc0\x0c\0\1\0\1\0\0\0\x05\0\4" + socket.inet_aton("203.0.113.7") if a else b""), who)
threading.Thread(target=dns, daemon=True).start()
class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(f"hello {self.client_address[0]}".encode())
http.server.ThreadingHTTPServer(("203.0.113.7", 80), Page).serve_forever()
P
v python3 /tmp/vs.py >/dev/null 2>&1 &
printf '[Interface]\nPrivateKey = %s\nAddress = 10.66.0.2/32\nDNS = 10.66.0.1\n[Peer]\nPublicKey = %s\nAllowedIPs = 0.0.0.0/0, ::/0\nEndpoint = 10.0.2.2:51820\n' \
    "$(cat /tmp/client.key)" "$(cat /tmp/server.pub)" >/tmp/sweden.conf; chmod 644 /tmp/sweden.conf
check "make a VPN bridge" $B bridge add Sweden vpn /tmp/sweden.conf
V=$($B bridges | awk '$2 == "Sweden" {print $1}')
refuse "not two with the same file" $B bridge add Norway vpn /tmp/sweden.conf
refuse "the desktop isn't told the VPN's key" sh -c "python3 -c 'import sys; sys.path.insert(0, \"/usr/lib/mcos-boxes\"); import common; print(common.ask({\"do\": \"list\"}))' | grep -F '$(cat /tmp/client.key)'"
check "a box on it" $B create Swede pink "$V"
check "starts" $B start swede
page() { inside swede "python3 -c \"import urllib.request as u; print(u.urlopen('http://$1/', timeout=8).read().decode())\""; }
check "goes out through the VPN" sh -c "$(declare -f inside); $(declare -f page); for i in 1 2 3 4 5 6; do page vpn.test | grep 'hello 10.66.0.2' && exit 0; sleep 3; done; exit 1"
check "names are only asked through the VPN" inside swede 'getent hosts deb.debian.org | grep 203.0.113.7'
check "also when the box asks another server" inside swede 'python3 -c "
import socket; s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(8)
s.sendto(bytes([0, 9, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 1, 97, 1, 98, 0, 0, 1, 0, 1]), (\"1.1.1.1\", 53)); assert socket.inet_aton(\"203.0.113.7\") in s.recv(512)"'
out='python3 -c "import socket; socket.create_connection((\"1.1.1.1\", 443), 8)"'
check "(the real internet works elsewhere)" inside play "$out"
refuse "nothing goes around the VPN" inside swede "$out"
v ip link set wg0 down
refuse "when the VPN stops there's no internet" inside swede "$out"
refuse "and no names" inside swede 'timeout 20 getent hosts deb.debian.org'
inside internet "ip link del vpn${V#b}"
refuse "not even when its connection is gone in the internet box" inside swede "$out"
v ip link set wg0 up
check "it comes back by itself" sh -c "$(declare -f inside); $(declare -f page); for i in 1 2 3 4 5 6 7 8 9 10; do page vpn.test | grep hello && exit 0; sleep 5; done; exit 1"
[ $fails = 0 ] || { v wg show | grep -v key; inside internet 'journalctl -b --no-pager -o cat -u mcos-box-agent | tail -15; wg show | grep -v key; ip rule; ip route show table all | grep -E "vpn|unreach"; nft list table inet mcos | head -12'; }
# copy and paste, with real key presses
k() { DISPLAY=:9 xdotool key --clearmodifiers "$@"; sleep 1.5; }
cb() { user timeout 5 wl-paste -n 2>/dev/null; }
is() { [ "$2" = "$3" ] && ok "$1" || bad "$1: '$2', not '$3'"; }
front() { $B launch "$1" "$2" >/dev/null 2>&1; sleep 5; DISPLAY=:9 xdotool mousemove 700 450 click 1; sleep .5; }
user sh -c 'printf "of the main system" | wl-copy'
for b in work bank; do inside $b 'pkill mousepad; pkill foot; pkill galculator; pkill -i thunar' >/dev/null; done; sleep 2
front bank org.xfce.mousepad; DISPLAY=:9 xdotool type "bank text"; k ctrl+a; k ctrl+c
is "copying inside a box doesn't reach the main system" "$(cb)" "of the main system"
k ctrl+shift+c; is "Ctrl+Shift+C copies it to the main system" "$(cb)" "bank text"
front work org.xfce.mousepad; k ctrl+v; DISPLAY=:9 xdotool type "-"; k ctrl+shift+v; k ctrl+a; k ctrl+shift+c
is "another box gets it on Ctrl+Shift+V, not on Ctrl+V" "$(cb)" "-bank text"
user sh -c 'printf "echo pasted >/tmp/pasted" | wl-copy'
front work foot; k ctrl+shift+v; k Return; check "Ctrl+Shift+V works in a terminal too" inside work 'grep -q pasted /tmp/pasted'
shot 6-terminal
# files to the main system: the box asks, the keys answer the question on the main system
printf '#!/bin/sh\necho "$1" >/tmp/wallpaper\n' >/usr/local/bin/plasma-apply-wallpaperimage; chmod 755 /usr/local/bin/plasma-apply-wallpaperimage
inside bank 'pkill mousepad; cd /home/user; echo "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"16\" height=\"9\"><rect width=\"16\" height=\"9\" fill=\"#0000ff\"/></svg>" >wall.svg; echo hi there >note.txt; echo x >tool.pdf; echo nonsense >bad.png; chown user: wall.svg note.txt tool.pdf bad.png'
send() { inside bank "timeout 100 runuser -u user -- mcos-box-send /home/user/$1" & sleep 5; DISPLAY=:9 xdotool key End; sleep 1; [ -z "${2:-}" ] || shot "$2"; DISPLAY=:9 xdotool key Return; }
t=$SECONDS; send wall.svg 7-send; wait $!
check "a picture from a box becomes the wallpaper ($((SECONDS - t)) s)" grep -qx /home/tester/Pictures/wall.png /tmp/wallpaper
check "as a new file with the same pixels" sh -c 'convert /home/tester/Pictures/wall.png -format "%w %h %[pixel:p{9,9}]" info: | tee /dev/stderr | grep -qE "^3840 2160 (blue|srgba?\(0,0,255)"'
send bad.png; wait $!; refuse "a broken picture doesn't arrive" ls /home/tester/Pictures/bad.png
send note.txt; wait $!; check "a text arrives" grep -qx "hi there" /home/tester/Downloads/note.txt
send tool.pdf; sleep 3; shot 8-warning; DISPLAY=:9 xdotool key Return; wait $!
refuse "anything else only after a second question, where no is the usual answer" sh -c 'ls /home/tester/Downloads | grep tool'
refuse "the boxes for opening pictures are gone" sh -c 'sleep 5; ls /var/lib/mcos-boxes/boxes | grep picture'
. /tests/senses.sh
# how fast windows are: a stand-in desktop without a speed limit, and a window that changes completely in every frame
mkdir -p /tmp/fast; chmod 777 /tmp/fast
runuser -u tester -- python3 /tests/frames.py desktop /tmp/fast/d & sleep 1
runuser -u tester -- env XDG_RUNTIME_DIR=/tmp/fast WAYLAND_DISPLAY=d python3 /tests/frames.py hub 6050 /run/mcos-boxes-screens/work >/dev/null & sleep 1
cat >/tmp/fps.sh <<'P'
U="runuser -u user -- env XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus"
date +%T; timeout 20 $U systemctl --user stop mcos-windows; date +%T
$U MCOS_PORT=6050 timeout -k 2 60 python3 /usr/lib/mcos-box/screen.py fast &
sleep 2
for s in "1920 1080" "2560 1440" "3840 2160"; do $U WAYLAND_DISPLAY=fast timeout -k 2 15 python3 /tmp/frames.py window $s 4; done
date +%T; echo over
P
inside work "echo $(base64 -w0 /tests/frames.py) | base64 -d >/tmp/frames.py; echo $(base64 -w0 /tmp/fps.sh) | base64 -d >/tmp/fps.sh; systemd-run -q --collect sh -c 'exec bash -x /tmp/fps.sh >/tmp/fps.log 2>&1 </dev/null'"
for _ in $(seq 40); do inside work 'cat /tmp/fps.log' >/tmp/fps 2>&1; grep -qx over /tmp/fps && break; sleep 2; done
sed 's/^/      /' /tmp/fps; grep -qx over /tmp/fps || inside work 'ps -eo pid,stat,wchan:30,etime,args | tail -25; dmesg | tail -5'
check "4K windows reach 60 frames per second" sh -c 'n=$(sed -n "s/^3840x2160: \([0-9]*\) .*/\1/p" /tmp/fps); [ "${n:-0}" -ge 60 ]'
check "delete a box" $B remove work
refuse "its programs are gone from the menu" sh -c 'sleep 6; ls /home/tester/.local/share/applications/mcos.box.work.*'
user timeout 15 mcos-boxes & sleep 8; shot 4-app
cat >/tmp/dialog.py <<'P'
import sys; sys.path.insert(0, "/usr/lib/mcos-boxes"); sys.argv = ["mcos-boxes"]
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QPushButton
def press():
    for w in QApplication.topLevelWidgets():
        for b in w.findChildren(QPushButton):
            if b.text().startswith("Bridges"): return b.click()
import app; real = QApplication.exec
QApplication.exec = lambda *a: (QTimer.singleShot(4000, press), real())[1]
app.main()
P
user timeout 15 python3 /tmp/dialog.py & sleep 10; shot 5-bridges
check "no crashes" sh -c '! grep -l Traceback /out/session.log && ! journalctl -u mcos-boxes --no-pager | grep Traceback'
