#!/usr/bin/bash
# Runs inside a Fedora container: builds the MC-OS live ISO into ./out
set -euo pipefail
dnf -y install kiwi kiwi-systemdeps distribution-gpg-keys
# kiwi 11 dropped --color-output, which Fedora's wrapper still passes
sed -i 's/ --color-output//' kiwi-build
./kiwi-build --kiwi-file=Fedora.kiwi --image-type=iso \
    --image-profile=KDE-Desktop-Live --output-dir=/src/out
