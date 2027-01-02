#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""MC-OS Boxes' service (root, on the main system): makes, starts and looks after the boxes.

A box is a virtual machine (QEMU/KVM) with its own disk on top of a shared, read-only Debian
image, and a second disk for the user's files, so "Reset" can throw the system away and keep
the files. The special box "internet" owns the network card and gives the others internet;
the main system itself has none (see lockdown.py).

The desktop talks to it over /run/mcos-boxes/service.sock, one JSON request per connection.
It talks to the boxes over vsock, which only exists between a box and the main system.
"""
import grp
import json
import os
import pwd
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

import lockdown
import selfupdate
import usb
import vpnfile
import wire
from common import (
    AGENT_PORT, APP_ID, COLOURS, ID, INTERNET, KINDS, MAIN_PROXY_PORT, NO_NET, PACKAGE, PICTURE_FILE, PICTURE_SIDE,
    PROXY_PORT, SCREENS, SHARE, SOCKET, clean,
)

DATA = "/var/lib/mcos-boxes"
BOXES = f"{DATA}/boxes"
RUN = "/run/mcos-boxes"
USER = "mcos-box"
APT_PORT = 3142        # the main system's apt
BOX_APT_PORT = 5002    # apt of boxes without internet
HOST_CID, ANY_CID = 2, 0xFFFFFFFF
FILE_LIMIT = 64 << 30
AGENT = 5       # goes up with the programs inside the boxes (guest/)
OLDEST = {INTERNET: 5}  # boxes older than this are made again from the newest image; the others may be older:
OLDEST_BOX = 3          # what the user installed from .deb files is lost when a box is made again
BRIDGE = "br-mcos"
TOR_LIMIT = 25
UPDATE_EVERY = 20 * 3600
UPDATES = f"{RUN}/updates"  # how many the main system has waiting; root/usr/bin/mcos-update reads it
GUESS_ZONE = "/var/lib/mcos/guess-timezone"

lock = threading.RLock()
telling = threading.Lock()
starting = {}      # id: Lock, so two clicks don't start a box twice
plugging = threading.Lock()
installing = set()  # ids of boxes without internet that may reach Debian's servers right now


class Problem(Exception):
    """Something the user should read."""


def run(*cmd, check=True, **kw):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kw)
    if check and r.returncode:
        print("failed:", *cmd, file=sys.stderr)
        raise RuntimeError(f"{cmd[0]}: {r.stdout.strip()[-300:] or 'failed'}")
    return r


# --- the boxes on disk
def folder(box):
    return f"{BOXES}/{box}"


def load(box):
    if not ID.fullmatch(str(box)):
        raise Problem("That box doesn't exist.")
    try:
        with open(f"{folder(box)}/box.json") as f:
            return json.load(f)
    except FileNotFoundError:
        raise Problem("That box doesn't exist any more.") from None


def save(conf):
    path = f"{folder(conf['id'])}/box.json"
    with open(path + ".new", "w") as f:
        json.dump(conf, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".new", path)


def all_boxes():
    out = []
    for box in sorted(os.listdir(BOXES)) if os.path.isdir(BOXES) else []:
        try:
            out.append(load(box))
        except (Problem, ValueError):
            continue
    return out


def base_image():
    images = sorted((f for f in os.listdir(SHARE) if re.fullmatch(r"base-[0-9.]+\.qcow2", f)),
                    key=lambda f: [int(n) for n in re.findall(r"\d+", f)])
    if not images:
        raise Problem("The Debian image the boxes are made from is missing. Install mcos-boxes-image.")
    # boxes keep working from their own copy when a newer image is installed
    kept = f"{DATA}/images/{images[-1]}"
    if not os.path.exists(kept):
        os.makedirs(os.path.dirname(kept), exist_ok=True)
        shutil.copyfile(f"{SHARE}/{images[-1]}", kept + ".new")
        os.chmod(kept + ".new", 0o644)
        os.replace(kept + ".new", kept)
    return kept


def tidy_images():
    used = {c.get("image") for c in all_boxes()}
    for f in os.listdir(f"{DATA}/images"):
        if f"{DATA}/images/{f}" not in used:
            os.unlink(f"{DATA}/images/{f}")


def new_disk(path, *args):
    run("qemu-img", "create", "-q", "-f", "qcow2", *args)
    shutil.chown(path, USER, USER)
    os.chmod(path, 0o600)


# --- bridges: networks the user makes, boxes pick one. Two are always there, "normal" and "tor".
def all_bridges():
    try:
        with open(f"{DATA}/bridges.json") as f:
            return json.load(f)
    except FileNotFoundError:
        return [{"id": "normal", "name": "Internet", "kind": "normal", "number": 1},
                {"id": "tor", "name": "Tor", "kind": "tor", "number": 2}]


def save_bridges(bridges):
    path = f"{DATA}/bridges.json"
    with open(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:  # VPN keys are in it
        json.dump(bridges, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".new", path)


def find_bridge(which):
    for b in all_bridges():
        if b["id"] == which:
            return b
    raise Problem("That internet bridge doesn't exist any more. Pick another one in the box's settings.")


def bridge_name(name, bridges, besides=None):
    name = clean(name, 30)
    if not name:
        raise Problem("Give the bridge a name first.")
    if name.lower() == NO_NET or any(b["name"].lower() == name.lower() for b in bridges if b["id"] != besides):
        raise Problem(f"There already is a bridge called {name}.")
    return name


def vpn_settings(text, key, besides=None):
    try:
        vpn = vpnfile.parse(text, key)
    except vpnfile.BadFile as e:
        raise Problem(str(e)) from None
    for b in all_bridges():  # the server would keep switching between the two
        if b["kind"] == "vpn" and b["id"] != besides and (b["vpn"]["key"], b["vpn"]["peer"]) == (vpn["key"], vpn["peer"]):
            raise Problem(f"{b['name']} already uses this file. Download one for another server.")
    return vpn


def change_vpn(which, text, key):
    with lock:
        if find_bridge(which)["kind"] != "vpn":
            raise Problem("Only a VPN bridge has a VPN file.")
        vpn, bridges = vpn_settings(text, key, which), all_bridges()
        for b in bridges:
            if b["id"] == which:
                b["vpn"] = vpn
        save_bridges(bridges)


def shown_bridges():
    """What the desktop may know: not the VPNs' keys."""
    return [{**b, "vpn": b["vpn"]["host"]} if "vpn" in b else b for b in all_bridges()]


