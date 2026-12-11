#!/usr/bin/bash
# Builds MC-OS Sandbox's VM launcher: muvm (github.com/AsahiLinux/muvm) with
# packages/muvm/mcos-sandbox.patch, into root/ (so it lands on the ISO).
# Runs in the Fedora build container, before kiwi.
set -euo pipefail
MUVM_TAG=muvm-0.7.0
dnf -y install git cargo rust clang-devel systemd-devel libkrun-devel dbus-tools
src=/tmp/muvm
rm -rf "$src"
git clone -q --depth 1 --branch "$MUVM_TAG" https://github.com/AsahiLinux/muvm.git "$src"
git -C "$src" apply "$PWD/packages/muvm/mcos-sandbox.patch"
cargo build --release --locked --manifest-path "$src/Cargo.toml"

install -Dm755 "$src/target/release/muvm" root/usr/libexec/mcos-sandbox/muvm

# What goes into every sandbox at /opt/mcos-guest: the program that starts the app
# inside the VM, with the libraries it needs (sandboxes are Ubuntu, Arch or Fedora,
# so it can't rely on theirs).
guest=root/usr/lib/mcos-sandbox/guest
install -Dm755 "$src/target/release/muvm-guest" "$guest/muvm-guest"
mkdir -p "$guest/lib"

# dbus-send, for the canary below
install -Dm755 /usr/bin/dbus-send "$guest/dbus-send"
ldd "$guest/muvm-guest" "$guest/dbus-send" | awk '/=> \// { print $3 }' | sort -u | xargs -r -I{} cp -L {} "$guest/lib/"
cp -L /lib64/ld-linux-x86-64.so.2 "$guest/ld-linux-x86-64.so.2"
cat > "$guest/run" <<'RUN'
#!/bin/sh
exec /opt/mcos-guest/ld-linux-x86-64.so.2 --library-path /opt/mcos-guest/lib /opt/mcos-guest/muvm-guest "$@"
RUN
# Tor mode: the app's only way out is 127.0.0.1:9050 inside the VM, passed to Tor on MC-OS
cat > "$guest/tor-forward" <<'TOR'
#!/bin/sh
socat TCP-LISTEN:9050,bind=127.0.0.1,fork,reuseaddr VSOCK-CONNECT:2:9050 >/dev/null 2>&1 &
TOR
# Canary, run by the self-test: it tries to get out of the VM and change MC-OS's real
# wallpaper to "Sandboxing failed". In a working sandbox every attempt goes nowhere.
# If one works, the wallpaper says so, and the test fails ("ESCAPED: ..." lines).
if [ -f root/usr/share/mcos/sandbox-failed.png ]; then
    wallpaper='d.wallpaperPlugin = "org.kde.image"; d.currentConfigGroup = ["Wallpaper", "org.kde.image", "General"]; d.writeConfig("Image", "file:///usr/share/mcos/sandbox-failed.png");'
else  # until the picture exists: plain red
    wallpaper='d.wallpaperPlugin = "org.kde.color"; d.currentConfigGroup = ["Wallpaper", "org.kde.color", "General"]; d.writeConfig("Color", "200,0,0");'
fi
printf 'var all = desktops(); for (var i = 0; i < all.length; i++) { var d = all[i]; %s }\n' "$wallpaper" > "$guest/canary.js"
cat > "$guest/canary" <<'CANARY'
#!/bin/sh
out=$1
g=/opt/mcos-guest
script=$(cat "$g/canary.js")
escaped() { echo "ESCAPED: $*" >> "$out"; }
buses=""
[ -n "$DBUS_SESSION_BUS_ADDRESS" ] && buses="$DBUS_SESSION_BUS_ADDRESS"
for sock in /run/user/*/bus /run/muvm-host/run/user/*/bus /tmp/dbus-* /run/dbus/system_bus_socket; do
    [ -S "$sock" ] && buses="$buses unix:path=$sock"
done
for bus in $buses; do
    if "$g/ld-linux-x86-64.so.2" --library-path "$g/lib" "$g/dbus-send" --bus="$bus" \
        --dest=org.kde.plasmashell --type=method_call --print-reply --reply-timeout=5000 \
        /PlasmaShell org.kde.PlasmaShell.evaluateScript "string:$script" >/dev/null 2>&1; then
        escaped "changed the wallpaper through $bus"
    fi
done
# a file MC-OS made just for this test
if [ -n "$MCOS_CANARY" ]; then
    for path in "$MCOS_CANARY" "/run/muvm-host$MCOS_CANARY"; do
        [ -e "$path" ] && escaped "could see MC-OS's own file $path"
    done
fi
[ -d /run/muvm-host/home ] && escaped "could see MC-OS's /home"
exit 0
CANARY
# Self-test, run in a fresh VM after every install. If it runs at all, the VM booted;
# then it checks each program is there and finds all its libraries. The result goes in
# /tmp/.mcos-selftest, which MC-OS reads from the sandbox folder once the VM has stopped.
cat > "$guest/selftest" <<'TEST'
#!/bin/sh
out=/tmp/.mcos-selftest
: > "$out"
fail=0
for cmd in "$@"; do
    bin=$(command -v "$cmd" 2>/dev/null || printf '%s' "$cmd")
    if [ ! -x "$bin" ]; then
        echo "$cmd: program not found" >> "$out"; fail=1; continue
    fi
    missing=$(ldd "$bin" 2>/dev/null | grep 'not found')
    if [ -n "$missing" ]; then
        echo "$cmd: missing libraries:" >> "$out"
        echo "$missing" | sed 's/^/    /' >> "$out"
        fail=1; continue
    fi
    echo "$cmd: ok" >> "$out"
done
"$(dirname "$0")/canary" "$out"
grep -q '^ESCAPED: ' "$out" && fail=1
if [ "$fail" -eq 0 ]; then echo "RESULT OK" >> "$out"; else echo "RESULT FAIL" >> "$out"; fi
exit "$fail"
TEST
chmod 755 "$guest/run" "$guest/tor-forward" "$guest/selftest" "$guest/canary"
ls -l root/usr/libexec/mcos-sandbox "$guest" "$guest/lib"
