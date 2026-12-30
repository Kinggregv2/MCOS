#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Makes protocol.py for the window filter (wlfilter.py): the messages of every Wayland
# interface a box may use, from Debian's own protocol files. What isn't here is refused.
import sys
import xml.etree.ElementTree as ET

FILES = ["wayland/wayland.xml"] + ["wayland-protocols/" + f for f in (
    "stable/xdg-shell/xdg-shell.xml", "stable/viewporter/viewporter.xml",
    "stable/presentation-time/presentation-time.xml",
    "unstable/xdg-decoration/xdg-decoration-unstable-v1.xml",
    "unstable/xdg-output/xdg-output-unstable-v1.xml",
    "staging/fractional-scale/fractional-scale-v1.xml",
    "staging/cursor-shape/cursor-shape-v1.xml",
    "staging/single-pixel-buffer/single-pixel-buffer-v1.xml")]
KINDS = {"int": "i", "uint": "u", "fixed": "f", "string": "s", "object": "o",
         "new_id": "n", "array": "a", "fd": "h"}

table = {}
for f in FILES:
    for iface in ET.parse(f"/usr/share/{f}").getroot().findall("interface"):
        def messages(tag):
            return [(m.get("name"), "".join(KINDS[a.get("type")] for a in m.findall("arg")),
                     next((a.get("interface") for a in m.findall("arg") if a.get("type") == "new_id"), None),
                     m.get("type") == "destructor") for m in iface.findall(tag)]
        table[iface.get("name")] = (int(iface.get("version")), messages("request"), messages("event"))

print("# Made by make-protocol.py: interface: (version, requests, events), each message is")
print("# (name, argument kinds, interface of the object it makes, whether it ends its object)")
print("INTERFACES = {")
for name, value in table.items():
    print(f"    {name!r}: {value!r},")
print("}")
