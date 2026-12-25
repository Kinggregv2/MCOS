#!/usr/bin/bash
# Packs ATLauncher (its official .jar, downloaded by the workflow into atlauncher/) as a
# small rpm in mcos-repo/, so MC OS Setup can offer it next to the MC OS launcher. The
# one the player doesn't pick is removed by Setup (root/usr/libexec/mcos-install-backend).
# ATLauncher keeps itself up to date in ~/.local/share/atlauncher.
# Runs in the Fedora build container.
set -euo pipefail
jar=$(ls atlauncher/*.jar 2>/dev/null | head -n1 || true)
if [[ -z $jar ]]; then
    echo "ATLauncher: no .jar downloaded; MC OS Setup will only offer the MC OS launcher"
    exit 0
fi
version=$(basename "$jar" .jar); version=${version#ATLauncher-}; version=${version//-/.}
[[ $version =~ ^[0-9.]+$ ]] || version=0
stage=$(mktemp -d)
install -Dm644 "$jar" "$stage/usr/share/atlauncher/ATLauncher.jar"
install -Dm755 packages/atlauncher/atlauncher "$stage/usr/bin/atlauncher"
install -Dm644 packages/atlauncher/atlauncher.desktop "$stage/usr/share/applications/atlauncher.desktop"
for icon in atlauncher/atlauncher.png atlauncher/atlauncher.svg; do
    [[ -f $icon ]] || continue
    case $icon in
        *.png) install -Dm644 "$icon" "$stage/usr/share/icons/hicolor/256x256/apps/atlauncher.png" ;;
        *.svg) install -Dm644 "$icon" "$stage/usr/share/icons/hicolor/scalable/apps/atlauncher.svg" ;;
    esac
done
files=$(cd "$stage" && find . -type f | sed 's|^\.||' | sort)
top=$(mktemp -d)
mkdir -p "$top/SPECS"
cat > "$top/SPECS/atlauncher.spec" <<SPEC
Name:           atlauncher
Version:        $version
Release:        1.mcos
Summary:        ATLauncher, a Minecraft launcher with ready-made modpacks
License:        GPL-3.0-only
URL:            https://github.com/ATLauncher/ATLauncher
BuildArch:      noarch
Requires:       java-25-openjdk
AutoReqProv:    no

%description
ATLauncher's official build, as offered by MC OS Setup.

%install
cp -a $stage/. %{buildroot}/

%files
$files
SPEC
rpmbuild -bb --define "_topdir $top" "$top/SPECS/atlauncher.spec" >/dev/null
mkdir -p mcos-repo
cp "$top"/RPMS/noarch/atlauncher-*.rpm mcos-repo/
sed -i 's|^\(\s*\)<!-- ATLAUNCHER:.*-->$|\1<package name="atlauncher"/>  <!-- ATLauncher (MC OS Setup keeps it only if picked) -->|' teams/mcos.xml
ls -l mcos-repo/atlauncher-*.rpm