def add_bridge(name, kind, vpn=None, key=None):
    if kind not in KINDS:
        raise Problem("A bridge goes to the internet directly, through Tor or through a VPN.")
    with lock:
        bridges = all_bridges()
        name = bridge_name(name, bridges)
        if kind == "tor" and sum(b["kind"] == "tor" for b in bridges) >= TOR_LIMIT:
            raise Problem(f"There can be {TOR_LIMIT} Tor bridges at most.")
        number = next((n for n in range(3, 251) if n not in {b["number"] for b in bridges}), None)
        if number is None:
            raise Problem("There can't be more bridges.")
        bridge = {"id": f"b{number}", "name": name, "kind": kind, "number": number}
        if kind == "vpn":
            bridge["vpn"] = vpn_settings(vpn, key)
        save_bridges(bridges + [bridge])
    return bridge["id"]


def rename_bridge(which, name):
    with lock:
        find_bridge(which)
        bridges = all_bridges()
        name = bridge_name(name, bridges, which)
        for b in bridges:
            if b["id"] == which:
                b["name"] = name
        save_bridges(bridges)


def remove_bridge(which):
    with lock:
        bridge = find_bridge(which)
        if bridge["number"] <= 2:
            raise Problem("This bridge is always there. You can rename it.")
        users = [c["label"] for c in all_boxes() if c["net"] == which and c["id"] != INTERNET]
        if users:
            raise Problem(f"{', '.join(users)} still uses this bridge. Pick another one in the box's settings first."
                          if len(users) == 1 else
                          f"{', '.join(users)} still use this bridge. Pick another one in their settings first.")
        save_bridges([b for b in all_bridges() if b["id"] != which])
    for c in all_boxes():  # running since before its settings were changed
        run("bridge", "vlan", "del", "dev", f"mbox{c['cid']}", "vid", str(bridge["number"]), check=False)


def bridges_for_internet():
    used = {c["net"] for c in all_boxes() if c["id"] != INTERNET}
    return [{"number": b["number"], "kind": b["kind"], "used": b["id"] in used, "vpn": b.get("vpn")}
            for b in all_bridges()]


def too_old(conf):
    return conf.get("agent", 1) < OLDEST.get(conf["id"], OLDEST_BOX)


def tell_internet():
    """The internet box makes a network for every bridge, also while boxes are running."""
    def tell():
        try:
            with telling:
                if running(INTERNET) and not too_old(load(INTERNET)):
                    call(load(INTERNET), {"do": "bridges", "bridges": bridges_for_internet()}, timeout=60)
        except (OSError, ValueError, EOFError, Problem) as e:
            print("bridges:", e, file=sys.stderr)  # it's told again when a box starts
    threading.Thread(target=tell, daemon=True).start()


def make_root(conf):
    conf["image"] = base_image()
    path = f"{folder(conf['id'])}/root.qcow2"
    if os.path.exists(path):
        os.unlink(path)
    conf["agent"] = AGENT
    new_disk(path, "-b", conf["image"], "-F", "qcow2", path)


