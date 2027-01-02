#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs inside every box (root): starts and installs programs when the main system asks.
Only the main system can reach it (vsock address 2)."""
import base64
import glob
import json
import os
import pwd
import re
import select
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request

import bridges

HOST = 2
AGENT_PORT, PROXY_PORT, BOX_APT_PORT, MAIN_PROXY_PORT, EVENTS_PORT = 5000, 5001, 5002, 5003, 6001
USER = "user"
WHO = pwd.getpwnam(USER)
RUNTIME = f"/run/user/{WHO.pw_uid}"
FOLDERS = ["/usr/local/share/applications", "/usr/share/applications", "/var/lib/flatpak/exports/share/applications",
           f"{WHO.pw_dir}/.local/share/applications"]
# what a Debian system may download from through the internet box's proxy
SERVERS = re.compile(r"(deb|security|ftp\.[a-z]{2}|cdn-fastly\.deb)\.debian\.org")
# the main system also gets MC-OS Boxes itself and NVIDIA's driver
MAIN_SERVERS = re.compile(SERVERS.pattern + r"|(api\.)?github\.com|(release-assets|objects)\.githubusercontent\.com"
                          r"|(developer\.)?download\.nvidia\.com")
apt_lock = threading.Lock()
PICTURE_SIDE = 8192
config = {}


def run(*cmd, **kw):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kw)


def as_user(*cmd):
    env = {"XDG_RUNTIME_DIR": RUNTIME, "DBUS_SESSION_BUS_ADDRESS": f"unix:path={RUNTIME}/bus",
           "HOME": WHO.pw_dir, "PATH": "/usr/local/bin:/usr/bin:/bin:/usr/games", "LANG": "C.UTF-8"}
    return subprocess.run(cmd, env=env, user=WHO.pw_uid, group=WHO.pw_gid, extra_groups=os.getgrouplist(USER, WHO.pw_gid),
                          cwd=WHO.pw_dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


# --- programs
def desktop_file(path):
    entry, section = {}, None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if line.startswith("["):
                section = line
            elif section == "[Desktop Entry]" and "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                entry.setdefault(k.strip(), v.strip())
    return entry


def icon(theme, name):
    """A program's icon as 64x64 plain pixels, so the main system never opens a picture from a box."""
    try:
        from gi.repository import GdkPixbuf
        path = name
        if not name.startswith("/"):
            found = theme.lookup_icon(re.sub(r"\.(png|svg|xpm)$", "", name), 64, 0)
            path = found.get_filename() if found else None
        if not path:
            return None
        pix = GdkPixbuf.Pixbuf.new_from_file_at_size(path, 64, 64).add_alpha(False, 0, 0, 0)
        full = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 64, 64)
        full.fill(0)
        w, h = pix.get_width(), pix.get_height()
        pix.copy_area(0, 0, w, h, full, (64 - w) // 2, (64 - h) // 2)
        rows, data = full.get_rowstride(), full.get_pixels()
        return base64.b64encode(b"".join(data[y * rows:y * rows + 256] for y in range(64))).decode()
    except Exception as e:  # noqa: BLE001 - a broken icon isn't worth more than this line
        print(f"icon {name}: {e}")
        return None


def picture(data, send):
    """Opens a picture and gives back its pixels, in a box that exists only for this."""
    from gi.repository import GdkPixbuf
    path = "/tmp/picture"
    with open(path, "wb") as f:
        f.write(data)
    try:
        kind, w, h = GdkPixbuf.Pixbuf.get_file_info(path)
        if kind and max(w, h) > PICTURE_SIDE:
            pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, PICTURE_SIDE, PICTURE_SIDE, True)
        elif kind and kind.is_scalable() and 0 < max(w, h) < 3840:  # a drawing is sharp at any size
            pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 3840, 3840, True)
        else:
            pix = GdkPixbuf.Pixbuf.new_from_file(path)
    except Exception as e:  # noqa: BLE001
        print("picture:", e)
        raise RuntimeError("This file isn't a picture, or it's damaged.") from None
    pix = (pix.apply_embedded_orientation() or pix).add_alpha(False, 0, 0, 0)
    w, h, row, pixels = pix.get_width(), pix.get_height(), pix.get_rowstride(), pix.get_pixels()
    send({"picture": [w, h]}, b"".join(pixels[y * row:y * row + w * 4] for y in range(h)))


