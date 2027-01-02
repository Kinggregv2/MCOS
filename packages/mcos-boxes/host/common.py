# SPDX-License-Identifier: GPL-3.0-or-later
"""What MC-OS Boxes' parts share: colours, names, and talking to the service."""
import json
import re
import socket

SOCKET = "/run/mcos-boxes/service.sock"
SHARE = "/usr/share/mcos-boxes"
LIB = "/usr/lib/mcos-boxes"
SCREENS = "/run/mcos-boxes-screens"  # the memory every box shares with the main system, for its windows

AGENT_PORT = 5000    # box: takes the service's requests
PROXY_PORT = 5001    # internet box: Debian's servers, for boxes without internet
MAIN_PROXY_PORT = 5003  # internet box: the main system's updates
WINDOWS_PORT = 6000  # main system: the boxes' windows
EVENTS_PORT = 6001   # main system: "a program was installed", "send this file"
SOUND_PORT = 6002    # main system: the boxes' sound
MICROPHONE_PORT = 6003  # main system: what a box may hear
CAMERA_PORT = 6004      # main system: what a box may see

INTERNET = "internet"
ID = re.compile(r"[a-z][a-z0-9-]{0,23}")
APP_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,120}")
PACKAGE = re.compile(r"[a-z0-9][a-z0-9.+-]{1,80}")

COLOURS = {  # name: (red, green, blue), white text is readable on all of them
    "red": (176, 32, 40), "orange": (178, 84, 8), "green": (38, 124, 52), "teal": (0, 118, 122),
    "blue": (32, 92, 178), "purple": (118, 58, 166), "pink": (176, 42, 118), "grey": (88, 92, 98),
}
KINDS = {"normal": "Internet", "tor": "Internet through Tor", "vpn": "Internet through a VPN"}
NO_NET = "none"  # a box without any bridge
PICTURE_SIDE = 8192  # the biggest picture that goes from a box to the main system
PICTURE_FILE = 200 << 20


def ask(request, progress=None):
    """Sends one request to the service and waits for its answer."""
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(SOCKET)
        s.sendall(json.dumps(request).encode() + b"\n")
        for line in s.makefile("r", encoding="utf-8"):
            answer = json.loads(line)
            if "progress" in answer:
                if progress:
                    progress(answer["progress"])
                continue
            if "error" in answer:
                raise RuntimeError(answer["error"])
            return answer.get("ok")
    raise RuntimeError("The boxes service stopped in the middle of this. Please try again.")


def clean(text, limit=80):
    """Text from a box, without line breaks or invisible characters."""
    return "".join(c if c.isprintable() else " " for c in str(text or ""))[:limit].strip()


def colour_scheme(name, rgb):
    """A KDE colour scheme for a box's title bars."""
    dim = tuple(int(c * 0.62 + 40) for c in rgb)

    def c(v):
        return ",".join(map(str, v))
    out = ["[General]", f"ColorScheme={name}", f"Name={name}", ""]
    for group, back in (("[Colors:Header]", rgb), ("[Colors:Header][Inactive]", dim),
                        ("[Colors:Window]", rgb), ("[Colors:Button]", rgb)):
        out += [group, f"BackgroundNormal={c(back)}", f"BackgroundAlternate={c(back)}",
                "ForegroundNormal=255,255,255", "ForegroundInactive=225,225,225",
                "DecorationFocus=255,255,255", "DecorationHover=255,255,255",
                "ForegroundNegative=255,190,190", ""]
    out += ["[WM]", f"activeBackground={c(rgb)}", "activeForeground=255,255,255", f"activeBlend={c(rgb)}",
            f"inactiveBackground={c(dim)}", "inactiveForeground=225,225,225", f"inactiveBlend={c(dim)}", ""]
    return "\n".join(out)
