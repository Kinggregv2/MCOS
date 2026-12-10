#!/usr/bin/bash
# Runs inside a Fedora container: builds the MC-OS live ISO into ./out
set -euo pipefail
dnf -y install kiwi kiwi-systemdeps distribution-gpg-keys
# signing key for the LibreWolf repository (see teams/mcos.xml)
install -Dm644 root/etc/pki/rpm-gpg/RPM-GPG-KEY-librewolf /etc/pki/rpm-gpg/RPM-GPG-KEY-librewolf
# kiwi 11 dropped --color-output, which Fedora's wrapper still passes
sed -i 's/ --color-output//' kiwi-build
./kiwi-build --kiwi-file=Fedora.kiwi --image-type=iso \
    --image-profile=KDE-Desktop-Live --output-dir=/src/out