def apps():
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    theme = Gtk.IconTheme.new()
    theme.set_custom_theme("Adwaita")
    out = {}
    for folder in FOLDERS:
        for path in sorted(glob.glob(f"{folder}/**/*.desktop", recursive=True)):
            app = os.path.relpath(path, folder).replace("/", "-")[:-8]
            try:
                e = desktop_file(path)
            except OSError:
                continue
            if (e.get("Type", "Application") != "Application" or e.get("NoDisplay") == "true"
                    or e.get("Hidden") == "true" or "OnlyShowIn" in e or not e.get("Name")):
                out.pop(app, None)
                continue
            out[app] = {"id": app, "name": e["Name"], "icon": icon(theme, e["Icon"]) if e.get("Icon") else None}
    return list(out.values())


def launch(app):
    path = next((f for d in FOLDERS for f in glob.glob(f"{d}/**/*.desktop", recursive=True)
                 if os.path.relpath(f, d).replace("/", "-") == f"{app}.desktop"), None)
    if path is None:
        raise RuntimeError("That program isn't installed in this box any more.")
    for _ in range(150):  # just started: the user's session may still be on its way
        if os.path.exists(f"{RUNTIME}/mcos-ready"):
            break
        time.sleep(0.2)
    for _ in range(40):  # so a browser's first page isn't an error
        if config.get("net") == "none" or run("ip", "-4", "route", "show", "default").stdout:
            break
        time.sleep(0.2)
    # gio ends as soon as the program runs; the program itself has to stay
    r = as_user("systemd-run", "--user", "--collect", "--quiet", "--wait", "--slice=app.slice", "-pKillMode=process",
                "gio", "launch", path)
    if r.returncode:
        raise RuntimeError(f"The program didn't start: {r.stdout.strip()[-300:]}")


# --- installing
APT_ENV = {"DEBIAN_FRONTEND": "noninteractive", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8",
           "HOME": "/root", "NEEDRESTART_MODE": "l"}


def apt(progress, *args):
    proxy = []
    if config.get("net") == "none" and not config.get("internet"):
        proxy = [f"-oAcquire::http{s}::Proxy=http://127.0.0.1:3142" for s in ("", "s")]
    r, w = os.pipe()
    p = subprocess.Popen(["apt-get", "-y", "-q", "-oDPkg::Lock::Timeout=300", "-oAcquire::Retries=3",
                          "-oDpkg::Options::=--force-confdef", "-oDpkg::Options::=--force-confold",
                          f"-oAPT::Status-Fd={w}", *proxy, *args],
                         env=APT_ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, errors="replace", pass_fds=[w])
    os.close(w)

    def status():
        with os.fdopen(r, errors="replace") as f:
            for line in f:
                bits = line.rstrip("\n").split(":", 3)
                if len(bits) == 4 and bits[0] in ("dlstatus", "pmstatus"):
                    half = 0 if bits[0] == "dlstatus" else 50
                    try:
                        progress(half + float(bits[2]) / 2, bits[3])
                    except ValueError:
                        pass
    t = threading.Thread(target=status, daemon=True)
    t.start()
    tail = p.communicate()[0]
    t.join(5)
    if p.returncode:
        errors = [ln for ln in tail.splitlines() if ln.startswith("E:")] or tail.splitlines()[-3:]
        text = " ".join(errors)
        if "Unable to locate package" in text or "no installation candidate" in text:
            raise RuntimeError("Debian doesn't have that program.")
        if "Temporary failure resolving" in text or "Could not connect" in text or "Unable to fetch" in text:
            raise RuntimeError("Couldn't download it. Check that the internet works, then try again.")
        raise RuntimeError(text[-400:])


def fresh_lists(progress, always=False):
    try:
        old = time.time() - os.path.getmtime("/var/lib/apt/mcos-updated") > 12 * 3600
    except OSError:
        old = True
    if old or always:
        progress(None, "Looking up the newest versions…")
        apt(lambda *_: None, "update", "-oAPT::Update::Error-Mode=any")
        open("/var/lib/apt/mcos-updated", "w").close()


def install(packages, progress):
    with apt_lock:
        fresh_lists(progress)
        apt(progress, "install", "--", *packages)


# --- the internet box
def become_internet(wanted):
    """Gives the other boxes internet: directly, or only through Tor. See bridges.py."""
    for path in glob.glob("/sys/class/net/*/address"):
        with open(path) as f:
            if f.read().strip() == "52:54:00:4d:43:01" and not path.split("/")[4].startswith("mb"):
                trunk = path.split("/")[4]
    run("nmcli", "device", "set", trunk, "managed", "no")
    bridges.start(trunk)
    config["trunk"] = trunk
    bridges.apply(trunk, wanted)
    for port, servers in ((PROXY_PORT, SERVERS), (MAIN_PROXY_PORT, MAIN_SERVERS)):
        serve(socket.AF_VSOCK, (0xFFFFFFFF, port),
              lambda c, p, servers=servers: proxy(c, servers) if p[0] == HOST else c.close())


