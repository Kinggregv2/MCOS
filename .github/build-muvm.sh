#!/usr/bin/bash
# Builds MC-OS Sandbox's VM launcher: muvm (github.com/AsahiLinux/muvm) with
# packages/muvm/mcos-sandbox.patch, into root/ (so it lands on the ISO).
# Runs in the Fedora build container before kiwi, or in the Debian one before build-iso.sh.
set -euo pipefail
MUVM_TAG=muvm-0.7.0
if command -v dnf >/dev/null; then
    dnf -y install git cargo rust clang-devel systemd-devel libkrun-devel dbus-tools
else
    # Debian has no libkrun: built here, and shipped next to muvm with its little kernel
    LIBKRUN_TAG=v1.19.8 LIBKRUNFW_TAG=v5.6.5
    apt-get -y -qq install git curl ca-certificates build-essential pkg-config patchelf libclang-dev \
        libudev-dev libsystemd-dev libvirglrenderer-dev libpipewire-0.3-dev libepoxy-dev libdrm-dev \
        libcap-ng-dev dbus-bin >/dev/null
    apt-get -y -qq install -t trixie-backports cargo rustc >/dev/null
    host=$PWD/root/usr/lib/mcos-sandbox/host
    rm -rf "$host" /tmp/libkrun /tmp/libkrunfw /tmp/krun
    mkdir -p "$host" /tmp/libkrunfw
    git clone -q --depth 1 --branch "$LIBKRUN_TAG" https://github.com/containers/libkrun.git /tmp/libkrun
    for goal in all install; do make -C /tmp/libkrun GPU=1 SND=1 NET=1 BLK=1 PREFIX=/tmp/krun $goal; done
    export PKG_CONFIG_PATH=/tmp/krun/lib64/pkgconfig:/tmp/krun/lib/pkgconfig
    curl -fsSL --retry 3 "https://github.com/containers/libkrunfw/releases/download/$LIBKRUNFW_TAG/libkrunfw-$(uname -m).tgz" |
        tar -xz -C /tmp/libkrunfw
    cp -L "$(find /tmp/krun -name 'libkrun.so.1')" "$host/libkrun.so.1"
    cp -L "$(find /tmp/libkrunfw -name 'libkrunfw.so.5' | head -n1)" "$host/libkrunfw.so.5"
    patchelf --set-rpath "\$ORIGIN" "$host/libkrun.so.1"
fi
src=/tmp/muvm
rm -rf "$src"
git clone -q --depth 1 --branch "$MUVM_TAG" https://github.com/AsahiLinux/muvm.git "$src"
git -C "$src" apply "$PWD/packages/muvm/mcos-sandbox.patch"
cargo build --release --locked --manifest-path "$src/Cargo.toml"

install -Dm755 "$src/target/release/muvm" root/usr/libexec/mcos-sandbox/muvm
[[ -z ${host:-} ]] || patchelf --set-rpath /usr/lib/mcos-sandbox/host root/usr/libexec/mcos-sandbox/muvm

# What goes into every sandbox at /opt/mcos-guest: the program that starts the app
# inside the VM, with the libraries it needs (sandboxes are Ubuntu, Arch or Fedora,
# so it can't rely on theirs).
guest=root/usr/lib/mcos-sandbox/guest
install -Dm755 "$src/target/release/muvm-guest" "$guest/muvm-guest"
mkdir -p "$guest/lib"

# dbus-send, for the canary below
install -Dm755 /usr/bin/dbus-send "$guest/dbus-send"
ldd "$guest/muvm-guest" "$guest/dbus-send" | awk '/=> \// { print $3 }' | sort -u | xargs -r -I{} cp -L {} "$guest/lib/"
case $(uname -m) in
    x86_64) loader=/lib64/ld-linux-x86-64.so.2 ;;
    aarch64) loader=/lib/ld-linux-aarch64.so.1 ;;
esac
cp -L "$loader" "$guest/ld.so"
cat > "$guest/run" <<'RUN'
#!/bin/sh
exec /opt/mcos-guest/ld.so --library-path /opt/mcos-guest/lib /opt/mcos-guest/muvm-guest "$@"
RUN
# Tor mode: the app's only way out is 127.0.0.1:9050 inside the VM, passed to Tor on MC-OS
cat > "$guest/tor-forward" <<'TOR'
#!/bin/sh
socat TCP-LISTEN:9050,bind=127.0.0.1,fork,reuseaddr VSOCK-CONNECT:2:9050 >/dev/null 2>&1 &
TOR
# Canary, run by the self-test: it tries to get out of the VM and reach MC-OS's real
# desktop (its session bus, where notifications and the desktop shell are). In a working
# sandbox every attempt goes nowhere. If one works, the test fails ("ESCAPED: ..." lines)
# and MC-OS shows a "Sandboxing failed" system notification.
cat > "$guest/canary" <<'CANARY'
#!/bin/sh
out=$1
g=/opt/mcos-guest
escaped() { echo "ESCAPED: $*" >> "$out"; }
buses=""
[ -n "$DBUS_SESSION_BUS_ADDRESS" ] && buses="$DBUS_SESSION_BUS_ADDRESS"
for sock in /run/user/*/bus /run/muvm-host/run/user/*/bus /tmp/dbus-* /run/dbus/system_bus_socket; do
    [ -S "$sock" ] && buses="$buses unix:path=$sock"
done
for bus in $buses; do
    for dest in org.freedesktop.Notifications:/org/freedesktop/Notifications org.kde.plasmashell:/PlasmaShell; do
        if "$g/ld.so" --library-path "$g/lib" "$g/dbus-send" --bus="$bus" \
            --dest="${dest%%:*}" --type=method_call --print-reply --reply-timeout=5000 \
            "${dest#*:}" org.freedesktop.DBus.Peer.Ping >/dev/null 2>&1; then
            escaped "reached MC-OS's desktop (${dest%%:*}) through $bus"
            break
        fi
    done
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