def create(label, colour="blue", net="normal", throwaway=False, box=None):
    label = clean(label, 30)
    if not label:
        raise Problem("Give the box a name first.")
    if label.lower().startswith("the main system"):  # it would look like it in questions
        raise Problem("A box can't have that name.")
    if colour not in COLOURS:
        raise Problem("That colour doesn't exist.")
    if net != NO_NET:
        find_bridge(net)
    with lock:
        boxes = all_boxes()
        if any(b["label"].lower() == label.lower() for b in boxes):
            raise Problem(f"There already is a box called {label}.")
        taken = {b["id"] for b in boxes}
        if not box:
            start = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:18]
            if not re.match("[a-z]", start):
                start = "box-" + start if start else "box"
            box, n = start, 2
            while box in taken or box == INTERNET:
                box, n = f"{start}-{n}", n + 1
        cid = 10
        while cid in {b["cid"] for b in boxes}:
            cid += 1
        conf = {"id": box, "label": label, "colour": colour, "net": net, "cid": cid, "apps": [],
                "throwaway": bool(throwaway), "fullscreen": False}
        os.makedirs(folder(box), 0o750, exist_ok=True)
        shutil.chown(folder(box), USER, USER)
        try:
            make_root(conf)
            if not throwaway and box != INTERNET:
                path = f"{folder(box)}/home.qcow2"
                new_disk(path, path, "1T")
            save(conf)
        except Exception:
            shutil.rmtree(folder(box), ignore_errors=True)
            raise
    return conf


def remove(box):
    conf = load(box)
    if box == INTERNET:
        raise Problem("The internet box is needed by all the others. Reset it instead.")
    stop(box)
    shutil.rmtree(folder(box))
    tidy_images()
    return conf["id"]


# --- running them
def unit(box):
    return f"mcos-box-{box}.service"


def running(box):
    return run("systemctl", "is-active", "-q", unit(box), check=False).returncode == 0


