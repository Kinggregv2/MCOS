#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The screen that programs in a box draw on (runs as the box's user).

Their Wayland messages go to the main system as they are. Their pictures are put in memory that
the box shares with the main system, where the desktop reads them directly: that's one copy per
frame, of only what changed, so windows keep up with big and fast monitors."""
import glob
import mmap
import os
import select
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from protocol import INTERFACES
from wire import POOL_SIZE, SHARED, SHARED_SIZE, Refused, Side, Wire, pack, unpack

PAGE = 4096
WORKERS = min(4, os.cpu_count() or 1)
copiers = ThreadPoolExecutor(WORKERS)


class Memory:
    """The shared memory, handed out in pieces."""
    def __init__(self):
        path = os.environ.get("MCOS_SHARED")
        while not path:  # the agent gives it to this user while the box starts
            for d in glob.glob("/sys/bus/pci/devices/*"):
                with open(f"{d}/vendor") as v, open(f"{d}/device") as n:
                    if (v.read().strip(), n.read().strip()) == ("0x1af4", "0x1110"):
                        path = next((p for p in (f"{d}/resource2_wc", f"{d}/resource2")
                                     if os.access(p, os.W_OK)), None)
            path or time.sleep(0.1)
        with open(path, "r+b") as f:
            self.view = memoryview(mmap.mmap(f.fileno(), SHARED_SIZE))
        self.free, self.lock = [(0, POOL_SIZE)], threading.Lock()

    def take(self, size):
        size = (size + PAGE - 1) // PAGE * PAGE
        with self.lock:
            for n, (at, length) in enumerate(self.free):
                if length >= size:
                    self.free[n:n + 1] = [(at + size, length - size)] if length > size else []
                    return at, size
        raise Refused("all the memory for windows is in use")

    def give(self, piece):
        with self.lock:
            out = []
            for at, length in sorted(self.free + [piece]):
                if out and out[-1][0] + out[-1][1] == at:
                    out[-1] = (out[-1][0], out[-1][1] + length)
                else:
                    out.append((at, length))
            self.free = out


class Pool:
    def __init__(self, fd):
        self.fd = fd

    def __del__(self):
        os.close(self.fd)


class Buffer:
    def __init__(self, pool, at, stride, height, piece):
        self.pool, self.at, self.stride, self.height, self.piece = pool, at, stride, height, piece
        self.surface, self.old = None, []  # where it was shown last, and which rows changed there since

    def copy(self, memory, rows):
        parts = []
        for top, bottom in rows:
            step = max(1 << 20, (bottom - top) * self.stride // WORKERS + PAGE)
            parts += [(a, min(a + step, bottom * self.stride))
                      for a in range(top * self.stride, bottom * self.stride, step)]
        if len(parts) == 1:
            self.part(memory, *parts[0])
        else:  # one processor alone is too slow for big windows on fast monitors
            for _ in copiers.map(lambda p: self.part(memory, *p), parts):
                pass

    def part(self, memory, a, b):
        while a < b:
            n = os.preadv(self.pool.fd, [memory.view[self.piece[0] + a:self.piece[0] + b]], self.at + a)
            if n <= 0:
                raise Refused("a program's picture is cut short")
            a += n


class Surface:
    def __init__(self):
        self.buffer, self.fresh, self.rows, self.all = None, False, [], False
        self.scale, self.odd = 1, False  # odd: turned or stretched


def merged(rows, height):
    out = []
    for top, bottom in sorted((max(0, a), min(height, b)) for a, b in rows):
        if top >= bottom:
            continue
        if out and top <= out[-1][1] + 16:
            out[-1] = (out[-1][0], max(out[-1][1], bottom))
        else:
            out.append((top, bottom))
    return out


class Program:
    """One program's connection."""
    def __init__(self, app, host, memory):
        self.app, self.host, self.memory = Side(app), Wire(host), memory
        self.objects = {1: "wl_display"}
        self.pools, self.buffers, self.surfaces = {}, {}, {}
        self.pid = struct.unpack("3i", app.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[0]
        self.host.kill = lambda: threading.Thread(target=self.kill, daemon=True).start()

    def kill(self):
        """Alt+F4 on the main system. Older programs share one window: there it's the one in front."""
        pid = self.pid
        with open(f"/proc/{pid}/comm") as f:
            older = f.read().strip() == "Xwayland"
        if older:
            def prop(*args):
                r = subprocess.run(["xprop", "-display", ":0", *args], stdout=subprocess.PIPE, text=True, timeout=5)
                return r.stdout.split()[-1] if r.stdout else ""
            window = prop("-root", "_NET_ACTIVE_WINDOW")
            if window.startswith("0x") and int(window, 16):
                owner = prop("-id", window, "_NET_WM_PID")
                if not owner.isdigit():
                    subprocess.run(["xkill", "-display", ":0", "-id", window], timeout=5)
                    return
                pid = int(owner)
        os.kill(pid, signal.SIGKILL)

    def run(self):
        app, host = self.app, self.host
        try:
            while True:
                app.flush()
                host.flush()
                poll = select.poll()
                app.watch(poll)
                host.watch(poll)
                events = dict(poll.poll())
                more = app.ready(events)
                for m in app.messages():
                    self.request(*m)
                if not more:
                    host.flush()
                    return
                more = host.ready(events)
                for m in host.messages():
                    self.event(*m)
                if not more:
                    app.flush()
                    return
        except Refused as e:
            print("window closed:", e, file=sys.stderr)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            app.sock.close()
            host.sock.close()
            time.sleep(1)  # until the desktop has let go of it too
            for b in self.buffers.values():
                self.memory.give(b.piece)

    def request(self, obj, op, body):
        iface = self.objects.get(obj)
        if iface is None or op >= len(INTERFACES[iface][1]):
            raise Refused(f"unknown request {iface}.{op}")
        name, kinds, makes, ends = INTERFACES[iface][1][op]
        if (iface, name) == ("wl_registry", "bind"):
            _, what, _, new = unpack("usun", body, self.app.fds)
            if what not in INTERFACES:
                raise Refused(f"unknown interface {what}")
            self.objects[new] = what
            return self.host.send(obj, op, body)
        args = unpack(kinds, body, self.app.fds)
        fds = [a for k, a in zip(kinds, args) if k == "h"]
        if makes:
            self.objects[args[kinds.index("n")]] = makes
        if iface == "wl_shm" and name == "create_pool":
            self.pools[args[0]] = Pool(args[1])
            body, fds = pack(kinds, (args[0], SHARED, POOL_SIZE))
        elif iface == "wl_shm_pool":
            if name == "resize":
                return None
            if name == "create_buffer":
                new, at, width, height, stride, form = args
                if at < 0 or height <= 0 or stride <= 0 or width <= 0:
                    raise Refused("bad picture size")
                piece = self.memory.take(stride * height)
                self.buffers[new] = Buffer(self.pools[obj], at, stride, height, piece)
                body, fds = pack(kinds, (new, piece[0], width, height, stride, form))
            else:
                self.pools.pop(obj, None)
        elif iface == "wl_surface":
            self.surface(obj, name, args)
        elif name == "create_surface":
            self.surfaces[args[0]] = Surface()
        elif name == "get_viewport" and args[1] in self.surfaces:
            self.surfaces[args[1]].odd = True
        if ends and obj >= 0xFF000000:
            self.objects.pop(obj, None)
        return self.host.send(obj, op, body, fds)

    def surface(self, obj, name, args):
        s = self.surfaces[obj]
        if name == "attach":
            s.buffer, s.fresh = self.buffers.get(args[0]), True
        elif name == "damage_buffer":
            s.rows.append((args[1], args[1] + args[3]))
        elif name == "damage":
            s.rows.append((args[1] * s.scale, (args[1] + args[3]) * s.scale))
            s.all |= s.odd
        elif name == "set_buffer_scale":
            s.scale = args[0]
        elif name == "set_buffer_transform":
            s.odd |= args[0] != 0
        elif name == "destroy":
            del self.surfaces[obj]
        elif name == "commit" and (s.fresh or s.rows):
            if b := s.buffer:
                rows = [(0, b.height)] if s.all or b.surface is not s else s.rows
                if not s.all:
                    for other in self.buffers.values():
                        if other.surface is s and other is not b:  # it misses this change
                            other.old = merged(other.old + s.rows, other.height)
                else:
                    for other in self.buffers.values():
                        if other.surface is s:
                            other.surface = None
                b.copy(self.memory, merged(rows + b.old, b.height))
                b.surface, b.old = s, []
            s.fresh, s.rows, s.all = False, [], False

    def event(self, obj, op, body):
        iface = self.objects.get(obj)
        if iface is None:
            return  # for something that's just been ended
        name, kinds, makes, _ = INTERFACES[iface][2][op]
        args = unpack(kinds, body, self.host.fds)
        if makes:
            self.objects[args[kinds.index("n")]] = makes
        if name == "delete_id" and iface == "wl_display":
            self.objects.pop(args[0], None)
            if b := self.buffers.pop(args[0], None):
                self.memory.give(b.piece)
        self.app.send(obj, op, body, [a for k, a in zip(kinds, args) if k == "h"])


def connect():
    if path := os.environ.get("MCOS_HOST"):
        s = socket.socket(socket.AF_UNIX)
        s.connect(path)
        return s
    for n in range(50):  # the desktop's side may just be starting
        s = socket.socket(socket.AF_VSOCK)
        try:
            s.connect((socket.VMADDR_CID_HOST, int(os.environ.get("MCOS_PORT", 6000))))
            return s
        except OSError:
            s.close()
            if n == 49:
                raise
            time.sleep(0.2)
    return None


def serve(app, memory):
    try:
        host = connect()
    except OSError as e:
        print("no desktop:", e, file=sys.stderr)
        app.close()
        return
    Program(app, host, memory).run()


def main():
    memory = Memory()
    path = os.path.join(os.environ["XDG_RUNTIME_DIR"], sys.argv[1])
    if os.path.exists(path):
        os.unlink(path)
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(path)
    listener.listen(64)
    while True:
        app, _ = listener.accept()
        threading.Thread(target=serve, args=(app, memory), daemon=True).start()


if __name__ == "__main__":
    main()
