#!/usr/bin/bash
# Puts a tested ISO where anyone can download it without signing in: this repository's "iso"
# release. MCOS Media Writer reads EDITION-ARCH.json from there:
#   https://github.com/Kinggregv2/MCOS/releases/download/iso/debian-x86_64.json
#   {"edition", "name", "version", "arch", "size", "sha256", "file",
#    "parts": [{"url", "size", "sha256"}, ...]}
# GitHub takes files up to 2 GiB, so a bigger ISO is cut in parts: the ISO is the parts one after
# the other. "size" and "sha256" are the whole ISO's.
# Usage: publish-iso.sh EDITION ARCH ISO NAME      (EDITION: fedora, debian, secure)
set -euo pipefail
edition=$1 arch=$2 iso=$3 name=$4
repo=${GITHUB_REPOSITORY:-Kinggregv2/MCOS}
base=https://github.com/$repo/releases/download/iso
version=$(date -u +%Y%m%d.%H%M)
file=mc-os-$edition-$version-$arch.iso
work=$(mktemp -d -p "$(dirname "$(realpath "$iso")")")
size=$(stat -c %s "$iso") sum=$(sha256sum "$iso" | cut -d' ' -f1)
if (( size < 2000 * 1024 * 1024 )); then
    ln "$(realpath "$iso")" "$work/$file"
else
    split -b 1900M --numeric-suffixes=1 -a 1 "$iso" "$work/$file.part"
fi
parts='[]'
for p in "$work/$file"*; do
    parts=$(jq -c --arg url "$base/$(basename "$p")" --argjson size "$(stat -c %s "$p")" \
        --arg sha256 "$(sha256sum "$p" | cut -d' ' -f1)" '. + [{$url, $size, $sha256}]' <<<"$parts")
done
jq -n --arg edition "$edition" --arg name "$name" --arg version "$version" --arg arch "$arch" --arg file "$file" \
    --argjson size "$size" --arg sha256 "$sum" --argjson parts "$parts" \
    '{$edition, $name, $version, $arch, $size, $sha256, $file, $parts}' >"$work/$edition-$arch.json"
cat "$work/$edition-$arch.json"

gh release view iso -R "$repo" >/dev/null 2>&1 ||
    gh release create iso -R "$repo" --latest=false --title "MC OS downloads" \
        --notes "The newest MC OS ISOs. The easiest way: MCOS Media Writer downloads one and writes it to a USB stick. A file in parts is one ISO: put the parts together in order (cat mc-os-….iso.part* > mc-os.iso)." ||
    gh release view iso -R "$repo" >/dev/null  # (the other edition's build made it at the same time)
# the files first, then the list that points to them, then away with the older ones (one stays,
# for downloads that are still going)
retry() { local i; for i in 1 2 3; do "$@" && return 0; sleep 20; done; return 1; }
for p in "$work/$file"*; do retry gh release upload iso "$p" -R "$repo" --clobber; done
retry gh release upload iso "$work/$edition-$arch.json" -R "$repo" --clobber
gh release view iso -R "$repo" --json assets -q '.assets[].name' >"$work/names"
grep -oE "^mc-os-$edition-[0-9.]+-$arch\.iso" "$work/names" | sort -u | head -n -2 | while read -r old; do
    grep -F "$old" "$work/names" | xargs -r -I{} gh release delete-asset iso {} -R "$repo" --yes
done
rm -rf "${work:?}"
