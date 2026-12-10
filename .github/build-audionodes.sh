#!/usr/bin/bash
# Builds MC-OS's Audio Nodes (sound only) from the latest release of
# github.com/Kinggregv2/AppToMic into mcos-repo/. Runs on the Ubuntu runner (needs dotnet and rpmbuild).
set -euo pipefail
tag=$(curl -fsSL -H "Authorization: Bearer ${GH_TOKEN:-}" https://api.github.com/repos/Kinggregv2/AppToMic/releases/latest |
      python3 -c 'import json, sys; print(json.load(sys.stdin)["tag_name"])')
echo "Audio Nodes $tag"
work=$(mktemp -d)
git clone -q --depth 1 --branch "$tag" https://github.com/Kinggregv2/AppToMic.git "$work/src"
python3 packages/audionodes/sound-only.py "$work/src"
ARCHES=x64 bash "$work/src/linux/package.sh" "${tag#v}"
mkdir -p mcos-repo
cp "$work"/src/linux/dist/audionodes-*.x86_64.rpm mcos-repo/
ls -l mcos-repo
