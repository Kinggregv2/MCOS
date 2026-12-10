#!/usr/bin/bash
# Runs inside a Fedora container: builds the MC-OS live ISO into ./out
set -euo pipefail
dnf -y install kiwi kiwi-systemdeps distribution-gpg-keys
# RPMs from local-rpms/ go onto the system for MC-OS Apps to install on request
install -Dm644 -t root/usr/share/mcos/packages local-rpms/*.rpm
# kiwi 11 dropped --color-output, which Fedora's wrapper still passes
sed -i 's/ --color-output//' kiwi-build
./kiwi-build --kiwi-file=Fedora.kiwi --image-type=iso \
    --image-profile=KDE-Desktop-Live --output-dir=/src/out

# Show what takes the most space, to help keep the ISO small
root=out-build/build/image-root
if [[ -d $root ]]; then
    echo "Largest packages (installed size, MiB):"
    rpm --root "$root" -qa --qf '%{SIZE} %{NAME}\n' | sort -rn | head -40 |
        awk '{printf "%8.1f  %s\n", $1/1048576, $2}'
fi
