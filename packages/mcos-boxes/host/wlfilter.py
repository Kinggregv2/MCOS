#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The window filter: what stands between a box's windows and the desktop.

A box is never trusted. Everything its programs say to the desktop is taken apart here and
only passed on when it's a known message of an interface on the list below. On the way:
 - every window gets the desktop's own title bar (in the box's colour), its title starts with
   the box's name, and its app id with "mcos.box.<box>.", so no box can look like another;
 - "full screen" becomes "maximised", so a box can't draw a fake desktop over everything;
 - what's copied is marked with the box it came from, and is only shown to that same box,
   until the user allows one paste for the window in front (SIGUSR1, Meta+Shift+V).
Screenshots, watching the keyboard, managing windows and so on aren't on the list, so a box
isn't even told that they exist.

    wlfilter.py <listening socket> <box id> <box name> [--fullscreen]
"""
import collections
import os
import select
import signal
import socket
import struct
import sys

from protocol import INTERFACES

ALLOWED = {
    "wl_compositor", "wl_subcompositor", "wl_shm", "wl_seat", "wl_output", "wl_data_device_manager",
    "xdg_wm_base", "wp_viewporter", "wp_presentation", "wp_fractional_scale_manager_v1",
    "wp_cursor_shape_manager_v1", "wp_single_pixel_buffer_manager_v1", "zxdg_output_manager_v1",
}
DECORATION = "zxdg_decoration_manager_v1"
TAG = "application/x-mcos-box-"
SERVER_IDS = 0xFF000000
MAX_FDS = 28
MAX_WAITING = 64 << 20  # bytes a side may leave unread before it's cut off

REQUESTS = {i: {m[0]: n for n, m in enumerate(v[1])} for i, v in INTERFACES.items()}
EVENTS = {i: {m[0]: n for n, m in enumerate(v[2])} for i, v in INTERFACES.items()}


class Refused(Exception):
    """The box broke the rules: its connection ends."""


class Obj:
    __slots__ = ("iface", "cid", "sid", "data")

    def __init__(self, iface, cid=None, sid=None):
        self.iface, self.cid, self.sid, self.data = iface, cid, sid, None


class Ids:
    """Gives out object numbers the way libwayland does: the lowest free one."""
    def __init__(self, first):
        self.next, self.free = first, []

    def take(self):
        if self.free:
            return self.free.pop()
        self.next += 1
        return self.next - 1

    def give(self, n):
        self.free.append(n)


class Side:
    """One of the two connections: messages in, messages out, with their file descriptors."""
    def __init__(self, sock):
        self.sock = sock
        sock.setblocking(False)
        self.data, self.fds = bytearray(), collections.deque()
        self.out = collections.deque()  # (bytes, fds)
        self.waiting = 0

    def read(self):
        try:
            data, anc, flags, _ = self.sock.recvmsg(65536, socket.CMSG_SPACE(4 * 253))
        except BlockingIOError:
            return True
        for level, kind, raw in anc:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                self.fds.extend(struct.unpack(f"{len(raw) // 4}i", raw[:len(raw) // 4 * 4]))
        if len(self.fds) > 1024 or flags & socket.MSG_CTRUNC:
            raise Refused("too many files")
        self.data += data
        return bool(data)

    def messages(self):
        at = 0
        while len(self.data) - at >= 8:
            obj, word = struct.unpack_from("=II", self.data, at)
            size = word >> 16
            if size < 8 or size % 4:
                raise Refused("bad message size")
            if len(self.data) - at < size:
                break
            body = bytes(self.data[at + 8:at + size])
            at += size
            yield obj, word & 0xFFFF, body
        del self.data[:at]

    def send(self, obj, opcode, body, fds=()):
        size = len(body) + 8
        if size > 0xFFFF:
            raise Refused("message too long")
        self.out.append((struct.pack("=II", obj, size << 16 | opcode) + body, list(fds)))
        self.waiting += size
        if self.waiting > MAX_WAITING:
            raise Refused("doesn't read its messages")

    def flush(self):
        while self.out:
            chunk, fds, taken = b"", [], 0
            for data, f in self.out:
                if chunk and (len(chunk) + len(data) > 32768 or len(fds) + len(f) > MAX_FDS):
                    break
                chunk += data
                fds += f
                taken += 1
            anc = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack(f"{len(fds)}i", *fds))] if fds else []
            try:
                sent = self.sock.sendmsg([chunk], anc)
            except BlockingIOError:
                return
            for f in fds:
                os.close(f)
            for _ in range(taken):
                self.out.popleft()
            if sent < len(chunk):
                self.out.appendleft((chunk[sent:], []))
            self.waiting -= sent


def unpack(kinds, body, fds):
    args, at = [], 0
    try:
        for k in kinds:
            if k == "h":
                args.append(fds.popleft())
                continue
            v = struct.unpack_from("=i" if k in "if" else "=I", body, at)[0]
            at += 4
            if k in "sa":
                if v > len(body) - at:
                    raise Refused("bad length")
                raw = body[at:at + v]
                at += (v + 3) & ~3
                if k == "s":
                    v = None if v == 0 else raw[:-1].decode("utf-8", "replace")
                else:
                    v = raw
            args.append(v)
    except (struct.error, IndexError):
        raise Refused("message cut short") from None
    if at != len(body):
        raise Refused("message with extra data")
    return args


def pack(kinds, args):
    out, fds = [], []
    for k, v in zip(kinds, args):
        if k == "h":
            fds.append(v)
        elif k in "sa":
            raw = b"" if v is None else v.encode() + b"\0" if k == "s" else v
            out.append(struct.pack("=I", len(raw)) + raw + b"\0" * (-len(raw) % 4))
        else:
            out.append(struct.pack("=i" if k in "if" else "=I", v))
    return b"".join(out), fds


def clean(text, limit=200):
    """A title without line breaks, direction tricks or other invisible characters."""
    return "".join(c if c.isprintable() else " " for c in text or "")[:limit]


class Filter:
    def __init__(self, client, server, box, name, fullscreen=False):
        self.client, self.server = Side(client), Side(server)
        self.box, self.name, self.fullscreen = box, name, fullscreen
        display = Obj("wl_display", 1, 1)
        self.by_cid, self.by_sid = {1: display}, {1: display}
        self.sids, self.cids = Ids(2), Ids(SERVER_IDS)
        self.globals = {}  # number: (interface, version)
        self.decoration = None  # our own decoration manager
        self.own_registry = None
        self.focused = False
        self.devices = set()
        self.shown = 0  # how many windows are there
        # our own registry: the decoration manager is used by us, not by the box
        self.own_registry = self.make("wl_registry", None)
        self.to_server(display, "get_registry", self.own_registry.sid)

    def count(self, sign, times=1):
        """Tells the session program (which reads our output) that windows came or went."""
        self.shown += times if sign == b"+" else -times
        if times:
            os.write(1, sign * times)

    # --- objects
    def make(self, iface, cid):
        obj = Obj(iface, cid, self.sids.take())
        self.by_sid[obj.sid] = obj
        if cid is not None:
            if not 0 < cid < SERVER_IDS or cid in self.by_cid:
                raise Refused(f"object number {cid} taken or not allowed")
            self.by_cid[cid] = obj
        return obj

    def to_server(self, obj, name, *args):
        op = REQUESTS[obj.iface][name]
        body, fds = pack(INTERFACES[obj.iface][1][op][1], args)
        self.server.send(obj.sid, op, body, fds)

    def to_client(self, obj, name, *args):
        op = EVENTS[obj.iface][name]
        body, fds = pack(INTERFACES[obj.iface][2][op][1], args)
        self.client.send(obj.cid, op, body, fds)

    # --- from the box
    def request(self, cid, op, body):
        obj = self.by_cid.get(cid)
        if obj is None:
            raise Refused(f"unknown object {cid}")
        requests = INTERFACES[obj.iface][1]
        if op >= len(requests):
            raise Refused(f"unknown request {obj.iface}.{op}")
        name, kinds, makes, ends = requests[op]
        if (obj.iface, name) == ("wl_registry", "bind"):
            return self.bind(obj, body)
        args = unpack(kinds, body, self.client.fds)
        if obj.iface.startswith("zxdg_") and "decoration" in obj.iface:
            return self.fake_decoration(obj, name, args)
        # what's changed or refused
        if obj.iface == "xdg_toplevel":
            if name == "set_title":
                args[0] = f"[{self.name}] {clean(args[0])}"
                obj.data["titled"] = True
            elif name == "set_app_id":
                args[0] = f"mcos.box.{self.box}.{clean(args[0])}"
            elif name == "set_fullscreen" and not self.fullscreen:
                return self.to_server(obj, "set_maximized")
            elif name == "unset_fullscreen" and not self.fullscreen:
                return self.to_server(obj, "unset_maximized")
            elif name == "destroy":
                self.to_server(obj.data["deco"], "destroy")
                self.count(b"-")
        elif obj.iface == "wl_data_source" and name == "offer" and (args[0] or "").startswith(TAG):
            return None
        # object numbers: ours instead of the box's
        new = None
        for n, k in enumerate(kinds):
            if k == "o" and args[n]:
                other = self.by_cid.get(args[n])
                if other is None or other.sid is None:
                    raise Refused(f"unknown object {args[n]} in {obj.iface}.{name}")
                args[n] = other.sid
            elif k == "n":
                if makes not in INTERFACES:
                    raise Refused(f"{obj.iface}.{name} isn't allowed")
                new = self.make(makes, args[n])
                args[n] = new.sid
        self.to_server(obj, name, *args)
        if ends:
            obj_data, obj.data = obj.data, None
            self.devices.discard(obj)
            if obj.iface == "wl_data_device" and obj_data:
                self.drop_offer(obj_data)
            if obj.sid >= SERVER_IDS:  # made by the desktop: free as soon as it's ended
                del self.by_sid[obj.sid], self.by_cid[obj.cid]
                self.cids.give(obj.cid)
        if new is None:
            return None
        if new.iface == "xdg_toplevel":
            if self.decoration is None:
                raise Refused("the desktop has no title bars")
            deco = self.make("zxdg_toplevel_decoration_v1", None)
            new.data = {"deco": deco, "titled": False}
            self.count(b"+")
            self.to_server(self.decoration, "get_toplevel_decoration", deco.sid, new.sid)
            self.to_server(deco, "set_mode", 2)
            self.to_server(new, "set_title", f"[{self.name}]")
            self.to_server(new, "set_app_id", f"mcos.box.{self.box}.")
        elif new.iface == "wl_data_source":
            self.to_server(new, "offer", TAG + self.box)
        elif new.iface == "wl_data_device":
            self.devices.add(new)
        return None

    def bind(self, registry, body):
        number, iface, version, cid = unpack("usun", body, self.client.fds)
        if number == 0 and iface == DECORATION and self.decoration:
            obj = Obj(DECORATION, cid)  # only exists between the box and us
            if not 0 < cid < SERVER_IDS or cid in self.by_cid:
                raise Refused("object number taken")
            self.by_cid[cid] = obj
            return
        known = self.globals.get(number)
        if known is None or known[0] != iface or not 0 < version <= known[1]:
            raise Refused(f"asked for {iface!r}, which isn't on offer")
        obj = self.make(iface, cid)
        body = struct.pack("=I", number) + pack("sun", (iface, version, obj.sid))[0]
        self.server.send(registry.sid, 0, body)

    def fake_decoration(self, obj, name, args):
        """The box may ask who draws the title bars. The answer is always: the desktop."""
        if name == "destroy":
            del self.by_cid[obj.cid]
            self.to_client(self.by_cid[1], "delete_id", obj.cid)
        elif name == "get_toplevel_decoration":
            cid = args[0]
            if not 0 < cid < SERVER_IDS or cid in self.by_cid:
                raise Refused("object number taken")
            deco = self.by_cid[cid] = Obj("zxdg_toplevel_decoration_v1", cid)
            self.to_client(deco, "configure", 2)

    # --- from the desktop
    def event(self, sid, op, body):
        obj = self.by_sid.get(sid)
        if obj is None:
            raise RuntimeError(f"event for unknown object {sid}")
        name, kinds, makes, _ = INTERFACES[obj.iface][2][op]
        args = unpack(kinds, body, self.server.fds)
        if obj.iface == "wl_display" and name == "delete_id":
            gone = self.by_sid.pop(args[0], None)
            self.sids.give(args[0])
            if gone is not None and gone.cid is not None:
                self.by_cid.pop(gone.cid, None)
                self.to_client(obj, "delete_id", gone.cid)
            return
        if obj.iface == "wl_display" and name == "error":
            other = self.by_sid.get(args[0])
            args[0] = other.cid if other and other.cid else 1
            print(f"{self.box}: the desktop refused: {args[2]}", file=sys.stderr)
            self.to_client(obj, "error", *args)
            return
        if obj.iface == "wl_registry":
            return self.registry_event(obj, name, args)
        if obj.iface in ("wl_data_device", "wl_data_offer") and self.clipboard(obj, name, args):
            return
        if obj.iface == "wl_data_source" and name in ("send", "target") and (args[0] or "").startswith(TAG):
            if name == "send":
                os.close(args[1])
            return
        if obj.iface == "wl_keyboard" and name in ("enter", "leave"):
            self.focused = name == "enter"
        if obj.cid is None:  # one of our own
            for k, v in zip(kinds, args):
                if k == "h":
                    os.close(v)
            return
        for n, k in enumerate(kinds):
            if k == "o" and args[n]:
                other = self.by_sid.get(args[n])
                args[n] = other.cid if other and other.cid else 0
            elif k == "n":
                raise RuntimeError(f"{obj.iface}.{name} makes an object")
        self.to_client(obj, name, *args)

    def registry_event(self, obj, name, args):
        if name == "global_remove":
            if obj.cid is not None and args[0] in self.globals:
                self.to_client(obj, name, *args)
            return
        number, iface, version = args
        if obj is self.own_registry:
            if iface == DECORATION:
                self.decoration = self.make(DECORATION, None)
                self.server.send(obj.sid, 0, struct.pack("=I", number)
                                 + pack("sun", (iface, 1, self.decoration.sid))[0])
            return
        if iface == DECORATION:
            self.to_client(obj, "global", 0, DECORATION, 1)
        elif iface in ALLOWED:
            version = min(version, INTERFACES[iface][0])
            self.globals[number] = (iface, version)
            self.to_client(obj, "global", number, iface, version)

    # --- copy and paste. An offer is held back until it's known to be this box's own.
    def clipboard(self, obj, name, args):
        if obj.iface == "wl_data_offer":
            if obj.cid is not None:
                return False
            obj.data.append((name, args))
            return True
        if name == "data_offer":
            offer = Obj("wl_data_offer", None, args[0])
            offer.data = []
            self.by_sid[offer.sid] = offer
            return True
        if name not in ("selection", "enter"):
            return False
        sid = args[-1]
        offer = self.by_sid.get(sid) if sid else None
        if name == "selection" and obj.data:  # a newer one: the held one is worth nothing now
            self.drop_offer(obj.data)
            obj.data = None
        shown = 0
        if offer:
            if ("offer", [TAG + self.box]) in offer.data:
                shown = self.show_offer(obj, offer)
            elif name == "selection":
                obj.data = offer
            else:
                self.drop_offer(offer)
        if name == "enter":
            surface = self.by_sid.get(args[1])
            args[1] = surface.cid if surface and surface.cid else 0
        self.to_client(obj, name, *args[:-1], shown)
        return True

    def show_offer(self, device, offer):
        offer.cid = self.cids.take()
        self.by_cid[offer.cid] = offer
        self.to_client(device, "data_offer", offer.cid)
        for name, args in offer.data:
            if not (name == "offer" and args[0].startswith(TAG)):
                self.to_client(offer, name, *args)
        offer.data = None
        return offer.cid

    def drop_offer(self, offer):
        if self.by_sid.pop(offer.sid, None):
            self.to_server(offer, "destroy")

    def allow_paste(self):
        """The user said: the window in front may have what's copied, this once."""
        if not self.focused:
            return
        for device in self.devices:
            if device.data:
                offer, device.data = device.data, None
                self.to_client(device, "selection", self.show_offer(device, offer))

    # --- the loop
    def run(self):
        wake_r, wake_w = os.pipe()
        os.set_blocking(wake_w, False)
        os.set_blocking(wake_r, False)
        signal.signal(signal.SIGUSR1, lambda *_: None)
        signal.set_wakeup_fd(wake_w, warn_on_full_buffer=False)
        c, s = self.client, self.server
        ready = False  # the box waits until our decoration manager is there
        try:
            while True:
                for side in (s, c):
                    side.flush()
                poll = select.poll()
                poll.register(wake_r, select.POLLIN)
                if ready:
                    poll.register(c.sock, select.POLLIN | (select.POLLOUT if c.out else 0))
                poll.register(s.sock, select.POLLIN | (select.POLLOUT if s.out else 0))
                events = dict(poll.poll())
                if wake_r in events:
                    os.read(wake_r, 100)
                    self.allow_paste()
                if events.get(s.sock.fileno(), 0) & ~select.POLLOUT:
                    if not s.read():
                        c.flush()
                        return
                    for m in s.messages():
                        self.event(*m)
                    ready = ready or self.decoration is not None
                if events.get(c.sock.fileno(), 0) & ~select.POLLOUT:
                    if not c.read():
                        return
                    for m in c.messages():
                        self.request(*m)
        except Refused as e:
            print(f"{self.box}: window closed: {e}", file=sys.stderr)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.count(b"-", self.shown)


