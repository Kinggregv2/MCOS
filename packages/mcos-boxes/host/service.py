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
from common import (
    AGENT_PORT, APP_ID, COLOURS, ID, INTERNET, NETS, PACKAGE, PROXY_PORT, SHARE, SOCKET, clean,
)

DATA = "/var/lib/mcos-boxes"
BOXES = f"{DATA}/boxes"
RUN = "/run/mcos-boxes"
USER = "mcos-box"
APT_PORT = 3142        # the main system's apt
BOX_APT_PORT = 5002    # apt of boxes without internet
HOST_CID, ANY_CID = 2, 0xFFFFFFFF
FILE_LIMIT = 64 << 30

lock = threading.RLock()
starting = {}      # id: Lock, so two clicks don't start a box twice
installing = set()  # ids of boxes without internet that may reach Debian's servers right now


class Problem(Exception):
    """Something the user should read."""


def run(*cmd, check=True, **kw):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kw)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(cmd)}: {r.stdout.strip()[-800:]}")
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


def make_root(conf):
    conf["image"] = base_image()
    path = f"{folder(conf['id'])}/root.qcow2"
    if os.path.exists(path):
        os.unlink(path)
    new_disk(path, "-b", conf["image"], "-F", "qcow2", path)


def create(label, colour="blue", net="normal", throwaway=False, box=None):
    label = clean(label, 30)
    if not label:
        raise Problem("Give the box a name first.")
    if colour not in COLOURS or net not in NETS:
        raise Problem("That colour or internet choice doesn't exist.")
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
        return 768
    total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") >> 20
    return max(1536, min(8192, total // 2))  # memory a box isn't using goes back to the computer


def tap(name, bridge, isolated):
    run("ip", "link", "del", name, check=False)
    run("ip", "tuntap", "add", "dev", name, "mode", "tap", "user", USER)
    with open(f"/proc/sys/net/ipv6/conf/{name}/disable_ipv6", "w") as f:
        f.write("1")
    run("ip", "link", "set", name, "master", bridge, "up")
    if isolated:  # boxes can only talk to the internet box, never to each other
        run("bridge", "link", "set", "dev", name, "isolated", "on")


def bridges():
    for name in ("br-boxes", "br-tor"):
        if not os.path.isdir(f"/sys/class/net/{name}"):
            run("ip", "link", "add", name, "type", "bridge", "stp_state", "0", "mcast_snooping", "0")
        with open(f"/proc/sys/net/ipv6/conf/{name}/disable_ipv6", "w") as f:
            f.write("1")
        run("ip", "link", "set", name, "up")


def network(conf):
    """QEMU's network options, and whether it needs the main system's own internet."""
    args, own = [], False

    def card(dev, name, mac):
        args.extend(["-netdev", f"tap,id={dev},ifname={name},script=no,downscript=no,vhost=off",
                     "-device", f"virtio-net-pci,netdev={dev},mac={mac},romfile="])

    if conf["id"] == INTERNET:
        tap("mbox-in", "br-boxes", False)
        tap("mbox-tor", "br-tor", False)
        card("in", "mbox-in", "52:54:00:4d:43:01")
        card("tor", "mbox-tor", "52:54:00:4d:43:02")
        if lockdown.enabled():
            cards, wired = lockdown.take_cards(USER)
            for address in cards:
                args += ["-device", f"vfio-pci,host={address}"]
            for n, name in enumerate(wired):
                tap(f"mbox-w{n}", lockdown.bridge_for(name), False)
                card(f"w{n}", f"mbox-w{n}", f"52:54:00:4d:57:{n:02x}")
        else:  # on a normal Debian: through the main system's internet, without touching it
            args += ["-netdev", "user,id=wan", "-device", "virtio-net-pci,netdev=wan,mac=52:54:00:4d:57:ff,romfile="]
            own = True
    elif conf["net"] != "none":
        name = f"mbox{conf['cid']}"
        tap(name, "br-tor" if conf["net"] == "tor" else "br-boxes", True)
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
           "-chardev", f"file,id=log,path={where}/console.log", "-serial", "chardev:log",
           "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny"]
    if os.path.exists(f"{where}/home.qcow2"):
        cmd += ["-drive", f"file={where}/home.qcow2,if=virtio,format=qcow2,discard=unmap,detect-zeroes=unmap"]
    families = "AF_UNIX AF_VSOCK" + (" AF_INET AF_INET6 AF_NETLINK" if own_internet else "")
    props = {"User": USER, "Group": USER, "SupplementaryGroups": "kvm", "NoNewPrivileges": "yes",
             "ProtectSystem": "strict", "ProtectHome": "yes", "PrivateTmp": "yes", "ReadWritePaths": where,
             "InaccessiblePaths": "-/run/user -/run/dbus", "RestrictAddressFamilies": families,
             "ProtectKernelTunables": "yes", "ProtectKernelModules": "yes", "ProtectControlGroups": "yes",
             "RestrictNamespaces": "yes", "LockPersonality": "yes", "CapabilityBoundingSet": "",
             "LimitMEMLOCK": "infinity", "UMask": "0077", "Description": f"Box {box}"}
    out = ["systemd-run", "--quiet", "--collect", "--service-type=exec", f"--unit={unit(box)}"]
    for k, v in props.items():
        out += ["-p", f"{k}={v}"]
    return out + ["--"] + cmd + net


def start(box, progress=None):
    conf = load(box)
    with lock:
        guard = starting.setdefault(box, threading.Lock())
    with guard:
        if not running(box):
            if box != INTERNET and conf["net"] != "none":
                start(INTERNET)
            if progress:
                progress({"text": f"Starting {conf['label']}…"})
            run("systemctl", "reset-failed", unit(box), check=False)
            run(*qemu(conf))
        deadline = time.monotonic() + (90 if os.path.exists("/dev/kvm") else 900)
        while True:
            try:
                call(conf, {"do": "setup", "id": box, "name": conf["label"], "zone": zone(),
                            "internet": box == INTERNET, "net": conf["net"]}, timeout=60)
                return conf
            except (OSError, ValueError, EOFError) as e:
                if not running(box):
                    raise Problem(f"{conf['label']} stopped while starting.") from e
                if time.monotonic() > deadline:
                    raise Problem(f"{conf['label']} is running, but doesn't answer. Restart it, and if that "
                                  "doesn't help, reset it (its files are kept).") from e
                time.sleep(0.3)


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


def call(conf, request, progress=None, timeout=None, body=None):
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
            if "error" in answer:
                raise Problem(f"{conf['label']}: {clean(answer['error'], 400)}")
            return answer.get("ok")


def with_packages(box, request, progress):
    conf = start(box, progress)
    if conf["net"] == "none" and box != INTERNET:
        # only while installing, only to Debian's servers, through the internet box
        start(INTERNET)
        with lock:
            installing.add(box)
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


def handle(req, progress, conn):
    do, box = req.get("do"), req.get("box")
    if do == "list":
        return {"boxes": [{**c, "running": running(c["id"])} for c in all_boxes()],
                "locked": lockdown.enabled(), "problem": lockdown.problem()}
    if do == "create":
        return create(req.get("label"), req.get("colour", "blue"), req.get("net", "normal"), req.get("throwaway"))
    if do == "remove":
        return remove(box)
    if do == "start":
        return start(box, progress)["id"]
    if do == "stop":
        return stop(box)
    if do == "set":
        with lock:
            conf = load(box)
            for key, ok in (("colour", COLOURS.__contains__), ("net", NETS.__contains__),
                            ("fullscreen", lambda v: isinstance(v, bool)),
                            ("memory", lambda v: isinstance(v, int) and 512 <= v <= 262144)):
                if key in req:
                    if not ok(req[key]):
                        raise Problem("That setting isn't possible.")
                    conf[key] = req[key]
            save(conf)
        return conf
    if do == "apps":
        return call(start(box, progress), {"do": "apps"}, timeout=120)
    if do == "launch":
        app = str(req.get("app"))
        if not APP_ID.fullmatch(app):
            raise Problem("That program doesn't exist.")
        return call(start(box, progress), {"do": "launch", "app": app}, timeout=60)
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
        if not 0 <= size <= FILE_LIMIT:
            raise Problem("That file is too big.")
        conf = start(box, progress)

        def parts(left=size):
            while left:
                data = conn.read(min(left, 1 << 20))
                if not data:
                    raise Problem("The file stopped halfway.")
                left -= len(data)
                yield data
        return call(conf, {"do": "put", "name": name, "size": size, "from": clean(req.get("from"), 40)}, body=parts())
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
            answer = {"ok": handle(req, progress, f)}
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


def to_proxy(conn):
    try:
        out = connect(start(INTERNET), PROXY_PORT)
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
    pwd.getpwnam(USER)
    for module in ("vhost_vsock", "tun", "bridge"):
        run("modprobe", module, check=False)
    bridges()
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
    listen(apt, lambda conn, _: to_proxy(conn) if lockdown.enabled() else conn.close())
    boxes = socket.socket(socket.AF_VSOCK)
    boxes.bind((ANY_CID, BOX_APT_PORT))
    listen(boxes, box_apt)
    threading.Thread(target=keep_clock, daemon=True).start()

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
