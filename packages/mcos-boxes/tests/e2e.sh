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
B="user mcos-boxes"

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
if inside throwaway-1 'pgrep -x Xwayland' >/dev/null; then
    echo "--- why not"
    inside throwaway-1 'for p in $(pgrep -f firefox-esr); do tr "\\0" " " </proc/$p/cmdline | cut -c1-120; echo; tr "\\0" "\\n" </proc/$p/environ | grep -E "^(DISPLAY|WAYLAND|GDK|MOZ|XDG)"; done | head -n 30; journalctl --no-pager -o cat _UID=1000 | grep -iv "portal" | tail -n 30'
    inside work 'cd /tmp; E="env HOME=/home/user XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus WAYLAND_DISPLAY=mcos-0 MOZ_ENABLE_WAYLAND=1"; runuser -u user -- $E MOZ_LOG=Widget:4,WidgetWayland:4 timeout 9 firefox-esr --no-remote 2>&1 | cut -c1-200 | head -n 40'
fi
check "the browser runs in it" inside throwaway-1 'pgrep -f firefox-esr'
inside throwaway-1 'pkill -f firefox-es[r]'; sleep 25
refuse "closing it deletes everything in it" test -e /var/lib/mcos-boxes/boxes/throwaway-1
check "Tor box is made" $B create Private purple tor
check "Tor box starts" $B start private
check "Tor box gets an address from the internet box" inside private 'for i in $(seq 20); do ip -4 -o addr show scope global | grep -q " 10.138" && exit 0; sleep 1; done; exit 1'
refuse "Tor box can't go around Tor (ping)" inside private 'ping -c2 -W3 1.1.1.1'
check "delete a box" $B remove work
refuse "its programs are gone from the menu" sh -c 'sleep 6; ls /home/tester/.local/share/applications/mcos.box.work.*'
user timeout 15 mcos-boxes & sleep 8; shot 4-app
check "no crashes" sh -c '! grep -l Traceback /out/session.log && ! journalctl -u mcos-boxes --no-pager | grep Traceback'