def desktop_socket():
    display = os.environ.get("WAYLAND_DISPLAY", "wayland-0")
    sock = socket.socket(socket.AF_UNIX)
    sock.connect(os.path.join(os.environ["XDG_RUNTIME_DIR"], display))
    return sock


def main():
    path, box, name = sys.argv[1:4]
    fullscreen = "--fullscreen" in sys.argv[4:]
    if os.path.exists(path + ".new"):
        os.unlink(path + ".new")
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(path + ".new")
    os.chmod(path + ".new", 0o600)
    listener.listen(32)
    os.replace(path + ".new", path)  # it only appears once it's ready
    children = set()

    def on_paste(*_):
        for pid in children:
            try:
                os.kill(pid, signal.SIGUSR1)
            except ProcessLookupError:
                pass

    signal.signal(signal.SIGUSR1, on_paste)
    while True:
        conn, _ = listener.accept()
        # every program gets its own process, so one can't slow down or break another
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR1})
        pid = os.fork()
        if pid == 0:
            listener.close()
            signal.signal(signal.SIGUSR1, signal.SIG_IGN)
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGUSR1})
            code = 0
            try:
                Filter(conn, desktop_socket(), box, name, fullscreen).run()
            except Exception:  # noqa: BLE001 - a broken program must not take the rest along
                import traceback
                traceback.print_exc()
                code = 1
            os._exit(code)
        conn.close()
        children.add(pid)
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGUSR1})
        while True:
            try:
                done, _ = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                children.clear()
                break
            if not done:
                break
            children.discard(done)


if __name__ == "__main__":
    main()
