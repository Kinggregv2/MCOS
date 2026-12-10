#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
# MC-OS's Audio Nodes is sound only: take the video nodes out of a checkout of
# github.com/Kinggregv2/AppToMic before it is built. Usage: sound-only.py <checkout>
import pathlib
import sys

src = pathlib.Path(sys.argv[1])
nodes = src / "linux/Core/Nodes.cs"
text = nodes.read_text()

anchor = "        public static Node Create(string type)\n"
if text.count(anchor) != 1 or "static NodeTypes()" in text:
    sys.exit("sound-only.py: Nodes.cs changed, update packages/audionodes/sound-only.py")

text = text.replace(anchor, '''        // MC-OS build: sound only. Every node in the Video group goes, and the ones elsewhere
        // that need a picture. Layouts that still have them open without them.
        static readonly string[] McosVideoTypes = { "recorder", "motion", "brightness" };
        static NodeTypes()
        {
            All.RemoveAll(e => e.Category == "Video" || McosVideoTypes.Contains(e.Type));
            Categories = Categories.Where(c => c != "Video").ToArray();
        }

''' + anchor)
nodes.write_text(text)

# premade modules that only make sense with video
for module in (src / "modules").glob("*.atm"):
    if "video" in module.name.lower():
        module.unlink()
        print("removed module", module.name)
