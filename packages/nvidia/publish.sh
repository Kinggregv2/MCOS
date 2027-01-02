#!/usr/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Makes the release "nvidia" the package source that Debian's apt reads on MC OS computers:
# publish.sh DIR, with the newly built packages in DIR/FAMILY/*.deb next to DIR/FAMILY/versions.
# A family without a new package keeps the one it has.
set -euo pipefail
dir=$(realpath "$1") repo=${GITHUB_REPOSITORY:-Kinggregv2/MCOS} tag=nvidia
work=$(mktemp -d); cd "$work"
gh release view "$tag" -R "$repo" >/dev/null 2>&1 ||
    gh release create "$tag" -R "$repo" --latest=false --title "NVIDIA drivers (Debian)" \
        --notes "CachyOS's NVIDIA driver packages, put into Debian packages. MC OS installs and updates them from here by itself. License: NVIDIA's, inside each package."
for f in Packages versions-nvidia versions-nvidia-580; do
    gh release download "$tag" -R "$repo" -p "$f" 2>/dev/null || :
done
touch Packages; cp Packages old

for family in nvidia nvidia-580; do
    deb=$(ls "$dir/$family"/*.deb 2>/dev/null | tail -n1) || :
    [[ -n $deb ]] || continue
    # (the newest build of this one package only)
    perl -00 -ne "print unless /^Package: mcos-\Q$family\E\$/m" old >kept
    (cd "$dir/$family" && apt-ftparchive packages . 2>/dev/null || dpkg-scanpackages -m . 2>/dev/null) |
        sed 's|^Filename: \./|Filename: |' >>kept
    mv kept old
    cp "$dir/$family/versions" "versions-$family"
    # the package first: nothing lists it before it's there
    gh release upload "$tag" -R "$repo" --clobber "$deb"
done
mv old Packages
gzip -9nk Packages
{
    echo "Origin: MC OS"; echo "Label: MC OS NVIDIA drivers"; echo "Suite: stable"
    echo "Date: $(date -Ru)"; echo "Architectures: amd64"; echo "SHA256:"
    for f in Packages Packages.gz; do echo " $(sha256sum "$f" | cut -d' ' -f1) $(stat -c%s "$f") $f"; done
} >Release
for f in versions-*; do [[ -f $f ]] && up+=("$f"); done
gh release upload "$tag" -R "$repo" --clobber Packages.gz Packages Release "${up[@]}"

# Packages nobody lists any more go after two days: a computer may still be downloading one.
gh api "repos/$repo/releases/tags/$tag" --jq '.assets[] | select(.name | endswith(".deb")) | select((.created_at | fromdate) < (now - 172800)) | .name' |
    while read -r f; do grep -qx "Filename: $f" Packages || gh release delete-asset "$tag" "$f" -R "$repo" --yes; done