def proxy(conn, servers):
    """A web proxy that only knows a few servers: for the updates of boxes without internet and of the main system."""
    f = conn.makefile("rb")
    try:
        first = f.readline(4096).decode("latin1").split()
        headers = []
        while (line := f.readline(8192)) not in (b"\r\n", b"\n", b""):
            headers.append(line)
        method, target, version = first
        if method == "CONNECT":
            host, port = target.rsplit(":", 1)
        else:
            host, port = re.fullmatch(r"http://([^/:]+)(?::(\d+))?/.*", target).groups()
            port = port or "80"
        if not servers.fullmatch(host) or port not in ("80", "443") or method not in ("CONNECT", "GET", "HEAD"):
            conn.sendall(b"HTTP/1.1 403 Only for updates\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return
        with socket.create_connection((host, int(port)), 30) as out:
            out.settimeout(None)
            if method == "CONNECT":
                conn.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
            else:  # one request per connection keeps every one of them checked
                path = target.split("/", 3)[3]
                keep = [h for h in headers if not h.lower().startswith((b"connection:", b"proxy-"))]
                out.sendall(f"{method} /{path} HTTP/1.1\r\n".encode("latin1") + b"".join(keep)
                            + b"Connection: close\r\n\r\n")
            splice(conn, out, method == "CONNECT")
    except (OSError, ValueError, AttributeError):
        pass
    finally:
        f.close()
        conn.close()


def splice(a, b, both=True):
    open_ = [a, b] if both else [b]
    while open_:
        for s in select.select(open_, [], [], 300)[0] or open_[:]:
            other = b if s is a else a
            try:
                data = s.recv(65536)
                if data:
                    other.sendall(data)
                    continue
            except OSError:
                pass
            open_.remove(s)
            if s is b:
                return
            try:
                other.shutdown(socket.SHUT_WR)
            except OSError:
                pass


def wifi():
    r = run("nmcli", "-t", "-e", "yes", "-f", "IN-USE,SIGNAL,SECURITY,SSID", "device", "wifi", "list")
    out = {}
    for line in r.stdout.splitlines():
        bits = [b.replace("\\:", ":").replace("\\\\", "\\") for b in re.split(r"(?<!\\):", line, maxsplit=3)]
        if len(bits) == 4 and bits[3]:
            use, signal, security, name = bits
            if name not in out or use == "*" or int(signal or 0) > out[name]["signal"]:
                out[name] = {"name": name, "signal": int(signal or 0), "locked": bool(security.strip("- ")),
                             "used": use == "*"}
    return sorted(out.values(), key=lambda n: (-n["used"], -n["signal"]))


# --- requests
def setup(req):
    if config:
        if config["internet"] and "trunk" in config:
            bridges.apply(config["trunk"], req["bridges"])
        return
    config.update(net=req["net"], internet=req["internet"])
    run("hostnamectl", "set-hostname", re.sub(r"[^a-z0-9-]", "", req["id"]) or "box")
    run("timedatectl", "set-timezone", req["zone"])
    if req["internet"]:
        become_internet(req["bridges"])


def handle(req, send, f):
    do = req["do"]

    def progress(percent, text):
        send({"progress": {"percent": percent, "text": text}})
    if do == "setup":
        return setup(req)
    if do == "apps":
        return apps()
    if do == "launch":
        return launch(req["app"])
    if do == "install":
        return install(req["packages"], progress)
    if do == "uninstall":
        with apt_lock:
            return apt(progress, "autoremove", "--purge", "--", *req["packages"])
    if do == "update":
        with apt_lock:
            fresh_lists(progress, True)
            # by itself, nothing that's installed is ever removed
            apt(progress, *(["upgrade", "--with-new-pkgs"] if req.get("quiet") else ["full-upgrade", "--autoremove"]))
            if config.get("net") == "none" or config.get("internet"):
                return None
            progress(None, "Updating what isn't from Debian…")
            r = run(sys.executable, "/usr/lib/mcos-box/update.py")
            if r.returncode:
                print("update:", r.stdout[-2000:])
                raise RuntimeError("Debian's programs are up to date, but MC-Browser couldn't be updated.")
            return None
    if do == "put":
        folder = f"{WHO.pw_dir}/Downloads"
        as_user("mkdir", "-p", folder)
        name = os.path.basename(req["name"]) or "file"
        stem, ext = os.path.splitext(name)
        n, path = 2, f"{folder}/{name}"
        while os.path.lexists(path):
            path, n = f"{folder}/{stem} ({n}){ext}", n + 1
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        os.fchown(fd, WHO.pw_uid, WHO.pw_gid)
        with os.fdopen(fd, "wb") as out:
            left = req["size"]
            while left:
                data = f.read(min(left, 1 << 20))
                if not data:
                    raise RuntimeError("The file stopped halfway.")
                out.write(data)
                left -= len(data)
        return os.path.basename(path)
    if do == "wifi":
        return wifi()
    if do == "wifi-join":
        r = run("nmcli", "--wait", "60", "device", "wifi", "connect", req["name"],
                *(["password", req["password"]] if req["password"] else []))
        if r.returncode:
            wrong = "ecrets were required" in r.stdout or "802-11-wireless-security" in r.stdout
            raise RuntimeError("Wrong password." if wrong else r.stdout.strip()[-200:])
        return None
    if do == "net-status":
        return run("nmcli", "-t", "networking", "connectivity", "check").stdout.strip()
    if do == "bridges":
        return bridges.apply(config["trunk"], req["bridges"])
    if do == "vpn-ready":
        return bridges.vpn_status().get(int(req["number"]), False)
    if do == "vpn-status":
        return bridges.vpn_status()
    if do == "picture":
        return picture(f.read(req["size"]), send)
    if do == "tor-ready":
        return bridges.ready(int(req["number"]))
    if do == "time":
        synced = run("timedatectl", "show", "-P", "NTPSynchronized").stdout.strip() == "yes"
        return time.time() if synced else None
    if do == "timezone":  # where the computer probably is
        with urllib.request.urlopen("https://geoip.fedoraproject.org/city", timeout=10) as r:
            return json.loads(r.read(100000)).get("time_zone")
    if do == "off":
        threading.Timer(0.3, lambda: run("systemctl", "poweroff")).start()
        return None
    if do == "test" and os.path.exists("/etc/mcos-box-test"):  # only in the image the tests make
        r = run("/bin/sh", input=req["script"])
        return {"code": r.returncode, "out": r.stdout[-4000:]}
    raise RuntimeError("This box is too old for that. Update it first.")


def serve_request(conn, peer):
    with conn:
        if peer[0] != HOST:
            return
        f = conn.makefile("rb")

        def send(answer, after=b""):
            conn.sendall(json.dumps(answer).encode() + b"\n")
            conn.sendall(after)
        try:
            line = f.readline(1 << 20)
            if not line:
                return
            answer = {"ok": handle(json.loads(line), send, f)}
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            answer = {"error": str(e) or type(e).__name__}
        try:
            send(answer)
        except OSError:
            pass


def serve(family, address, target):
    s = socket.socket(family)
    if family == socket.AF_INET:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(address)
    s.listen(64)

    def loop():
        while True:
            conn, peer = s.accept()
            threading.Thread(target=target, args=(conn, peer), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()


def to_host_apt(conn, _):
    out = socket.socket(socket.AF_VSOCK)
    try:
        out.connect((HOST, BOX_APT_PORT))
        splice(conn, out)
    except OSError:
        pass
    conn.close()
    out.close()


def watch_programs():
    """Tells the desktop when programs were added or removed inside the box itself."""
    def state():
        return [(f, os.stat(f).st_mtime_ns) for f in FOLDERS if os.path.isdir(f)]
    before = state()
    while True:
        time.sleep(3)
        now = state()
        if now != before and not apt_lock.locked():
            before = now
            try:
                with socket.socket(socket.AF_VSOCK) as s:
                    s.settimeout(5)
                    s.connect((HOST, EVENTS_PORT))
                    s.sendall(b'{"event": "programs"}\n')
            except OSError:
                pass


def screen_memory():
    """The memory shared with the main system is for the programs' windows (screen.py)."""
    for d in glob.glob("/sys/bus/pci/devices/*"):
        with open(f"{d}/vendor") as v, open(f"{d}/device") as n:
            if (v.read().strip(), n.read().strip()) == ("0x1af4", "0x1110"):
                with open(f"{d}/enable", "w") as f:
                    f.write("1")
                for name in ("resource2_wc", "resource2"):
                    if os.path.exists(f"{d}/{name}"):
                        os.chown(f"{d}/{name}", WHO.pw_uid, WHO.pw_gid)


def main():
    screen_memory()
    shutil.rmtree("/run/mcos", ignore_errors=True)
    serve(socket.AF_INET, ("127.0.0.1", 3142), to_host_apt)
    serve(socket.AF_VSOCK, (0xFFFFFFFF, AGENT_PORT), serve_request)
    watch_programs()


if __name__ == "__main__":
    main()
