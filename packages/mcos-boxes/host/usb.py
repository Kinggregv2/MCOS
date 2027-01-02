# SPDX-License-Identifier: GPL-3.0-or-later
"""USB devices: what's plugged in, and giving a device to a box.

The service opens the device and hands only that open file to the box's QEMU, so a box never gets
to any other device, also when it breaks out of its virtual machine."""
import glob
import json
import os
import re
import socket

from common import clean

DEVICES = "/sys/bus/usb/devices"
KINDS = {"01": "sound", "02": "modem", "03": "input", "06": "camera or phone", "07": "printer", "08": "drive",
         "0e": "camera", "e0": "wireless"}
NAMES = {"sound": "Sound device", "modem": "Serial device", "input": "Keyboard, mouse or other input", "camera or phone": "Camera or phone",
         "printer": "Printer", "drive": "USB drive", "camera": "Camera", "wireless": "Bluetooth or wireless adapter"}


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def devices():
    """What's plugged in. Names come from the devices, so they're only text."""
    out, seen = [], set()
    for path in sorted(glob.glob(f"{DEVICES}/[0-9]*-[0-9]*")):
        port = os.path.basename(path)
        if ":" in port or read(f"{path}/bDeviceClass") == "09":  # a part of a device; a hub
            continue
        vendor, product = read(f"{path}/idVendor"), read(f"{path}/idProduct")
        if not vendor or not read(f"{path}/busnum"):
            continue
        serial = re.sub(r"[^A-Za-z0-9._-]", "", read(f"{path}/serial"))[:60]
        which = f"{vendor}:{product}:{serial or 'port-' + port}"
        if which in seen:
            which += f"@{port}"
        seen.add(which)
        classes = [read(p) for p in sorted(glob.glob(f"{path}/{port}:*/bInterfaceClass"))]
        kind = next((KINDS[c] for c in classes if c in KINDS), "")
        maker, model = clean(read(f"{path}/manufacturer"), 40), clean(read(f"{path}/product"), 60)
        name = model if model and model.lower().startswith(maker.lower()) else f"{maker} {model}".strip()
        out.append({"id": which, "name": name or NAMES.get(kind, "USB device"), "kind": kind, "path": path,
                    "bus": int(read(f"{path}/busnum")), "number": int(read(f"{path}/devnum"))})
    return out


def in_use(device):
    """Whether the main system uses this drive: it has to be ejected first."""
    numbers = set()
    blocks = [f"{at}/block/{b}" for at, folders, _ in os.walk(device["path"]) if "block" in folders for b in os.listdir(f"{at}/block")]
    for block in blocks:
        for part in [block] + glob.glob(f"{block}/*/partition"):
            part = part.removesuffix("/partition")
            if os.path.isdir(f"{part}/holders") and os.listdir(f"{part}/holders"):
                return True  # an opened encrypted drive, for example the main system itself
            numbers.add(read(f"{part}/dev"))
    return any(line.split()[2] in numbers for line in read("/proc/1/mountinfo").splitlines())


class Qmp:
    """QEMU's control line."""
    def __init__(self, path):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(10)
        try:
            self.sock.connect(path)
            self.lines = self.sock.makefile("rb")
            self.lines.readline()
            self.do("qmp_capabilities")
        except BaseException:
            self.sock.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.lines.close()
        self.sock.close()

    def do(self, what, fds=(), **args):
        data = json.dumps({"execute": what, "arguments": args}).encode() + b"\n"
        if fds:
            socket.send_fds(self.sock, [data], fds)
        else:
            self.sock.sendall(data)
        while line := self.lines.readline(1 << 20):
            answer = json.loads(line)
            if "error" in answer:
                raise RuntimeError(answer["error"].get("desc", "QEMU refused"))
            if "return" in answer:
                return answer["return"]
        raise OSError("QEMU hung up")


def name(device):
    return f"given-{device['bus']}-{device['number']}"  # the number is never used again after unplugging


def match(path, wanted):
    """Makes a running box have exactly these devices. Returns what couldn't be given."""
    wanted, failed = {name(d): d for d in wanted}, {}
    with Qmp(path) as q:
        there = {p["name"] for p in q.do("qom-list", path="/machine/peripheral") if p["name"].startswith("given-")}
        for gone in there - wanted.keys():
            q.do("device_del", id=gone)
        for new in wanted.keys() - there:
            d = wanted[new]
            group = d["bus"] * 1000 + d["number"]
            try:
                fd = os.open(f"/dev/bus/usb/{d['bus']:03}/{d['number']:03}", os.O_RDWR | os.O_CLOEXEC)
                try:
                    q.do("add-fd", [fd], **{"fdset-id": group})
                finally:
                    os.close(fd)
                try:
                    q.do("device_add", driver="usb-host", id=new, bus="usb.0", hostdevice=f"/dev/fdset/{group}")
                finally:
                    q.do("remove-fd", **{"fdset-id": group})
            except (OSError, RuntimeError) as e:
                failed[d["id"]] = str(e)
    return failed