def memory(conf):
    if conf.get("memory"):
        return conf["memory"]
    if conf["id"] == INTERNET:
        # with a real network card this memory is taken for good, so it's only as much as the Tors need
        return 1024 + 100 * sum(b["kind"] == "tor" for b in all_bridges())
    total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") >> 20
    return max(1536, min(8192, total // 2))  # memory a box isn't using goes back to the computer


def tap(name, bridge, number=None):
    """A box's network cable. Boxes on a numbered bridge only reach the internet box, never each other."""
    run("ip", "link", "del", name, check=False)
    run("ip", "tuntap", "add", "dev", name, "mode", "tap", "user", USER)
    lockdown.no_ipv6(name)
    run("ip", "link", "set", name, "master", bridge)
    if number:
        run("bridge", "link", "set", "dev", name, "isolated", "on")
        run("bridge", "vlan", "add", "dev", name, "vid", str(number), "pvid", "untagged")
    run("ip", "link", "set", name, "up")


def virtual_switch():
    """All bridges are VLANs on one switch: a box's port belongs to its bridge only, whatever it sends."""
    if not os.path.isdir(f"/sys/class/net/{BRIDGE}"):
        run("ip", "link", "add", BRIDGE, "type", "bridge", "stp_state", "0", "mcast_snooping", "0",
            "vlan_filtering", "1", "vlan_default_pvid", "0")
    lockdown.no_ipv6(BRIDGE)
    run("ip", "link", "set", BRIDGE, "up")


def network(conf):
    """QEMU's network options, and whether it needs the main system's own internet."""
    args, own = [], False

    def card(dev, name, mac):
        args.extend(["-netdev", f"tap,id={dev},ifname={name},script=no,downscript=no,vhost=off",
                     "-device", f"virtio-net-pci,netdev={dev},mac={mac},romfile="])

    if conf["id"] == INTERNET:
        tap("mbox-in", BRIDGE)
        run("bridge", "vlan", "add", "dev", "mbox-in", "vid", "1-250")
        card("in", "mbox-in", "52:54:00:4d:43:01")
        if lockdown.enabled():
            cards, wired = lockdown.take_cards(USER)
            for address in cards:
                args += ["-device", f"vfio-pci,host={address}"]
            for n, name in enumerate(wired):
                tap(f"mbox-w{n}", lockdown.bridge_for(name))
                card(f"w{n}", f"mbox-w{n}", f"52:54:00:4d:57:{n:02x}")
        else:  # on a normal Debian: through the main system's internet, without touching it
            args += ["-netdev", "user,id=wan", "-device", "virtio-net-pci,netdev=wan,mac=52:54:00:4d:57:ff,romfile="]
            own = True
    elif conf["net"] != NO_NET:
        name = f"mbox{conf['cid']}"
        tap(name, BRIDGE, find_bridge(conf["net"])["number"])
        card("net", name, f"52:54:00:4d:{conf['cid'] >> 8:02x}:{conf['cid'] & 255:02x}")
    return args, own


def qemu(conf):
    box, where = conf["id"], folder(conf["id"])
    kvm = os.path.exists("/dev/kvm")
    if not kvm and not os.environ.get("MCOS_BOXES_SLOW"):
        raise Problem("This computer's virtual machine support is turned off. Turn on \"Virtualization\" "
                      "(VT-x or AMD-V, sometimes SVM) in the BIOS settings.")
    net, own_internet = network(conf)
    cpus = 2 if box == INTERNET else max(2, os.cpu_count() or 2)
    cmd = ["qemu-system-x86_64", "-name", box, "-nodefaults", "-no-user-config", "-display", "none", "-vga", "none",
           "-machine", "q35,accel=" + ("kvm" if kvm else "tcg"), "-cpu", "host" if kvm else "max",
           "-smp", str(min(cpus, 16)), "-m", str(memory(conf)),
           "-device", "virtio-rng-pci", "-device", "virtio-balloon-pci,free-page-reporting=on",
           "-drive", f"file={where}/root.qcow2,if=virtio,format=qcow2,discard=unmap,detect-zeroes=unmap",
           "-device", f"vhost-vsock-pci,guest-cid={conf['cid']}",
           "-device", "qemu-xhci,id=usb",  # for usb.py
           "-chardev", f"socket,id=qmp,path={where}/qmp,server=on,wait=off", "-mon", "chardev=qmp,mode=control",
           "-chardev", f"file,id=log,path={where}/console.log", "-serial", "chardev:log",
           "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny"]
    if os.path.exists(f"{where}/home.qcow2"):
        cmd += ["-drive", f"file={where}/home.qcow2,if=virtio,format=qcow2,discard=unmap,detect-zeroes=unmap"]
    screen = None if box == INTERNET else f"{SCREENS}/{box}"
    if screen:  # what the box's windows show. A new file, so nothing of an older box is left in it
        if os.path.lexists(screen):
            os.unlink(screen)
        fd = os.open(screen, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        os.ftruncate(fd, wire.SHARED_SIZE)
        os.fchown(fd, pwd.getpwnam(USER).pw_uid, grp.getgrnam("mcos-boxes").gr_gid)
        os.fchmod(fd, 0o660)
        os.close(fd)
        cmd += ["-object", f"memory-backend-file,id=screen,share=on,mem-path={screen},size={wire.SHARED_SIZE}",
                "-device", "ivshmem-plain,memdev=screen"]
    families = "AF_UNIX AF_VSOCK AF_NETLINK" + (" AF_INET AF_INET6" if own_internet else "")
    props = {"User": USER, "Group": USER, "SupplementaryGroups": "kvm", "NoNewPrivileges": "yes",
             "ProtectSystem": "strict", "ProtectHome": "yes", "PrivateTmp": "yes", "ReadWritePaths": f"{where} {screen or ''}".strip(),
             "TemporaryFileSystem": f"{BOXES}:ro", "BindPaths": where,  # other boxes' disks aren't there
             "InaccessiblePaths": "-/run/user -/run/dbus", "RestrictAddressFamilies": families,
             "ProtectKernelTunables": "yes", "ProtectKernelModules": "yes", "ProtectControlGroups": "yes",
             "RestrictNamespaces": "yes", "LockPersonality": "yes", "CapabilityBoundingSet": "",
             "LimitMEMLOCK": "infinity", "UMask": "0077", "Description": f"Box {box}"}
    out = ["systemd-run", "--quiet", "--collect", "--service-type=exec", f"--unit={unit(box)}"]
    for k, v in props.items():
        out += ["-p", f"{k}={v}"]
    if screen:  # (seen from the box's process, the file is a mount and can't go away)
        out += ["-p", f"ExecStopPost=+/usr/bin/nsenter -t 1 -m /bin/rm -f {screen}"]
    return out + ["--"] + cmd + net


def start(box, progress=None):
    load(box)
    with lock:
        guard = starting.setdefault(box, threading.Lock())
    conf = start_only(box, guard, progress)
    if conf.get("again"):
        with lock:
            conf = load(box)
            conf["again"] = False
            save(conf)
        try:
            with_packages(box, {"do": "install", "packages": conf["apps"]}, progress)
        except (Problem, OSError, ValueError, EOFError):
            with lock:
                conf = load(box)
                conf["again"] = True
                save(conf)
            raise
    return conf


def start_only(box, guard, progress):
    with guard:
        conf = load(box)
        if too_old(conf) and (box == INTERNET or not running(box)):
            # made by an older MC-OS Boxes: it gets the new Debian, and its programs again
            stop(box)
            conf["again"] = bool(conf["apps"])
            make_root(conf)
            save(conf)
            tidy_images()
        if box != INTERNET and conf["net"] != NO_NET:
            find_bridge(conf["net"])
        if not running(box):
            if box != INTERNET and conf["net"] != NO_NET:
                start(INTERNET)
            if progress:
                progress({"text": f"Starting {conf['label']}…"})
            run("systemctl", "reset-failed", unit(box), check=False)
            run(*qemu(conf))
            plugged.set()
        deadline = time.monotonic() + (240 if os.path.exists("/dev/kvm") else 900)
        while True:
            try:
                call(conf, {"do": "setup", "id": box, "name": conf["label"], "zone": zone(),
                            "internet": box == INTERNET, "net": conf["net"],
                            "bridges": bridges_for_internet() if box == INTERNET else []}, timeout=60)
                return conf
            except (OSError, ValueError, EOFError) as e:
                if not running(box):
                    raise Problem(f"{conf['label']} stopped while starting.") from e
                if time.monotonic() > deadline:
                    raise Problem(f"{conf['label']} is running, but doesn't answer. Restart it, and if that "
                                  "doesn't help, reset it (its files are kept).") from e
                time.sleep(0.3)


# --- USB devices
plugged = threading.Event()


def usb_devices():
    """What's plugged in, and which box has it (also while that box is off)."""
    owners = {u["id"]: c["id"] for c in all_boxes() for u in c.get("usb", [])}
    return [{"id": d["id"], "name": d["name"], "kind": d["kind"], "box": owners.get(d["id"])} for d in usb.devices()]


def usb_match():
    """Gives the running boxes their devices. Returns what didn't work: {device: why}."""
    failed = {}
    with plugging:
        there = usb.devices()
        for conf in all_boxes():
            mine = {u["id"] for u in conf.get("usb", [])}
            path = f"{folder(conf['id'])}/qmp"
            if not os.path.exists(path) or not (mine or conf["id"] in usb_match.had) or not running(conf["id"]):
                continue
            wanted = [d for d in there if d["id"] in mine and not usb.in_use(d)]
            try:
                failed.update(usb.match(path, wanted))
                (usb_match.had.add if wanted else usb_match.had.discard)(conf["id"])
            except (OSError, RuntimeError, ValueError) as e:
                failed.update({d["id"]: str(e) for d in wanted})
    return failed


usb_match.had = set()  # boxes that have a device now


def usb_give(which, box):
    device = next((d for d in usb.devices() if d["id"] == which), None)
    if box is not None:
        conf = load(box)
        if device is None:
            raise Problem("That device isn't plugged in any more.")
        if usb.in_use(device):
            raise Problem(f"The main system is using {device['name']}. Eject it there first, in the file manager.")
    with lock:
        for c in all_boxes():
            kept = [u for u in c.get("usb", []) if u["id"] != which]
            if c["id"] == box:
                kept.append({"id": which, "name": device["name"]})
            if kept != c.get("usb", []):
                c["usb"] = kept
                save(c)
                usb_match.had.add(c["id"])
    why = usb_match().get(which)
    if why:
        print("usb:", why, file=sys.stderr)
        raise Problem(f"{conf['label']} can't use {device['name']}. Unplug it, plug it in again and turn the box off and on.")


def usb_watch():
    """A device that belongs to a box goes to it whenever it's plugged in, or the box is started."""
    before = None
    while True:
        plugged.wait(2)
        try:
            now = sorted(os.listdir(usb.DEVICES)) if os.path.isdir(usb.DEVICES) else []
            if now != before or plugged.is_set() or usb_watch.again:
                plugged.clear()
                before = now
                failed = usb_match()
                for which, why in failed.items():
                    print(f"usb {which}: {why}", file=sys.stderr)
                usb_watch.again = (usb_watch.again or 5) - 1 if failed else 0  # just plugged in, it may not be ready
        except Exception as e:  # noqa: BLE001
            print("usb:", e, file=sys.stderr)


usb_watch.again = 0


# --- updates nobody has to start
def dial(host):
    if not lockdown.enabled():
        return socket.create_connection((host, 443), 60)
    s = connect(start(INTERNET), MAIN_PROXY_PORT)
    s.settimeout(60)
    return selfupdate.through(s, host)


def keep_updated():
    """Everything in the running boxes, and MC-OS Boxes itself, once a day."""
    time.sleep(300)
    while True:
        for conf in all_boxes():
            if conf.get("throwaway") or time.time() - conf.get("updated", 0) < UPDATE_EVERY or not running(conf["id"]):
                continue
            try:
                with_packages(conf["id"], {"do": "update", "quiet": True}, None)
                with lock:
                    conf = load(conf["id"])
                    conf["updated"] = int(time.time())
                    save(conf)
            except (Problem, OSError, ValueError, EOFError, RuntimeError) as e:
                print(f"updating {conf['id']}:", e, file=sys.stderr)  # again in an hour
        stamp = f"{DATA}/looked-for-updates"
        try:
            if not os.path.exists(stamp) or time.time() - os.path.getmtime(stamp) > UPDATE_EVERY:
                files = selfupdate.check(dial, f"{DATA}/update")
                with open(stamp, "w"):
                    pass
                if files:
                    selfupdate.install(files)
        except (Problem, OSError, ValueError, KeyError, EOFError, RuntimeError, subprocess.SubprocessError) as e:
            print("updating MC-OS Boxes:", e, file=sys.stderr)
        time.sleep(3600)


def wait_for_net(conf, progress):
    """Tor and VPNs need a while to connect; without this a browser's first page would be an error.
    Returns what the user should know when it doesn't work."""
    bridge = None if conf["net"] == NO_NET else find_bridge(conf["net"])
    if not bridge or bridge["kind"] == "normal":
        return None
    internet, tor = start(INTERNET), bridge["kind"] == "tor"
    for n in range(90 if tor else 25):
        try:
            if call(internet, {"do": "tor-ready" if tor else "vpn-ready", "number": bridge["number"]}, timeout=30):
                return None
        except (OSError, ValueError, EOFError):
            pass
        if n == 0 and progress:
            progress({"text": f"{bridge['name']} is connecting{' to Tor' if tor else ''}…"})
        time.sleep(1)
    if tor:
        return None
    return (f"{conf['label']} has no internet now: the VPN of {bridge['name']} doesn't answer. If other bridges work, "
            "its file may have expired. Download a new one from the VPN's website and put it in with Bridges > VPN file.")


def stop(box):
    conf = load(box)
    if running(box):
        try:
            call(conf, {"do": "off"}, timeout=5)
        except (OSError, ValueError, EOFError):
            pass
        for _ in range(100):
            if not running(box):
                break
            time.sleep(0.2)
        else:
            run("systemctl", "stop", unit(box), check=False)
    if conf.get("throwaway"):
        shutil.rmtree(folder(box), ignore_errors=True)


def zone():
    try:
        return os.path.realpath("/etc/localtime").split("/zoneinfo/", 1)[1]
    except IndexError:
        return "UTC"


# --- talking to a box
def connect(conf, port, timeout=10):
    s = socket.socket(socket.AF_VSOCK)
    s.settimeout(timeout)
    try:
        s.connect((conf["cid"], port))
    except OSError:
        s.close()
        raise
    return s


def call(conf, request, progress=None, timeout=None, body=None, picture=None):
    """One request to a box's agent. What comes back is only ever treated as data."""
    with connect(conf, AGENT_PORT) as s:
        s.settimeout(timeout)
        s.sendall(json.dumps(request).encode() + b"\n")
        if body:
            for part in body:
                s.sendall(part)
        lines = s.makefile("rb")
        while True:
            line = lines.readline(32 << 20)
            if not line:
                raise EOFError("no answer")
            answer = json.loads(line)
            if not isinstance(answer, dict):
                raise ValueError("bad answer")
            if "progress" in answer:
                p = answer["progress"]
                if progress and isinstance(p, dict):
                    percent = p.get("percent")
                    progress({"text": clean(p.get("text"), 120),
                              "percent": max(0, min(100, percent)) if isinstance(percent, (int, float)) else None})
                continue
            if "picture" in answer and picture:
                picture(answer["picture"], lines)
                continue
            if "error" in answer:
                raise Problem(f"{conf['label']}: {clean(answer['error'], 400)}")
            return answer.get("ok")


def with_packages(box, request, progress):
    conf = start(box, progress)
    if conf["net"] == NO_NET and box != INTERNET:
        # only while installing, only to Debian's servers, through the internet box
        start(INTERNET)
        with lock:
            installing.add(box)
    else:
        why = wait_for_net(conf, progress)
        if why:
            raise Problem(why)
    try:
        return call(conf, request, progress)
    finally:
        with lock:
            installing.discard(box)


def packages(names):
    names = [str(n) for n in names or []]
    if not names or not all(PACKAGE.fullmatch(n) for n in names):
        raise Problem("Those aren't names of Debian programs.")
    return names


def body(conn, size, limit):
    if not 0 <= size <= limit:
        raise Problem("That file is too big.")

    def parts(left=size):
        while left:
            data = conn.read(min(left, 1 << 20))
            if not data:
                raise Problem("The file stopped halfway.")
            left -= len(data)
            yield data
    return parts()


def clean_picture(conn, size, progress, out):
    """Opens a picture in a box that's made for it and deleted right after. Only its pixels come back,
    so whatever is hidden in the file never reaches the main system."""
    data = body(conn, size, PICTURE_FILE)
    progress({"text": "Making a clean copy of the picture…"})
    conf = create(f"Picture {os.urandom(4).hex()}", "grey", NO_NET, True)
    try:
        with lock:
            conf.update(hidden=True, memory=2048)
            save(conf)

        def picture(shape, lines):
            w, h = shape
            if not (type(w) is type(h) is int and 1 <= w <= PICTURE_SIDE and 1 <= h <= PICTURE_SIDE):
                raise Problem("That picture is too big.")
            out(json.dumps({"picture": [w, h]}).encode() + b"\n")
            left = w * h * 4
            while left:
                pixels = lines.read(min(left, 1 << 20))
                if not pixels:
                    raise EOFError("half a picture")
                out(pixels)
                left -= len(pixels)
        call(start(conf["id"]), {"do": "picture", "size": size}, timeout=120, body=data, picture=picture)
    except Problem as e:
        raise Problem(str(e).removeprefix(f"{conf['label']}: ")) from None
    finally:
        run("systemctl", "kill", "-sKILL", unit(conf["id"]), check=False)
        threading.Thread(target=stop, args=(conf["id"],), daemon=True).start()


def handle(req, progress, conn, out):
    do, box = req.get("do"), req.get("box")
    if do == "list":
        return {"boxes": [{**c, "running": running(c["id"])} for c in all_boxes() if not c.get("hidden")],
                "bridges": shown_bridges(),
                "newest": AGENT, "locked": lockdown.enabled(), "problem": lockdown.problem()}
    if do == "create":
        conf = create(req.get("label"), req.get("colour", "blue"), req.get("net", "normal"), req.get("throwaway"))
        tell_internet()
        return conf
    if do == "remove":
        remove(box)
        return tell_internet()
    if do == "bridge-status":  # which VPNs answer
        internet = load(INTERNET)
        if not running(INTERNET) or too_old(internet):
            return {}
        return {str(int(k)): bool(v) for k, v in call(internet, {"do": "vpn-status"}, timeout=20).items()}
    if do == "picture":
        return clean_picture(conn, int(req["size"]), progress, out)
    if do in ("bridge-add", "bridge-rename", "bridge-remove", "bridge-vpn"):
        if do == "bridge-add":
            answer = add_bridge(req.get("name"), req.get("kind"), req.get("vpn"), req.get("key"))
        elif do == "bridge-vpn":
            answer = change_vpn(req.get("bridge"), req.get("vpn"), req.get("key"))
        elif do == "bridge-rename":
            answer = rename_bridge(req.get("bridge"), req.get("name"))
        else:
            answer = remove_bridge(req.get("bridge"))
        tell_internet()
        return answer
    if do == "usb":
        return usb_devices()
    if do == "usb-give":
        return usb_give(str(req.get("device")), box)
    if do == "start":
        return start(box, progress)["id"]
    if do == "stop":
        return stop(box)
    if do == "set":
        with lock:
            conf = load(box)
            for key, ok in (("colour", COLOURS.__contains__), ("net", lambda v: v == NO_NET or find_bridge(v)),
                            ("fullscreen", lambda v: isinstance(v, bool)),
                            ("memory", lambda v: isinstance(v, int) and 512 <= v <= 262144)):
                if key in req:
                    if not ok(req[key]):
                        raise Problem("That setting isn't possible.")
                    conf[key] = req[key]
            save(conf)
        tell_internet()
        return conf
    if do == "apps":
        return call(start(box, progress), {"do": "apps"}, timeout=120)
    if do == "launch":
        app = str(req.get("app"))
        if not APP_ID.fullmatch(app):
            raise Problem("That program doesn't exist.")
        conf = start(box, progress)
        why = wait_for_net(conf, progress)
        call(conf, {"do": "launch", "app": app}, timeout=60)
        if why:
            raise Problem(why)
        return None
    if do in ("install", "uninstall"):
        names = packages(req.get("packages"))
        out = with_packages(box, {"do": do, "packages": names}, progress)
        with lock:
            conf = load(box)
            conf["apps"] = sorted(set(conf["apps"]) - set(names) | (set(names) if do == "install" else set()))
            save(conf)
        return out
    if do == "programs":  # Debian's list of programs, for the search
        if progress:
            progress({"text": "Downloading Debian's list of programs…"})
        run("apt-get", "-q", "-oDPkg::Lock::Timeout=120", "update")
        return None
    if do == "update":
        return with_packages(box, {"do": "update"}, progress)
    if do == "reset":
        conf = load(box)
        if conf.get("throwaway"):
            raise Problem("Close this box instead: everything in it is deleted then.")
        stop(box)
        make_root(conf)
        save(conf)
        tidy_images()
        if conf["apps"]:
            with_packages(box, {"do": "install", "packages": conf["apps"]}, progress)
        return None
    if do == "put":
        size, name = int(req["size"]), os.path.basename(clean(req["name"], 200)) or "file"
        data = body(conn, size, FILE_LIMIT)
        conf = start(box, progress)
        return call(conf, {"do": "put", "name": name, "size": size, "from": clean(req.get("from"), 40)}, body=data)
    if do in ("wifi", "wifi-join", "net-status"):
        ask_box = {"do": do}
        if do == "wifi-join":
            ask_box.update(name=str(req["name"]), password=str(req.get("password") or ""))
        return call(start(INTERNET, progress), ask_box, timeout=90)
    if do == "lockdown":
        if req.get("on"):
            lockdown.turn_on()
        else:
            lockdown.turn_off()
        return None
    raise Problem("The boxes service doesn't know how to do that.")


def serve_desktop(conn):
    with conn:
        f = conn.makefile("rb")

        def send(answer):
            conn.sendall(json.dumps(answer).encode() + b"\n")

        def progress(p):
            try:
                send({"progress": p})
            except OSError:
                pass  # the window was closed: carry on
        try:
            req = json.loads(f.readline(1 << 20))
            answer = {"ok": handle(req, progress, f, conn.sendall)}
        except Problem as e:
            answer = {"error": str(e)}
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            answer = {"error": f"Something went wrong: {str(e)[-300:]}"}
        try:
            send(answer)
        except OSError:
            pass


# --- apt without internet: main system -> internet box -> Debian's servers
def splice(a, b):
    def one(src, dst):
        try:
            while data := src.recv(65536):
                dst.sendall(data)
        except OSError:
            pass
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass
    t = threading.Thread(target=one, args=(a, b), daemon=True)
    t.start()
    one(b, a)
    t.join()
    a.close()
    b.close()


def to_proxy(conn, port=PROXY_PORT):
    try:
        out = connect(start(INTERNET), port)
        out.settimeout(None)
    except (Problem, OSError, RuntimeError):
        conn.close()
        return
    splice(conn, out)


def listen(sock, target):
    sock.listen(64)

    def loop():
        while True:
            conn, peer = sock.accept()
            threading.Thread(target=target, args=(conn, peer), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()


def box_apt(conn, peer):
    with lock:
        ok = peer[0] in {c["cid"] for c in all_boxes() if c["id"] in installing}
    if ok:
        to_proxy(conn)
    else:
        conn.close()


def main_updates():
    """Without internet of its own, the main system gets its updates from here: MC-OS's own programs right away,
    Debian's are counted for MC-OS Update, which installs them."""
    files = selfupdate.check(dial, f"{DATA}/update-main", selfupdate.MAIN)
    if files:
        selfupdate.install(files, "mcos-main-update")
    apt = ["apt-get", "-q", "-oDPkg::Lock::Timeout=300"]
    run(*apt, "-oAPT::Update::Error-Mode=any", "update")
    waiting = run("apt-get", "-s", "-q", "dist-upgrade").stdout
    with open(UPDATES + ".new", "w") as f:
        f.write(f"{len(re.findall(r'^Inst ', waiting, re.M))}\n")
    os.replace(UPDATES + ".new", UPDATES)


def keep_main_updated():
    time.sleep(60)
    while lockdown.enabled():
        try:
            main_updates()
            time.sleep(6 * 3600)
        except Exception as e:  # noqa: BLE001 - no internet yet, or another installer is busy
            print("main system's updates:", e, file=sys.stderr)
            time.sleep(300)


def keep_time_zone():
    """MC OS Setup leaves a note when it couldn't ask the internet where the computer is."""
    while lockdown.enabled() and os.path.exists(GUESS_ZONE):
        try:
            if not zone().startswith(("UTC", "Etc/")):  # someone picked one already
                return os.unlink(GUESS_ZONE)
            found = call(load(INTERNET), {"do": "timezone"}, timeout=30) if running(INTERNET) else None
            if isinstance(found, str) and re.fullmatch(r"[A-Za-z_]+(/[A-Za-z0-9_+-]+){1,2}", found) and \
                    os.path.isfile("/usr/share/zoneinfo/" + found):
                run("timedatectl", "set-timezone", found)
                return os.unlink(GUESS_ZONE)
        except Exception as e:  # noqa: BLE001
            print("time zone:", e, file=sys.stderr)
        time.sleep(30)
    return None


def keep_clock():
    """The main system can't ask the internet for the time, so the internet box does. It isn't
    trusted: it can only correct the clock by up to an hour."""
    while True:
        time.sleep(60)
        try:
            if lockdown.enabled() and running(INTERNET):
                now = call(load(INTERNET), {"do": "time"}, timeout=20)
                if isinstance(now, (int, float)) and 2 < abs(now - time.time()) < 3600:
                    time.clock_settime(time.CLOCK_REALTIME, now)
                time.sleep(6 * 3600)
        except Exception as e:  # noqa: BLE001
            print("clock:", e, file=sys.stderr)


def main():
    os.makedirs(BOXES, exist_ok=True)
    os.makedirs(f"{DATA}/images", exist_ok=True)
    os.makedirs(RUN, exist_ok=True)
    os.makedirs(SCREENS, 0o755, exist_ok=True)
    if not os.path.ismount(SCREENS):  # not in /dev/shm: a full one stops every box, and other programs too
        run("mount", "-t", "tmpfs", "-o", "size=75%,mode=755,nosuid,nodev,noexec", "mcos-boxes", SCREENS)
    pwd.getpwnam(USER)
    for module in ("vhost_vsock", "tun", "bridge"):
        run("modprobe", module, check=False)
    virtual_switch()
    # whoever may use sudo on this computer may use the boxes
    for who in grp.getgrnam("sudo").gr_mem:
        if who not in grp.getgrnam("mcos-boxes").gr_mem:
            run("adduser", "--quiet", who, "mcos-boxes", check=False)
    for conf in all_boxes():  # left over from a power cut
        if conf.get("throwaway") and not running(conf["id"]):
            shutil.rmtree(folder(conf["id"]), ignore_errors=True)
    if not os.path.exists(folder(INTERNET)):
        create("Internet", "grey", "normal", box=INTERNET)
    if lockdown.enabled():
        lockdown.firewall()
        threading.Thread(target=lambda: start(INTERNET), daemon=True).start()
    apt = socket.socket()
    apt.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    apt.bind(("127.0.0.1", APT_PORT))
    listen(apt, lambda conn, _: to_proxy(conn, MAIN_PROXY_PORT) if lockdown.enabled() else conn.close())
    boxes = socket.socket(socket.AF_VSOCK)
    boxes.bind((ANY_CID, BOX_APT_PORT))
    listen(boxes, box_apt)
    for job in (keep_clock, keep_time_zone, usb_watch, keep_updated, keep_main_updated):
        threading.Thread(target=job, daemon=True).start()

    if os.path.exists(SOCKET):
        os.unlink(SOCKET)
    server = socket.socket(socket.AF_UNIX)
    server.bind(SOCKET)
    os.chown(SOCKET, 0, grp.getgrnam("mcos-boxes").gr_gid)
    os.chmod(SOCKET, 0o660)
    listen(server, lambda conn, _: serve_desktop(conn))
    run("systemd-notify", "--ready", check=False)
    threading.Event().wait()


if __name__ == "__main__":
    main()
