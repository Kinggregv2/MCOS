#!/usr/bin/bash
# Builds MC-OS Sandbox's VM launcher: muvm (github.com/AsahiLinux/muvm) with
# packages/muvm/mcos-sandbox.patch, into root/ (so it lands on the ISO).
# Runs in the Fedora build container, before kiwi.
set -euo pipefail
MUVM_TAG=muvm-0.7.0
dnf -y install git cargo rust clang-devel systemd-devel libkrun-devel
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
ldd "$guest/muvm-guest" | awk '/=> \// { print $3 }' | xargs -r -I{} cp -L {} "$guest/lib/"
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
if [ "$fail" -eq 0 ]; then echo "RESULT OK" >> "$out"; else echo "RESULT FAIL" >> "$out"; fi
exit "$fail"
TEST
chmod 755 "$guest/run" "$guest/tor-forward" "$guest/selftest"
ls -l root/usr/libexec/mcos-sandbox "$guest" "$guest/lib"
